"""Share a failure out among the steps that caused it together.

    shared = share_blame(recording, failed)
    print(shared.explanation)

`find_cause` looks for one step that decided a failure. Often several did a part of the damage. Let f be the chance
that the run fails given what has happened so far. The blame of a step is how far it moved f up. So the parts, together
with the chance of failing that was there from the start, always add up to 100%.

This spends its replays where f is known least, over the whole run. It estimates; it does not prove. To prove one of
the steps, pass a part of the run to `find_cause`: steps=range(0, k).
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field

from fathom_sdk.cause import Probe, costs_from_each_step
from fathom_sdk.replay import Recording, Replay, ReplayError, Step, run_sync, why_stopped
from fathom_sdk.search import StepSearch

_LIKELY = 0.8  # chance of a jump from which on a step is listed
_WORTH_NAMING = 0.15  # and the least blame


@dataclass
class Share:
    """The part of one step."""

    step: Step
    blame: float  # how much it raised the chance of failing
    chance: float  # how likely it is that it raised it by 20 points or more


@dataclass
class SharedBlame:
    """How a failure came about, step by step."""

    from_start: float  # chance of failing before the first step: the part of the prompt, the model, the tools and the task
    shares: list[Share]  # steps that very likely did a good part of the damage, most to blame first
    by_step: dict[int, float]  # the blame of every step, by index
    replays: int
    explanation: str
    restarts: dict[int, tuple[int, int]] = field(default_factory=dict)  # per step: (failed, all) replays that started there


def share_blame(recording: Recording, failed: Callable[[Recording | Replay], bool], **options) -> SharedBlame:
    """Estimate how much each step contributed to a failure. See `share_blame_async` for the options."""
    return run_sync(share_blame_async(recording, failed, **options))


async def share_blame_async(
    recording: Recording,
    failed: Callable[[Recording | Replay], bool],
    *,
    budget: int = 120,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seed: int | None = None,
) -> SharedBlame:
    """Estimate how much each step contributed to a failure.

    Args:
        recording: A failed run.
        failed: Tells a bad outcome from a good one, as in `find_cause`.
        budget: How many replays to run. More give a sharper picture.
        parallel: Replays to run at the same time.
        simulate: Stand-ins for steps that write, by step name.
        seed: Makes Python's `random` repeatable.
    """
    if not failed(recording):
        raise ValueError("this run did not fail, so there is no blame to share")
    probe = Probe(recording, failed, simulate, random.Random(seed).getrandbits(32), parallel)
    await probe.check()
    search = StepSearch(len(recording.steps), costs=costs_from_each_step(recording), decisive=0.9, shared=True)
    while probe.count < budget:
        # In a round of several, the first goes where most is unknown and the others to the next best places.
        starts = search.widest_gaps(min(probe.parallel, budget - probe.count))
        for index, outcome in zip(starts, await probe.fail(starts)):
            if outcome is None:
                raise ReplayError(why_stopped(next(iter(probe.stops.values()))))
            search.update(index, outcome)
    by_step = search.blame()
    shares = [Share(step, by_step[step.index], search.chance_of_jump(step.index)) for step in recording.steps]
    shares = [share for share in shares if share.chance >= _LIKELY and share.blame >= _WORTH_NAMING]
    shares.sort(key=lambda share: -share.blame)
    from_start = search.fail_rate(0)
    return SharedBlame(
        from_start, shares, by_step, probe.count, _explain(from_start, shares), {i: (bad, n) for i, (bad, n) in sorted(probe.restarts.items())}
    )


def _explain(from_start: float, shares: list[Share]) -> str:
    start = f"Started over, this case fails about {from_start:.0%} of the time. "
    if not shares:
        if from_start >= 0.8:
            return start + "So it was nearly lost before the first step: look at the agent's prompt, model or tools."
        return start + "No step stands out. Several may have done a little damage each, or more replays are needed."
    names = [f"'{share.step.name}' (steps[{share.step.index}]) raised that by about {share.blame:.0%}" for share in shares]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return start + listed + "."
