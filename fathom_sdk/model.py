"""Trace every call to a model by wrapping the client library once.

    llm = trace_model(OpenAI(), client=client)

Works for clients that look like those of OpenAI (also as used with other servers) and Anthropic.
Tools and other code still need `@fathom_trace` where they should be told apart or may write.
"""

import inspect
from operator import attrgetter

from fathom_sdk.client import FathomClient
from fathom_sdk.tracer import fathom_trace

_CALLS = ("chat.completions.create", "chat.completions.parse", "responses.create", "responses.parse", "messages.create")


def trace_model(llm, *, client: FathomClient, name: str = "model"):
    """Trace the model calls made through `llm`, and return `llm`.

    Args:
        llm: An OpenAI, AsyncOpenAI, Anthropic or AsyncAnthropic object, or one that has the same methods.
            Objects derived from it later, by `with_options` for example, are not traced.
        client: Where spans are sent.
        name: The name these steps get.
    """
    found = False
    for path in _CALLS:
        place, method = path.rsplit(".", 1)
        try:
            owner = attrgetter(place)(llm)
            original = getattr(owner, method)
        except AttributeError:
            continue
        found = True
        if not hasattr(original, "fathom_model"):
            setattr(owner, method, _traced(original, fathom_trace(client=client, kind="llm_call", name=name)))
    if not found:
        raise TypeError(f"a {type(llm).__name__} has no model calls known to Fathom. Put @fathom_trace on the function that calls it")
    return llm


def _traced(original, trace):
    if _is_async(original):

        @trace
        async def ask(**request):
            return await original(**request)

        @trace
        async def pieces(**request):
            async for piece in await original(**request):
                yield piece

        async def call(**request):
            return _Stream(pieces(**request)) if request.get("stream") else await ask(**request)

    else:

        @trace
        def ask(**request):
            return original(**request)

        @trace
        def pieces(**request):
            yield from original(**request)

        def call(**request):
            return _Stream(pieces(**request)) if request.get("stream") else ask(**request)

    call.fathom_model = True
    return call


def _is_async(function) -> bool:
    return inspect.iscoroutinefunction(inspect.unwrap(function))


class _Stream:
    """The pieces of an answer, usable the way the client libraries' own streams are."""

    def __init__(self, pieces):
        self.pieces = pieces

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.pieces)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await anext(self.pieces)

    def close(self):
        return self.pieces.aclose() if hasattr(self.pieces, "aclose") else self.pieces.close()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.pieces.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *error):
        await self.pieces.aclose()
