"""Makes recordings and replays follow the agent into the threads and asyncio tasks it starts.

Python gives a new thread an empty context. A traced step there would not know that it is
part of a replay, and a step that writes would really write. So from the first recording on,
threads and thread pools hand the context on. Outside recordings nothing changes for them.

A task does get its creator's context, but two tasks that call the same step must be told
apart. Each is known by when it was created, because the order in which they go on varies.

Libraries such as LangChain copy the context themselves and hand over a function that runs in
the copy. The place of the thread or task must then be noted in that copy.
"""

import asyncio
import functools
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context, copy_context

from fathom_sdk.context import current_session

_lock = threading.Lock()
_installed = False


def follow():
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True
        threading.Thread.start = _start(threading.Thread.start)
        ThreadPoolExecutor.submit = _submit(ThreadPoolExecutor.submit)
        asyncio.BaseEventLoop.create_task = _create_task(asyncio.BaseEventLoop.create_task)


def _start(original):
    def start(self):
        if session := current_session.get():
            context, run = copy_context(), self.run
            context.run(session.enter_thread)
            self.run = lambda: session.run_thread(context, run)
        return original(self)

    return start


def _submit(original):
    def submit(self, function, /, *args, **kwargs):
        # Always in the caller's context: the pool's own threads may date from a recording that is over.
        context = copy_context()
        if session := current_session.get():
            _note(session, _own_context(function, args), session.enter_thread) or context.run(session.enter_thread)
        # The pool may start threads of its own now. How many depends on timing, so they are not the agent's.
        token = current_session.set(None)
        try:
            return original(self, context.run, function, *args, **kwargs)
        finally:
            current_session.reset(token)

    return submit


def _create_task(original):
    @functools.wraps(original)
    def create_task(self, coro, **options):
        session = current_session.get()
        name = getattr(coro, "__qualname__", "")
        given = options.get("context")
        if session and given is None:
            with session.creating_task(name):
                return original(self, coro, **options)
        if session:
            _note(session, given, session.enter_task, name)
        return original(self, coro, **options)

    return create_task


def _note(session, context: Context | None, enter, *args) -> bool:
    """Note the place in a context that the caller brought, if it belongs to this recording and nobody is using it."""
    if context is None or context.get(current_session) is not session:
        return False
    try:
        context.run(enter, *args)
        return True
    except RuntimeError:  # in use: the new thread or task shares it with whoever started it
        return False


def _own_context(function, args) -> Context | None:
    """The innermost context that `function(*args)` will run in, if the caller brought one: `context.run, work`."""
    found = None
    parts = [function, *args]
    while parts:
        part = parts.pop(0)
        if isinstance(part, functools.partial):
            parts = [part.func, *part.args, *parts]
        elif isinstance(owner := getattr(part, "__self__", None), Context):
            found = owner
    return found
