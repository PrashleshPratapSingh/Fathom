"""Find which step made a run fail, and prove it by running the agent again.

    recording = record(agent, "order A1")
    cause = find_cause(recording, failed=lambda run: run.result != "refund")
    print(cause.explanation)

Two stages, on separate replays:

1. Search. `StepSearch` picks the replays that narrow down the step fastest.
2. Proof. Fresh replays compare "redo this step" with "keep it and redo only what follows",
   in pairs, until the difference is clear. If the step made no difference, both would fail
   equally often, and that is called "proven" at most 5% of the time, whatever the search
   believed and however long the comparison went on.

If the proof fails, the search learns from its replays and goes on, and a second proof on
fresh replays may follow. The two share the 5%, most of it for the first.

A step here includes the untraced code between it and the next traced step.
"""

import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from fathom_sdk.attempt import attempts
from fathom_sdk.replay import Call, Recording, Replay, ReplayError, Step, run_sync, why_stopped
from fathom_sdk.search import Bet, StepSearch, pairs_that_can_prove

_ALPHAS = (0.04, 0.01)  # chance of a false proof at the first and at the second attempt
_MOST_PAIRS = 20  # a difference that does not show in this many pairs of replays is not worth more
_STILL_FAILS = 0.3  # failing this often after the guilty step is redone hints at a second one


@dataclass
class Cause:
    """The outcome of a search. `step` is None when no single step decides."""

    step: Step | None
    confidence: float  # how sure the search was, before the proof
    proven: bool
    explanation: str
    replays: int
    p_value: float | None = None
    fail_rate_redone: float | None = None  # when the step is done again
    fail_rate_kept: float | None = None  # when it is kept and only later steps are done again
    blocked_by: str | None = None  # a step that writes and stopped the replays
    belief: dict[int | None, float] = field(default_factory=dict)  # probability per step index
    history: list[tuple[int, bool]] = field(default_factory=list)  # (replayed from, failed) that the search learned from
    restarts: dict[int, tuple[int, int]] = field(default_factory=dict)  # per step: (failed, all) replays that started there
    blame: dict[int, float] = field(default_factory=dict)  # per step: how much it raised the chance of failing, as far as is known


def find_cause(recording: Recording, failed: Callable[[Recording | Replay], bool], **options) -> Cause:
    """Find the step that made the recorded run fail. See `find_cause_async` for the options."""
    return run_sync(find_cause_async(recording, failed, **options))


async def find_cause_async(
    recording: Recording,
    failed: Callable[[Recording | Replay], bool],
    *,
    budget: int = 100,
    confidence: float = 0.95,
    hints: dict[int, float] | None = None,
    decisive: float = 0.5,
    steps: range | None = None,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seed: int | None = None,
) -> Cause:
    """Find the step that made the recorded run fail.

    Args:
        recording: A failed run.
        failed: Tells a bad outcome from a good one. Gets an object with `result` and `error`.
        budget: The most replays to run, search and proof together.
        confidence: How sure the search must be before it moves on to the proof.
        hints: Suspicion per step index, from an LLM judge for example. A wrong hint costs replays, not accuracy.
        decisive: How likely it is, before any replay, that a single step decided. `survey_failures(...).ceiling()`
            gives the largest value your agent's failures allow. Lower values end hopeless searches sooner and
            miss more steps with a weak effect. The proof is equally strict with any value.
        steps: Search only this part of the run, `range(0, 10)` for example. Two steps can both have decided a failure:
            after one is proven, search the steps before it for the other.
        parallel: Replays to run at the same time. Faster, but a few more replays, as each round is planned ahead.
        simulate: Stand-ins for steps that write, by step name.
        seed: Makes Python's `random` repeatable. It does not control a model's own sampling.
    """
    if not failed(recording):
        raise ValueError("this run did not fail, so there is no cause to find")
    count = len(recording.steps)
    if steps is not None and not (isinstance(steps, range) and steps.step == 1 and 0 <= steps.start < steps.stop <= count):
        raise ValueError(f"steps must be a range within the run's {count} steps, not {steps}")
    probe = Probe(recording, failed, simulate, seed, parallel)
    await probe.check()

    search = StepSearch(count, costs=costs_from_each_step(recording), hints=hints, decisive=decisive, allowed=steps)
    cause = await _attempt(recording, probe, search, budget, confidence, _ALPHAS[0])
    if cause.p_value is not None and not cause.proven and pairs_that_can_prove(_ALPHAS[1]) <= (budget - probe.count) // 2:
        cause = await _attempt(recording, probe, search, budget, confidence, _ALPHAS[1])
    cause.replays, cause.restarts = probe.count, {index: (bad, tried) for index, (bad, tried) in sorted(probe.restarts.items())}
    if cause.proven and cause.step.index and cause.fail_rate_redone >= _STILL_FAILS:
        cause.explanation += (
            f" Even so, redoing it still failed {cause.fail_rate_redone:.0%} of the time, so an earlier step may matter too. "
            f"To look for one, pass steps=range(0, {cause.step.index}). share_blame shows how much each step contributed."
        )
    if probe.changed_inputs:
        cause.explanation += _changed_inputs(recording, probe.changed_inputs)
    return cause


async def _attempt(recording, probe: "Probe", search: StepSearch, budget: int, confidence: float, alpha: float) -> Cause:
    """Search until sure enough, then try to prove it."""
    reserve = min(20, budget // 3)
    while probe.count < budget - reserve and not search.is_settled(confidence):
        indices = search.next_probes(min(probe.parallel, budget - reserve - probe.count))
        for index, outcome in zip(indices, await probe.fail(indices)):
            if outcome is not None:
                search.update(index, outcome)
                probe.history.append((index, outcome))
        if probe.is_stuck():
            break
    index, sure = search.best()
    cause = Cause(None, sure, False, "", 0, belief=search.posterior(), history=probe.history, blame=search.blame())
    if probe.is_stuck():
        _explain_block(cause, probe)
    elif index is None:
        cause.explanation = _no_step(probe.history)
    else:
        cause.step = recording.steps[index]
        await _prove(cause, probe, search, budget, alpha)
    return cause


async def _prove(cause: Cause, probe: "Probe", search: StepSearch, budget: int, alpha: float):
    """Compare redoing the step with keeping it, on replays the search has not seen, until the difference is clear."""
    index = cause.step.index
    following = index + 1 if index + 1 < len(probe.recording.steps) else None
    name = f"'{cause.step.name}' (steps[{index}])"
    bet = Bet(*search.rates(index))
    redone, kept = [], []
    while (room := min(_MOST_PAIRS - len(redone), (budget - probe.count) // 2)) > 0 and bet.p_value > alpha and not bet.is_hopeless:
        pairs = min(room, max(1, probe.parallel // 2))
        outcomes = await probe.fail([index, following] * pairs, stop_when_blocked=True)
        if None in outcomes:
            # Leaving this replay out would bias the comparison: runs that write may end well more often than others.
            _explain_block(cause, probe, f"The search points at {name}, but this cannot be proven yet. ")
            return
        for pair in zip(outcomes[::2], outcomes[1::2]):
            bet.add(*pair)
            redone.append(pair[0])
            kept.append(pair[1])
    if not redone:
        cause.explanation = f"The search points at {name}, but no replays were left to prove it."
        return
    cause.p_value = bet.p_value
    cause.fail_rate_redone = sum(redone) / len(redone)
    cause.fail_rate_kept = sum(kept) / len(kept)
    cause.proven = cause.p_value <= alpha
    if not cause.proven:
        for start, outcome in [(index, o) for o in redone] + [(following, o) for o in kept]:
            if start in search.allowed:  # not for None, where everything was restored, nor for steps left out
                search.update(start, outcome)
                probe.history.append((start, outcome))
    cause.explanation = (
        f"Doing {name} again, the run failed {sum(redone)} of {len(redone)} times. "
        f"Keeping it and redoing only what follows, it failed {sum(kept)} of {len(kept)} times. "
    ) + ("So this step decided the failure." if cause.proven else "That is not enough to prove it.")


def _explain_block(cause: Cause, probe: "Probe", start: str = ""):
    cause.blocked_by = name = probe.blocked.most_common(1)[0][0]
    cause.explanation = f"{start}Replays called '{name}' in a new way and stopped there. {why_stopped(probe.stops[name])}."


class Probe:
    """Runs replays and judges them, keeping count."""

    def __init__(self, recording, failed, simulate, seed, parallel):
        self.recording, self.failed, self.simulate, self.parallel = recording, failed, simulate, max(1, parallel)
        self.seeds = random.Random(seed)
        self.count = 0
        self.blocked = Counter()
        self.stops: dict[str, Call] = {}
        self.history: list[tuple[int, bool]] = []
        self.restarts: dict[int, list[int]] = {}
        self.changed_inputs: list[int] = []  # steps that get other inputs even when nothing is redone

    async def check(self):
        """With every step restored, the run must fail as it did."""
        if not self.recording.steps or not (await self.fail([None]))[0]:
            raise ReplayError("something outside the traced steps decides the outcome, so no traced step can be blamed")

    async def fail(self, starts: list[int | None], stop_when_blocked: bool = False) -> list[bool | None]:
        """Replay from each of these steps (None restores everything). An outcome of None means a write stopped it."""
        outcomes = []
        while len(outcomes) < len(starts) and not (stop_when_blocked and None in outcomes):
            now = [(self.recording, index) for index in starts[len(outcomes) :][: self.parallel]]
            for run, outcome in await attempts(now, self.failed, parallel=self.parallel, simulate=self.simulate, seeds=self.seeds):
                self.count += 1
                outcomes.append(outcome)
                if run.from_step is None:
                    self.changed_inputs = run.changed_inputs
                elif outcome is not None:
                    counts = self.restarts.setdefault(run.from_step, [0, 0])
                    counts[0] += outcome
                    counts[1] += 1
                if outcome is None:
                    self.blocked[run.stopped_at.name] += 1
                    self.stops[run.stopped_at.name] = run.stopped_at
        return outcomes

    def is_stuck(self) -> bool:
        blocked = self.blocked.total()
        return blocked >= 3 and blocked > len(self.history)


def costs_from_each_step(recording: Recording) -> list[int]:
    """Model calls a replay from each step has to repeat, plus one for the rest."""
    costs, calls = [], 1
    for step in reversed(recording.steps):
        calls += step.kind in ("llm_call", "agent_decision")
        costs.append(calls)
    return costs[::-1]


def _changed_inputs(recording: Recording, indices: list[int]) -> str:
    return (
        f" Note: even with every step restored, {len(indices)} of {len(recording.steps)} steps got other inputs than in the "
        f"recording, first '{recording.steps[indices[0]].name}' (steps[{indices[0]}]). A new id or the time of day is "
        "harmless. Something the agent remembers from the run before is not."
    )


def _no_step(history) -> str:
    if all(failed for _, failed in history):
        return (
            f"The run always failed again ({len(history)} of {len(history)} replays), whichever step it restarted from. "
            "The agent repeats this mistake, so look at its prompt, model or tools rather than at one step."
        )
    return "The run sometimes recovers, but no single step makes the difference. share_blame shows how much each step contributed."
