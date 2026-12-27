"""Copies an agent, so that what it remembers from one run does not leak into the next.

Most agents written as classes keep their conversation on `self`. Replaying such an agent
as it is would continue the recorded conversation instead of repeating it.
"""

import copy
import sys
from collections import deque
from types import FunctionType, MethodType, ModuleType

# Things that hold a connection, a lock, a file or a local model. A copy would be broken or huge, so all runs share them.
_RESOURCE = ("close", "aclose", "__enter__", "__aenter__", "__del__", "__call__")


def copy_agent(agent):
    """The same agent with its own state.

    A function is returned as it is, and so is an object that cannot be copied faithfully.
    """
    if isinstance(agent, MethodType):
        owner = agent.__self__
        return agent if isinstance(owner, type) else MethodType(agent.__func__, _copy_object(owner))
    if hasattr(agent, "__dict__") and not isinstance(agent, (type, FunctionType)):
        return _copy_object(agent)
    return agent


def copy_value(value):
    """A deep copy that shares LangChain objects. Raises like `copy.deepcopy`."""
    shared = [part for part in _reachable(value) if _is_langchain(part)] if "langchain_core.runnables" in sys.modules else []
    return copy.deepcopy(value, {id(part): part for part in shared})


def _copy_object(owner):
    shared, traced = {}, {}  # traced: the owner's own methods, wrapped by @fathom_trace and kept as attributes
    for value in _reachable(owner):
        if isinstance(value, FunctionType):
            if _method_of(value) is owner and any(value is attribute for attribute in vars(owner).values()):
                traced[id(value)] = value
            elif _leads_back(value, owner):
                return owner  # this function would go on using the original
        elif value is not owner and _is_resource(value):
            shared[id(value)] = value
    if _defines(owner, "__del__") or _is_langchain(owner):
        return owner
    try:
        twin = copy.deepcopy(owner, dict(shared))
    except Exception:
        try:
            twin = copy.copy(owner)
        except Exception:
            return owner
        for name, value in vars(owner).items():
            try:
                setattr(twin, name, copy.deepcopy(value, {**shared, id(owner): twin}))
            except Exception:  # this attribute stays shared
                pass
    for name, value in vars(owner).items():
        if id(value) in traced:
            setattr(twin, name, value.fathom_wrap(MethodType(value.__wrapped__.__func__, twin)))
    return twin


def _reachable(owner):
    """Everything `owner` leads to, without looking inside resources."""
    seen, waiting = set(), [owner]
    while waiting:
        value = waiting.pop()
        if id(value) in seen or isinstance(value, (str, bytes, int, float, type, ModuleType)):
            continue
        seen.add(id(value))
        yield value
        if isinstance(value, MethodType):
            waiting.append(value.__self__)
        elif isinstance(value, dict):
            waiting.extend(value.values())
        elif isinstance(value, (list, tuple, set, frozenset, deque)):
            waiting.extend(value)
        elif hasattr(value, "__dict__") and not isinstance(value, FunctionType) and (value is owner or not _is_resource(value)):
            waiting.extend(vars(value).values())


def _is_resource(value) -> bool:
    return not isinstance(value, MethodType) and (_defines(value, *_RESOURCE) or _is_langchain(value))


def _is_langchain(value) -> bool:
    """Models, tools and compiled LangGraph agents. A copy would break: they compare parts of themselves by identity."""
    runnables = sys.modules.get("langchain_core.runnables")  # not imported here: most users do not have it
    return runnables is not None and isinstance(value, runnables.Runnable)


def _defines(value, *names) -> bool:
    return any(name in vars(kind) for kind in type(value).__mro__ for name in names)


def _method_of(function):
    """Whose method this is, if `@fathom_trace` wrapped a bound one."""
    return getattr(getattr(function, "__wrapped__", None), "__self__", None) if hasattr(function, "fathom_wrap") else None


def _leads_back(function, owner) -> bool:
    """Whether this function uses `owner` through its closure, directly or by way of other functions."""
    seen, waiting = set(), [function]
    while waiting:
        value = waiting.pop()
        if value is owner or getattr(value, "__self__", None) is owner:
            return True
        if not isinstance(value, FunctionType) or id(value) in seen:
            continue
        seen.add(id(value))
        waiting.append(getattr(value, "__wrapped__", None))
        for cell in value.__closure__ or ():
            try:
                waiting.append(cell.cell_contents)
            except ValueError:  # not filled yet
                pass
    return False
