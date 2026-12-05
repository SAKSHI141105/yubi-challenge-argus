"""Timezone helpers. Every calendar computation happens in the CUSTOMER's zone.

Epoch conversion is done arithmetically (epoch + timedelta) instead of
``datetime.fromtimestamp`` so behaviour is identical on every OS (Windows
rejects negative timestamps in ``fromtimestamp``).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SECONDS_PER_DAY = 86_400


@lru_cache(maxsize=1024)
def get_zone(name: object) -> Optional[ZoneInfo]:
    if not isinstance(name, str) or not name or len(name) > 64:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError, TypeError):
        return None


def to_local(ts: float, tz: object) -> Optional[datetime]:
    zone = get_zone(tz)
    if zone is None:
        return None
    try:
        return (_EPOCH + timedelta(seconds=ts)).astimezone(zone)
    except (OverflowError, ValueError, OSError):
        return None


def local_seconds_of_day(ts: float, tz: object) -> Optional[int]:
    """Whole seconds since local midnight (floored), or None if undeterminable."""
    dt = to_local(ts, tz)
    if dt is None:
        return None
    return dt.hour * 3600 + dt.minute * 60 + dt.second


def local_date(ts: float, tz: object) -> Optional[str]:
    dt = to_local(ts, tz)
    return None if dt is None else dt.date().isoformat()


def parse_hms(value: object) -> int:
    """Parse 'HH:MM' / 'HH:MM:SS' (or an int of seconds) into seconds of day.
    '24:00' is accepted as the end-of-day bound (86400)."""
    if isinstance(value, int) and not isinstance(value, bool):
        secs = value
    elif isinstance(value, str):
        parts = value.strip().split(":")
        if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
            raise ValueError(f"time {value!r} must look like HH:MM or HH:MM:SS")
        h, m = int(parts[0]), int(parts[1])
        s = int(parts[2]) if len(parts) == 3 else 0
        if m > 59 or s > 59:
            raise ValueError(f"time {value!r} has minutes/seconds out of range")
        secs = h * 3600 + m * 60 + s
    else:
        raise ValueError(f"time {value!r} must be a string HH:MM[:SS] or integer seconds")
    if not 0 <= secs <= SECONDS_PER_DAY:
        raise ValueError(f"time {value!r} is outside 00:00..24:00")
    return secs


def fmt_hms(secs: int) -> str:
    return f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
