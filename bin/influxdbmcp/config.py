"""Configuration handling: paths, settings, secrets and atomic file writes.

Files in the configuration directory (``INFLUXDBMCP_CONFIG_DIR``):

* ``settings.json``     - non-secret settings (InfluxDB connection, limits, MCP options)
* ``secrets.json``      - InfluxDB password (mode 0640, never sent to MCP clients)
* ``tokens.json``       - SHA-256 hashes of MCP access tokens (never the tokens themselves)
* ``measurements.yaml`` - semantic measurement metadata (versionable)
* ``building.yaml``     - building description (versionable)
* ``ca.crt``            - optional custom CA certificate for InfluxDB TLS verification

Runtime state written by the service lives in ``INFLUXDBMCP_STATE_DIR``.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

PLUGIN_FOLDER = "influxdbmcp"


def _lbhome() -> Path:
    """LoxBerry home: $LBHOMEDIR, else the home directory of the 'loxberry' user (like LoxBerry's SDK),
    else derived from this file's location (<home>/bin/plugins/<folder>/influxdbmcp/config.py)."""
    env = os.environ.get("LBHOMEDIR")
    if env:
        return Path(env)
    try:
        import pwd

        return Path(pwd.getpwnam("loxberry").pw_dir)
    except (ImportError, KeyError):
        return Path(__file__).resolve().parents[4]


def config_dir() -> Path:
    env = os.environ.get("INFLUXDBMCP_CONFIG_DIR")
    return Path(env) if env else _lbhome() / "config" / "plugins" / PLUGIN_FOLDER


def state_dir() -> Path:
    env = os.environ.get("INFLUXDBMCP_STATE_DIR")
    return Path(env) if env else _lbhome() / "data" / "plugins" / PLUGIN_FOLDER / "state"


def log_dir() -> Path:
    env = os.environ.get("INFLUXDBMCP_LOG_DIR")
    return Path(env) if env else _lbhome() / "log" / "plugins" / PLUGIN_FOLDER


class InfluxSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    scheme: Literal["http", "https"] = "https"
    host: str = "localhost"
    port: int = Field(default=8086, ge=1, le=65535)
    database: str = "stats4lox"
    username: str = "mcp_readonly"
    verify_tls: bool = True
    # auto: verify the host name unless the CA file is a single self-signed certificate without any host name
    # (e.g. Stats4Lox); that certificate is then pinned. off: only allowed together with a CA file.
    tls_hostname_check: Literal["auto", "on", "off"] = "auto"
    ca_file: str = ""  # empty = system trust store; relative paths are resolved in config dir
    timeout_seconds: float = Field(default=30.0, ge=1, le=300)
    max_rows: int = Field(default=10000, ge=10, le=1_000_000)
    max_raw_points: int = Field(default=200_000, ge=1000, le=5_000_000)
    max_range_days: float = Field(default=3660, ge=1)
    max_concurrent_queries: int = Field(default=2, ge=1, le=16)
    allowed_measurements: list[str] = Field(default_factory=list)  # regex, full match; empty = all
    denied_measurements: list[str] = Field(default_factory=list)
    enforce_read_only_user: bool = True

    @field_validator("host")
    @classmethod
    def _host(cls, v: str) -> str:
        v = v.strip()
        if not v or any(c in v for c in "/?#@ \t"):
            raise ValueError("host must be a plain hostname or IP address")
        return v

    @field_validator("database", "username")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be empty")
        return v

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"{self.scheme}://{host}:{self.port}"


class McpSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    port: int = Field(default=8766, ge=1024, le=65535)
    public_path: str = "/plugins/influxdbmcp/mcp"
    public_base_url: str = ""  # e.g. https://loxberry ; empty = derived from hostname
    allowed_hosts: list[str] = Field(default_factory=list)  # additional Host header values
    allow_any_host: bool = False
    allowed_origins: list[str] = Field(default_factory=list)
    require_https: bool = True
    timezone: str = "Europe/Berlin"


class LoggingSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    max_bytes: int = Field(default=2_000_000, ge=100_000, le=50_000_000)
    backup_count: int = Field(default=3, ge=1, le=20)
    log_queries: bool = True


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: int = 1
    influx: InfluxSettings = Field(default_factory=InfluxSettings)
    mcp: McpSettings = Field(default_factory=McpSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)

    def resolved_ca_file(self, cfg_dir: Path | None = None) -> Path | None:
        if not self.influx.ca_file:
            return None
        p = Path(self.influx.ca_file)
        if not p.is_absolute():
            p = (cfg_dir or config_dir()) / p
        return p

    def public_url(self) -> str:
        base = self.mcp.public_base_url.rstrip("/") or f"https://{socket.gethostname().lower()}"
        return base + self.mcp.public_path


def atomic_write(path: Path, data: str | bytes, mode: int = 0o640) -> None:
    """Write a file atomically (temp file + rename) with explicit permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode("utf-8") if isinstance(data, str) else data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


def load_settings(cfg_dir: Path | None = None) -> Settings:
    data = _read_json((cfg_dir or config_dir()) / "settings.json", {})
    return Settings.model_validate(data)


def save_settings(settings: Settings, cfg_dir: Path | None = None) -> None:
    atomic_write((cfg_dir or config_dir()) / "settings.json", settings.model_dump_json(indent=2) + "\n")


def load_password(cfg_dir: Path | None = None) -> str:
    data = _read_json((cfg_dir or config_dir()) / "secrets.json", {})
    return str(data.get("influx_password", "")) if isinstance(data, dict) else ""


def save_password(password: str, cfg_dir: Path | None = None) -> None:
    atomic_write(
        (cfg_dir or config_dir()) / "secrets.json",
        json.dumps({"influx_password": password}, indent=2) + "\n",
        mode=0o640,
    )
