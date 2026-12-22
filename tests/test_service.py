"""DataService behaviour with a fake InfluxDB: limits, timeouts, error handling, query building."""

from __future__ import annotations

import time

import httpx2
import pytest

from influxdbmcp.influx import InfluxClient
from influxdbmcp.service import DataService, ToolError

from .conftest import FakeInflux, series


def svc_with(fake, settings, cfg_dir):
    return DataService(settings, fake.client(settings), cfg_dir)


async def test_queries_use_get_and_quote_identifiers(settings, cfg_dir):
    def router(q):
        if q.startswith("SHOW FIELD KEYS"):
            return series('a "b"', ["fieldKey", "fieldType"], [["Default", "float"]])
        if q.startswith("SHOW MEASUREMENTS"):
            return series("measurements", ["name"], [['a "b"']])
        return series('a "b"', ["time", "Default"], [[1767571200000, 1.0]])

    fake = FakeInflux(router)
    svc = svc_with(fake, settings, cfg_dir)
    await svc.get_time_series('a "b"', None, "2026-01-01", "2026-01-02", tags={"room": "K'che"})
    q = fake.queries[-1]
    assert 'FROM "a \\"b\\""' in q and "\"room\" = 'K\\'che'" in q
    assert "time >= '2025-12-31T23:00:00Z'" in q or "time >= '2026-01-01T00:00:00Z'" in q
    assert set(fake.methods) <= {"GET", "POST"}
    assert fake.methods.count("POST") == 1  # only the empty write-privilege probe


async def test_refuses_admin_and_writer(settings, cfg_dir):
    for fake, needle in ((FakeInflux(admin=True), "ADMIN"), (FakeInflux(writable=True), "WRITE")):
        svc = svc_with(fake, settings, cfg_dir)
        with pytest.raises(ToolError, match=needle):
            await svc.list_measurements()
        assert not [q for q in fake.queries if q != "SHOW USERS"]


async def test_enforcement_can_be_disabled(settings, cfg_dir):
    settings.influx.enforce_read_only_user = False
    fake = FakeInflux(lambda q: series("measurements", ["name"], [["x"]]), admin=True)
    svc = svc_with(fake, settings, cfg_dir)
    assert (await svc.list_measurements())["total"] == 1


async def test_row_limit_truncates_stream(settings, cfg_dir):
    settings.influx.max_rows = 50
    chunks = [series("m", ["time", "v"], [[i, i] for i in range(k * 40, k * 40 + 40)]) for k in range(5)]
    fake = FakeInflux(lambda q: chunks)
    svc = svc_with(fake, settings, cfg_dir)
    res = await svc.query_influxql("SELECT v FROM m")
    assert res["truncated"] and res["row_count"] == 50 and "hint" in res


async def test_query_timeout(settings, cfg_dir):
    settings.influx.timeout_seconds = 1

    async def slow(request):
        if request.url.path == "/query" and "SHOW USERS" not in str(request.url):
            import anyio
            await anyio.sleep(3)
        if request.url.path == "/write":
            return httpx2.Response(403)
        if "SHOW+USERS" in str(request.url) or "SHOW%20USERS" in str(request.url):
            return httpx2.Response(403, json={"error": "requires admin privilege"})
        return httpx2.Response(200, text='{"results":[{"statement_id":0}]}')

    client = InfluxClient(settings.influx, "pw", transport=httpx2.MockTransport(slow))
    svc = DataService(settings, client, cfg_dir)
    t0 = time.monotonic()
    with pytest.raises(ToolError, match="time limit"):
        await svc.query_influxql("SELECT * FROM m")
    assert time.monotonic() - t0 < 2.5


async def test_influx_error_is_reported(settings, cfg_dir):
    fake = FakeInflux(lambda q: {"results": [{"statement_id": 0, "error": "field type conflict"}]})
    svc = svc_with(fake, settings, cfg_dir)
    with pytest.raises(ToolError, match="type conflict"):
        await svc.query_influxql("SELECT * FROM m")


async def test_invalid_arguments(settings, cfg_dir):
    svc = svc_with(FakeInflux(), settings, cfg_dir)
    with pytest.raises(ToolError, match="Invalid time"):
        await svc.get_statistics([{"measurement": "m"}], "last tuesday")
    with pytest.raises(ToolError, match="At most"):
        await svc.get_statistics([{"measurement": "m"}] * 21)
    with pytest.raises(ToolError, match="2 to 6"):
        await svc.compare_periods([{"measurement": "m"}], [{"start": "-1d"}])


async def test_broken_metadata_file_gives_clear_error(settings, cfg_dir):
    (cfg_dir / "measurements.yaml").write_text("series: [{measurement: a, bogus: 1}]")
    svc = svc_with(FakeInflux(), settings, cfg_dir)
    with pytest.raises(ToolError, match="measurements.yaml is invalid"):
        svc.get_house_context()


def test_semantic_tools(settings, cfg_dir):
    (cfg_dir / "building.yaml").write_text(
        "rooms: [{id: wz, name: Wohnzimmer}]\nsystems: [{id: hk, name: Heizkreis, rooms: [wz]}]\n")
    (cfg_dir / "measurements.yaml").write_text(
        "series:\n"
        "  - {measurement: T, field: Default, room: wz, semantic_type: room_temperature, mapping_status: confirmed}\n"
        "  - {measurement: V, field: Default, room: wz, semantic_type: heating_valve_setpoint,\n"
        "     relations: [{type: controls_room_of, target: T.Default}]}\n")
    svc = svc_with(FakeInflux(), settings, cfg_dir)
    ctx = svc.get_house_context()
    assert ctx["measurement_metadata"]["by_status"] == {"confirmed": 1, "unknown": 1}
    room = svc.get_room_context("Wohnzimmer")
    assert {m["measurement"] for m in room["measurements"]} == {"T", "V"} and room["systems"][0]["id"] == "hk"
    desc = svc.get_measurement_description("V")
    assert "REQUESTED" in desc["series"][0]["semantic_type_description"]
    rel = svc.get_related_measurements("T")
    assert rel["related"][0]["relation"] == "controls_room_of"
    assert svc.get_measurements_by_category(semantic_type="room_temperature")["count"] == 1
    unknown = svc.get_measurement_description("X")
    assert unknown["mapping_status"] == "unknown"
    with pytest.raises(ToolError, match="not found"):
        svc.get_room_context("Keller")
