"""Trace every model and tool call of smolagents with one line.

    from fathom_sdk.smolagents import trace_smolagents

    trace_smolagents(client=client, tools={"search_hotels": "read", "book_hotel": "write"})

From then on, in the whole program, each of these calls is a step, in a `ToolCallingAgent` and in a `CodeAgent` alike.
With a `CodeAgent`, a tool call that the model wrote into its code is a step of its own. The code must run in this
process, as it does by default: calls made in a remote sandbox cannot be seen from here.
"""

import re

try:
    import smolagents  # noqa: F401
except ImportError as error:
    raise ImportError("trace_smolagents needs smolagents: pip install smolagents") from error

from smolagents.models import ChatMessage, Model
from smolagents.tools import Tool

from fathom_sdk.client import FathomClient
from fathom_sdk.frameworks import Call, Settings, put_back, trace_calls, wrap_overrides
from fathom_sdk.tracer import fathom_trace


def trace_smolagents(*, client: FathomClient, tools: dict[str, str] | None = None):
    """Trace all model and tool calls that smolagents makes in this program. Calling it again replaces the settings.

    Args:
        client: Where spans are sent.
        tools: What each tool does to the outside world, by tool name: "none", "read", "write" or "unknown".
            Replays carry out only "none" and "read". A tool that is not listed counts as "unknown" and is held back.
    """
    _settings.use(client, {"final_answer": "none", **(tools or {})})


def _install():
    wrap_overrides(Model, "generate", trace_calls(_model_call, "call"))
    wrap_overrides(Model, "generate_stream", trace_calls(_model_call, "stream"))
    wrap_overrides(Tool, "__call__", trace_calls(_tool_call, "call"))


_settings = Settings(_install)
_CALL_ID = re.compile(r"(?<='id': ')[^']+(?=')")  # agents tell the model about their earlier tool calls in this form


def _model_call(model, args, options):
    messages = args[0] if args else options["messages"]
    plain = [_plain(message) for message in messages]
    shown = {"messages": plain}
    if tools := options.get("tools_to_call_from"):
        shown["tools"] = [tool.name for tool in tools]

    def given(shown):
        changed = messages
        if shown["messages"] is not plain:
            changed = put_back(shown["messages"], plain, messages)
            changed = [ChatMessage.from_dict(dict(one)) if isinstance(one, dict) and "role" in one else one for one in changed]
        return ((changed, *args[1:]), options) if args else ((), {**options, "messages": changed})

    trace = fathom_trace(client=_settings.client, kind="llm_call", name="model", model=getattr(model, "model_id", None))
    return Call("model", trace, shown, given)


def _plain(message) -> dict:
    """Without what differs in every run and says nothing about what was asked, such as the ids of tool calls."""
    fields = dict(message) if isinstance(message, dict) else message.dict()
    if isinstance(content := fields.get("content"), str):
        fields["content"] = _CALL_ID.sub("...", content)
    elif isinstance(content, list):
        fields["content"] = [{**part, "text": _CALL_ID.sub("...", part["text"])} if "text" in part else part for part in content]
    kept = {key: value for key, value in fields.items() if key in ("role", "content") and value is not None}
    return {**kept, "role": getattr(kept.get("role"), "value", kept.get("role"))}


def _tool_call(tool, args, options):
    clean = {key: value for key, value in options.items() if key == "sanitize_inputs_outputs"}
    asked = {key: value for key, value in options.items() if key not in clean}
    if len(args) == 1 and not asked and isinstance(args[0], dict) and all(key in tool.inputs for key in args[0]):
        args, asked = (), dict(args[0])
    names = [*tool.inputs, *(f"input_{i}" for i in range(len(tool.inputs), len(args)))][: len(args)]
    shown = {**dict(zip(names, args)), **asked}
    trace = fathom_trace(client=_settings.client, kind="tool_call", name=tool.name, side_effects=_settings.effects_of(tool.name))
    return Call(tool.name, trace, shown, lambda shown: (tuple(shown.pop(one) for one in names), {**shown, **clean}))
