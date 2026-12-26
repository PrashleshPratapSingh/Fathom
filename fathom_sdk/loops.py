"""Runs Fathom's coroutines from ordinary code.

Clients such as AsyncOpenAI keep connections open, and a connection only works in the event
loop it was made in. `asyncio.run` makes a new loop every time, so an agent would break
between recording and replay. Here all runs of a thread share one loop.

The loop runs only while there is something to wait for. An agent that is an ordinary
function is called without one, as it would be without Fathom, and may start its own.
"""

import asyncio
import atexit
import inspect
import threading
import time
import weakref

from fathom_sdk.context import current_session

_own = threading.local()
_loops = weakref.WeakSet()


def drive(coroutine):
    """Run a coroutine that awaits only through `settle` and `pause`."""
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    finally:
        coroutine.close()
        _cancel_leftovers()
    raise RuntimeError("the coroutine waited for something outside `settle` and `pause`")


async def settle(value):
    """The value itself, or what it gives when awaited: in the running loop, or else in this thread's own."""
    if not inspect.isawaitable(value):
        return value
    if _is_running():
        return await value
    # The task that waits is ours, not one the agent started, so the session must not count it.
    session = current_session.get()
    token = current_session.set(None)
    try:
        return _loop().run_until_complete(_in_session(value, session))
    finally:
        current_session.reset(token)


async def pause(seconds: float):
    if _is_running():
        await asyncio.sleep(seconds)
    else:
        time.sleep(seconds)


async def _in_session(value, session):
    current_session.set(session)
    return await value


def _is_running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _loop() -> asyncio.AbstractEventLoop:
    loop = getattr(_own, "loop", None)
    if loop is None or loop.is_closed():
        loop = _own.loop = asyncio.new_event_loop()
        _loops.add(loop)
    return loop


def _cancel_leftovers():
    """As `asyncio.run` does: tasks the agent did not wait for end with the run."""
    loop = getattr(_own, "loop", None)
    if loop is None or loop.is_closed() or not (tasks := asyncio.all_tasks(loop)):
        return
    for task in tasks:
        task.cancel()
    loop.run_until_complete(asyncio.wait(tasks))
    for task in tasks:
        task.cancelled() or task.exception()  # looked at, so asyncio does not complain about it


@atexit.register
def _close():
    for loop in list(_loops):
        if not loop.is_running():
            loop.close()
