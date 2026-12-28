"""The `@fathom_trace` decorator: records one function call as one span.

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def web_search(query: str) -> dict: ...

    @fathom_trace(client=client, kind="llm_call", model="gpt-4o")
    async def summarize(text: str) -> str: ...

Works on sync and async functions, and on both kinds of generators.
Calls made inside a traced call become its children.
"""

import asyncio
import functools
import inspect
import time
import traceback
from uuid import uuid4

from fathom_sdk import clock
from fathom_sdk.client import FathomClient
from fathom_sdk.context import current_run_id, current_session, current_span_id
from fathom_sdk.replay import ReplayCall
from fathom_sdk.serialize import scrub_text, to_jsonable
from fathom_sdk.streams import drain, drain_async, pass_on, pass_on_async
from fathom_sdk.types import SpanData

_DEFAULT_SIDE_EFFECTS = {"retrieval": "read", "processing": "none", "llm_call": "none", "agent_decision": "none"}


def fathom_trace(
    client: FathomClient,
    kind: str = "processing",
    name: str | None = None,
    model: str | None = None,
    metadata: dict | None = None,
    side_effects: str | None = None,
    llm_request: dict | None = None,
):
    """Trace a function.

    Args:
        client: Where spans are sent.
        kind: "llm_call", "tool_call", "retrieval", "processing" or "agent_decision".
        name: Span name. Defaults to the function name.
        model: Model name for LLM calls. Read from the response when it reports one.
        metadata: Extra data stored with every span.
        side_effects: "none", "read", "write" or "unknown". Decides what may be re-run safely.
        llm_request: Full request parameters, if they differ from the function arguments.
    """

    def decorator(func):
        wrapper = wrap(func)
        wrapper.fathom_wrap = decorator  # to wrap the same method of a copied agent
        return wrapper

    def wrap(func):
        step = _Step(func, client, kind, name, model, metadata, side_effects, llm_request)

        if inspect.isasyncgenfunction(func):

            @functools.wraps(func)
            async def async_stream(*args, **kwargs):
                call = _observe(step, args, kwargs)
                if not call.session:
                    pieces = pass_on_async(call)
                    try:
                        async for piece in pieces:
                            yield piece
                    finally:
                        await pieces.aclose()
                    return
                with call:
                    if not call.done:
                        call.result = await drain_async(call.function(*call.args, **call.kwargs), step.name)
                for piece in call.result:
                    yield piece

            return async_stream

        if inspect.isgeneratorfunction(func):

            @functools.wraps(func)
            def stream(*args, **kwargs):
                call = _observe(step, args, kwargs)
                if not call.session:
                    return (yield from pass_on(call))
                with call:
                    if not call.done:
                        call.result = drain(call.function(*call.args, **call.kwargs), step.name)
                yield from call.result

            return stream

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                with _observe(step, args, kwargs) as call:
                    if not call.done:
                        result = call.function(*call.args, **call.kwargs)
                        call.result = await result if inspect.isawaitable(result) else result
                return call.result

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args, **kwargs):
            with _observe(step, args, kwargs) as call:
                if not call.done:
                    call.result = call.function(*call.args, **call.kwargs)
            return call.result

        return sync_wrapper

    return decorator


def _observe(step, args, kwargs):
    session = current_session.get()
    if session and session.replaying:
        return ReplayCall(session, step, args, kwargs)
    return _Recording(step, args, kwargs, session)


class _Step:
    """What is known about a traced function before it is called."""

    def __init__(self, func, client, kind, name, model, metadata, side_effects, llm_request):
        self.function = func
        self.client = client
        self.kind = kind
        self.name = name or func.__name__
        self.model = model
        self.metadata = {"code": f"{func.__module__}:{func.__qualname__}", **to_jsonable(metadata or {})}
        self.side_effects = side_effects or _DEFAULT_SIDE_EFFECTS.get(kind, "unknown")
        self.llm_request = to_jsonable(llm_request)
        self.signature = inspect.signature(func)
        self.extra = next((p.name for p in self.signature.parameters.values() if p.kind is p.VAR_KEYWORD), None)

    def arguments(self, args, kwargs) -> dict:
        """The call's arguments by name, without `self`. Those collected by `**extra` are listed like the others."""
        try:
            bound = self.signature.bind(*args, **kwargs)
        except TypeError:  # wrong arguments: the call itself is about to raise the real error
            return {"args": args, "kwargs": kwargs}
        bound.apply_defaults()
        first = next(iter(bound.arguments), None)
        if first in ("self", "cls"):
            del bound.arguments[first]
        named = dict(bound.arguments)
        return {**named.pop(self.extra), **named} if self.extra else named


class _Recording:
    """Measures one call and queues its span, whether the call returns or raises."""

    result = None
    done = False

    def __init__(self, step: _Step, args, kwargs, session=None):
        self.step = step
        self.function, self.args, self.kwargs = step.function, args, kwargs
        self.session = session
        self.arguments = step.arguments(args, kwargs)
        self.inputs = to_jsonable(self.arguments)

    def __enter__(self):
        step = self.step
        self.id = uuid4()
        self.parent_id = current_span_id.get()
        self.run_id = current_run_id.get() or step.client.current_run_id
        if self.run_id is None and self.session:
            self.run_id = self.session.run_id_for(step.client)
        self.owns_run = self.run_id is None
        if self.owns_run:  # a top-level call outside any run is a run of its own
            self.run_id = step.client._open_run(step.name)
        self.run_token = current_run_id.set(self.run_id)
        self.span_token = current_span_id.set(self.id)
        if self.session:
            self.session.begin(self)
        self.started_at = clock.now()
        self.clock = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb):
        latency_ms = (time.perf_counter() - self.clock) * 1000
        if self.session:
            self.session.end(self, self.result, exc)
        current_span_id.reset(self.span_token)
        current_run_id.reset(self.run_token)

        step = self.step
        step.client.buffer_span(
            make_span(
                step,
                self.inputs,
                self.result,
                exc,
                id=self.id,
                run_id=self.run_id,
                parent_span_id=self.parent_id,
                latency_ms=round(latency_ms, 2),
                started_at=self.started_at,
                ended_at=clock.now(),
            )
        )
        if self.owns_run:
            step.client.finish_run(self.run_id, "completed" if exc is None else "failed")
        return False


def make_span(step: _Step, inputs: dict, result, error: BaseException | None, **fields) -> SpanData:
    """Describe one call for the backend. `inputs` must already be plain JSON."""
    status, message, output = "completed", None, {}
    if error is None:
        output = to_jsonable(result)
        if not isinstance(output, dict):
            output = {"result": output}
    else:
        status = "cancelled" if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt)) else "failed"
        message = scrub_text("".join(traceback.format_exception(error)))
    tokens, model = usage_of(result)
    model = model or step.model
    llm_request = step.llm_request
    if step.kind == "llm_call" and not llm_request:
        llm_request = {"model": model, "input": inputs}
    span = {
        "name": step.name,
        "kind": step.kind,
        "status": status,
        "input_data": inputs,
        "output_data": output,
        "error_message": message,
        "token_count": tokens,
        "model_name": model,
        "metadata": step.metadata,
        "side_effects": step.side_effects,
        "llm_request": llm_request,
    }
    return SpanData(**{**span, **fields})


def usage_of(result) -> tuple[int, str | None]:
    """Read token use and model name from an OpenAI- or Anthropic-style response, or from the pieces of one."""
    if isinstance(result, list):
        reports = (usage_of(piece) for piece in reversed(result) if not isinstance(piece, (list, str)))
        return next((report for report in reports if report[0]), (0, None))

    def get(obj, key):
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

    if get(result, "type") in ("response.completed", "response.incomplete"):  # the last piece of an OpenAI response
        result = get(result, "response")
    usage, model = get(result, "usage") or get(result, "token_usage"), get(result, "model")  # smolagents has the second
    if usage is None and (usage := get(result, "usage_metadata")):  # LangChain
        model = get(get(result, "response_metadata"), "model_name")
    counts = [get(usage, key) for key in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens")]
    total = sum(n for n in counts if isinstance(n, int))
    return total, model if isinstance(model, str) and usage else None
