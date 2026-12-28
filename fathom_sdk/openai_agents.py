"""Trace every model and tool call of the OpenAI Agents SDK with one line.

    from fathom_sdk.openai_agents import trace_openai_agents

    trace_openai_agents(client=client, tools={"search_hotels": "read", "book_hotel": "write"})

From then on, in the whole program, each of these calls is a step. This covers `Runner.run`, `run_sync` and
`run_streamed`, handoffs, and agents used as tools. It works with every model the SDK can talk to.

Tools that OpenAI runs on its own servers, such as web search, are part of the model call that used them.
"""

import json

try:
    import agents
except ImportError as error:
    raise ImportError("trace_openai_agents needs the OpenAI Agents SDK: pip install openai-agents") from error

from agents import tool as _tool_module
from agents.models.interface import Model

try:
    from agents.run_internal import tool_execution as _execution
except ImportError as error:
    raise ImportError("trace_openai_agents needs a newer version: pip install -U openai-agents") from error

from fathom_sdk.client import FathomClient
from fathom_sdk.frameworks import Call, Settings, trace_calls, wrap_overrides
from fathom_sdk.tracer import fathom_trace

_INVOKE = "_invoke_function_tool_with_metadata"


def trace_openai_agents(*, client: FathomClient, tools: dict[str, str] | None = None):
    """Trace all calls that the OpenAI Agents SDK makes in this program. Calling it again replaces the settings.

    Args:
        client: Where spans are sent.
        tools: What each tool does to the outside world, by tool name: "none", "read", "write" or "unknown".
            Replays carry out only "none" and "read". A tool that is not listed counts as "unknown" and is held back.
    """
    _settings.use(client, tools)


def _install():
    if not hasattr(_execution, _INVOKE):
        raise ImportError(f"this version of the OpenAI Agents SDK ({agents.__version__}) is not supported: pip install -U openai-agents")
    wrap_overrides(Model, "get_response", trace_calls(_model_call, "acall"))
    wrap_overrides(Model, "stream_response", trace_calls(_model_call, "astream"))
    traced = _tool_call(getattr(_execution, _INVOKE))
    setattr(_execution, _INVOKE, traced)
    setattr(_tool_module, _INVOKE, traced)


_settings = Settings(_install)

_ORDER = ("system_instructions", "input", "model_settings", "tools", "output_schema", "handoffs", "tracing")


def _model_call(model, args, options):
    asked = {**dict(zip(_ORDER, args)), **options}
    shown = {"instructions": asked["system_instructions"], "input": asked["input"]}
    if names := [one.name for one in asked["tools"]] + [one.tool_name for one in asked["handoffs"]]:
        shown["tools"] = names

    def given(shown):
        return (), {**asked, "system_instructions": shown["instructions"], "input": shown["input"]}

    name = getattr(model, "model", None)
    trace = fathom_trace(client=_settings.client, kind="llm_call", name="model", model=name if isinstance(name, str) else None)
    return Call("model", trace, shown, given)


def _tool_call(original):
    async def invoke(*, function_tool, context, arguments, **options):
        results = []

        async def use(**shown):
            changed = arguments if shown == asked else json.dumps(shown)
            result = await original(function_tool=function_tool, context=context, arguments=changed, **options)
            results.append(result)
            return result.output

        try:
            asked = json.loads(arguments or "{}")
        except ValueError:
            asked = None
        if not isinstance(asked, dict):  # the SDK tells the model that its arguments make no sense
            return await original(function_tool=function_tool, context=context, arguments=arguments, **options)

        if getattr(function_tool, "_is_agent_tool", False):  # its own calls are steps too
            trace = fathom_trace(client=_settings.client, name=function_tool.name)
        else:
            effects = _settings.effects_of(function_tool.name)
            trace = fathom_trace(client=_settings.client, kind="tool_call", name=function_tool.name, side_effects=effects)
        output = await trace(use)(**asked)
        if results and results[0].output is output:
            return results[0]
        return _tool_module._FunctionToolInvocationResult(output)

    return invoke
