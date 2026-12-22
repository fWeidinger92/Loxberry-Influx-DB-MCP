from datetime import UTC, datetime

import pytest

from influxdbmcp.timeutil import (
    TimeParseError,
    get_zone,
    iso,
    parse_duration_seconds,
    parse_range,
    parse_time,
    to_influx_duration,
)

NOW = datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
TZ = get_zone("Europe/Berlin")


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("now", "2026-03-15T12:00:00Z"),
        ("-7d", "2026-03-08T12:00:00Z"),
        ("now-1h30m", "2026-03-15T10:30:00Z"),
        ("now - 2w", "2026-03-01T12:00:00Z"),
        ("now+1d", "2026-03-16T12:00:00Z"),
        ("2026-01-15", "2026-01-14T23:00:00Z"),  # local midnight (CET)
        ("2026-07-15T06:00", "2026-07-15T04:00:00Z"),  # CEST
        ("2026-01-15T06:00:00Z", "2026-01-15T06:00:00Z"),
        ("2026-01-15T06:00:00+02:00", "2026-01-15T04:00:00Z"),
        ("today", "2026-03-14T23:00:00Z"),
        ("yesterday", "2026-03-13T23:00:00Z"),
        ("start_of_month", "2026-02-28T23:00:00Z"),
        ("start_of_year", "2025-12-31T23:00:00Z"),
        ("start_of_week", "2026-03-08T23:00:00Z"),  # Monday 2026-03-09
    ],
)
def test_parse_time(expr, expected):
    assert iso(parse_time(expr, TZ, NOW)) == expected


@pytest.mark.parametrize("bad", ["yesterdayish", "7 days ago", "-7x", "2026-13-01", "now-", "drop database"])
def test_parse_time_invalid(bad):
    with pytest.raises(TimeParseError):
        parse_time(bad, TZ, NOW)


def test_durations():
    assert parse_duration_seconds("1h30m") == 5400
    assert parse_duration_seconds("15min") == 900
    assert parse_duration_seconds("1mo") == 30 * 86400
    assert to_influx_duration("1h") == "1h"
    assert to_influx_duration("15min") == "900s"
    with pytest.raises(TimeParseError):
        parse_duration_seconds("1h;DROP")
    with pytest.raises(TimeParseError):
        to_influx_duration("1h) fill(none); DROP")


def test_range_validation():
    s, e = parse_range("-1d", None, TZ, now=NOW)
    assert (e - s).total_seconds() == 86400
    with pytest.raises(TimeParseError, match="after"):
        parse_range("now", "-1d", TZ, now=NOW)
    with pytest.raises(TimeParseError, match="too large"):
        parse_range("-400d", None, TZ, max_range_days=365, now=NOW)
