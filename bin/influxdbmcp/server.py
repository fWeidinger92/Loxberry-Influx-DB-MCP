"""MCP server definition (tools, resources, prompts) and ASGI application."""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__, prompts
from .auth import BearerAuthMiddleware, TokenStore
from .config import Settings, config_dir, load_password
from .influx import InfluxClient
from .semantic import SEMANTIC_TYPES
from .service import DataService, ToolError
from .status import StatusTracker

log = logging.getLogger("influxdbmcp.server")

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

INSTRUCTIONS = """\
Read-only access to the building's historical time series in InfluxDB 1.x (Loxone data recorded by Stats4Lox)
plus a documented semantic model of the building. Nothing can be controlled or modified.

Recommended workflow:
1. get_house_context - building, rooms, technical systems and how well measurements are documented.
2. list_measurements / get_measurements_by_category / get_room_context - find relevant series.
3. get_measurement_description and describe_measurement - meaning, unit, fields, tags.
4. get_data_availability - check gaps and recording mode before interpreting data.
5. get_statistics, get_aggregated_values, get_state_durations, compare_periods - server-side analysis.
6. get_time_series for raw points (limited), query_influxql only when the specialised tools are insufficient.

Semantics: mapping_status 'confirmed' = verified by the owner; 'suspected' = automatic or unverified guess;
'unknown' = not documented. Loxone values are typically held until the next change (event-based): use
time-weighted means and state durations, not arithmetic means. Times accept ISO 8601 or relative
expressions such as '-7d', 'now-24h', 'today', 'start_of_month'. Output times use the configured local time zone.
Results are limited in size; responses contain 'truncated' flags and hints when limits apply.
"""

SeriesList = Annotated[
    list[dict[str, Any]],
    Field(description="Series to analyse: list of {\"measurement\": str, \"field\": str (optional, default field "
                      "if omitted), \"tags\": {tag: value or [values]} (optional)}. Max 20."),
]
Start = Annotated[str | None, Field(description="Start time: ISO 8601 or relative ('-7d', 'now-24h', 'today', "
                                                "'start_of_month'). Default depends on tool.")]
End = Annotated[str | None, Field(description="End time (exclusive): ISO 8601 or relative. Default 'now'.")]
Tags = Annotated[dict[str, Any] | None, Field(description="Optional tag filter {tag_key: value or [values]}.")]
Measurement = Annotated[str, Field(description="Exact measurement name (see list_measurements).")]
FieldName = Annotated[str | None, Field(description="Field name. Optional when the measurement has a single/default "
                                                    "field (Stats4Lox uses 'Default').")]


def _local_host_names() -> list[str]:
    names = {"localhost", "127.0.0.1", "[::1]"}
    try:
        hn = socket.gethostname()
        names.update({hn, f"{hn}.local", socket.getfqdn()})
    except OSError:
        pass
    try:
        if not sys.platform.startswith("linux"):
            raise OSError("hostname -I is Linux only")
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, errors="replace", timeout=3,
                             check=False).stdout
        for ip in out.split():
            names.add(f"[{ip}]" if ":" in ip else ip)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET, no packet is sent for UDP connect
            names.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(n for n in names if n)


def transport_security(settings: Settings) -> TransportSecuritySettings:
    hosts: list[str] = []
    for h in [*_local_host_names(), *settings.mcp.allowed_hosts]:
        h = h.strip().lower()
        if h:
            hosts += [h, f"{h}:*"]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        validate_host=not settings.mcp.allow_any_host,
        allowed_hosts=sorted(set(hosts)),
        validate_origin=True,
        allowed_origins=list(settings.mcp.allowed_origins),
    )


def build_mcp(service: DataService, status: StatusTracker | None = None) -> MCPServer:
    mcp = MCPServer(
        name="InfluxDB MCP",
        title="LoxBerry InfluxDB MCP (read-only)",
        instructions=INSTRUCTIONS,
        version=__version__,
        log_level="WARNING",
    )

    async def run(name: str, fn: Callable[[], Awaitable[Any]] | Callable[[], Any], args: dict[str, Any]) -> str:
        t0 = time.perf_counter()
        if status:
            status.record_tool_call()
        try:
            result = fn()
            if hasattr(result, "__await__"):
                result = await result  # type: ignore[misc]
        except ToolError as exc:
            log.info("tool=%s status=error duration_ms=%.0f error=%s", name, (time.perf_counter() - t0) * 1000, exc)
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("tool=%s unexpected error", name)
            raise ToolError(f"Internal error in {name}: {exc.__class__.__name__}") from exc
        text = json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":"))
        log.info("tool=%s status=ok duration_ms=%.0f bytes=%d args=%s", name, (time.perf_counter() - t0) * 1000,
                 len(text), json.dumps(args, ensure_ascii=False, default=str)[:300])
        return text

    def tool(**kw: Any) -> Callable:
        return mcp.tool(annotations=READ_ONLY, structured_output=False, **kw)

    # ------------------------------------------------------------- schema tools
    @tool()
    async def list_measurements(
        search: Annotated[str | None, Field(description="Case-insensitive substring filter on name, display name, "
                                                        "room or semantic type")] = None,
        mapping_status: Annotated[str | None, Field(description="Filter: confirmed, suspected, unknown, unmapped")] = None,
        limit: Annotated[int, Field(ge=1, le=1000)] = 200,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> str:
        """List all measurements in the database (paginated) with their semantic mapping status.
        Start here to explore the database without knowing names in advance."""
        return await run("list_measurements", lambda: service.list_measurements(search, mapping_status, limit, offset),
                         {"search": search})

    @tool()
    async def describe_measurement(measurement: Measurement) -> str:
        """Describe one measurement: fields with data types, first/last timestamps and last values, tag keys,
        sample tag values, series count and documented semantics."""
        return await run("describe_measurement", lambda: service.describe_measurement(measurement),
                         {"measurement": measurement})

    @tool()
    async def get_database_schema(
        search: Annotated[str | None, Field(description="Optional substring filter on measurement names")] = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> str:
        """Database overview: retention policies and, per measurement, field keys/types, tag keys and semantics
        (paginated)."""
        return await run("get_database_schema", lambda: service.get_database_schema(limit, offset, search),
                         {"search": search, "offset": offset})

    @tool()
    async def list_field_keys(measurement: Annotated[str | None, Field(
            description="Measurement name; omit for all measurements")] = None) -> str:
        """List field keys and their InfluxDB data types (float, integer, string, boolean)."""
        return await run("list_field_keys", lambda: service.list_field_keys(measurement), {"measurement": measurement})

    @tool()
    async def list_tag_keys(measurement: Annotated[str | None, Field(
            description="Measurement name; omit for all measurements")] = None) -> str:
        """List tag keys (Stats4Lox typically: name, description, uuid, type, category, room, msno, source)."""
        return await run("list_tag_keys", lambda: service.list_tag_keys(measurement), {"measurement": measurement})

    @tool()
    async def list_tag_values(
        tag_key: Annotated[str, Field(description="Tag key, e.g. 'room' or 'category'")],
        measurement: Annotated[str | None, Field(description="Restrict to one measurement")] = None,
        limit: Annotated[int, Field(ge=1, le=5000)] = 200,
    ) -> str:
        """List distinct values of a tag key with the number of measurements using each value
        (e.g. all Loxone rooms or categories)."""
        return await run("list_tag_values", lambda: service.list_tag_values(tag_key, measurement, limit),
                         {"tag_key": tag_key, "measurement": measurement})

    @tool()
    async def get_data_availability(
        measurement: Measurement,
        field: FieldName = None,
        start: Start = None,
        end: End = None,
        interval: Annotated[str | None, Field(description="Bucket size for coverage counting, e.g. '1h', '1d'. "
                                                          "Auto if omitted.")] = None,
        tags: Tags = None,
        gap_threshold: Annotated[str | None, Field(description="Report gaps longer than this (e.g. '30m'). "
                                                               "Default: 3x expected/median interval.")] = None,
    ) -> str:
        """Check data coverage and quality: all-time first/last point, point count, empty periods, gaps, sampling
        regularity (periodic vs event-based) and how to interpret missing points. Default range: last 7 days."""
        return await run("get_data_availability", lambda: service.get_data_availability(
            measurement, field, start, end, interval, tags, gap_threshold), {"measurement": measurement,
                                                                              "start": start, "end": end})

    # ------------------------------------------------------------- value tools
    @tool()
    async def get_latest_values(
        measurements: Annotated[list[str] | None, Field(description="Measurement names (max 200)")] = None,
        field: FieldName = None,
        tags: Tags = None,
        lookback: Annotated[str, Field(description="Only consider values newer than this, e.g. '30d'")] = "30d",
        room: Annotated[str | None, Field(description="Alternatively: all documented series of this room id")] = None,
        semantic_type: Annotated[str | None, Field(description="Alternatively: all documented series of this "
                                                               "semantic type, e.g. room_temperature")] = None,
    ) -> str:
        """Current (most recent) value, timestamp and age for several series, with semantic metadata and state
        labels. Useful to detect stale sensors."""
        return await run("get_latest_values", lambda: service.get_latest_values(
            measurements, field, tags, lookback, room, semantic_type), {"measurements": measurements, "room": room})

    @tool()
    async def get_time_series(
        measurement: Measurement,
        field: FieldName = None,
        start: Start = None,
        end: End = None,
        tags: Tags = None,
        limit: Annotated[int, Field(ge=1, le=100000, description="Max points per series")] = 1000,
        order: Annotated[str, Field(description="'asc' or 'desc'")] = "asc",
        group_by_tags: Annotated[list[str] | None, Field(description="Split into series per tag value")] = None,
    ) -> str:
        """Raw points of one field in a time range (default last 24h). Limited; for long ranges use
        get_aggregated_values instead."""
        return await run("get_time_series", lambda: service.get_time_series(
            measurement, field, start, end, tags, limit, order, group_by_tags),
            {"measurement": measurement, "start": start, "end": end})

    @tool()
    async def get_aggregated_values(
        measurement: Measurement,
        field: FieldName = None,
        start: Start = None,
        end: End = None,
        interval: Annotated[str, Field(description="Bucket size, e.g. '15m', '1h', '1d', '1w'")] = "1h",
        aggregations: Annotated[list[str] | None, Field(description=(
            "Any of: mean, median, min, max, count, sum, stddev, first, last, spread, mode, pNN (percentile, e.g. "
            "p95), integral_hours (e.g. W -> Wh), integral_seconds, time_weighted_mean (sample-and-hold, computed "
            "from raw points), state_durations (seconds per state per bucket). Default: mean,min,max,count"))] = None,
        fill: Annotated[str, Field(description="Empty buckets: none, null, previous, linear, 0")] = "none",
        tags: Tags = None,
        group_by_tags: Annotated[list[str] | None, Field(description="Additionally group by these tag keys")] = None,
    ) -> str:
        """Server-side aggregation per time bucket (GROUP BY time). Buckets >= 1h are aligned to the local time
        zone. Default range: last 7 days. Use for trends, daily profiles and long periods."""
        return await run("get_aggregated_values", lambda: service.get_aggregated_values(
            measurement, field, start, end, interval, aggregations, fill, tags, group_by_tags),
            {"measurement": measurement, "interval": interval, "start": start, "end": end})

    @tool()
    async def get_statistics(
        series: SeriesList,
        start: Start = None,
        end: End = None,
        time_weighted: Annotated[bool, Field(description="Compute time-weighted mean and (for discrete signals) "
                                                         "state durations from raw points")] = True,
        method: Annotated[str | None, Field(description="Time weighting: 'step' (sample-and-hold, default for "
                                                        "Loxone/event data), 'linear', or 'auto' (uses metadata)")] = None,
        max_gap: Annotated[str | None, Field(description="Do not hold a value longer than this (e.g. '1h'); "
                                                         "longer gaps count as unknown")] = None,
        percentiles: Annotated[list[float] | None, Field(description="Optional percentiles, e.g. [5, 95]")] = None,
    ) -> str:
        """Statistics for one or more series over a range (default last 24h): count, min/max with timestamps,
        arithmetic mean, median, stddev, spread, first/last, time-weighted mean with coverage and state durations
        for discrete signals."""
        return await run("get_statistics", lambda: service.get_statistics(
            series, start, end, time_weighted, method, max_gap, percentiles), {"series": series, "start": start,
                                                                                "end": end})

    @tool()
    async def get_state_durations(
        measurement: Measurement,
        field: FieldName = None,
        start: Start = None,
        end: End = None,
        tags: Tags = None,
        max_gap: Annotated[str | None, Field(description="Max time a state is assumed to persist without new data")] = None,
    ) -> str:
        """Time spent in each discrete state (on/off, open/closed, operating modes), number of entries/starts,
        longest duration and transitions, using sample-and-hold semantics (default last 24h)."""
        return await run("get_state_durations", lambda: service.get_state_durations(
            measurement, field, start, end, tags, max_gap), {"measurement": measurement, "start": start, "end": end})

    @tool()
    async def compare_periods(
        series: SeriesList,
        periods: Annotated[list[dict[str, str]], Field(description="2-6 periods: [{\"label\": \"last_week\", "
                                                                   "\"start\": \"-14d\", \"end\": \"-7d\"}, ...]. "
                                                                   "Changes are relative to the first period.")],
        time_weighted: bool = True,
        method: Annotated[str | None, Field(description="'step', 'linear' or 'auto'")] = None,
        max_gap: Annotated[str | None, Field(description="Max hold duration, e.g. '1h'")] = None,
    ) -> str:
        """Compare statistics of the same series across several periods (e.g. this week vs. last week, this
        winter vs. last winter), including absolute and percentage changes."""
        return await run("compare_periods", lambda: service.compare_periods(
            series, periods, time_weighted, method, max_gap), {"series": series, "periods": periods})

    @tool()
    async def query_influxql(
        query: Annotated[str, Field(description="One read-only InfluxQL statement: SELECT (no INTO) or SHOW "
                                                "MEASUREMENTS/FIELD KEYS/TAG KEYS/TAG VALUES/SERIES/RETENTION "
                                                "POLICIES/...CARDINALITY. Use explicit time ranges.")],
        max_rows: Annotated[int | None, Field(ge=1, description="Row limit (capped by the server setting)")] = None,
    ) -> str:
        """Run a validated, read-only InfluxQL query against the configured database (no other databases, no
        writes, no admin statements, single statement only). Use only when the specialised tools are not enough;
        time values in results are returned in the local time zone."""
        return await run("query_influxql", lambda: service.query_influxql(query, max_rows), {"query": query})

    # ------------------------------------------------------------- semantic tools
    @tool()
    async def get_house_context() -> str:
        """Building description: type, construction, heated area, floors, rooms, heating/heat pump/buffer/hot water/
        ventilation/PV/battery systems, their relations and documentation status of measurements."""
        return await run("get_house_context", service.get_house_context, {})

    @tool()
    async def get_room_context(room: Annotated[str, Field(description="Room id, name or alias")]) -> str:
        """Everything known about one room: details, floor, systems supplying it and all documented
        measurements in the room."""
        return await run("get_room_context", lambda: service.get_room_context(room), {"room": room})

    @tool()
    async def get_measurement_description(measurement: Measurement, field: FieldName = None) -> str:
        """Documented meaning of a measurement: display name, description, room, system, category, unit, data type,
        value range, scale factor, state meanings, recording mode, semantic type, relations and mapping status."""
        return await run("get_measurement_description",
                         lambda: service.get_measurement_description(measurement, field), {"measurement": measurement})

    @tool()
    async def get_measurements_by_category(
        category: Annotated[str | None, Field(description="e.g. heating, heat_pump, energy, climate, photovoltaic")] = None,
        semantic_type: Annotated[str | None, Field(description="e.g. room_temperature, heating_valve_position, "
                                                               "flow_temperature, compressor_state")] = None,
        room: Annotated[str | None, Field(description="Room id")] = None,
        system: Annotated[str | None, Field(description="System id")] = None,
        mapping_status: Annotated[str | None, Field(description="confirmed, suspected or unknown")] = None,
    ) -> str:
        """Find documented series by category, semantic type, room, system or mapping status. Also returns the
        available categories and semantic types."""
        return await run("get_measurements_by_category", lambda: service.get_measurements_by_category(
            category, semantic_type, room, system, mapping_status), {"category": category, "semantic_type": semantic_type})

    @tool()
    async def get_related_measurements(measurement: Measurement, field: FieldName = None) -> str:
        """Series related to a measurement: explicit relations (e.g. set point of, controls) plus implicit ones
        (same room, same system)."""
        return await run("get_related_measurements", lambda: service.get_related_measurements(measurement, field),
                         {"measurement": measurement})

    # ------------------------------------------------------------- resources
    @mcp.resource("influxdbmcp://building", name="building", mime_type="application/json",
                  description="Building description and documentation status")
    def building_resource() -> str:
        return json.dumps(service.get_house_context(), ensure_ascii=False, indent=1)

    @mcp.resource("influxdbmcp://rooms/{room}", name="room", mime_type="application/json",
                  description="Context of one room including its measurements")
    def room_resource(room: str) -> str:
        return json.dumps(service.get_room_context(room), ensure_ascii=False, indent=1)

    @mcp.resource("influxdbmcp://catalog", name="measurement-catalog", mime_type="application/json",
                  description="All documented measurement metadata")
    def catalog_resource() -> str:
        return json.dumps(service.get_measurements_by_category(), ensure_ascii=False, indent=1)

    @mcp.resource("influxdbmcp://semantic-types", name="semantic-types", mime_type="application/json",
                  description="Semantic measurement types and their meaning")
    def semantic_types_resource() -> str:
        return json.dumps(SEMANTIC_TYPES, ensure_ascii=False, indent=1)

    @mcp.resource("influxdbmcp://guide", name="usage-guide", mime_type="text/markdown",
                  description="How to use this server")
    def guide_resource() -> str:
        return INSTRUCTIONS

    # ------------------------------------------------------------- prompts
    def _register_prompt(key: str) -> None:
        meta = prompts.PROMPTS[key]
        if key == "room_valve_analysis":
            def fn(room: str, period: str = "the last 14 days") -> str:
                return prompts.render(key, period, room)
        else:
            def fn(period: str = "the last 30 days") -> str:  # type: ignore[misc]
                return prompts.render(key, period)
        fn.__name__ = key
        mcp.prompt(name=key, title=meta["title"], description=meta["description"])(fn)

    for key in prompts.PROMPTS:
        _register_prompt(key)

    return mcp


def create_app(settings: Settings, cfg_dir: Path | None = None, status: StatusTracker | None = None,
               client: InfluxClient | None = None) -> tuple[Any, DataService]:
    """Create the authenticated ASGI application."""
    cfg = cfg_dir or config_dir()
    status = status or StatusTracker()
    if client is None:
        client = InfluxClient(settings.influx, load_password(cfg), settings.resolved_ca_file(cfg))
    service = DataService(settings, client, cfg, status)
    mcp = build_mcp(service, status)
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security(settings),
        max_request_body_size=1_000_000,
    )
    store = TokenStore(cfg / "tokens.json")

    def on_auth(info: Any) -> None:
        status.record_auth(info.name)

    app = BearerAuthMiddleware(mcp_app, store, on_auth=on_auth, require_https=lambda: settings.mcp.require_https)
    return app, service
