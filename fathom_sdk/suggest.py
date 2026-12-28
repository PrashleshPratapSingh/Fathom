"""Let a model suggest how to fix a failure, and keep only what replays prove.

    def ask(prompt):                      # any model you like, as a function from text to text
        return client.responses.create(model="...", input=prompt).output_text

    found = suggest_fix(recording, failed, cause, ask, goal="the refund must follow the policy")
    print(found.explanation)              # Adding this rule at 'model' (steps[4]) ...
    print(found.rule)

The model sees the guilty step: what it was asked, what it answered, and an answer that turned out well if there is one.
It proposes a few rules. Each is added to the prompt of that step and tried on a few replays, and the best one has to
prove itself on fresh replays. A model is often convinced of rules that do nothing; those do not get through.
"""

import inspect
import json
import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from fathom_sdk.attempt import attempts
from fathom_sdk.cause import Cause
from fathom_sdk.replay import MODEL_CALLS, Change, Recording, Replay, ReplayError, Step, run_sync, why_stopped
from fathom_sdk.search import Bet
from fathom_sdk.serialize import to_jsonable

_ALPHA = 0.05
_TRIES = 4  # replays per rule before one is chosen
_MOST_PAIRS = 25
_LONGEST = 6000  # characters of a prompt or an answer that are shown to the model

_PROMPT = """An AI agent failed at a task. {found}
{goal}
{seen}
{better}
Suggest {count} different rules to add to the instructions of {place}, so that it makes this kind of mistake less often.
Each rule is one or two short sentences, says what to do, and holds for other cases of this task too. Never give away the
answer to this case. Reply with a JSON list of {count} strings and nothing else."""


@dataclass
class Suggestion:
    """The best rule that was found, and whether it helps."""

    rule: str | None  # None if no rule did better than chance on the first tries
    works: bool
    explanation: str
    step: Step
    change: Change | None = None  # to try it yourself: recording.replay(step.index, change)
    fail_rate_before: float | None = None
    fail_rate_after: float | None = None
    p_value: float | None = None
    replays: int = 0
    tried: dict[str, float] = field(default_factory=dict)  # every rule, and how often the run failed with it at first


def suggest_fix(recording: Recording, failed: Callable[[Recording | Replay], bool], cause: Cause, ask: Callable[[str], str], **options) -> Suggestion:
    """Find a rule that makes the recorded case fail less often. See `suggest_fix_async` for the options."""
    return run_sync(suggest_fix_async(recording, failed, cause, ask, **options))


async def suggest_fix_async(
    recording: Recording,
    failed: Callable[[Recording | Replay], bool],
    cause: Cause,
    ask: Callable[[str], str],
    *,
    goal: str = "",
    rules: int = 4,
    add_rule: Callable[[dict, str], dict] | None = None,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seed: int | None = None,
) -> Suggestion:
    """Find a rule that makes the recorded case fail less often.

    A rule without effect is said to work at most 5% of the time, however many rules were tried first.

    Args:
        recording: The failed run.
        failed: Tells a bad outcome from a good one, as in `find_cause`.
        cause: What `find_cause` said about it. If no single step is to blame, the rule goes into every model call.
        ask: Sends a text to a model and returns its answer. It may be async.
        goal: What the agent should have done, in a sentence. Helps the model a lot.
        rules: How many rules to try.
        add_rule: Adds a rule to the input of the step, given that input and the rule, and returns the arguments that
            change. Needed only if the step takes neither messages nor a text called prompt, instructions or system.
        parallel: Replays to run at the same time.
        simulate: Stand-ins for steps that write, by step name.
        seed: Makes Python's `random` repeatable.
    """
    everywhere = cause.step is None
    step = cause.step or next((step for step in recording.steps if step.kind in MODEL_CALLS and not step.has_children), None)
    if step is None or step.kind not in MODEL_CALLS:
        raise ReplayError("a rule can only be added to a model call, and this failure was not decided by one")
    add_rule = add_rule or add_rule_to_prompt
    calls = [step] if not everywhere else [step for step in recording.steps if step.kind in MODEL_CALLS]
    if not any(_added(add_rule, call.input, "") for call in calls):
        add_rule(step.input, "")  # says what is missing, before anything is spent
    seeds = random.Random(seed)

    def with_rule_added(rule):
        return Change(every=lambda asked: _added(add_rule, asked, rule)) if everywhere else Change(input=add_rule(step.input, rule))

    async def count(change, times):
        starts = [(recording, step.index)] * times
        runs = await attempts(starts, failed, change, parallel=parallel, simulate=simulate, seeds=seeds)
        for run, outcome in runs:
            if outcome is None:
                raise ReplayError(why_stopped(run.stopped_at))
        return runs

    plain = await count(Change(), _TRIES)
    better = next((run.calls[0].output for run, outcome in plain if not outcome and run.calls and run.calls[0].error is None), None)
    base = sum(outcome for _, outcome in plain) / _TRIES
    answer = ask(_prompt_for_run(recording, goal, rules) if everywhere else _prompt(step, better, goal, rules))
    proposed = _rules(await answer if inspect.isawaitable(answer) else answer)[:rules]
    if not proposed:
        raise ValueError("the model did not answer with a JSON list of rules")

    found = Suggestion(None, False, "", step, replays=_TRIES)
    for rule in proposed:
        outcomes = [outcome for _, outcome in await count(with_rule_added(rule), _TRIES)]
        found.replays += _TRIES
        found.tried[rule] = sum(outcomes) / _TRIES
    rule = min(found.tried, key=found.tried.get)
    where = "every model call" if everywhere else f"'{step.name}' (steps[{step.index}])"
    if found.tried[rule] >= max(base, 0.25):  # not even lucky
        found.explanation = f"None of {len(proposed)} rules helped {'in' if everywhere else 'at'} {where} on the first tries. Look at what the step is given rather than at how it is told."
        return found

    found.rule, found.change = rule, with_rule_added(rule)
    bet, with_rule, without = Bet(0.2, 0.8), [], []  # four tries say too little to expect anything more precise
    while len(without) < _MOST_PAIRS and bet.p_value > _ALPHA and not bet.is_hopeless:
        pairs = min(_MOST_PAIRS - len(without), max(1, parallel // 2))
        after = [outcome for _, outcome in await count(found.change, pairs)]
        before = [outcome for _, outcome in await count(Change(), pairs)]
        for pair in zip(after, before):
            bet.add(*pair)
        with_rule += after
        without += before
    found.replays += len(with_rule) + len(without)
    found.p_value = bet.p_value
    found.works = bet.p_value <= _ALPHA
    if without:
        found.fail_rate_before, found.fail_rate_after = sum(without) / len(without), sum(with_rule) / len(with_rule)
        counted = f"Without it, the run failed {sum(without)} of {len(without)} times from there. With it, {sum(with_rule)} of {len(with_rule)} times. "
    else:
        counted = "It did no better than nothing on the first tries. "
    found.explanation = f'Adding this rule {"to" if everywhere else "at"} {where}: "{rule}" {counted}' + (
        "So the rule works on this case. Put it into the agent's prompt, and check other cases with `fathom check`."
        if found.works
        else "That is not enough to say it helps."
    )
    return found


def add_rule_to_prompt(asked: dict, rule: str) -> dict:
    """The arguments of a model call that change when a rule is added: the system message, or a text with the instructions."""
    for name in ("instructions", "system", "system_instructions", "system_prompt"):
        if isinstance(asked.get(name), str):
            return {name: f"{asked[name]}\n\n{rule}"}
    for name, value in asked.items():
        if isinstance(value, list) and value and all(isinstance(message, dict) and "role" in message for message in value):
            first = value[0]
            if first["role"] not in ("system", "developer"):
                return {name: [{"role": "system", "content": rule}, *value]}
            if isinstance(first.get("content"), list):
                content = [*first["content"], {"type": "text", "text": rule}]
            else:
                content = f"{first.get('content') or ''}\n\n{rule}"
            return {name: [{**first, "content": content}, *value[1:]]}
    texts = [name for name, value in asked.items() if isinstance(value, str)]
    if name := next((name for name in ("prompt", "input", "question") if name in texts), texts[0] if len(asked) == 1 and texts else None):
        return {name: f"{asked[name]}\n\n{rule}"}
    raise ValueError("this step takes no messages and no prompt; pass add_rule to say where a rule goes")


def _added(add_rule, asked: dict, rule: str) -> dict:
    try:
        return add_rule(asked, rule)
    except ValueError:  # this call has no instructions, others do
        return {}


def _prompt_for_run(recording: Recording, goal: str, count: int) -> str:
    steps = [step for step in recording.steps if not step.has_children]
    each = max(300, 2 * _LONGEST // max(1, len(steps)))
    told = "\n\n".join(f"{n}. {step.name}\nasked: {_shown(step.input, each)}\nanswered: {_answer(step, each)}" for n, step in enumerate(steps, 1))
    return _PROMPT.format(
        found="Replays showed that no single step is to blame: it makes the mistake again, wherever it starts over.",
        goal=f"What the agent should do: {goal}\n" if goal else "",
        seen=f"All its steps, in order:\n<steps>\n{told}\n</steps>",
        better="",
        place="the agent",
        count=count,
    )


def _answer(step: Step, longest: int = _LONGEST) -> str:
    return _shown(step.output, longest) if step.error is None else f"It raised {type(step.error).__name__}: {step.error}"


def _prompt(step: Step, better, goal: str, count: int) -> str:
    seen = f"What the step was asked:\n<asked>\n{_shown(step.input)}\n</asked>\n\nWhat it answered, after which the run failed:\n<answer>\n{_answer(step)}\n</answer>"
    return _PROMPT.format(
        found="Replays showed that this step decided the failure.",
        goal=f"What the agent should do: {goal}\n" if goal else "",
        seen=seen,
        place="this step",
        better=f"\nWhat it answered on another try, after which the run went well:\n<better>\n{_shown(better)}\n</better>\n" if better is not None else "",
        count=count,
    )


def _shown(value, longest: int = _LONGEST) -> str:
    value = to_jsonable(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
    half = longest // 2
    return text if len(text) <= longest else f"{text[:half]}\n[...]\n{text[-half:]}"


def _rules(answer: str) -> list[str]:
    """The list in the answer, also if the model wrote something around it."""
    for start in (found.start() for found in re.finditer(r"\[", answer)):
        try:
            value, _ = json.JSONDecoder().raw_decode(answer[start:])
        except ValueError:
            continue
        rules = [rule.strip() for rule in value if isinstance(rule, str) and rule.strip()] if isinstance(value, list) else []
        if rules:
            return list(dict.fromkeys(rules))
    return []
