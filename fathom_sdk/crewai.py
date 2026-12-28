"""Trace every model and tool call of CrewAI crews, agents and flows with one line.

    from fathom_sdk.crewai import trace_crewai

    trace_crewai(client=client, tools={"search_hotels": "read", "book_hotel": "write"})

From then on, in the whole program, each of these calls is a step. A tool is listed as CrewAI writes its name to the
model: "Search Hotels" is "search_hotels".

A crew remembers what its tools answered before. Build it inside the function that you record, so that every replay
starts with a fresh one.
"""

try:
    import crewai  # noqa: F401
except ImportError as error:
    raise ImportError("trace_crewai needs CrewAI: pip install crewai") from error

from crewai.llms.base_llm import BaseLLM
from crewai.tools.base_tool import BaseTool
from crewai.tools.structured_tool import CrewStructuredTool
from crewai.utilities.string_utils import sanitize_tool_name

from fathom_sdk.client import FathomClient
from fathom_sdk.frameworks import Call, Settings, trace_calls, wrap_overrides
from fathom_sdk.tracer import fathom_trace


def trace_crewai(*, client: FathomClient, tools: dict[str, str] | None = None):
    """Trace all model and tool calls that CrewAI makes in this program. Calling it again replaces the settings.

    Args:
        client: Where spans are sent.
        tools: What each tool does to the outside world, by tool name: "none", "read", "write" or "unknown".
            Replays carry out only "none" and "read". A tool that is not listed counts as "unknown" and is held back.
    """
    _settings.use(client, {sanitize_tool_name(name): effects for name, effects in (tools or {}).items()})


def _install():
    wrap_overrides(BaseLLM, "call", trace_calls(_model_call, "call"))
    wrap_overrides(BaseLLM, "acall", trace_calls(_model_call, "acall"))
    wrap_overrides(BaseTool, "run", trace_calls(_tool_call, "call"))
    wrap_overrides(BaseTool, "arun", trace_calls(_tool_call, "acall"))
    wrap_overrides(CrewStructuredTool, "invoke", trace_calls(_structured_call, "call"))
    wrap_overrides(CrewStructuredTool, "ainvoke", trace_calls(_structured_call, "acall"))


_settings = Settings(_install)


def _model_call(llm, args, options):
    messages = args[0] if args else options["messages"]
    plain = messages if isinstance(messages, str) else [dict(message) for message in messages]
    shown = {"messages": plain}
    if tools := (args[1] if len(args) > 1 else options.get("tools")):
        shown["tools"] = [_name_of(tool) for tool in tools]

    def given(shown):
        changed = messages if shown["messages"] is plain else shown["messages"]
        return ((changed, *args[1:]), options) if args else ((), {**options, "messages": changed})

    model = getattr(llm, "model", None)
    trace = fathom_trace(client=_settings.client, kind="llm_call", name="model", model=model if isinstance(model, str) else None)
    return Call("model", trace, shown, given)


def _name_of(tool) -> str:
    return tool.get("function", tool).get("name", "?") if isinstance(tool, dict) else getattr(tool, "name", str(tool))


def _trace_tool(name):
    return fathom_trace(client=_settings.client, kind="tool_call", name=name, side_effects=_settings.effects_of(name))


def _tool_call(tool, args, options):
    name = sanitize_tool_name(tool.name)
    schema = getattr(tool.args_schema, "model_fields", None) or {}
    names = [*schema, *(f"input_{i}" for i in range(len(schema), len(args)))][: len(args)]
    shown = {**dict(zip(names, args)), **options}
    return Call(name, _trace_tool(name), shown, lambda shown: (tuple(shown.pop(one) for one in names), shown))


def _structured_call(tool, args, options):
    name = sanitize_tool_name(tool.name)
    asked = args[0] if args else options["input"]
    shown = dict(asked) if isinstance(asked, dict) else {"input": asked}

    def given(shown):
        changed = shown if isinstance(asked, dict) else shown["input"]
        return ((changed, *args[1:]), options) if args else ((), {**options, "input": changed})

    return Call(name, _trace_tool(name), shown, given)
