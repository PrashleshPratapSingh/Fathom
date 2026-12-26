"""Makes recordings and replays follow the agent into the threads and asyncio tasks it starts.

Python gives a new thread an empty context. A traced step there would not know that it is
part of a replay, and a step that writes would really write. So from the first recording on,
threads and thread pools hand the context on. Outside recordings nothing changes for them.

A task does get its creator's context, but two tasks that call the same step must be told
apart. Each is known by when it was created, because the order in which they go on varies.
"""

import asyncio
import functools
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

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
            context.run(session.enter_thread)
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
        if not session or options.get("context") is not None:
            return original(self, coro, **options)
        with session.enter_task(getattr(coro, "__qualname__", "")):
            return original(self, coro, **options)

    return create_task
