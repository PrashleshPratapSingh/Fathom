"""Replays and their verdicts, for everything that counts how often a case fails.

A replay in which the model could not be reached says nothing about the agent, whatever the agent
made of it. Counting it would blame the agent for a rate limit. So it is run again after a pause.
"""

import asyncio
import random
from collections.abc import Callable, Sequence

from fathom_sdk.loops import pause, settle
from fathom_sdk.replay import Change, Recording, Replay, ReplayError, fingerprint, python_random_kept, run_sync

_WAITS = (1, 2, 4, 8, 16)  # seconds between tries

# Error classes of openai, anthropic, httpx, requests and aiohttp, known by name because none of them is required.
_UNREACHABLE = {"ConnectionError", "TimeoutError", "Timeout", "APIConnectionError", "TransportError", "ClientConnectionError"}
_REFUSED = {401, 402, 403, 408, 409, 429}  # key, quota, timeout or rate limit

_sleep = pause


async def attempt(
    recording: Recording,
    failed: Callable[[Recording | Replay], bool],
    from_step: int | None,
    change: Change = Change(),
    *,
    simulate: dict[str, Callable] | None,
    seed: int,
) -> tuple[Replay, bool | None]:
    """Replay and judge. The verdict is None when a step that writes stopped the replay."""
    expected = any(step.kind == "llm_call" and _is_outage(step.error) for step in recording.steps)
    for wait in (*_WAITS, None):
        run = await recording.replay_async(from_step, change, simulate=simulate, seed=seed)
        error = None if expected else _outage(run)
        if error is None:
            break
        if wait is None:
            raise ReplayError(
                f"the model could not be reached, so nothing can be said about the agent: {type(error).__name__}: {error}"
            )
        await _sleep(wait)
    if run.stopped_at:
        return run, None
    try:
        return run, bool(failed(run))
    except Exception:
        if run.error is None:
            raise
        return run, True  # it raised instead of giving the result that `failed` wanted to read


async def attempts(
    starts: Sequence[tuple[Recording, int | None]],
    failed: Callable[[Recording | Replay], bool],
    change: Change = Change(),
    *,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seeds: random.Random | None = None,
) -> list[tuple[Replay, bool | None]]:
    """One attempt from each start, up to `parallel` at a time, in the order asked for.

    An ordinary function runs in threads, an async one in the loop it always had. Agents that draw
    from Python's `random` run one at a time: there is only one generator, and each replay rewinds it.
    """
    seeds = seeds or random.Random()
    jobs = [
        lambda start=start, seed=seeds.getrandbits(32): attempt(start[0], failed, start[1], change, simulate=simulate, seed=seed)
        for start in starts
    ]
    if parallel <= 1 or len(jobs) <= 1 or any(recording.uses_random for recording, _ in starts):
        return [await job() for job in jobs]
    with python_random_kept():
        done = []
        if any(recording.is_async is None for recording, _ in starts):  # loaded from a file: the first replay will tell
            done = [await jobs[0]()]
        in_threads = not starts[0][0].is_async
        return done + await settle(_side_by_side(jobs[len(done) :], parallel, in_threads))


async def _side_by_side(jobs, parallel: int, in_threads: bool) -> list:
    results, waiting = [None] * len(jobs), iter(enumerate(jobs))

    async def work():
        for index, job in waiting:
            results[index] = await (asyncio.to_thread(lambda job=job: run_sync(job())) if in_threads else job())

    workers = [asyncio.create_task(work()) for _ in range(min(parallel, len(jobs)))]
    try:
        await asyncio.gather(*workers)
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    return results


def _outage(run: Replay) -> BaseException | None:
    """The error of a model call that did not get through, unless the agent tried the same call again with success."""
    answered = set()
    for call in reversed(run.calls):
        key = call.name, fingerprint(call.input)
        if call.error is None:
            answered.add(key)
        elif call.kind == "llm_call" and key not in answered and _is_outage(call.error):
            return call.error
    return None


def _is_outage(error: BaseException | None) -> bool:
    while error is not None:
        status = getattr(error, "status_code", None) or getattr(getattr(error, "response", None), "status_code", None)
        if isinstance(status, int) and (status in _REFUSED or status >= 500):
            return True
        if any(kind.__name__ in _UNREACHABLE for kind in type(error).__mro__):
            return True
        error = error.__cause__
    return False
