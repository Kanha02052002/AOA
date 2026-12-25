"""Session arithmetic and duration text. No clocks, no side effects."""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field

MINIMUM = 60
_UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}


@dataclass
class Session:
    started_at: float
    ends_at: float
    extensions: list = field(default_factory=list)

    def to_json(self) -> dict:
        return {"started_at": self.started_at, "ends_at": self.ends_at, "extensions": self.extensions}

    @staticmethod
    def from_json(raw: dict) -> "Session":
        started, ends = float(raw["started_at"]), float(raw["ends_at"])
        if not (math.isfinite(started) and math.isfinite(ends)):
            raise ValueError("session times are not finite")
        return Session(started, ends, list(raw.get("extensions", [])))


def clamp(seconds: float, max_duration: float) -> float:
    return min(max(seconds, MINIMUM), max(max_duration, MINIMUM))


def new_session(now: float, seconds: float, max_duration: float) -> Session:
    return Session(now, now + clamp(seconds, max_duration))


def extended(session: Session, extra: float, now: float, max_duration: float) -> Session:
    """Push the end out by `extra`, never past `now + max_duration`."""
    end = min(max(session.ends_at, now) + max(extra, 0), now + max(max_duration, MINIMUM))
    end = max(end, session.ends_at)
    return Session(session.started_at, end, session.extensions + [end - session.ends_at])


def parse_duration(text: str) -> int:
    """`7200`, `2h`, `1h30m` or `1d 2h` in seconds. Raises ValueError."""
    compact = "".join(text.lower().split())
    if re.fullmatch(r"[0-9]+", compact):
        seconds = int(compact)
    elif re.fullmatch(r"(?:[0-9]+[dhms])+", compact):
        parts = re.findall(r"([0-9]+)([dhms])", compact)
        if len({unit for _, unit in parts}) != len(parts):
            raise ValueError(f"a unit is repeated in {text!r}")
        seconds = sum(int(n) * _UNITS[unit] for n, unit in parts)
    else:
        raise ValueError(f"not a duration: {text!r} (try 90m, 2h, 1h30m or a number of seconds)")
    if not 0 < seconds <= 2**31 - 1:
        raise ValueError(f"duration out of range: {text!r}")
    return seconds


def format_remaining(seconds: float) -> str:
    """Minute granularity: `3d 2h`, `2h 14m`, `14m`, `<1m`."""
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return "<1m"
    days, hours, mins = minutes // 1440, minutes % 1440 // 60, minutes % 60
    if days:
        return f"{days}d {hours}h" if hours else f"{days}d"
    if hours:
        return f"{hours}h {mins}m" if mins else f"{hours}h"
    return f"{mins}m"


def format_countdown(seconds: float) -> str:
    """Ticking form: `1d 2:03:04`, `2:03:04`, `03:04`. Rounds up, so zero
    only shows once the end is reached."""
    total = math.ceil(max(seconds, 0))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    mins, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}:{mins:02d}:{secs:02d}"
    if hours:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_end(ends_at: float, now: float) -> str:
    end, today = time.localtime(ends_at), time.localtime(now)
    clock = time.strftime("%H:%M", end)
    if end[:3] == today[:3]:
        return clock
    return time.strftime("%a " if ends_at - now < 6 * 86400 else "%d %b ", end) + clock
