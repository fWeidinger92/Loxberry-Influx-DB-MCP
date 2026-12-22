"""Parsing of user/agent supplied time expressions and durations.

Accepted time expressions (converted to aware UTC datetimes):

* ``now``
* relative: ``-7d``, ``now-7d``, ``now-1h30m``, ``now+1d`` (units: s, m/min, h, d, w, mo=30d, y=365d)
* ISO 8601: ``2026-01-15``, ``2026-01-15T06:00``, ``2026-01-15T06:00:00Z``,
  ``2026-01-15T06:00:00+01:00``. Values without offset are interpreted in the
  configured local time zone.
* Calendar anchors: ``today``, ``yesterday``, ``start_of_week``, ``start_of_month``,
  ``start_of_year`` (local time zone).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_UNIT_SECONDS = {
    "s": 1,
    "sec": 1,
    "m": 60,
    "min": 60,
    "h": 3600,
    "d": 86400,
    "w": 7 * 86400,
    "mo": 30 * 86400,
    "y": 365 * 86400,
}
_REL_PART = re.compile(r"(\d+(?:\.\d+)?)(mo|min|sec|s|m|h|d|w|y)")
_REL_RE = re.compile(r"^(?:now)?\s*([+-])\s*((?:\d+(?:\.\d+)?(?:mo|min|sec|s|m|h|d|w|y))+)$")
_INFLUX_DURATION_RE = re.compile(r"^(?:\d+(?:ns|u|µ|ms|s|m|h|d|w))+$")


class TimeParseError(ValueError):
    pass


def get_zone(name: str | None) -> tzinfo:
    if not name:
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TimeParseError(f"Unknown time zone {name!r}") from exc


def parse_duration_seconds(text: str) -> float:
    """Parse ``1h30m`` style durations into seconds."""
    if not isinstance(text, str):
        raise TimeParseError("Duration must be a string such as '15m', '1h' or '1d'")
    s = text.strip().lower().replace(" ", "")
    pos = 0
    total = 0.0
    for m in _REL_PART.finditer(s):
        if m.start() != pos:
            break
        total += float(m.group(1)) * _UNIT_SECONDS[m.group(2)]
        pos = m.end()
    if pos != len(s) or pos == 0:
        raise TimeParseError(f"Invalid duration {text!r}. Use e.g. '30s', '15m', '1h', '1d', '1w'")
    return total


def to_influx_duration(text: str) -> str:
    """Convert a duration to a valid InfluxQL duration literal (e.g. for GROUP BY time())."""
    s = text.strip().lower().replace(" ", "")
    if _INFLUX_DURATION_RE.match(s):
        return s
    seconds = parse_duration_seconds(text)
    if seconds <= 0:
        raise TimeParseError("Duration must be positive")
    if seconds == int(seconds):
        return f"{int(seconds)}s"
    return f"{int(seconds * 1000)}ms"


def parse_time(text: str | None, tz: tzinfo, now: datetime | None = None) -> datetime:
    """Parse a time expression into an aware UTC datetime."""
    now = now or datetime.now(UTC)
    if text is None:
        return now
    if isinstance(text, datetime):
        return text if text.tzinfo else text.replace(tzinfo=tz)
    s = str(text).strip()
    low = s.lower().replace(" ", "")
    if low in ("", "now", "now()"):
        return now
    local_now = now.astimezone(tz)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    anchors = {
        "today": midnight,
        "yesterday": midnight - timedelta(days=1),
        "start_of_week": midnight - timedelta(days=local_now.weekday()),
        "start_of_month": midnight.replace(day=1),
        "start_of_year": midnight.replace(month=1, day=1),
    }
    if low in anchors:
        return anchors[low].astimezone(UTC)
    m = _REL_RE.match(low)
    if m:
        seconds = parse_duration_seconds(m.group(2))
        sign = -1 if m.group(1) == "-" else 1
        return now + timedelta(seconds=sign * seconds)
    try:
        iso = s.replace("Z", "+00:00").replace("z", "+00:00")
        dt = datetime.fromisoformat(iso)
    except ValueError as exc:
        raise TimeParseError(
            f"Invalid time {text!r}. Use ISO 8601 (2026-01-15T06:00:00Z), 'now', '-7d', 'now-24h', "
            "'today', 'yesterday', 'start_of_week', 'start_of_month' or 'start_of_year'"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(UTC)


def parse_range(
    start: str | None,
    end: str | None,
    tz: tzinfo,
    default_start: str = "-24h",
    max_range_days: float | None = None,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    now = now or datetime.now(UTC)
    s = parse_time(start if start not in (None, "") else default_start, tz, now)
    e = parse_time(end if end not in (None, "") else "now", tz, now)
    if e <= s:
        raise TimeParseError(f"End time ({iso(e)}) must be after start time ({iso(s)})")
    if max_range_days is not None and (e - s).total_seconds() > max_range_days * 86400:
        raise TimeParseError(f"Time range too large (max {max_range_days:g} days)")
    return s, e


def iso(dt: datetime) -> str:
    """RFC 3339 UTC representation used in InfluxQL and tool output."""
    dt = dt.astimezone(UTC)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def from_epoch_ms(ms: int | float) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, UTC)


def influx_time_literal(dt: datetime) -> str:
    return "'" + iso(dt) + "'"


def human_duration(seconds: float) -> str:
    seconds = float(seconds)
    if seconds < 120:
        return f"{seconds:.0f}s"
    if seconds < 7200:
        return f"{seconds / 60:.1f}min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / 86400:.1f}d"
