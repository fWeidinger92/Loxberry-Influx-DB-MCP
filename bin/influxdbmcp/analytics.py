"""Pure analytics helpers for irregular and event-based time series.

All functions take points as ``(epoch_seconds, value)`` tuples sorted by time.

Event-based Loxone values are *held* until the next change. A plain arithmetic
mean over such points is biased toward periods with many changes, therefore the
time-weighted mean uses sample-and-hold (``step``) semantics by default. For
continuously sampled analog signals, ``linear`` (trapezoidal) weighting is offered.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

Point = tuple[float, Any]


def _clean(points: Sequence[Point]) -> list[Point]:
    return [(float(t), v) for t, v in points if v is not None and not (isinstance(v, float) and math.isnan(v))]


def _segments(
    points: Sequence[Point],
    start: float,
    end: float,
    prior: Point | None,
    max_gap: float | None,
) -> tuple[list[tuple[float, float, Any]], float]:
    """Build hold segments ``(seg_start, seg_end, value)`` clipped to [start, end).

    A value is held until the next point, but at most ``max_gap`` seconds. Time not
    covered by any segment is returned as ``unknown`` seconds.
    """
    pts = [p for p in _clean(points) if start <= p[0] < end]
    seq: list[Point] = []
    if prior is not None and prior[1] is not None and prior[0] < start:
        seq.append((float(prior[0]), prior[1]))
    seq.extend(pts)
    segs: list[tuple[float, float, Any]] = []
    for i, (t, v) in enumerate(seq):
        nxt = seq[i + 1][0] if i + 1 < len(seq) else end
        hold_end = nxt if max_gap is None else min(nxt, t + max_gap)
        s, e = max(t, start), min(hold_end, end)
        if e > s:
            segs.append((s, e, v))
    covered = sum(e - s for s, e, _ in segs)
    return segs, max(0.0, (end - start) - covered)


def time_weighted_mean(
    points: Sequence[Point],
    start: float,
    end: float,
    prior: Point | None = None,
    method: str = "step",
    max_gap: float | None = None,
) -> dict[str, Any]:
    """Time-weighted mean over [start, end).

    ``prior`` is the last point before ``start`` (needed to know the state at ``start``).
    Returns mean, covered/unknown seconds and coverage ratio.
    """
    if end <= start:
        raise ValueError("end must be after start")
    total = end - start
    if method == "linear":
        pts = _clean(points)
        pts = [(t, float(v)) for t, v in pts if start <= t <= end]
        if prior is not None and prior[1] is not None and pts and prior[0] < start:
            t0, v0 = float(prior[0]), float(prior[1])
            t1, v1 = pts[0]
            if max_gap is None or t1 - t0 <= max_gap:
                vs = v0 + (v1 - v0) * (start - t0) / (t1 - t0) if t1 > t0 else v1
                pts.insert(0, (start, vs))
        area = 0.0
        covered = 0.0
        for (t0, v0), (t1, v1) in zip(pts, pts[1:], strict=False):
            dt = t1 - t0
            if dt <= 0 or (max_gap is not None and dt > max_gap):
                continue
            area += (v0 + v1) / 2 * dt
            covered += dt
        if pts:
            t_last, v_last = pts[-1]
            tail = end - t_last if max_gap is None else min(end - t_last, max_gap)
            if tail > 0:
                area += v_last * tail
                covered += tail
        mean = area / covered if covered > 0 else None
    else:
        segs, _unknown = _segments(points, start, end, prior, max_gap)
        covered = 0.0
        area = 0.0
        for s, e, v in segs:
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            area += fv * (e - s)
            covered += e - s
        mean = area / covered if covered > 0 else None
    return {
        "time_weighted_mean": mean,
        "method": method,
        "covered_seconds": round(covered, 3),
        "unknown_seconds": round(max(0.0, total - covered), 3),
        "coverage_ratio": round(covered / total, 4) if total else 0.0,
    }


def _state_key(v: Any) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def state_durations(
    points: Sequence[Point],
    start: float,
    end: float,
    prior: Point | None = None,
    max_gap: float | None = None,
    labels: dict[str, str] | None = None,
    max_states: int = 50,
) -> dict[str, Any]:
    """Durations per discrete state (e.g. on/off, window open/closed, operating modes).

    ``entries`` counts how often a state was entered within the range (e.g. compressor starts).
    """
    segs, unknown = _segments(points, start, end, prior, max_gap)
    states: dict[str, dict[str, Any]] = {}
    prev_key: str | None = None
    prev_end: float | None = None
    transitions = 0
    for s, e, v in segs:
        key = _state_key(v)
        st = states.setdefault(key, {"seconds": 0.0, "entries": 0, "longest_seconds": 0.0, "_run": 0.0})
        contiguous = prev_end is not None and abs(prev_end - s) < 1e-9
        if key != prev_key or not contiguous:
            if prev_key is not None and key != prev_key and contiguous:
                transitions += 1
            if key != prev_key:
                st["entries"] += 1
            st["_run"] = 0.0
        st["seconds"] += e - s
        st["_run"] += e - s
        st["longest_seconds"] = max(st["longest_seconds"], st["_run"])
        prev_key, prev_end = key, e
    total = end - start
    out = []
    for key, st in sorted(states.items(), key=lambda kv: -kv[1]["seconds"])[:max_states]:
        out.append({
            "state": key,
            "label": (labels or {}).get(key),
            "seconds": round(st["seconds"], 3),
            "hours": round(st["seconds"] / 3600, 3),
            "share_of_range": round(st["seconds"] / total, 4) if total else 0.0,
            "entries": st["entries"],
            "longest_seconds": round(st["longest_seconds"], 3),
        })
    return {
        "states": out,
        "transitions": transitions,
        "unknown_seconds": round(unknown, 3),
        "distinct_states": len(states),
        "truncated_states": len(states) > max_states,
    }


def find_gaps(
    timestamps: Sequence[float],
    start: float,
    end: float,
    threshold: float,
    max_gaps: int = 50,
) -> dict[str, Any]:
    """Find intervals without data longer than ``threshold`` seconds (including range edges)."""
    ts = sorted(t for t in timestamps if start <= t < end)
    edges = [start, *ts, end]
    gaps = []
    longest = 0.0
    for a, b in zip(edges, edges[1:], strict=False):
        d = b - a
        longest = max(longest, d)
        if d > threshold:
            gaps.append((a, b, d))
    gaps.sort(key=lambda g: -g[2])
    return {
        "gap_count": len(gaps),
        "longest_gap_seconds": round(longest, 3),
        "total_gap_seconds": round(sum(g[2] for g in gaps), 3),
        "gaps": gaps[:max_gaps],
        "truncated": len(gaps) > max_gaps,
    }


def merge_empty_buckets(buckets: Sequence[tuple[float, int]], interval: float) -> list[tuple[float, float]]:
    """Merge consecutive empty buckets ``(bucket_start, count)`` into ranges."""
    ranges: list[tuple[float, float]] = []
    for t, count in buckets:
        if count:
            continue
        if ranges and abs(ranges[-1][1] - t) < 1e-6:
            ranges[-1] = (ranges[-1][0], t + interval)
        else:
            ranges.append((t, t + interval))
    return ranges


def describe_change(a: float | None, b: float | None) -> dict[str, Any]:
    if a is None or b is None:
        return {"absolute": None, "percent": None}
    diff = b - a
    pct = (diff / abs(a) * 100) if a else None
    return {"absolute": diff, "percent": round(pct, 2) if pct is not None else None}
