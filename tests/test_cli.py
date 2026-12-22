"""Configuration management through the admin CLI used by the web UI."""

from __future__ import annotations

import io
import json
import logging
import os
import sys

import pytest

from influxdbmcp import cli
from influxdbmcp.auth import TokenStore, hash_token
from influxdbmcp.config import load_password, load_settings
from influxdbmcp.logsetup import RedactingFilter


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    monkeypatch.setenv("INFLUXDBMCP_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("INFLUXDBMCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("INFLUXDBMCP_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("LBHOMEDIR", str(tmp_path / "lb"))
    return tmp_path


def call(monkeypatch, capsys, command, payload=None):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload or {})))
    rc = cli.main([command])
    out = json.loads(capsys.readouterr().out)
    return rc, out


def test_settings_roundtrip_and_password_never_returned(env, monkeypatch, capsys):
    rc, out = call(monkeypatch, capsys, "settings-set", {"settings": {"influx": {"host": "influx.lan", "port": 8087}},
                                                         "password": "geheim"})
    assert rc == 0 and out["ok"]
    rc, out = call(monkeypatch, capsys, "settings-get")
    assert out["settings"]["influx"]["host"] == "influx.lan"
    assert out["password_set"] is True
    assert "geheim" not in json.dumps(out)
    assert load_password() == "geheim"
    call(monkeypatch, capsys, "settings-set", {"settings": {"influx": {"port": 8086}}})
    assert load_password() == "geheim"  # unchanged when not supplied
    call(monkeypatch, capsys, "settings-set", {"clear_password": True})
    assert load_password() == ""


@pytest.mark.parametrize("bad", [{"influx": {"port": 0}}, {"influx": {"host": "http://x/"}},
                                 {"influx": {"allowed_measurements": ["("]}}])
def test_settings_validation(env, monkeypatch, capsys, bad):
    rc, out = call(monkeypatch, capsys, "settings-set", {"settings": bad})
    assert rc == 1 and not out["ok"]
    assert load_settings().influx.port == 8086


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_secret_files_are_not_world_readable(env, monkeypatch, capsys):
    call(monkeypatch, capsys, "settings-set", {"password": "x"})
    call(monkeypatch, capsys, "token-create", {"name": "a"})
    for name in ("secrets.json", "tokens.json", "settings.json"):
        assert (env / "config" / name).stat().st_mode & 0o007 == 0


def test_token_lifecycle(env, monkeypatch, capsys):
    rc, out = call(monkeypatch, capsys, "token-create", {"name": "VS Code"})
    token = out["token"]
    assert token.startswith("imcp_") and len(token) > 40
    stored = (env / "config" / "tokens.json").read_text()
    assert token not in stored and hash_token(token) in stored
    _, listed = call(monkeypatch, capsys, "token-list")
    assert listed["tokens"][0]["name"] == "VS Code" and "hash" not in listed["tokens"][0]
    assert TokenStore().verify(token)
    call(monkeypatch, capsys, "token-revoke", {"id": listed["tokens"][0]["id"]})
    assert TokenStore().verify(token) is None
    rc, out = call(monkeypatch, capsys, "token-revoke", {"id": "nope"})
    assert rc == 1


def test_client_config_never_contains_token(env, monkeypatch, capsys):
    _, tok = call(monkeypatch, capsys, "token-create", {"name": "x"})
    _, cfg = call(monkeypatch, capsys, "client-config")
    assert tok["token"] not in json.dumps(cfg)
    vscode = json.loads(cfg["vscode_mcp_json"])
    assert vscode["servers"]["loxberry-influxdb"]["type"] == "http"
    assert vscode["inputs"][0]["password"] is True


def test_catalog_and_building_management(env, monkeypatch, capsys):
    call(monkeypatch, capsys, "catalog-save", {"meta": {"measurement": "Temp", "field": "Default", "states": [],
                                                        "mapping_status": "confirmed"}})
    call(monkeypatch, capsys, "catalog-apply-suggestions", {"suggestions": [
        {"measurement": "Temp", "field": "Default", "semantic_type": "room_temperature", "mapping_status": "suspected"},
        {"measurement": "Valve", "field": "Default", "semantic_type": "heating_valve_setpoint",
         "mapping_status": "suspected"}]})
    _, cat = call(monkeypatch, capsys, "catalog-get")
    by_id = {s["id"]: s for s in cat["catalog"]["series"]}
    assert by_id["Temp.Default"]["mapping_status"] == "confirmed"  # existing entries are not overwritten
    assert by_id["Valve.Default"]["mapping_status"] == "suspected"  # suggestions are never confirmed
    _, exp = call(monkeypatch, capsys, "catalog-export", {"format": "json"})
    call(monkeypatch, capsys, "catalog-delete", {"ids": ["Temp.Default", "Valve.Default"]})
    call(monkeypatch, capsys, "catalog-import", {"text": exp["content"], "merge": False})
    _, cat = call(monkeypatch, capsys, "catalog-get")
    assert len(cat["catalog"]["series"]) == 2
    rc, out = call(monkeypatch, capsys, "building-save", {"building": {"rooms": [{"id": "a"}, {"id": "a"}]}})
    assert rc == 1 and "Duplicate" in out["error"]
    rc, _ = call(monkeypatch, capsys, "building-save", {"building": {"building": {"name": "Haus"},
                                                                    "systems": [{"id": "wp", "parameters": []}]}})
    assert rc == 0
    _, exp = call(monkeypatch, capsys, "building-export", {"format": "yaml"})
    assert "Haus" in exp["content"]


def test_detect_reads_stats4lox_without_credentials(env, monkeypatch, capsys):
    s4l = env / "lb" / "config" / "plugins" / "stats4lox"
    (s4l / "influxdb").mkdir(parents=True)
    (s4l / "stats4lox.json").write_text(json.dumps({"influx": {"influxurl": "https://localhost:8086",
                                                               "influxdatabase": "stats4lox"}}))
    (s4l / "cred.json").write_text(json.dumps({"influx": {"influxuser": "admin", "influxpass": "topsecret"}}))
    (s4l / "influxdb" / "influxdb-selfsigned.crt").write_text("cert")
    _, out = call(monkeypatch, capsys, "detect")
    assert out["stats4lox"] and out["host"] == "localhost" and out["port"] == 8086 and out["scheme"] == "https"
    assert out["database"] == "stats4lox" and out["stats4lox_certificate"].endswith(".crt")
    assert "topsecret" not in json.dumps(out) and "admin" not in json.dumps(out)


def test_ca_upload_rejects_private_keys(env, monkeypatch, capsys):
    pem = "-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----\n-----BEGIN PRIVATE KEY-----\nx\n"
    rc, out = call(monkeypatch, capsys, "ca-upload", {"pem": pem})
    assert rc == 1 and "private key" in out["error"]


def test_unknown_command_and_bad_input(env, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("[1,2]"))
    assert cli.main(["token-list"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    with pytest.raises(SystemExit):
        cli.main(["rm-rf"])


def test_log_redaction():
    f = RedactingFilter()
    rec = logging.LogRecord("x", logging.INFO, "", 0, "auth Bearer imcp_abcdef and password=hunter2 q?u=a&p=pw", (), None)
    f.filter(rec)
    msg = rec.getMessage()
    assert "imcp_abcdef" not in msg and "hunter2" not in msg and "p=pw" not in msg
