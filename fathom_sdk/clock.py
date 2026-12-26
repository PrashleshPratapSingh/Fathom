"""The time of day, as finely as the computer can measure it.

The clock of Windows moves in jumps of up to 16 ms on Python before 3.13, so a step could seem
to start before its parent or end after it. So one reading of it is carried on with the
precise timer, until the two disagree: then the system clock was corrected, or the computer slept.
"""

import time
from datetime import datetime, timezone

_TOLERANCE = 0.05  # seconds; well above the jumps

_offset = time.time() - time.perf_counter()


def now() -> datetime:
    global _offset
    offset = time.time() - time.perf_counter()
    if abs(offset - _offset) > _TOLERANCE:
        _offset = offset
    return datetime.fromtimestamp(time.perf_counter() + _offset, timezone.utc)
