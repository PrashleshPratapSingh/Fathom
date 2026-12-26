"""Turn any Python value into JSON-safe data, with secrets removed.

Everything the SDK sends passes through here, so a password in a function
argument, a header dict or an error message never leaves the process.
"""

import math
import re

HIDDEN = "[hidden]"
MAX_TEXT = 10_000
CUT = "... [truncated]"
MAX_DEPTH = 8

# Matches the end of a field name, so `api_key` and `accessToken` are hidden
# while counters such as `max_tokens` stay readable.
_NAMES = (
    r"(?:api[_-]?key|access[_-]?key|secret[_-]?key|private[_-]?key|passw(?:or)?d|passphrase"
    r"|secrets?|authorization|cookie|credentials?|token)"
)
_SECRET_NAME = re.compile(_NAMES + "$", re.IGNORECASE)

# `api_key="value"`, `password: value`, `?token=value`. Tracebacks quote source code, so these occur.
_SECRET_ASSIGNED = re.compile(
    rf"""({_NAMES}["']?\s*[=:]\s*(?:Bearer\s+|Basic\s+)?["']?)([^\s"'&,;)}}\]]+)""", re.IGNORECASE
)

_SECRET_TEXT = re.compile(
    r"\bsk-[A-Za-z0-9_-]{16,}"  # OpenAI, Anthropic
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}"  # GitHub
    r"|\bAKIA[0-9A-Z]{16}\b"  # AWS
    r"|\bAIza[0-9A-Za-z_-]{30,}"  # Google
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"  # Slack
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"  # JWT
    r"|(?<=Bearer )[A-Za-z0-9._~+/=-]{12,}"
    r"|(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"  # user:password in a URL
)

_ADDRESS = re.compile(r" at 0x[0-9A-Fa-f]+")  # differs between runs, says nothing


def scrub_text(text: str) -> str:
    """Replace anything that looks like a credential inside free text."""
    return _SECRET_TEXT.sub(HIDDEN, _SECRET_ASSIGNED.sub(rf"\1{HIDDEN}", text))


def to_jsonable(value) -> object:
    """Plain JSON types, safe to send: secrets hidden, long text cut. Never raises."""
    return _plain(value, 0, clean=True)


def to_plain(value) -> object:
    """Plain JSON types with nothing hidden or cut. For comparing values inside this process."""
    return _plain(value, 0, clean=False)


def _plain(value, depth: int, clean: bool):
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        if not clean:
            return value
        text = scrub_text(value)
        return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + CUT
    if isinstance(value, (bytes, bytearray)):
        return f"<bytes len={len(value)}>" if clean else value.hex()
    if depth >= MAX_DEPTH:
        return f"<{type(value).__name__}>"
    try:
        if isinstance(value, dict):
            return _fields(value.items(), depth, clean)
        if isinstance(value, (list, tuple)):
            return [_plain(item, depth + 1, clean) for item in value]
        if isinstance(value, (set, frozenset)):  # sorted, because set order changes between processes
            return sorted((_plain(item, depth + 1, clean) for item in value), key=repr)
        fields = getattr(value, "__dict__", None)
        if fields and not callable(value):
            return _fields(((k, v) for k, v in fields.items() if not k.startswith("_")), depth, clean)
        return _plain(_ADDRESS.sub("", str(value)), depth, clean)
    except Exception:
        return f"<{type(value).__name__}>"


def _fields(items, depth: int, clean: bool) -> dict:
    return {
        str(key): HIDDEN if clean and value and _SECRET_NAME.search(str(key)) else _plain(value, depth + 1, clean)
        for key, value in items
    }
