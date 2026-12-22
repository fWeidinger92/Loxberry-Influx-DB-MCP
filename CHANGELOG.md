# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.3] - 2026-12-22

### Added
- LoxBerry plugin auto-update: `AUTOMATIC_UPDATES=true`, `release.cfg`/`prerelease.cfg` are published by the
  GitHub release workflow (tag `vX.Y.Z` = release, `vX.Y.Z-beta.N` = pre-release).
- GitHub Actions: CI (lint, tests, build) and release workflow; `tools/release.py` for version bumps.

### Fixed
- Connection test reported "Unexpected response from /ping: HTTP 401". Stats4Lox enables `ping-auth-enabled`, so
  `/ping` also needs a valid login; a 401 now gives a clear message (no password stored / login rejected).
  The integration test InfluxDB now uses the same setting.

## [0.1.2] - 2026-12-22

### Fixed
- Connection to InfluxDB with the Stats4Lox certificate failed with "Hostname mismatch": Stats4Lox creates a
  self-signed certificate without CN/SAN, so no host name can ever match. Such a certificate is now pinned when
  it is configured as CA certificate (chain verification stays active, only the impossible host name comparison is
  skipped). New setting `tls_hostname_check` (`auto`/`on`/`off`) in the database settings.
- Duplicated text in TLS error messages.

## [0.1.1] - 2026-12-22

### Fixed
- LoxBerry installer warning "HARDCODED PATH'S": no shipped file contains a literal LoxBerry home path any more.
  The home directory is taken from the installer arguments, `LBHOMEDIR`, the `loxberry` user's home or the
  script location. The package build now fails if such a path is found.

## [0.1.0] - 2026-12-22

### Added
- Read-only MCP server (Streamable HTTP, MCP Python SDK 2.4.0) bound to 127.0.0.1, published through Apache at
  `/plugins/influxdbmcp/mcp`.
- 19 MCP tools: schema exploration (`list_measurements`, `describe_measurement`, `get_database_schema`,
  `list_field_keys`, `list_tag_keys`, `list_tag_values`, `get_data_availability`), values and analytics
  (`get_latest_values`, `get_time_series`, `get_statistics`, `get_aggregated_values`, `get_state_durations`,
  `compare_periods`, `query_influxql`) and semantics (`get_house_context`, `get_room_context`,
  `get_measurement_description`, `get_measurements_by_category`, `get_related_measurements`).
- MCP resources (building, rooms, catalog, semantic types, guide) and 7 analysis prompts.
- Time-weighted means (sample-and-hold or linear), state durations, gap detection and period comparison.
- InfluxQL validator (single read-only statement, no comments, no cross-database access, measurement allow/deny).
- Runtime verification that the InfluxDB user has neither admin nor write privileges.
- Bearer-token authentication with hashed token storage and live revocation; HTTPS enforcement; Host/Origin
  validation against DNS rebinding.
- Semantic measurement metadata and building description in YAML with JSON/YAML import/export and rule-based
  mapping suggestions (stored as `suspected`, never `confirmed`).
- LoxBerry web interface (German/English): dashboard, database, MCP & access, measurements, building, diagnostics.
- LoxBerry lifecycle scripts: isolated venv with hash-pinned wheels, dedicated system account, hardened systemd
  unit, Apache reverse proxy with automatic rollback, configuration preserved across upgrades, clean uninstall.
- Unit, integration (real InfluxDB 1.12.4 + Apache 2.4), installer lifecycle and UI tests.
