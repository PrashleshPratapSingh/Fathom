"""What the connections to agent frameworks have in common.

Every framework sends its model calls through a method that each kind of model overrides, and its tool calls through one
or two functions. `wrap_overrides` finds all versions of such a method, now and later. `trace_calls` turns each call
into a step, showing what a person would want to see and passing on what the framework needs.
"""

import functools
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

from fathom_sdk.client import FathomClient

EFFECTS = ("none", "read", "write", "unknown")
_END = object()
_running: ContextVar[tuple] = ContextVar("fathom_running_calls", default=())


class Settings:
    """Where a connection sends its steps, and what each tool does. Replaced when the user calls `trace_...` again."""

    def __init__(self, install: Callable[[], None]):
        self.client: FathomClient | None = None
        self.tools: dict[str, str] = {}
        self._install = install

    def use(self, client: FathomClient, tools: dict[str, str] | None):
        tools = dict(tools or {})
        if wrong := {effect for effect in tools.values() if effect not in EFFECTS}:
            raise ValueError(f"unknown side effects {sorted(wrong)}: use one of {', '.join(EFFECTS)}")
        if self.client is None:
            self._install()
        self.client, self.tools = client, tools

    def effects_of(self, tool: str) -> str:
        return self.tools.get(tool, "unknown")


def wrap_overrides(base: type, name: str, wrap: Callable):
    """Replace the method `name` in `base` and in every class that overrides it, including classes made later."""

    def replace(cls):
        if (method := vars(cls).get(name)) and not hasattr(method, "fathom_original"):
            wrapped = wrap(method)
            wrapped.fathom_original = method
            type.__setattr__(cls, name, wrapped)

    def replace_all(cls):
        replace(cls)
        for child in cls.__subclasses__():
            replace_all(child)

    replace_all(base)
    own = vars(base).get("__init_subclass__")

    def __init_subclass__(cls, **options):
        if own:
            own.__func__(cls, **options)
        else:
            super(base, cls).__init_subclass__(**options)
        replace(cls)

    type.__setattr__(base, "__init_subclass__", classmethod(__init_subclass__))


def trace_calls(describe: Callable, how: str) -> Callable:
    """Make a wrapper for a method that is called `how`: "call", "acall", "stream" or "astream".

    `describe(self, args, options)` returns a `Call`, or None if this call is part of a step already. A method that
    calls itself, or the version of its parent class, is still one step.
    """

    def wrap(original):
        def plan(self, args, options):
            call = describe(self, args, options)
            return None if call is None or call.key in _running.get() else call

        if how == "call":

            @functools.wraps(original)
            def wrapper(self, *args, **options):
                if not (call := plan(self, args, options)):
                    return original(self, *args, **options)

                def run(**shown):
                    args, options = call.given(shown)
                    with _as_running(call.key):
                        return original(self, *args, **options)

                return call.trace(run)(**call.shown)

        elif how == "acall":

            @functools.wraps(original)
            async def wrapper(self, *args, **options):
                if not (call := plan(self, args, options)):
                    return await original(self, *args, **options)

                async def run(**shown):
                    args, options = call.given(shown)
                    with _as_running(call.key):
                        return await original(self, *args, **options)

                return await call.trace(run)(**call.shown)

        elif how == "stream":

            @functools.wraps(original)
            def wrapper(self, *args, **options):
                if not (call := plan(self, args, options)):
                    yield from original(self, *args, **options)
                    return

                def run(**shown):
                    args, options = call.given(shown)
                    source = iter(original(self, *args, **options))
                    try:
                        while True:
                            with _as_running(call.key):  # only while it works, not while the agent does
                                piece = next(source, _END)
                            if piece is _END:
                                return
                            yield piece
                    finally:
                        if hasattr(source, "close"):
                            source.close()

                yield from call.trace(run)(**call.shown)

        else:

            @functools.wraps(original)
            async def wrapper(self, *args, **options):
                if not (call := plan(self, args, options)):
                    async for piece in original(self, *args, **options):
                        yield piece
                    return

                async def run(**shown):
                    args, options = call.given(shown)
                    source = aiter(original(self, *args, **options))
                    try:
                        while True:
                            with _as_running(call.key):
                                piece = await anext(source, _END)
                            if piece is _END:
                                return
                            yield piece
                    finally:
                        if hasattr(source, "aclose"):
                            await source.aclose()

                async for piece in call.trace(run)(**call.shown):
                    yield piece

        return wrapper

    return wrap


class Call:
    """One call of a model or a tool.

    Args:
        key: Calls with the same key that run inside this one belong to it.
        trace: What makes it a step, from `fathom_trace`.
        shown: The arguments to show, compare and edit.
        given: Turns these, possibly edited, back into the arguments and options of the framework's method.
    """

    def __init__(self, key, trace: Callable, shown: dict, given: Callable[[dict], tuple[tuple, dict]]):
        self.key, self.trace, self.shown, self.given = key, trace, shown, given


@contextmanager
def _as_running(key):
    token = _running.set((*_running.get(), key))
    try:
        yield
    finally:
        _running.reset(token)


def put_back(shown: list, plain: list, originals: list) -> list:
    """The messages to pass on after some were edited. One that was not keeps all it had, such as a provider's own fields."""
    known = [[one, message] for one, message in zip(plain, originals)]
    messages = []
    for one in shown:
        match = next((pair for pair in known if pair[0] == one), None)
        if match:
            known.remove(match)
        messages.append(match[1] if match else one)
    return messages
