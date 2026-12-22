"""Tool implementations shared by the MCP server and the admin CLI.

Every InfluxQL statement built here uses :func:`quote_ident`/:func:`quote_string` and
validated time ranges; free user queries go through :func:`validate_query`.
"""

from __future__ import annotations

import logging
import math
import statistics
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError as SdkToolError

from . import analytics
from .config import Settings, config_dir
from .influx import InfluxClient, InfluxError, QueryResult
from .influxql import (
    InfluxQLValidationError,
    MeasurementPolicy,
    quote_ident,
    quote_string,
    validate_query,
)
from .semantic import (
    SEMANTIC_TYPES,
    Building,
    MeasurementCatalog,
    SeriesMeta,
    load_building,
    load_catalog,
    series_key,
)
from .status import StatusTracker
from .timeutil import (
    TimeParseError,
    get_zone,
    human_duration,
    iso,
    parse_duration_seconds,
    parse_range,
    to_influx_duration,
)

log = logging.getLogger("influxdbmcp.service")

AGGREGATIONS = {
    "mean": "MEAN", "median": "MEDIAN", "min": "MIN", "max": "MAX", "count": "COUNT", "sum": "SUM",
    "stddev": "STDDEV", "first": "FIRST", "last": "LAST", "spread": "SPREAD", "mode": "MODE",
}
FILL_OPTIONS = {"none", "null", "previous", "linear", "0"}
MAX_SERIES_PER_CALL = 20
MAX_BUCKETS = 5000


class ToolError(SdkToolError):
    """User-facing error (invalid arguments, access denied, data problems); the message reaches the client."""


class _FileCache:
    """Reload a YAML-backed model when its file changes."""

    def __init__(self, path: Path, loader: Any) -> None:
        self.path, self.loader = path, loader
        self._mtime: int | None = -1
        self._value: Any = None

    def get(self) -> Any:
        try:
            mtime = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            mtime = None
        if mtime != self._mtime:
            try:
                self._value = self.loader(self.path)
            except Exception as exc:  # noqa: BLE001 - config errors must not crash tools
                log.error("Could not load %s: %s", self.path.name, exc)
                raise ToolError(f"Configuration file {self.path.name} is invalid: {exc}") from exc
            self._mtime = mtime
        return self._value


class DataService:
    def __init__(
        self,
        settings: Settings,
        client: InfluxClient,
        cfg_dir: Path | None = None,
        status: StatusTracker | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.cfg_dir = cfg_dir or config_dir()
        self.status = status
        self.db = settings.influx.database
        self.policy = MeasurementPolicy(settings.influx.allowed_measurements, settings.influx.denied_measurements)
        self.tz = get_zone(settings.mcp.timezone)
        self._catalog = _FileCache(self.cfg_dir / "measurements.yaml", lambda p: load_catalog(p))
        self._building = _FileCache(self.cfg_dir / "building.yaml", lambda p: load_building(p))
        self._cache: dict[str, tuple[float, Any]] = {}
        self._admin_checked = False
        self._blocked: str | None = None

    # ------------------------------------------------------------------ helpers
    @property
    def catalog(self) -> MeasurementCatalog:
        return self._catalog.get() or MeasurementCatalog()

    @property
    def building(self) -> Building:
        return self._building.get() or Building()

    def _cached(self, key: str, ttl: float) -> Any:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        return None

    def _store(self, key: str, value: Any) -> Any:
        self._cache[key] = (time.monotonic(), value)
        return value

    async def check_admin(self) -> bool | None:
        """Return True if the configured user has InfluxDB admin privileges, None if unknown.

        ``SHOW USERS`` requires admin privileges; it only reads user names.
        """
        try:
            await self.client.query("SHOW USERS", max_rows=1000)
            return True
        except InfluxError as exc:
            msg = str(exc).lower()
            if "admin" in msg or "authoriz" in msg or "privilege" in msg or "denied" in msg:
                return False
            return None

    async def _ensure_privileges(self) -> None:
        if not self.settings.influx.enforce_read_only_user or self._admin_checked:
            return
        is_admin = await self.check_admin()
        if is_admin is None:
            return
        try:
            write_denied = await self.client.probe_write_denied()
        except InfluxError:
            return
        if write_denied is None:
            return
        self._admin_checked = True
        if is_admin:
            self._blocked = ("The configured InfluxDB user has ADMIN privileges (or InfluxDB authentication is "
                             "disabled). For safety this plugin refuses to operate. Configure a dedicated user with "
                             "READ privilege only (see documentation).")
        elif not write_denied:
            self._blocked = ("The configured InfluxDB user has WRITE privilege on the database. For safety this "
                             "plugin refuses to operate. Grant READ only: REVOKE ALL ON <db> FROM <user>; "
                             "GRANT READ ON <db> TO <user>.")
        if self._blocked:
            log.error(self._blocked)

    async def _q(self, q: str, max_rows: int | None = None) -> QueryResult:
        await self._ensure_privileges()
        if self._blocked:
            raise ToolError(self._blocked)
        try:
            res = await self.client.query(q, max_rows=max_rows)
        except InfluxError as exc:
            if self.status:
                self.status.record_query(False, str(exc))
            log.warning("Query failed: %s", exc)
            raise ToolError(str(exc)) from exc
        if self.status:
            self.status.record_query(True)
        if self.settings.logging.log_queries:
            log.info("query rows=%d truncated=%s duration_ms=%.0f q=%s", res.row_count, res.truncated,
                     res.duration_ms, q[:500])
        return res

    def _fmt_time(self, value: Any) -> Any:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000.0, UTC).astimezone(self.tz).isoformat()
        return value

    def _range(self, start: str | None, end: str | None, default_start: str = "-24h") -> tuple[datetime, datetime]:
        try:
            return parse_range(start, end, self.tz, default_start, self.settings.influx.max_range_days)
        except TimeParseError as exc:
            raise ToolError(str(exc)) from exc

    def _check_measurement(self, measurement: str) -> None:
        if not isinstance(measurement, str) or not measurement:
            raise ToolError("measurement must be a non-empty string")
        if not self.policy.is_allowed(measurement):
            if self.status:
                self.status.record_rejected(f"measurement {measurement!r} not allowed")
            raise ToolError(f"Access to measurement {measurement!r} is not allowed by the plugin configuration")

    def _where(self, start: datetime | None, end: datetime | None, tags: dict[str, Any] | None,
               extra: Iterable[str] = ()) -> str:
        parts: list[str] = []
        if start is not None:
            parts.append(f"time >= '{iso(start)}'")
        if end is not None:
            parts.append(f"time < '{iso(end)}'")
        for key, value in (tags or {}).items():
            if isinstance(value, (list, tuple)):
                if not value:
                    continue
                parts.append("(" + " OR ".join(f"{quote_ident(key)} = {quote_string(v)}" for v in value) + ")")
            else:
                parts.append(f"{quote_ident(key)} = {quote_string(value)}")
        parts.extend(extra)
        return (" WHERE " + " AND ".join(parts)) if parts else ""

    def _meta_for(self, measurement: str, field: str | None = None) -> SeriesMeta | None:
        candidates = self.catalog.find(measurement, field)
        exact = [c for c in candidates if c.field == (field or "")]
        return (exact or candidates or [None])[0]

    @staticmethod
    def _meta_summary(meta: SeriesMeta | None) -> dict[str, Any] | None:
        if meta is None:
            return None
        out = {
            "id": meta.id,
            "display_name": meta.display_name or None,
            "semantic_type": meta.semantic_type or None,
            "unit": meta.unit or None,
            "room": meta.room or None,
            "system": meta.system or None,
            "category": meta.category or None,
            "recording_mode": meta.recording_mode,
            "mapping_status": meta.mapping_status,
        }
        if meta.states:
            out["states"] = meta.states
        if meta.scale_factor not in (None, 1, 1.0):
            out["scale_factor"] = meta.scale_factor
            out["scale_hint"] = "Raw values are returned. Multiply by scale_factor to obtain the unit."
        return {k: v for k, v in out.items() if v is not None}

    # ------------------------------------------------------------------ schema
    async def _all_measurements(self) -> list[str]:
        cached = self._cached("measurements", 60)
        if cached is not None:
            return cached
        res = await self._q("SHOW MEASUREMENTS", max_rows=100_000)
        names = [row[0] for s in res.series for row in s.values if row]
        return self._store("measurements", [n for n in names if self.policy.is_allowed(n)])

    async def _all_field_keys(self) -> dict[str, dict[str, str]]:
        cached = self._cached("fieldkeys", 300)
        if cached is not None:
            return cached
        res = await self._q("SHOW FIELD KEYS", max_rows=200_000)
        out: dict[str, dict[str, str]] = {}
        for s in res.series:
            if not self.policy.is_allowed(s.name):
                continue
            out.setdefault(s.name, {}).update({row[0]: row[1] for row in s.values})
        return self._store("fieldkeys", out)

    async def _all_tag_keys(self) -> dict[str, list[str]]:
        cached = self._cached("tagkeys", 300)
        if cached is not None:
            return cached
        res = await self._q("SHOW TAG KEYS", max_rows=200_000)
        out: dict[str, list[str]] = {}
        for s in res.series:
            if self.policy.is_allowed(s.name):
                out.setdefault(s.name, []).extend(row[0] for row in s.values)
        return self._store("tagkeys", out)

    async def _fields_of(self, measurement: str) -> dict[str, str]:
        self._check_measurement(measurement)
        fields = (await self._all_field_keys()).get(measurement)
        if fields is None:
            res = await self._q(f"SHOW FIELD KEYS FROM {quote_ident(measurement)}")
            fields = {row[0]: row[1] for s in res.series for row in s.values}
        if not fields:
            known = await self._all_measurements()
            close = [m for m in known if measurement.lower() in m.lower()][:10]
            raise ToolError(f"Measurement {measurement!r} not found or has no fields."
                            + (f" Similar: {close}" if close else " Use list_measurements."))
        return fields

    async def _resolve_field(self, measurement: str, field: str | None) -> tuple[str, str]:
        fields = await self._fields_of(measurement)
        if field:
            if field not in fields:
                raise ToolError(f"Field {field!r} does not exist in {measurement!r}. Available fields: {sorted(fields)}")
            return field, fields[field]
        meta = self._meta_for(measurement)
        if meta and meta.field in fields:
            return meta.field, fields[meta.field]
        if len(fields) == 1:
            name = next(iter(fields))
            return name, fields[name]
        for preferred in ("Default", "value", "Value"):
            if preferred in fields:
                return preferred, fields[preferred]
        raise ToolError(f"Measurement {measurement!r} has several fields; specify one of {sorted(fields)}")

    async def list_measurements(self, search: str | None = None, mapping_status: str | None = None,
                                limit: int = 200, offset: int = 0) -> dict[str, Any]:
        names = await self._all_measurements()
        cat = self.catalog
        mapped: dict[str, list[SeriesMeta]] = {}
        for s in cat.series:
            mapped.setdefault(s.measurement, []).append(s)
        items = []
        needle = (search or "").lower()
        for name in names:
            metas = mapped.get(name, [])
            texts = [name] + [m.display_name for m in metas] + [m.room for m in metas] + [m.semantic_type for m in metas]
            if needle and not any(needle in (t or "").lower() for t in texts):
                continue
            status = "unmapped" if not metas else (
                "confirmed" if all(m.mapping_status == "confirmed" for m in metas) else "suspected"
                if any(m.mapping_status in ("confirmed", "suspected") for m in metas) else "unknown")
            if mapping_status and mapping_status != status:
                continue
            entry: dict[str, Any] = {"measurement": name, "mapping": status}
            if metas:
                entry["series"] = [
                    {k: v for k, v in {"field": m.field or None, "display_name": m.display_name or None,
                                       "semantic_type": m.semantic_type or None, "room": m.room or None,
                                       "unit": m.unit or None, "status": m.mapping_status}.items() if v is not None}
                    for m in metas
                ]
            items.append(entry)
        limit = max(1, min(int(limit), 1000))
        page = items[offset: offset + limit]
        return {
            "database": self.db,
            "total": len(items),
            "returned": len(page),
            "offset": offset,
            "truncated": offset + len(page) < len(items),
            "measurements": page,
            "hint": "Use describe_measurement for fields/tags, get_measurement_description for semantics.",
        }

    async def list_field_keys(self, measurement: str | None = None) -> dict[str, Any]:
        if measurement:
            return {"measurement": measurement, "fields": await self._fields_of(measurement)}
        all_fields = await self._all_field_keys()
        return {"measurements": len(all_fields), "fields": all_fields}

    async def list_tag_keys(self, measurement: str | None = None) -> dict[str, Any]:
        if measurement:
            self._check_measurement(measurement)
            res = await self._q(f"SHOW TAG KEYS FROM {quote_ident(measurement)}")
            return {"measurement": measurement, "tag_keys": [r[0] for s in res.series for r in s.values]}
        tags = await self._all_tag_keys()
        return {"measurements": len(tags), "tag_keys": tags}

    async def list_tag_values(self, tag_key: str, measurement: str | None = None, limit: int = 200) -> dict[str, Any]:
        limit = max(1, min(int(limit), 5000))
        q = "SHOW TAG VALUES"
        if measurement:
            self._check_measurement(measurement)
            q += f" FROM {quote_ident(measurement)}"
        q += f" WITH KEY = {quote_ident(tag_key)}"
        res = await self._q(q, max_rows=50_000)
        values: dict[str, set[str]] = {}
        for s in res.series:
            if not self.policy.is_allowed(s.name):
                continue
            for row in s.values:
                values.setdefault(row[1], set()).add(s.name)
        ordered = sorted(values)
        out = [{"value": v, "measurement_count": len(values[v])} for v in ordered[:limit]]
        return {"tag_key": tag_key, "measurement": measurement, "total": len(ordered), "values": out,
                "truncated": len(ordered) > limit}

    async def get_database_schema(self, limit: int = 100, offset: int = 0, search: str | None = None) -> dict[str, Any]:
        names = await self._all_measurements()
        if search:
            names = [n for n in names if search.lower() in n.lower()]
        fields = await self._all_field_keys()
        tags = await self._all_tag_keys()
        limit = max(1, min(int(limit), 500))
        page = names[offset: offset + limit]
        out = []
        for n in page:
            metas = self.catalog.find(n)
            out.append({
                "measurement": n,
                "fields": fields.get(n, {}),
                "tag_keys": tags.get(n, []),
                "semantics": [self._meta_summary(m) for m in metas] or None,
            })
        rps = await self._q("SHOW RETENTION POLICIES")
        return {
            "database": self.db,
            "retention_policies": [dict(zip(s.columns, r, strict=False)) for s in rps.series for r in s.values],
            "total_measurements": len(names),
            "offset": offset,
            "returned": len(out),
            "truncated": offset + len(out) < len(names),
            "measurements": out,
            "notes": ("Stats4Lox: measurement = configured statistic name, fields = Loxone outputs (e.g. Default), "
                      "tags may include name, description, uuid, type, category, room, msno, source "
                      "(grabber=periodic polling, mqttlive=event-based, import=historical Miniserver statistics)."),
        }

    async def describe_measurement(self, measurement: str, max_tag_values: int = 25) -> dict[str, Any]:
        fields = await self._fields_of(measurement)
        mq = quote_ident(measurement)
        tag_res = await self._q(f"SHOW TAG KEYS FROM {mq}")
        tag_keys = [r[0] for s in tag_res.series for r in s.values]
        tag_values: dict[str, Any] = {}
        if tag_keys:
            keys = ", ".join(quote_ident(k) for k in tag_keys)
            tv = await self._q(f"SHOW TAG VALUES FROM {mq} WITH KEY IN ({keys})", max_rows=20_000)
            for s in tv.series:
                for k, v in s.values:
                    tag_values.setdefault(k, [])
                    if len(tag_values[k]) < max_tag_values:
                        tag_values[k].append(v)
        stmts = []
        for f in fields:
            fq = quote_ident(f)
            stmts.append(f"SELECT FIRST({fq}) FROM {mq}")
            stmts.append(f"SELECT LAST({fq}) FROM {mq}")
        firsts_lasts: dict[str, dict[str, Any]] = {}
        if stmts:
            res = await self._q("; ".join(stmts[:60]))
            by_sid = {s.statement_id: s for s in res.series}
            for i, f in enumerate(list(fields)[:30]):
                first, last = by_sid.get(2 * i), by_sid.get(2 * i + 1)
                firsts_lasts[f] = {
                    "first_time": self._fmt_time(first.values[0][0]) if first and first.values else None,
                    "last_time": self._fmt_time(last.values[0][0]) if last and last.values else None,
                    "last_value": last.values[0][1] if last and last.values else None,
                }
        card = await self._q(f"SHOW SERIES EXACT CARDINALITY FROM {mq}")
        series_count = sum(r[0] for s in card.series for r in s.values if r and isinstance(r[0], int))
        metas = self.catalog.find(measurement)
        return {
            "measurement": measurement,
            "fields": [{"field": f, "type": t, **firsts_lasts.get(f, {})} for f, t in fields.items()],
            "tag_keys": tag_keys,
            "tag_values_sample": tag_values,
            "series_count": series_count,
            "semantics": [m.model_dump(exclude_defaults=True) for m in metas] or None,
            "mapping_hint": None if metas else "No semantic metadata yet - meaning is unconfirmed.",
        }

    # ------------------------------------------------------------------ values
    def _series_list(self, series: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        if not series:
            raise ToolError("At least one series ({measurement, field?, tags?}) is required")
        if len(series) > MAX_SERIES_PER_CALL:
            raise ToolError(f"At most {MAX_SERIES_PER_CALL} series per call")
        out = []
        for s in series:
            if isinstance(s, str):
                s = {"measurement": s}
            if not isinstance(s, dict) or "measurement" not in s:
                raise ToolError("Each series needs a 'measurement' (and optionally 'field' and 'tags')")
            out.append({"measurement": s["measurement"], "field": s.get("field") or None, "tags": s.get("tags") or {}})
        return out

    async def get_latest_values(self, measurements: list[str] | None = None, field: str | None = None,
                                tags: dict[str, Any] | None = None, lookback: str = "30d",
                                room: str | None = None, semantic_type: str | None = None,
                                limit: int = 50) -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        targets: list[tuple[str, str | None]] = []
        if measurements:
            targets = [(m, field) for m in measurements]
        else:
            metas = [m for m in self.catalog.series
                     if (not room or m.room == room) and (not semantic_type or m.semantic_type == semantic_type)]
            if not (room or semantic_type):
                raise ToolError("Specify measurements, or filter catalogued series by room or semantic_type")
            targets = [(m.measurement, m.field or None) for m in metas]
        notes = []
        if len(targets) > limit:
            notes.append(f"Only the first {limit} of {len(targets)} series were queried")
            targets = targets[:limit]
        try:
            lb = parse_duration_seconds(lookback)
        except TimeParseError as exc:
            raise ToolError(str(exc)) from exc
        since = datetime.now(UTC) - timedelta(seconds=lb)
        resolved = []
        for m, f in targets:
            if f is None:
                fields = await self._fields_of(m)
                meta = self._meta_for(m)
                if len(fields) > 1 and not (meta and meta.field in fields) and "Default" not in fields:
                    resolved.extend((m, name, ftype) for name, ftype in list(fields.items())[:20])
                    continue
            fname, ftype = await self._resolve_field(m, f)
            resolved.append((m, fname, ftype))
        stmts = [f"SELECT LAST({quote_ident(f)}) FROM {quote_ident(m)}{self._where(since, None, tags)}"
                 for m, f, _ in resolved]
        res = await self._q("; ".join(stmts)) if stmts else QueryResult()
        by_sid = {s.statement_id: s for s in res.series}
        now = datetime.now(UTC)
        items = []
        for i, (m, f, ftype) in enumerate(resolved):
            s = by_sid.get(i)
            meta = self._meta_for(m, f)
            entry: dict[str, Any] = {"measurement": m, "field": f, "type": ftype}
            if s and s.values:
                ts, val = s.values[0][0], s.values[0][1]
                entry.update({"time": self._fmt_time(ts), "value": val,
                              "age": human_duration((now.timestamp() * 1000 - ts) / 1000)})
                if meta and meta.states:
                    entry["state_label"] = meta.states.get(analytics._state_key(val))
            else:
                entry["value"] = None
                entry["note"] = f"no value within the last {lookback}"
            entry["meta"] = self._meta_summary(meta)
            items.append(entry)
        return {"lookback": lookback, "values": items, "notes": notes}

    async def get_time_series(self, measurement: str, field: str | None = None, start: str | None = None,
                              end: str | None = None, tags: dict[str, Any] | None = None, limit: int = 1000,
                              order: str = "asc", group_by_tags: list[str] | None = None) -> dict[str, Any]:
        s, e = self._range(start, end)
        fname, ftype = await self._resolve_field(measurement, field)
        limit = max(1, min(int(limit), self.settings.influx.max_rows))
        direction = "DESC" if str(order).lower() == "desc" else "ASC"
        gb = ""
        if group_by_tags:
            gb = " GROUP BY " + ", ".join(quote_ident(t) for t in group_by_tags)
        q = (f"SELECT {quote_ident(fname)} FROM {quote_ident(measurement)}{self._where(s, e, tags)}"
             f"{gb} ORDER BY time {direction} LIMIT {limit + 1}")
        res = await self._q(q, max_rows=limit * 5 + 1)
        out_series = []
        truncated = res.truncated
        for ser in res.series:
            rows = ser.values
            if len(rows) > limit:
                rows, truncated = rows[:limit], True
            out_series.append({"tags": ser.tags or None,
                               "points": [[self._fmt_time(t), v] for t, v in rows]})
        total_points = sum(len(x["points"]) for x in out_series)
        result = {
            "measurement": measurement,
            "field": fname,
            "type": ftype,
            "start": self._fmt_time(s.timestamp() * 1000),
            "end": self._fmt_time(e.timestamp() * 1000),
            "point_count": total_points,
            "columns": ["time", "value"],
            "series": out_series,
            "truncated": truncated,
            "meta": self._meta_summary(self._meta_for(measurement, fname)),
        }
        if truncated:
            result["hint"] = (f"Result truncated to {limit} points. Use get_aggregated_values with an interval, "
                              "or a shorter time range.")
        return result

    async def _prior_point(self, measurement: str, field: str, start: datetime,
                           tags: dict[str, Any] | None) -> tuple[float, Any] | None:
        q = (f"SELECT LAST({quote_ident(field)}) FROM {quote_ident(measurement)}"
             f"{self._where(None, start, tags)}")
        res = await self._q(q, max_rows=10)
        s = res.first()
        if s and s.values and s.values[0][1] is not None:
            return s.values[0][0] / 1000.0, s.values[0][1]
        return None

    async def _raw_points(self, measurement: str, field: str, start: datetime, end: datetime,
                          tags: dict[str, Any] | None) -> tuple[list[tuple[float, Any]], bool]:
        limit = self.settings.influx.max_raw_points
        q = (f"SELECT {quote_ident(field)} FROM {quote_ident(measurement)}{self._where(start, end, tags)} "
             f"ORDER BY time ASC LIMIT {limit + 1}")
        res = await self._q(q, max_rows=limit + 1)
        pts = [(t / 1000.0, v) for ser in res.series for t, v in ser.values]
        if len(res.series) > 1:
            pts.sort(key=lambda p: p[0])
        truncated = res.truncated or len(pts) > limit
        return pts[:limit], truncated

    def _default_method_and_gap(self, meta: SeriesMeta | None, method: str | None,
                                max_gap: str | None) -> tuple[str, float | None]:
        m = (method or "auto").lower()
        if m not in ("auto", "step", "linear"):
            raise ToolError("method must be 'auto', 'step' or 'linear'")
        if m == "auto":
            m = "linear" if (meta and meta.recording_mode == "periodic"
                             and meta.data_type in ("float", "unknown")
                             and meta.semantic_type.endswith(("temperature", "humidity", "co2"))) else "step"
        gap = None
        try:
            if max_gap:
                gap = parse_duration_seconds(max_gap)
            elif meta and meta.recording_mode == "periodic" and meta.expected_interval:
                gap = 3 * parse_duration_seconds(meta.expected_interval)
        except TimeParseError as exc:
            raise ToolError(str(exc)) from exc
        return m, gap

    async def _stats_one(self, ser: dict[str, Any], s: datetime, e: datetime, time_weighted: bool,
                         method: str | None, max_gap: str | None, percentiles: list[float],
                         with_extremes_time: bool = True) -> dict[str, Any]:
        m = ser["measurement"]
        fname, ftype = await self._resolve_field(m, ser["field"])
        tags = ser["tags"]
        meta = self._meta_for(m, fname)
        fq, mq = quote_ident(fname), quote_ident(m)
        where = self._where(s, e, tags)
        out: dict[str, Any] = {"measurement": m, "field": fname, "type": ftype, "tags": tags or None}
        numeric = ftype in ("float", "integer")
        if numeric:
            pct = "".join(f", PERCENTILE({fq}, {float(p):g}) AS p{str(p).replace('.', '_')}" for p in percentiles)
            stmts = [f"SELECT COUNT({fq}) AS count, MEAN({fq}) AS mean, MEDIAN({fq}) AS median, "
                     f"STDDEV({fq}) AS stddev, SPREAD({fq}) AS spread, SUM({fq}) AS sum{pct} FROM {mq}{where}"]
            if with_extremes_time:
                stmts += [f"SELECT MIN({fq}) FROM {mq}{where}", f"SELECT MAX({fq}) FROM {mq}{where}"]
            stmts += [f"SELECT FIRST({fq}) FROM {mq}{where}", f"SELECT LAST({fq}) FROM {mq}{where}"]
        else:
            stmts = [f"SELECT COUNT({fq}) AS count FROM {mq}{where}",
                     f"SELECT FIRST({fq}) FROM {mq}{where}", f"SELECT LAST({fq}) FROM {mq}{where}"]
        res = await self._q("; ".join(stmts))
        by_sid = {x.statement_id: x for x in res.series}
        agg = by_sid.get(0)
        if agg and agg.values:
            row = dict(zip(agg.columns, agg.values[0], strict=False))
            row.pop("time", None)
            out.update({k: v for k, v in row.items()})
        else:
            out["count"] = 0
        idx = 1
        if numeric and with_extremes_time:
            for name in ("min", "max"):
                x = by_sid.get(idx)
                if x and x.values:
                    out[name] = x.values[0][1]
                    out[f"{name}_time"] = self._fmt_time(x.values[0][0])
                idx += 1
        for name in ("first", "last"):
            x = by_sid.get(idx)
            if x and x.values:
                out[name] = x.values[0][1]
                out[f"{name}_time"] = self._fmt_time(x.values[0][0])
            idx += 1
        out["arithmetic_mean_note"] = ("'mean' is the arithmetic mean of samples and is biased for irregular or "
                                       "event-based data; prefer time_weighted.time_weighted_mean") if numeric else None

        is_discrete = (not numeric) or ftype == "boolean" or bool(meta and meta.states) or bool(
            meta and meta.data_type == "boolean")
        if time_weighted and out.get("count"):
            mth, gap = self._default_method_and_gap(meta, method, max_gap)
            prior = await self._prior_point(m, fname, s, tags)
            pts, truncated = await self._raw_points(m, fname, s, e, tags)
            if truncated and numeric:
                integ = await self._q(f"SELECT INTEGRAL({fq}, 1s) FROM {mq}{where}")
                x = integ.first()
                area = x.values[0][1] if x and x.values else None
                out["time_weighted"] = {
                    "time_weighted_mean": (area / (e - s).total_seconds()) if area is not None else None,
                    "method": "linear (server-side INTEGRAL approximation)",
                    "note": "Too many raw points; computed via INTEGRAL over the full range (no gap handling).",
                }
            elif numeric and ftype != "boolean":
                out["time_weighted"] = analytics.time_weighted_mean(pts, s.timestamp(), e.timestamp(), prior, mth, gap)
                out["time_weighted"]["max_gap_seconds"] = gap
                out["time_weighted"]["state_at_start_known"] = prior is not None
            if is_discrete and not truncated:
                labels = meta.states if meta else None
                out["state_durations"] = analytics.state_durations(pts, s.timestamp(), e.timestamp(), prior,
                                                                   gap, labels)
        out["meta"] = self._meta_summary(meta)
        return {k: v for k, v in out.items() if v is not None}

    async def get_statistics(self, series: list[dict[str, Any]], start: str | None = None, end: str | None = None,
                             time_weighted: bool = True, method: str | None = None, max_gap: str | None = None,
                             percentiles: list[float] | None = None) -> dict[str, Any]:
        s, e = self._range(start, end)
        pcts = [float(p) for p in (percentiles or []) if 0 < float(p) < 100][:5]
        results = []
        for ser in self._series_list(series):
            results.append(await self._stats_one(ser, s, e, time_weighted, method, max_gap, pcts))
        return {"start": self._fmt_time(s.timestamp() * 1000), "end": self._fmt_time(e.timestamp() * 1000),
                "duration": human_duration((e - s).total_seconds()), "series": results}

    async def compare_periods(self, series: list[dict[str, Any]], periods: list[dict[str, str]],
                              time_weighted: bool = True, method: str | None = None,
                              max_gap: str | None = None) -> dict[str, Any]:
        if not periods or len(periods) < 2 or len(periods) > 6:
            raise ToolError("Provide 2 to 6 periods as [{label, start, end}, ...]")
        parsed = []
        for i, p in enumerate(periods):
            s, e = self._range(p.get("start"), p.get("end"))
            parsed.append((p.get("label") or f"period_{i + 1}", s, e))
        out = []
        for ser in self._series_list(series):
            per = []
            for label, s, e in parsed:
                st = await self._stats_one(ser, s, e, time_weighted, method, max_gap, [], with_extremes_time=False)
                st.pop("meta", None)
                per.append({"label": label, "start": self._fmt_time(s.timestamp() * 1000),
                            "end": self._fmt_time(e.timestamp() * 1000), **st})
            base = per[0]
            for p in per[1:]:
                p["change_vs_" + str(base["label"])] = {
                    k: analytics.describe_change(_num(base.get(k)), _num(p.get(k)))
                    for k in ("mean", "median", "count")
                }
                twa = (base.get("time_weighted") or {}).get("time_weighted_mean")
                twb = (p.get("time_weighted") or {}).get("time_weighted_mean")
                p["change_vs_" + str(base["label"])]["time_weighted_mean"] = analytics.describe_change(twa, twb)
            out.append({"measurement": ser["measurement"], "field": per[0].get("field"),
                        "meta": self._meta_summary(self._meta_for(ser["measurement"], per[0].get("field"))),
                        "periods": per})
        return {"series": out}

    async def get_aggregated_values(self, measurement: str, field: str | None = None, start: str | None = None,
                                    end: str | None = None, interval: str = "1h",
                                    aggregations: list[str] | None = None, fill: str = "none",
                                    tags: dict[str, Any] | None = None,
                                    group_by_tags: list[str] | None = None) -> dict[str, Any]:
        s, e = self._range(start, end, "-7d")
        fname, ftype = await self._resolve_field(measurement, field)
        try:
            inf_interval = to_influx_duration(interval)
            step = parse_duration_seconds(interval) if not inf_interval.endswith(("ns", "u", "µ", "ms")) else 1
        except TimeParseError as exc:
            raise ToolError(str(exc)) from exc
        buckets = (e - s).total_seconds() / max(step, 1)
        if buckets > MAX_BUCKETS:
            raise ToolError(f"Too many buckets ({buckets:.0f}); max {MAX_BUCKETS}. Use a larger interval.")
        fill = str(fill).lower()
        if fill not in FILL_OPTIONS:
            raise ToolError(f"fill must be one of {sorted(FILL_OPTIONS)}")
        aggs = [a.lower() for a in (aggregations or ["mean", "min", "max", "count"])]
        if len(aggs) > 10:
            raise ToolError("At most 10 aggregations")
        fq, mq = quote_ident(fname), quote_ident(measurement)
        selects, client_side = [], []
        for a in aggs:
            if a in AGGREGATIONS:
                selects.append(f"{AGGREGATIONS[a]}({fq}) AS {quote_ident(a)}")
            elif a.startswith("p") and a[1:].replace(".", "", 1).isdigit() and 0 < float(a[1:]) < 100:
                selects.append(f"PERCENTILE({fq}, {float(a[1:]):g}) AS {quote_ident(a)}")
            elif a in ("integral_hours", "integral_seconds"):
                unit = "1h" if a == "integral_hours" else "1s"
                selects.append(f"INTEGRAL({fq}, {unit}) AS {quote_ident(a)}")
            elif a in ("time_weighted_mean", "state_durations"):
                client_side.append(a)
            else:
                raise ToolError(f"Unknown aggregation {a!r}. Allowed: {sorted(AGGREGATIONS)}, pNN (e.g. p95), "
                                "integral_hours, integral_seconds, time_weighted_mean, state_durations")
        gb_tags = [quote_ident(t) for t in (group_by_tags or [])]
        tz_clause = f" tz({quote_string(self.settings.mcp.timezone)})" if step >= 3600 and self.settings.mcp.timezone else ""
        out_series: list[dict[str, Any]] = []
        truncated = False
        columns: list[str] = ["time"]
        if selects:
            q = (f"SELECT {', '.join(selects)} FROM {mq}{self._where(s, e, tags)} GROUP BY "
                 f"{', '.join([f'time({inf_interval})', *gb_tags])} fill({fill}){tz_clause}")
            res = await self._q(q)
            truncated = res.truncated
            for ser in res.series:
                columns = ser.columns
                out_series.append({"tags": ser.tags or None,
                                   "rows": [[self._fmt_time(r[0]), *r[1:]] for r in ser.values]})
        if client_side:
            if group_by_tags:
                raise ToolError("time_weighted_mean/state_durations cannot be combined with group_by_tags")
            meta = self._meta_for(measurement, fname)
            mth, gap = self._default_method_and_gap(meta, None, None)
            prior = await self._prior_point(measurement, fname, s, tags)
            pts, raw_trunc = await self._raw_points(measurement, fname, s, e, tags)
            if raw_trunc:
                raise ToolError("Too many raw points for client-side time weighting; shorten the range")
            edges = self._bucket_edges(s, e, step)
            tw_rows = []
            idx = 0
            prev = prior
            for b0, b1 in edges:
                bucket_pts = []
                while idx < len(pts) and pts[idx][0] < b1:
                    if pts[idx][0] >= b0:
                        bucket_pts.append(pts[idx])
                    idx += 1
                row: dict[str, Any] = {"time": self._fmt_time(b0 * 1000)}
                if "time_weighted_mean" in client_side:
                    try:
                        tw = analytics.time_weighted_mean(bucket_pts, b0, b1, prev, mth, gap)
                        row["time_weighted_mean"] = tw["time_weighted_mean"]
                        row["coverage_ratio"] = tw["coverage_ratio"]
                    except (TypeError, ValueError):
                        row["time_weighted_mean"] = None
                if "state_durations" in client_side:
                    sd = analytics.state_durations(bucket_pts, b0, b1, prev, gap, meta.states if meta else None)
                    row["state_seconds"] = {x["state"]: x["seconds"] for x in sd["states"]}
                    row["entries"] = {x["state"]: x["entries"] for x in sd["states"]}
                tw_rows.append(row)
                if bucket_pts:
                    prev = bucket_pts[-1]
            out_series.append({"client_side": True, "method": mth, "rows": tw_rows})
        result = {
            "measurement": measurement, "field": fname, "type": ftype, "interval": inf_interval,
            "fill": fill, "timezone": self.settings.mcp.timezone if tz_clause else "UTC",
            "start": self._fmt_time(s.timestamp() * 1000), "end": self._fmt_time(e.timestamp() * 1000),
            "columns": columns, "series": out_series, "truncated": truncated,
            "meta": self._meta_summary(self._meta_for(measurement, fname)),
        }
        if truncated:
            result["hint"] = "Result truncated; use a larger interval or shorter range."
        return result

    def _bucket_edges(self, s: datetime, e: datetime, step: float) -> list[tuple[float, float]]:
        if step >= 86400 and step % 86400 == 0:
            local = s.astimezone(self.tz)
            cur = local.replace(hour=0, minute=0, second=0, microsecond=0)
            days = int(step // 86400)
            edges = []
            while cur.timestamp() < e.timestamp():
                nxt = cur + timedelta(days=days)
                edges.append((max(cur.timestamp(), s.timestamp()), min(nxt.timestamp(), e.timestamp())))
                cur = nxt
            return edges
        t = math.floor(s.timestamp() / step) * step
        edges = []
        while t < e.timestamp():
            edges.append((max(t, s.timestamp()), min(t + step, e.timestamp())))
            t += step
        return edges

    async def get_state_durations(self, measurement: str, field: str | None = None, start: str | None = None,
                                  end: str | None = None, tags: dict[str, Any] | None = None,
                                  max_gap: str | None = None) -> dict[str, Any]:
        s, e = self._range(start, end)
        fname, ftype = await self._resolve_field(measurement, field)
        meta = self._meta_for(measurement, fname)
        _, gap = self._default_method_and_gap(meta, "step", max_gap)
        prior = await self._prior_point(measurement, fname, s, tags)
        pts, truncated = await self._raw_points(measurement, fname, s, e, tags)
        if truncated:
            raise ToolError("Too many raw points in range; shorten the range or aggregate per day")
        sd = analytics.state_durations(pts, s.timestamp(), e.timestamp(), prior, gap, meta.states if meta else None)
        if len(sd["states"]) > 20 and ftype == "float":
            sd["warning"] = "Many distinct values - this looks like an analog signal; consider get_statistics."
        return {"measurement": measurement, "field": fname, "type": ftype,
                "start": self._fmt_time(s.timestamp() * 1000), "end": self._fmt_time(e.timestamp() * 1000),
                "state_at_start_known": prior is not None, "max_gap_seconds": gap, **sd,
                "meta": self._meta_summary(meta),
                "notes": "Values are held until the next point (sample-and-hold). 'entries' includes the "
                         "state at the start of the range."}

    async def get_data_availability(self, measurement: str, field: str | None = None, start: str | None = None,
                                    end: str | None = None, interval: str | None = None,
                                    tags: dict[str, Any] | None = None,
                                    gap_threshold: str | None = None) -> dict[str, Any]:
        s, e = self._range(start, end, "-7d")
        fname, ftype = await self._resolve_field(measurement, field)
        meta = self._meta_for(measurement, fname)
        fq, mq = quote_ident(fname), quote_ident(measurement)
        span = (e - s).total_seconds()
        if interval:
            try:
                step = parse_duration_seconds(interval)
            except TimeParseError as exc:
                raise ToolError(str(exc)) from exc
        else:
            step = next(x for x in (300, 900, 3600, 6 * 3600, 86400, 7 * 86400, 30 * 86400) if span / x <= 500)
        if span / step > MAX_BUCKETS:
            raise ToolError("Interval too small for the range")
        tag_where = self._where(None, None, tags)
        stmts = [
            f"SELECT COUNT({fq}) FROM {mq}{self._where(s, e, tags)} GROUP BY time({int(step)}s) fill(0)",
            f"SELECT FIRST({fq}) FROM {mq}{tag_where}",
            f"SELECT LAST({fq}) FROM {mq}{tag_where}",
        ]
        res = await self._q("; ".join(stmts), max_rows=MAX_BUCKETS + 10)
        by_sid = {x.statement_id: x for x in res.series}
        buckets = [(r[0] / 1000.0, r[1] or 0) for r in (by_sid[0].values if 0 in by_sid else [])]
        total = sum(c for _, c in buckets)
        empty = analytics.merge_empty_buckets(buckets, step)
        out: dict[str, Any] = {
            "measurement": measurement, "field": fname,
            "range": {"start": self._fmt_time(s.timestamp() * 1000), "end": self._fmt_time(e.timestamp() * 1000)},
            "all_time_first": self._fmt_time(by_sid[1].values[0][0]) if 1 in by_sid and by_sid[1].values else None,
            "all_time_last": self._fmt_time(by_sid[2].values[0][0]) if 2 in by_sid and by_sid[2].values else None,
            "point_count": total,
            "bucket_interval": human_duration(step),
            "buckets_total": len(buckets),
            "buckets_empty": sum(1 for _, c in buckets if not c),
            "empty_ranges": [{"start": self._fmt_time(a * 1000), "end": self._fmt_time(b * 1000),
                              "duration": human_duration(b - a)} for a, b in empty[:50]],
            "empty_ranges_truncated": len(empty) > 50,
        }
        if 0 < total <= min(self.settings.influx.max_raw_points, 100_000):
            pts, _ = await self._raw_points(measurement, fname, s, e, tags)
            ts = [p[0] for p in pts]
            diffs = [b - a for a, b in zip(ts, ts[1:], strict=False) if b > a]
            if diffs:
                med = statistics.median(diffs)
                cv = (statistics.pstdev(diffs) / statistics.mean(diffs)) if len(diffs) > 2 else None
                out["sampling"] = {
                    "median_interval_seconds": round(med, 3),
                    "min_interval_seconds": round(min(diffs), 3),
                    "max_interval_seconds": round(max(diffs), 3),
                    "regularity_cv": round(cv, 3) if cv is not None else None,
                    "looks_like": "periodic" if cv is not None and cv < 0.5 else "event-based/irregular",
                }
                if gap_threshold:
                    thr = parse_duration_seconds(gap_threshold)
                elif meta and meta.expected_interval:
                    thr = 3 * parse_duration_seconds(meta.expected_interval)
                else:
                    thr = max(3 * med, 600)
                g = analytics.find_gaps(ts, s.timestamp(), e.timestamp(), thr)
                out["gaps"] = {
                    "threshold_seconds": thr,
                    "gap_count": g["gap_count"],
                    "longest_gap": human_duration(g["longest_gap_seconds"]),
                    "total_gap_duration": human_duration(g["total_gap_seconds"]),
                    "largest": [{"start": self._fmt_time(a * 1000), "end": self._fmt_time(b * 1000),
                                 "duration": human_duration(d)} for a, b, d in g["gaps"][:20]],
                }
        rec = meta.recording_mode if meta else "unknown"
        out["interpretation"] = (
            "Event-based series only store changes: periods without points usually mean 'value unchanged', "
            "not missing data." if rec == "event" else
            "For periodic series, periods without points indicate missing data (logging/collector outage)."
            if rec == "periodic" else
            "Recording mode unknown: empty periods are either unchanged values (event-based) or outages "
            "(periodic). See 'sampling.looks_like'.")
        out["meta"] = self._meta_summary(meta)
        return out

    async def query_influxql(self, query: str, max_rows: int | None = None) -> dict[str, Any]:
        try:
            vq = validate_query(query, self.db, self.policy)
        except InfluxQLValidationError as exc:
            if self.status:
                self.status.record_rejected(str(exc))
            log.warning("Rejected query: %s | %s", exc, query[:300])
            raise ToolError(f"Query rejected: {exc}") from exc
        limit = max(1, min(int(max_rows or self.settings.influx.max_rows), self.settings.influx.max_rows))
        res = await self._q(vq.text, max_rows=limit)
        series = []
        for ser in res.series:
            if not self.policy.is_allowed(ser.name) and ser.name:
                continue
            values = ser.values
            if vq.statement == "SHOW MEASUREMENTS":
                values = [r for r in values if r and self.policy.is_allowed(r[0])]
            elif vq.statement == "SHOW SERIES":
                values = [r for r in values if r and self.policy.is_allowed(str(r[0]).split(",", 1)[0])]
            tcol = ser.columns.index("time") if "time" in ser.columns else None
            rows = [[self._fmt_time(v) if j == tcol else v for j, v in enumerate(r)] for r in values]
            series.append({"name": ser.name, "tags": ser.tags or None, "columns": ser.columns, "values": rows})
        out = {"statement": vq.statement, "row_count": res.row_count, "truncated": res.truncated,
               "max_rows": limit, "duration_ms": res.duration_ms, "series": series}
        if res.messages:
            out["messages"] = res.messages
        if res.truncated:
            out["hint"] = f"Result truncated after {limit} rows; add LIMIT, aggregation or a narrower time range."
        return out

    # ------------------------------------------------------------------ semantics
    def get_house_context(self) -> dict[str, Any]:
        b = self.building
        cat = self.catalog
        counts: dict[str, int] = {}
        for s in cat.series:
            counts[s.mapping_status] = counts.get(s.mapping_status, 0) + 1
        return {
            "building": b.building.model_dump(exclude_defaults=True),
            "floors": [f.model_dump(exclude_defaults=True) for f in b.floors],
            "rooms": [r.model_dump(exclude_defaults=True) for r in b.rooms],
            "systems": [x.model_dump(exclude_defaults=True) for x in b.systems],
            "relations": [x.model_dump(exclude_defaults=True) for x in b.relations],
            "measurement_metadata": {"series": len(cat.series), "by_status": counts},
            "timezone": self.settings.mcp.timezone,
            "notes": ("mapping_status 'suspected' = automatically derived or unverified meaning; only 'confirmed' "
                      "entries were verified by the owner. Empty building fields mean 'not documented'."),
        }

    def get_room_context(self, room: str) -> dict[str, Any]:
        b = self.building
        r = b.find_room(room)
        rid = r.id if r else room
        series = [s for s in self.catalog.series if s.room in (rid, room)]
        systems = [x.model_dump(exclude_defaults=True) for x in b.systems if rid in x.rooms]
        if r is None and not series:
            raise ToolError(f"Room {room!r} not found. Known rooms: {[x.id for x in b.rooms]}")
        return {
            "room": r.model_dump(exclude_defaults=True) if r else {"id": room, "note": "not documented in building"},
            "floor": next((f.model_dump(exclude_defaults=True) for f in b.floors if r and f.id == r.floor), None),
            "systems": systems,
            "measurements": [self._full_meta(s) for s in series],
        }

    @staticmethod
    def _full_meta(s: SeriesMeta) -> dict[str, Any]:
        d = s.model_dump(exclude_defaults=True)
        d["id"] = s.id
        d["mapping_status"] = s.mapping_status
        if s.semantic_type in SEMANTIC_TYPES:
            d["semantic_type_description"] = SEMANTIC_TYPES[s.semantic_type]
        return d

    def get_measurement_description(self, measurement: str, field: str | None = None) -> dict[str, Any]:
        self._check_measurement(measurement)
        metas = self.catalog.find(measurement, field)
        if not metas:
            return {"measurement": measurement, "field": field, "mapping_status": "unknown",
                    "note": "No semantic metadata documented. Use describe_measurement to inspect tags/fields; "
                            "do not assume a meaning without evidence."}
        out = []
        b = self.building
        for s in metas:
            d = self._full_meta(s)
            room = b.find_room(s.room) if s.room else None
            if room:
                d["room_details"] = room.model_dump(exclude_defaults=True)
            sysm = next((x for x in b.systems if x.id == s.system), None)
            if sysm:
                d["system_details"] = sysm.model_dump(exclude_defaults=True)
            out.append(d)
        return {"measurement": measurement, "series": out}

    def get_measurements_by_category(self, category: str | None = None, semantic_type: str | None = None,
                                     room: str | None = None, system: str | None = None,
                                     mapping_status: str | None = None) -> dict[str, Any]:
        items = [
            self._full_meta(s) for s in self.catalog.series
            if (not category or s.category == category)
            and (not semantic_type or s.semantic_type == semantic_type)
            and (not room or s.room == room)
            and (not system or s.system == system)
            and (not mapping_status or s.mapping_status == mapping_status)
            and self.policy.is_allowed(s.measurement)
        ]
        cats: dict[str, int] = {}
        types: dict[str, int] = {}
        for s in self.catalog.series:
            if s.category:
                cats[s.category] = cats.get(s.category, 0) + 1
            if s.semantic_type:
                types[s.semantic_type] = types.get(s.semantic_type, 0) + 1
        return {"filter": {"category": category, "semantic_type": semantic_type, "room": room, "system": system,
                           "mapping_status": mapping_status},
                "count": len(items), "series": items[:500], "truncated": len(items) > 500,
                "available_categories": cats, "available_semantic_types": types}

    def get_related_measurements(self, measurement: str, field: str | None = None) -> dict[str, Any]:
        self._check_measurement(measurement)
        cat = self.catalog
        metas = cat.find(measurement, field)
        if not metas:
            return {"measurement": measurement, "related": [],
                    "note": "No metadata for this measurement; relations unknown."}
        related: dict[str, dict[str, Any]] = {}
        for m in metas:
            for rel in m.relations:
                tgt = cat.get(rel.target)
                related[rel.target] = {"relation": rel.type, "description": rel.description or None,
                                       "direction": "outgoing", **(self._full_meta(tgt) if tgt else {"id": rel.target})}
            for other in cat.series:
                if other.id == m.id:
                    continue
                for rel in other.relations:
                    if rel.target == m.id:
                        related.setdefault(other.id, {"relation": rel.type, "direction": "incoming",
                                                      **self._full_meta(other)})
                if m.room and other.room == m.room:
                    related.setdefault(other.id, {"relation": "same_room", "direction": "implicit",
                                                  **self._full_meta(other)})
                elif m.system and other.system == m.system:
                    related.setdefault(other.id, {"relation": "same_system", "direction": "implicit",
                                                  **self._full_meta(other)})
        return {"measurement": measurement, "series": [x.id for x in metas],
                "related": list(related.values())[:200]}

    # ------------------------------------------------------------------ admin helpers
    async def scan_series(self, sample_days: int = 30) -> list[dict[str, Any]]:
        """Inventory of all measurement/field combinations with tags and recent min/max/last."""
        fields = await self._all_field_keys()
        tag_keys = await self._all_tag_keys()
        since = datetime.now(UTC) - timedelta(days=sample_days)
        samples: dict[tuple[str, str], dict[str, Any]] = {}
        try:
            res = await self._q(f"SELECT MIN(*), MAX(*), LAST(*), COUNT(*) FROM /.*/ WHERE time >= '{iso(since)}'",
                                max_rows=100_000)
            for ser in res.series:
                row = dict(zip(ser.columns, ser.values[0], strict=False)) if ser.values else {}
                for f in fields.get(ser.name, {}):
                    samples[(ser.name, f)] = {"min": _num(row.get(f"min_{f}")), "max": _num(row.get(f"max_{f}")),
                                              "last": row.get(f"last_{f}"), "count": row.get(f"count_{f}")}
        except ToolError as exc:
            log.warning("Sample scan failed: %s", exc)
        tag_values: dict[str, dict[str, list[str]]] = {}
        interesting = ["name", "description", "type", "category", "room", "source"]
        try:
            keys = ", ".join(quote_ident(k) for k in interesting)
            tv = await self._q(f"SHOW TAG VALUES WITH KEY IN ({keys})", max_rows=200_000)
            for ser in tv.series:
                for k, v in ser.values:
                    tag_values.setdefault(ser.name, {}).setdefault(k, [])
                    if v not in tag_values[ser.name][k]:
                        tag_values[ser.name][k].append(v)
        except ToolError as exc:
            log.warning("Tag scan failed: %s", exc)
        out = []
        for m, fdict in sorted(fields.items()):
            for f, ftype in fdict.items():
                out.append({"measurement": m, "field": f, "type": ftype, "tag_keys": tag_keys.get(m, []),
                            "tags": tag_values.get(m, {}), "sample": samples.get((m, f), {}),
                            "key": series_key(m, f)})
        return out


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None
