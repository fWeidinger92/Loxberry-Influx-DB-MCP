"""Integration tests against a real InfluxDB 1.x (HTTPS, authentication, synthetic data).

Start the test instance with ``tests/integration/setup_influx.sh <influxd> <workdir>`` and set
INFLUXDBMCP_IT_HOST, INFLUXDBMCP_IT_PORT, INFLUXDBMCP_IT_CA and INFLUXDBMCP_IT_WRONG_CA.
Credentials below are the throw-away test credentials created by that script.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx2
import pytest

from influxdbmcp.auth import TokenStore
from influxdbmcp.config import Settings
from influxdbmcp.influx import InfluxAuthError, InfluxClient, InfluxConnectionError, InfluxError
from influxdbmcp.server import create_app
from influxdbmcp.service import DataService, ToolError
from influxdbmcp.status import StatusTracker

from ..conftest import LiveServer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("INFLUXDBMCP_IT_PORT"), reason="INFLUXDBMCP_IT_* not set"),
]

START, END = "2026-01-05T00:00:00Z", "2026-01-12T00:00:00Z"
USERS = {"readonly": ("mcp_readonly", "readonlypw"), "writer": ("writer", "writerpw"), "admin": ("admin", "adminpw")}


def make_settings(ca: str | None = None, user: str = "readonly", **influx) -> Settings:
    s = Settings()
    s.mcp.timezone = "UTC"
    s.influx.host = os.environ.get("INFLUXDBMCP_IT_HOST", "localhost")
    s.influx.port = int(os.environ.get("INFLUXDBMCP_IT_PORT", "18086"))
    s.influx.scheme = "https"
    s.influx.database = "stats4lox"
    s.influx.username = USERS[user][0]
    s.influx.ca_file = ca if ca is not None else os.environ["INFLUXDBMCP_IT_CA"]
    for k, v in influx.items():
        setattr(s.influx, k, v)
    return s


def client_for(settings: Settings, user: str = "readonly", password: str | None = None) -> InfluxClient:
    ca = Path(settings.influx.ca_file) if settings.influx.ca_file else None
    return InfluxClient(settings.influx, password if password is not None else USERS[user][1], ca)


@pytest.fixture
async def svc(tmp_path):
    s = make_settings()
    c = client_for(s)
    yield DataService(s, c, tmp_path)
    await c.aclose()


# ------------------------------------------------------------------ TLS and authentication

async def test_tls_with_custom_ca():
    async with client_for(make_settings()) as c:
        info = await c.ping()
        assert info["version"].startswith("1.")


async def test_tls_wrong_ca_is_rejected():
    async with client_for(make_settings(ca=os.environ["INFLUXDBMCP_IT_WRONG_CA"])) as c:
        with pytest.raises(InfluxConnectionError, match="verification failed"):
            await c.ping()


async def test_tls_system_store_rejects_private_ca():
    async with client_for(make_settings(ca="")) as c:
        with pytest.raises(InfluxConnectionError, match="(?i)certificate"):
            await c.ping()


async def test_tls_hostname_mismatch():
    s = make_settings()
    s.influx.host = "127.0.0.2"  # not in the certificate SAN
    async with client_for(s) as c:
        with pytest.raises(InfluxConnectionError):
            await c.ping()


async def test_wrong_password():
    async with client_for(make_settings(), password="wrong") as c:
        with pytest.raises(InfluxAuthError, match="rejected the login"):
            await c.query("SHOW MEASUREMENTS")
        # Stats4Lox enables ping-auth-enabled: /ping needs a valid login as well
        with pytest.raises(InfluxAuthError, match="rejected the login of user 'mcp_readonly'"):
            await c.ping()


async def test_missing_password_on_ping():
    async with client_for(make_settings(), password="") as c:
        with pytest.raises(InfluxAuthError, match="no password is configured"):
            await c.ping()


async def test_plain_http_against_https_port_fails():
    s = make_settings()
    s.influx.scheme = "http"
    async with client_for(s) as c:
        with pytest.raises(InfluxError):
            await c.ping()


# ------------------------------------------------------------------ privileges

async def test_readonly_user_privileges(tmp_path):
    s = make_settings()
    async with client_for(s) as c:
        svc = DataService(s, c, tmp_path)
        assert await svc.check_admin() is False
        assert await c.probe_write_denied() is True
        await svc.list_measurements()  # not blocked


@pytest.mark.parametrize("user,needle", [("writer", "WRITE"), ("admin", "ADMIN")])
async def test_service_refuses_privileged_users(tmp_path, user, needle):
    s = make_settings(user=user)
    async with client_for(s, user) as c:
        svc = DataService(s, c, tmp_path)
        with pytest.raises(ToolError, match=needle):
            await svc.list_measurements()


async def test_database_permissions_block_writes_even_without_validator():
    """Second layer: statements bypassing the validator are refused by InfluxDB for the READ user."""
    async with client_for(make_settings()) as c:
        for stmt in ('DROP MEASUREMENT "Zaehler Strom"', 'SELECT * INTO "copy" FROM "Zaehler Strom"',
                     "CREATE DATABASE hacked", "DELETE FROM \"Zaehler Strom\""):
            with pytest.raises(InfluxError):
                await c.query(stmt)
        with pytest.raises(InfluxError):
            await c.query('SELECT * FROM "secret"', database="otherdb")
        res = await c.query("SHOW MEASUREMENTS")
        names = [r[0] for r in res.first().values]
        assert "Zaehler Strom" in names and "copy" not in names


async def test_validator_rejections(svc):
    for q in ("DROP DATABASE stats4lox", "SELECT * FROM otherdb.autogen.secret", "SHOW DATABASES",
              'SELECT * FROM "Zaehler Strom"; DROP MEASUREMENT "Zaehler Strom"', "SHOW USERS"):
        with pytest.raises(ToolError, match="rejected"):
            await svc.query_influxql(q)


# ------------------------------------------------------------------ schema tools

async def test_schema_exploration(svc):
    lm = await svc.list_measurements()
    names = {m["measurement"] for m in lm["measurements"]}
    assert 'Weird "Name", with=chars' in names and "Wohnzimmer Temperatur" in names
    d = await svc.describe_measurement('Weird "Name", with=chars')
    assert d["fields"][0]["field"] == "Default"
    d = await svc.describe_measurement("Raumregler Bad")
    assert {f["field"] for f in d["fields"]} == {"tempActual", "tempTarget"}
    assert "room" in d["tag_keys"] and d["tag_values_sample"]["room"] == ["Bad"]
    schema = await svc.get_database_schema()
    assert schema["total_measurements"] == 7
    assert schema["retention_policies"][0]["name"] == "autogen"
    tv = await svc.list_tag_values("room")
    assert {v["value"] for v in tv["values"]} == {"Bad", "Wohnzimmer"}
    fk = await svc.list_field_keys("Heizung Status")
    assert fk["fields"] == {"Default": "string"}
    tk = await svc.list_tag_keys()
    assert "source" in tk["tag_keys"]["Zaehler Strom"]


async def test_field_resolution(svc):
    with pytest.raises(ToolError, match="several fields"):
        await svc.get_statistics([{"measurement": "Raumregler Bad"}], START, END)
    with pytest.raises(ToolError, match="does not exist"):
        await svc.get_statistics([{"measurement": "Raumregler Bad", "field": "nope"}], START, END)
    with pytest.raises(ToolError, match="not found"):
        await svc.get_statistics([{"measurement": "Unbekannt"}], START, END)


# ------------------------------------------------------------------ values and analytics

async def test_time_series_and_truncation(svc):
    ts = await svc.get_time_series("Wohnzimmer Temperatur", None, "2026-01-05T00:00:00Z", "2026-01-06T00:00:00Z",
                                   limit=100000)
    assert ts["point_count"] == 288 and not ts["truncated"]
    ts = await svc.get_time_series("Wohnzimmer Temperatur", None, START, END, limit=50)
    assert ts["point_count"] == 50 and ts["truncated"] and "hint" in ts
    q = await svc.query_influxql(f'SELECT "Default" FROM "Wohnzimmer Temperatur" WHERE time >= \'{START}\'',
                                 max_rows=10)
    assert q["truncated"] and q["row_count"] == 10


async def test_time_weighted_mean_event_based_valve(svc):
    st = await svc.get_statistics([{"measurement": "Wohnzimmer Stellwert Ventil"}], START, END, method="step")
    s = st["series"][0]
    assert s["time_weighted"]["time_weighted_mean"] == pytest.approx(100 * 4 / 24, rel=1e-6)
    assert s["mean"] > 90  # arithmetic mean is biased by sample density
    assert s["count"] == 7 * 41
    assert s["min"] == 0 and s["max"] == 100 and "max_time" in s


async def test_state_durations_compressor(svc):
    sd = await svc.get_state_durations("Waermepumpe Verdichter", None, START, END)
    by = {x["state"]: x for x in sd["states"]}
    assert by["1"]["hours"] == pytest.approx(3.5 * 7)
    assert by["1"]["entries"] == 14
    assert by["0"]["hours"] == pytest.approx(20.5 * 7)
    assert sd["unknown_seconds"] == 0


async def test_string_field_states(svc):
    st = await svc.get_statistics([{"measurement": "Heizung Status"}], START, END)
    s = st["series"][0]
    assert s["count"] == 7
    states = {x["state"]: x["hours"] for x in s["state_durations"]["states"]}
    assert states == {"Standby": pytest.approx(96), "Heizen": pytest.approx(72)}


async def test_data_availability_detects_outage(svc):
    da = await svc.get_data_availability("Wohnzimmer Temperatur", None, START, END, interval="1h")
    assert da["buckets_empty"] == 6
    assert da["empty_ranges"][0]["start"].startswith("2026-01-07T06:00")
    assert da["sampling"]["median_interval_seconds"] == 300
    assert da["gaps"]["gap_count"] == 1
    assert da["all_time_first"].startswith("2026-01-05T00:00")


async def test_aggregations(svc):
    ag = await svc.get_aggregated_values("Wohnzimmer Temperatur", None, START, END, "1d",
                                         ["mean", "min", "max", "count", "p95", "stddev"])
    rows = ag["series"][0]["rows"]
    assert len(rows) == 7
    assert rows[0][ag["columns"].index("count")] == 288
    assert rows[0][ag["columns"].index("mean")] == pytest.approx(21.0, abs=0.01)
    ag = await svc.get_aggregated_values("Wohnzimmer Stellwert Ventil", None, START, END, "1d",
                                         ["mean", "time_weighted_mean"])
    tw = [r["time_weighted_mean"] for r in ag["series"][-1]["rows"]]
    assert tw == [pytest.approx(100 * 4 / 24)] * 7
    ag = await svc.get_aggregated_values("Zaehler Strom", None, START, END, "1d", ["spread", "last"], fill="previous")
    assert ag["series"][0]["rows"][1][ag["columns"].index("last")] == 1012
    with pytest.raises(ToolError, match="Unknown aggregation"):
        await svc.get_aggregated_values("Zaehler Strom", None, START, END, "1d", ["mean); DROP DATABASE x"])
    with pytest.raises(ToolError, match="Too many buckets"):
        await svc.get_aggregated_values("Zaehler Strom", None, START, END, "1s")


async def test_compare_periods(svc):
    cmp = await svc.compare_periods(
        [{"measurement": "Raumregler Bad", "field": "tempTarget"}, {"measurement": "Wohnzimmer Stellwert Ventil"}],
        [{"label": "a", "start": "2026-01-05", "end": "2026-01-08"},
         {"label": "b", "start": "2026-01-08", "end": "2026-01-11"}])
    p = cmp["series"][0]["periods"]
    assert p[0]["mean"] == 23 and p[1]["change_vs_a"]["mean"]["absolute"] == 0
    assert cmp["series"][1]["periods"][1]["time_weighted"]["time_weighted_mean"] == pytest.approx(16.6667, rel=1e-3)


async def test_latest_values(svc):
    lv = await svc.get_latest_values(["Zaehler Strom", "Raumregler Bad"], field=None, lookback="2000d")
    assert lv["values"][0]["value"] == 1072
    assert {v["field"] for v in lv["values"][1:]} == {"tempActual", "tempTarget"}
    lv = await svc.get_latest_values(["Raumregler Bad"], field="tempTarget", lookback="2000d")
    assert lv["values"][0]["value"] == 23


async def test_measurement_policy(tmp_path):
    s = make_settings(denied_measurements=["Zaehler.*"])
    async with client_for(s) as c:
        svc = DataService(s, c, tmp_path)
        names = {m["measurement"] for m in (await svc.list_measurements())["measurements"]}
        assert "Zaehler Strom" not in names
        with pytest.raises(ToolError, match="not allowed"):
            await svc.get_time_series("Zaehler Strom", None, START, END)
        with pytest.raises(ToolError, match="rejected"):
            await svc.query_influxql('SELECT * FROM "Zaehler Strom"')
        res = await svc.query_influxql("SHOW MEASUREMENTS")
        assert ["Zaehler Strom"] not in res["series"][0]["values"]
        res = await svc.query_influxql("SHOW FIELD KEYS")
        assert "Zaehler Strom" not in {x["name"] for x in res["series"]}


async def test_scan_and_suggestions(svc):
    from influxdbmcp.semantic import suggest_for_series

    inv = await svc.scan_series(sample_days=10000)
    by = {(r["measurement"], r["field"]): r for r in inv}
    assert len(inv) == 8
    valve = by[("Wohnzimmer Stellwert Ventil", "Default")]
    assert valve["sample"]["max"] == 100
    sug = suggest_for_series(valve["measurement"], valve["field"], valve["type"], valve["tags"], valve["sample"])
    assert sug["semantic_type"] == "heating_valve_setpoint" and sug["recording_mode"] == "event"


async def test_end_to_end_mcp_over_http(tmp_path):
    s = make_settings()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "secrets.json").write_text(json.dumps({"influx_password": "readonlypw"}))
    app, _svc = create_app(s, cfg, StatusTracker(tmp_path / "status.json"))
    token, _ = TokenStore(cfg / "tokens.json").create("it")
    headers = {"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {token}",
               "X-InfluxDBMCP-Scheme": "https", "MCP-Protocol-Version": "2025-06-18"}
    with LiveServer(app) as srv:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_state_durations",
                           "arguments": {"measurement": "Waermepumpe Verdichter", "start": START, "end": END}}}
        r = httpx2.post(srv.url + "/mcp", json=body, headers=headers, timeout=30)
        result = r.json()["result"]
        assert not result["isError"], result
        data = json.loads(result["content"][0]["text"])
        assert {x["state"] for x in data["states"]} == {"0", "1"}
