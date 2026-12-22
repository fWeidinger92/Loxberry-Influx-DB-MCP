# Anleitung für Plugin-Entwickler

## Entwicklungsumgebung

```bash
uv venv .venv --python 3.13
uv pip install --python .venv mcp==2.4.0 pyyaml pytest pytest-asyncio ruff
.venv/bin/python -m pytest          # Windows: .venv\Scripts\python.exe -m pytest
.venv/bin/ruff check bin tests tools
```

`pyproject.toml` setzt `pythonpath = ["bin"]`; das Paket liegt in `bin/influxdbmcp` (wird von LoxBerry nach
`/opt/loxberry/bin/plugins/influxdbmcp/` kopiert). Den Dienst lokal starten:

```bash
export INFLUXDBMCP_CONFIG_DIR=$PWD/.dev/config INFLUXDBMCP_STATE_DIR=$PWD/.dev/state INFLUXDBMCP_LOG_DIR=$PWD/.dev/log
PYTHONPATH=bin python -m influxdbmcp settings-set <<< '{"settings":{"influx":{"host":"localhost"}},"password":"..."}'
PYTHONPATH=bin python -m influxdbmcp token-create <<< '{"name":"dev"}'
PYTHONPATH=bin python -m influxdbmcp serve
```

Direktaufrufe ohne Apache benötigen den Header `X-InfluxDBMCP-Scheme: https` (oder `require_https: false`).

## Testarten

| Suite | Inhalt | Ausführen |
|---|---|---|
| `tests/test_*.py` | Unit-Tests: Validator, Zeiten, Analytik, Semantik, CLI/Konfiguration, Service mit Fake-InfluxDB, HTTP-Ebene (Auth, HTTPS, Host/Origin, Tool-Aufrufe über echtes uvicorn) | `pytest` |
| `tests/integration/test_influx_integration.py` | echte InfluxDB 1.x über HTTPS: Zertifikatsprüfung (richtige/falsche CA, Hostname), Authentifizierung, Rechte (Reader/Writer/Admin), Rechte als zweite Schicht, Schema, Zeitreihen, Aggregation, fehlende Daten, ereignisbasierte Reihen, zeitgewichtete Zustände, Periodenvergleich, Measurement-Sperren, End-to-End-MCP | siehe unten |
| `tests/integration/e2e_apache.sh` | MCP-Client → Apache (Plugin-Snippet, HTTP+HTTPS) → Dienst → InfluxDB; Token, HTTPS-Pflicht inkl. Spoofing, Origin, Host, keine Geheimnisse in Logs | siehe unten |
| `tests/shell/test_lifecycle.sh` | Installation → Konfiguration → Update (Konfiguration bleibt erhalten) → Apache-Fehler-Rollback → deaktivierter Dienst → Deinstallation, echte venv + Hash-geprüfte pip-Installation | `INFLUXDBMCP_SHELL_TESTS=1 pytest tests/test_shell.py` oder direkt mit bash |
| `tests/loxberry/verify_installation.sh` | **nur auf echter LoxBerry** | [TESTING_ON_LOXBERRY.md](TESTING_ON_LOXBERRY.md) |
| `tools/check_wheels.py` | Binär-Wheels für aarch64/x86_64, Python 3.11–3.13 | `python tools/check_wheels.py` |

Testdaten sind synthetisch (`tests/integration/gen_data.py`), es werden keine produktiven Gebäudedaten verwendet.

### Integrationstests mit echter InfluxDB (ohne root, Linux/WSL)

```bash
# InfluxDB 1.12.x aus dem offiziellen Debian-Paket entpacken (kein root nötig)
mkdir -p ~/influxtest && cd ~/influxtest
curl -sfLO https://repos.influxdata.com/debian/packages/influxdb_1.12.4-1_amd64.deb
dpkg-deb -x influxdb_1.12.4-1_amd64.deb root
bash <repo>/tests/integration/setup_influx.sh ~/influxtest/root/usr/bin/influxd ~/influxtest/it 18086
export INFLUXDBMCP_IT_HOST=localhost INFLUXDBMCP_IT_PORT=18086 \
       INFLUXDBMCP_IT_CA=~/influxtest/it/ca.crt INFLUXDBMCP_IT_WRONG_CA=~/influxtest/it/wrong-ca.crt
pytest tests/integration
```

Das Skript erzeugt eine Test-CA, ein Serverzertifikat (SAN `localhost`, `127.0.0.1`), aktiviert HTTPS und
Authentifizierung und legt die Benutzer `admin`, `mcp_readonly` (READ), `writer` (ALL) sowie die Datenbanken
`stats4lox` und `otherdb` an. Die Passwörter darin sind reine Testwerte.

### Apache-End-to-End-Test (ohne root)

```bash
mkdir -p ~/apachetest && cd ~/apachetest
apt-get download apache2-bin libapr1t64 libaprutil1t64 && mkdir root && for d in *.deb; do dpkg-deb -x $d root; done
bash <repo>/tests/integration/e2e_apache.sh ~/influxtest/it ~/apachetest/root
```

### Weboberfläche lokal

`tools/dev-ui.sh <php> <venv> [port] [settings.json] [secrets.json]` startet den PHP-Entwicklungsserver mit
Stub-SDK (`tools/dev-loxberry/`) und einem Fake-LoxBerry-Baum, der auf das Repository verlinkt. PHP 8 genügt
(z. B. `apt-get download php8.x-cli php8.x-common` und entpacken).

## Konventionen

- Siehe [AGENTS.md](../AGENTS.md) (Sicherheitsregeln, Quoting, keine Schreibpfade, LF-Zeilenenden).
- Neue Tools: Logik in `service.py` (gibt JSON-serialisierbare Dicts zurück, Fehler als `ToolError`), Registrierung
  in `server.py` mit `READ_ONLY`-Annotation und aussagekräftiger Beschreibung, Doku in `docs/MCP_TOOLS.md`, Tests.
- Neue UI-Texte in **beiden** Sprachdateien.
- Neue CLI-Befehle zusätzlich in `IMCP_ACTIONS` (`webfrontend/htmlauth/lib.php`) freischalten.

## Abhängigkeiten aktualisieren

```bash
uv pip compile bin/requirements.in --universal --python-version 3.11 --generate-hashes --no-header -o bin/requirements.lock
python tools/check_wheels.py
pytest && bash tests/shell/test_lifecycle.sh
```

## Release und LoxBerry-Auto-Update

LoxBerry lädt regelmäßig `release.cfg` bzw. `prerelease.cfg` (URLs aus `plugin.cfg`, `[AUTOUPDATE]`) **ohne
Anmeldung** herunter, vergleicht `VERSION` mit der installierten Version und installiert bei neuerer Version das ZIP
aus `ARCHIVEURL` – je nach Einstellung der Nutzerin bzw. des Nutzers in der Plugin-Verwaltung (Aus / Benachrichtigen /
Release / Prerelease). Voraussetzung: Das Repository ist **öffentlich** (oder die Dateien liegen auf einem anderen
öffentlich erreichbaren Server).

Ablauf:

1. `python tools/release.py bump 0.2.0` – setzt die Version in `plugin.cfg`, `pyproject.toml`,
   `bin/influxdbmcp/__init__.py` und legt einen CHANGELOG-Abschnitt an. CHANGELOG ausfüllen.
2. Commit und Push, CI (`.github/workflows/ci.yml`) muss grün sein.
3. `git tag v0.2.0 && git push origin v0.2.0` (Vorabversion: `v0.2.0-beta.1`).
4. Der Workflow `.github/workflows/release.yml` prüft, dass Tag und `plugin.cfg` übereinstimmen, führt Lint und Tests
   aus, baut das ZIP und erstellt das GitHub-Release (Notizen aus CHANGELOG, ZIP + SHA-256). Danach legt er einen
   Branch `autoupdate/vX.Y.Z` mit aktualisiertem `release.cfg`/`prerelease.cfg` an (bei Vorabversionen nur
   `prerelease.cfg`) und öffnet einen Pull Request, weil `main` geschützt ist.
5. **Pull Request mergen.** Erst damit wird die Version für LoxBerry sichtbar. Damit der Workflow den PR selbst
   öffnen darf: *Settings → Actions → General → „Allow GitHub Actions to create and approve pull requests“*.
   Sonst steht im Workflow-Log ein Link zum manuellen Öffnen.

Manuell ohne GitHub Actions: `python tools/build_plugin.py`, Release mit dem ZIP anlegen, dann
`python tools/release.py cfg 0.2.0` und `release.cfg`/`prerelease.cfg` committen.

Zurückziehen einer fehlerhaften Version: `release.cfg` auf die vorherige Version zurücksetzen verhindert weitere
Auto-Updates; bereits aktualisierte Installationen benötigen eine neue, höhere Version.