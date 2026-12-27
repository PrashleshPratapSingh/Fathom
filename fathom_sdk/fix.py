"""Prove that a fix helps, by running the failed case again with it and without it.

    fix = prove_fix(recording, failed, step=4, change=Change(input={"prompt": better}))
    fix = prove_fix(recording, failed, agent=improved_agent)
    print(fix.explanation)

And keep the failure from coming back, in an ordinary test:

    recording = Recording.load("case.json", agent)
    assert fail_rate(recording, failed) <= 0.2
"""

import copy
import random
from collections.abc import Callable
from dataclasses import dataclass

from fathom_sdk.attempt import attempts
from fathom_sdk.replay import Change, Recording, Replay, ReplayError, run_sync
from fathom_sdk.search import fisher_one_sided

_ALPHA = 0.05
_UNCHANGED = Change()


@dataclass
class Fix:
    """How often the case fails without and with the fix."""

    works: bool
    explanation: str
    fail_rate_before: float
    fail_rate_after: float
    p_value: float
    replays: int


def prove_fix(recording: Recording, failed: Callable[[Recording | Replay], bool], **options) -> Fix:
    """Test whether a fix makes the recorded case fail less often. See `prove_fix_async` for the options."""
    return run_sync(prove_fix_async(recording, failed, **options))


async def prove_fix_async(
    recording: Recording,
    failed: Callable[[Recording | Replay], bool],
    *,
    step: int = 0,
    change: Change = _UNCHANGED,
    agent: Callable | None = None,
    each: int = 10,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seed: int | None = None,
) -> Fix:
    """Test whether a fix makes the recorded case fail less often.

    A fix without effect is called one at most 5% of the time. That holds per call, so
    trying many fixes until one passes needs a second, fresh call for the winner.

    Args:
        recording: The run to repeat.
        failed: Tells a bad outcome from a good one, as in `find_cause`.
        step: Where the replays start. Earlier steps are restored on both sides.
        change: What to do differently at that step.
        agent: A changed version of the recorded function.
        each: Replays without the fix, and the same number with it.
        parallel: Replays to run at the same time.
        simulate: Stand-ins for steps that write, by step name.
        seed: Makes Python's `random` repeatable.
    """
    if change is _UNCHANGED and agent is None:
        raise ValueError("pass a change or a changed agent to compare with the recorded one")
    changed = copy.copy(recording)
    if agent:
        changed.agent, changed.is_async = agent, None
    seeds = random.Random(seed)
    before = await _failures(recording, failed, step, _UNCHANGED, each, parallel, simulate, seeds)
    after = await _failures(changed, failed, step, change, each, parallel, simulate, seeds)
    p_value = fisher_one_sided(after, each, before, each)
    works = p_value <= _ALPHA
    explanation = (
        f"Without the fix, the case failed {before} of {each} times. With it, {after} of {each} times. "
        + ("So the fix works." if works else "That is not enough to say it helps.")
    )
    return Fix(works, explanation, before / each, after / each, p_value, 2 * each)


def fail_rate(
    recording: Recording,
    failed: Callable[[Recording | Replay], bool],
    *,
    step: int = 0,
    replays: int = 10,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seed: int | None = None,
) -> float:
    """How often the recorded case fails when it is done again from `step`, with the agent's code of today."""
    failures = _failures(recording, failed, step, _UNCHANGED, replays, parallel, simulate, random.Random(seed))
    return run_sync(failures) / replays


async def _failures(recording, failed, step, change, replays, parallel, simulate, seeds) -> int:
    starts = [(recording, step)] * replays
    failures = 0
    for run, outcome in await attempts(starts, failed, change, parallel=parallel, simulate=simulate, seeds=seeds):
        if outcome is None:
            name = run.stopped_at.name
            raise ReplayError(f"'{name}' writes, so it was not run. Pass simulate={{'{name}': ...}} to say what it would return")
        failures += outcome
    return failures
