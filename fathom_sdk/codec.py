"""Exact JSON for the Python values agents pass around.

Unlike pickle, reading a file never runs code from it.
"""

import base64
import math
import sys


class Unsupported(TypeError):
    """The value has no exact JSON form. The message is its type name."""


class RecordedError(Exception):
    """Stands in for a recorded exception whose class is not loaded."""


def encode(value):
    if value is None or isinstance(value, (bool, str)) or type(value) is int:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else {"$float": str(value)}
    if type(value) is list:
        return [encode(item) for item in value]
    if type(value) is dict:
        if all(type(key) is str and not key.startswith("$") for key in value):
            return {key: encode(item) for key, item in value.items()}
        return {"$dict": [[encode(key), encode(item)] for key, item in value.items()]}
    if type(value) in (tuple, set, frozenset):
        return {f"${type(value).__name__}": [encode(item) for item in value]}
    if type(value) is bytes:
        return {"$bytes": base64.b64encode(value).decode()}
    if isinstance(value, BaseException):
        try:
            args = encode(value.args)
        except Unsupported:
            args = encode((str(value),))
        return {"$error": [type(value).__module__, type(value).__qualname__, args]}
    if _is_model(type(value)):
        return {"$model": [type(value).__module__, type(value).__qualname__, encode(value.model_dump(mode="json"))]}
    raise Unsupported(type(value).__name__)


def decode(data):
    if isinstance(data, list):
        return [decode(item) for item in data]
    if not isinstance(data, dict):
        return data
    tag, body = next(iter(data.items()), (None, None))
    if tag is None or not tag.startswith("$"):
        return {key: decode(item) for key, item in data.items()}
    if tag == "$float":
        return float(body)
    if tag == "$dict":
        return {decode(key): decode(item) for key, item in body}
    if tag in ("$tuple", "$set", "$frozenset"):
        return {"$tuple": tuple, "$set": set, "$frozenset": frozenset}[tag](decode(item) for item in body)
    if tag == "$bytes":
        return base64.b64decode(body)
    if tag == "$error":
        return _error(*body)
    if tag == "$model":
        module, name, fields = body
        kind = getattr(sys.modules.get(module), name, None)
        if not _is_model(kind):
            raise ValueError(f"cannot rebuild {module}.{name}: import it first, and it must be a pydantic model")
        return kind.model_validate(decode(fields))
    raise ValueError(f"unknown tag {tag}")


def _is_model(kind) -> bool:
    """Whether this is a pydantic class, without depending on pydantic."""
    pydantic = sys.modules.get("pydantic")
    return pydantic is not None and isinstance(kind, type) and issubclass(kind, pydantic.BaseModel)


def _error(module: str, name: str, args) -> BaseException:
    # Only look among modules that are already imported: a file must not cause an import.
    kind = getattr(sys.modules.get(module), name, None)
    args = decode(args)
    if isinstance(kind, type) and issubclass(kind, BaseException):
        try:
            return kind(*args)
        except Exception:
            pass
    return RecordedError(f"{name}: {', '.join(map(str, args))}")
