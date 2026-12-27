"""Trace every model, tool and retriever call of LangChain and LangGraph agents with one line.

    from fathom_sdk.langchain import trace_langchain

    trace_langchain(client=client, tools={"search_hotels": "read", "book_hotel": "write"})

From then on, in the whole program, each of these calls is a step. This covers `invoke`, `stream`, `batch` and their
async versions, in agents, graphs and chains alike. The agent itself stays as it is.

LangChain lets every call through a few methods of its base classes, and those are what is wrapped here. They also
carry things that differ in every run without meaning anything: random message ids, callbacks, the ids of tool calls.
These are left out of what a step shows, and put back when a recorded answer is used again.
"""

import dataclasses
import functools
import inspect
from contextlib import contextmanager
from contextvars import ContextVar

try:
    import langchain_core  # noqa: F401
except ImportError as error:
    raise ImportError("trace_langchain needs LangChain: pip install langchain") from error

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, convert_to_messages
from langchain_core.prompt_values import PromptValue
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables.config import ContextThreadPoolExecutor, ensure_config
from langchain_core.tools import BaseTool
from langchain_core.tools.base import _format_output

from fathom_sdk.client import FathomClient
from fathom_sdk.tracer import fathom_trace

_EFFECTS = ("none", "read", "write", "unknown")
_ROLES = {"human": "user", "HumanMessageChunk": "user", "ai": "assistant", "AIMessageChunk": "assistant"}
_THIS_CALL = "<this call>"  # stands for the id of the tool call in a recorded answer
_END = object()

_client: FathomClient | None = None
_tools: dict[str, str] = {}
_streaming: ContextVar = ContextVar("fathom_langchain_streaming", default=None)


def trace_langchain(*, client: FathomClient, tools: dict[str, str] | None = None):
    """Trace all LangChain calls of this program. Calling it again replaces the settings.

    Args:
        client: Where spans are sent.
        tools: What each tool does to the outside world, by tool name: "none", "read", "write" or "unknown".
            Replays carry out only "none" and "read". A tool that is not listed counts as "unknown" and is held back.
    """
    global _client, _tools
    if wrong := {effect for effect in (tools or {}).values() if effect not in _EFFECTS}:
        raise ValueError(f"unknown side effects {sorted(wrong)}: use one of {', '.join(_EFFECTS)}")
    if _client is None:
        _install()
    _client, _tools = client, dict(tools or {})


def _install():
    BaseChatModel.invoke, BaseChatModel.ainvoke = _model_call(BaseChatModel.invoke), _model_call(BaseChatModel.ainvoke)
    BaseChatModel.stream, BaseChatModel.astream = _model_stream(BaseChatModel.stream), _model_stream(BaseChatModel.astream)
    BaseTool.run, BaseTool.arun = _tool_call(BaseTool.run), _tool_call(BaseTool.arun)
    BaseRetriever.invoke, BaseRetriever.ainvoke = _retrieval(BaseRetriever.invoke), _retrieval(BaseRetriever.ainvoke)
    # Its own `map` gives the threads their contexts in the order they happen to start. The inherited one keeps the order.
    if "map" in vars(ContextThreadPoolExecutor):
        del ContextThreadPoolExecutor.map


# ── Models ──


def _model_call(original):
    def step(model, input, config):
        question = _Question(input)

        def ask(messages, /, **options):
            return original(model, question.with_messages(messages), config, **options)

        async def ask_async(messages, /, **options):
            return await ask(messages, **options)

        traced = _model_step(model, config)(ask_async if inspect.iscoroutinefunction(original) else ask)
        return functools.partial(traced, question.shown)

    # A model that cannot stream answers a `stream` by calling `invoke`. That is part of a step already.
    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def ainvoke(self, input, config=None, **options):
            if _streaming.get() is self:
                return await original(self, input, config, **options)
            return await step(self, input, config)(**options)

        return ainvoke

    @functools.wraps(original)
    def invoke(self, input, config=None, **options):
        if _streaming.get() is self:
            return original(self, input, config, **options)
        return step(self, input, config)(**options)

    return invoke


def _model_stream(original):
    if inspect.isasyncgenfunction(original):

        @functools.wraps(original)
        async def astream(self, input, config=None, **options):
            question = _Question(input)

            async def ask(messages, /, **options):
                source = original(self, question.with_messages(messages), config, **options)
                while True:
                    with _as_streaming(self):
                        piece = await anext(source, _END)
                    if piece is _END:
                        return
                    yield piece

            async for piece in _model_step(self, config)(ask)(question.shown, **options):
                yield piece

        return astream

    @functools.wraps(original)
    def stream(self, input, config=None, **options):
        question = _Question(input)

        def ask(messages, /, **options):
            source = original(self, question.with_messages(messages), config, **options)
            while True:
                with _as_streaming(self):
                    piece = next(source, _END)
                if piece is _END:
                    return
                yield piece

        yield from _model_step(self, config)(ask)(question.shown, **options)

    return stream


@contextmanager
def _as_streaming(model):
    token = _streaming.set(model)
    try:
        yield
    finally:
        _streaming.reset(token)


def _model_step(model, config):
    """The step is called what the user called it, or else like the graph node that asks."""
    config = ensure_config(config)
    name = config.get("run_name") or (config.get("metadata") or {}).get("langgraph_node") or "model"
    model_name = getattr(model, "model_name", None) or getattr(model, "model", None)
    return fathom_trace(client=_client, kind="llm_call", name=name, model=model_name if isinstance(model_name, str) else None)


class _Question:
    """What a model is asked, in LangChain's form and in a plain one to show, compare and edit."""

    def __init__(self, input):
        self.input = input
        if isinstance(input, PromptValue):
            self.messages = input.to_messages()
        else:
            self.messages = [HumanMessage(input)] if isinstance(input, str) else convert_to_messages(input)
        self.shown = [_plain(message) for message in self.messages]

    def with_messages(self, shown):
        """What to pass on. Messages that were not edited keep all they had, such as a provider's own fields."""
        if shown is self.shown:
            return self.input
        known = [[plain, message] for plain, message in zip(self.shown, self.messages)]
        messages = []
        for plain in convert_to_messages([shown]) if isinstance(shown, str) else shown:
            match = next((pair for pair in known if pair[0] == plain), None)
            if match:
                known.remove(match)
            messages.append(match[1] if match else plain)
        return convert_to_messages(messages)


def _plain(message) -> dict:
    plain = {"role": _ROLES.get(message.type) or getattr(message, "role", message.type), "content": message.content}
    if isinstance(message, AIMessage) and message.tool_calls:
        plain["tool_calls"] = [{key: call[key] for key in ("name", "args", "id")} for call in message.tool_calls]
    if isinstance(message, ToolMessage):
        plain["tool_call_id"] = message.tool_call_id
    return plain


# ── Tools and retrievers ──


def _tool_call(original):
    def step(tool, tool_input, call_id, args, options):
        """The traced call and its arguments."""
        if isinstance(tool_input, dict):
            shown = _asked_for(tool, tool_input)
            given = lambda arguments: {**tool_input, **arguments}
        else:
            only = next(iter(tool.args), "tool_input")
            shown = {only: tool_input}
            given = lambda arguments: arguments[only]

        def use(**arguments):
            answer = original(tool, given(arguments), *args, tool_call_id=call_id, **options)
            return _without_id(answer, tool.name, call_id)

        async def use_async(**arguments):
            answer = await original(tool, given(arguments), *args, tool_call_id=call_id, **options)
            return _without_id(answer, tool.name, call_id)

        effects = _tools.get(tool.name, "unknown")
        trace = fathom_trace(client=_client, kind="tool_call", name=tool.name, side_effects=effects)
        return trace(use_async if inspect.iscoroutinefunction(original) else use), shown

    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def arun(self, tool_input, *args, tool_call_id=None, **options):
            use, shown = step(self, tool_input, tool_call_id, args, options)
            return _with_id(await use(**shown), self.name, tool_call_id)

        return arun

    @functools.wraps(original)
    def run(self, tool_input, *args, tool_call_id=None, **options):
        use, shown = step(self, tool_input, tool_call_id, args, options)
        return _with_id(use(**shown), self.name, tool_call_id)

    return run


def _asked_for(tool, tool_input: dict) -> dict:
    """The arguments the model gave, without those LangChain passes in by itself, such as the state of the graph."""
    if declared := getattr(tool.args_schema, "model_fields", {}):
        injected = declared.keys() - getattr(tool.tool_call_schema, "model_fields", declared).keys()
    else:
        injected = ()
    return {
        name: value
        for name, value in tool_input.items()
        if name not in injected and type(value).__name__ != "ToolRuntime"
    }


def _without_id(answer, name, call_id):
    """A recorded answer may be used for another call of the same tool, so it must not name the call it was made for."""
    if call_id is None:
        return answer
    if isinstance(answer, ToolMessage) and answer == ToolMessage(answer.content, tool_call_id=call_id, name=name):
        return answer.content  # nothing but a text
    return _replace_id(answer, call_id, _THIS_CALL)


def _with_id(answer, name, call_id):
    if call_id is None:
        return answer
    return _replace_id(_format_output(answer, None, call_id, name, "success"), _THIS_CALL, call_id)


def _replace_id(answer, old, new):
    """In a message, a list of them, or a LangGraph command that adds some to the state."""
    if isinstance(answer, ToolMessage):
        return answer.model_copy(update={"tool_call_id": new}) if answer.tool_call_id == old else answer
    if isinstance(answer, list):
        return [_replace_id(item, old, new) for item in answer]
    if dataclasses.is_dataclass(answer) and isinstance(update := getattr(answer, "update", None), dict):
        return dataclasses.replace(answer, update={key: _replace_id(value, old, new) for key, value in update.items()})
    return answer


def _retrieval(original):
    def step(retriever, config):
        name = ensure_config(config).get("run_name") or retriever.get_name()
        return fathom_trace(client=_client, kind="retrieval", name=name)

    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def ainvoke(self, input, config=None, **options):
            async def find(query, /, **options):
                return await original(self, query, config, **options)

            return await step(self, config)(find)(input, **options)

        return ainvoke

    @functools.wraps(original)
    def invoke(self, input, config=None, **options):
        def find(query, /, **options):
            return original(self, query, config, **options)

        return step(self, config)(find)(input, **options)

    return invoke
