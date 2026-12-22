# AGENTS.md

Guidance for AI coding agents working on this repository.

## What this is
A LoxBerry plugin ("InfluxDB MCP") that exposes InfluxDB 1.x data **read-only** to MCP clients, plus a semantic
building model. The repository root *is* the plugin root (LoxBerry copies `bin/`, `config/`, `templates/`,
`webfrontend/`, ... into its own tree). Read `docs/ARCHITECTURE.md` and `docs/SECURITY.md` before changing behaviour.

## Layout
- `bin/influxdbmcp/` – Python package (service + admin CLI). Key modules:
  `influxql.py` (validator/quoting), `influx.py` (HTTP client), `service.py` (tool logic), `server.py` (MCP tools,
  ASGI app), `auth.py` (tokens), `analytics.py` (pure functions), `semantic.py` (metadata/building/suggestions),
  `cli.py` (JSON CLI for the web UI and `serve`), `config.py`.
- `bin/system/` – installer library (`common.sh`), systemd unit and Apache templates.
- `webfrontend/htmlauth/` – PHP pages (`index.php`, `ajax.php`, `lib.php`) and the vanilla-JS UI (`js/app.js`).
- `templates/lang/` – UI strings (`language_en.ini`, `language_de.ini`; keep both in sync).
- Hook scripts at the root (`preroot.sh`, `postinstall.sh`, ...), `uninstall/uninstall`, `sudoers/sudoers`, `dpkg/apt`.
- `tests/` – pytest suites; `tests/integration/` (real InfluxDB), `tests/shell/` (installer lifecycle).
- `tools/` – build, wheel check, prompt doc generator, UI dev harness (never packaged).

## Commands
```bash
uv venv .venv --python 3.13 && uv pip install --python .venv mcp==2.4.0 pyyaml pytest pytest-asyncio ruff
.venv/bin/python -m pytest                    # unit tests (integration/shell tests skip without env)
.venv/bin/ruff check bin tests tools
python tools/check_wheels.py                  # aarch64/x86_64 wheel availability for requirements.lock
python tools/gen_prompt_docs.py               # after editing prompts.py
python tools/build_plugin.py                  # dist/loxberry-plugin-influxdbmcp-<version>.zip
```
Integration and installer tests: see `docs/DEVELOPMENT.md`.

## Rules (non-negotiable)
- Never add any code path that writes to InfluxDB, changes InfluxDB/Stats4Lox/Grafana configuration, contacts the
  Loxone Miniserver, controls devices or runs shell commands on behalf of MCP clients.
- All InfluxQL built in code must use `quote_ident`/`quote_string` and validated time/duration values. User supplied
  InfluxQL must go through `validate_query`. Do not loosen the validator without tests.
- The only POST to InfluxDB is the **empty** write-privilege probe (`InfluxClient.probe_write_denied`).
- Never log or return secrets (InfluxDB password, tokens). Tokens are stored only as SHA-256 hashes.
- Automatic suggestions must never be stored as `mapping_status: confirmed`.
- Keep the web UI free of `innerHTML` with dynamic data; build DOM nodes with text.
- PHP must forward JSON unchanged (decoding/re-encoding turns `{}` into `[]`).
- Shell scripts must keep LF line endings (`.gitattributes`); the build normalises them too.
- Keep versions in `plugin.cfg`, `pyproject.toml` and `bin/influxdbmcp/__init__.py` identical (`python tools/release.py bump X.Y.Z`);
  update CHANGELOG.md. Releases are made only by pushing a `vX.Y.Z` tag (see docs/DEVELOPMENT.md); never edit
  `release.cfg`/`prerelease.cfg` to point at a release that does not exist yet.
- Dependency changes: edit `bin/requirements.in`, regenerate `bin/requirements.lock` with
  `uv pip compile bin/requirements.in --universal --python-version 3.11 --generate-hashes`, run `tools/check_wheels.py`.
- Mark tests that need a real LoxBerry with `@pytest.mark.loxberry`; never use real building data in tests.
