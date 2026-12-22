# Architektur

```
 MCP-Client (VS Code, Claude Code, ...)
        │  HTTPS, Authorization: Bearer <token>
        ▼
 Apache (LoxBerry)  /plugins/influxdbmcp/mcp ── conf-available/influxdbmcp.conf
        │  ProxyPreserveHost, setzt X-InfluxDBMCP-Scheme (https|http, Client-Wert wird überschrieben)
        ▼
 influxdbmcp.service  (127.0.0.1:8766, Benutzer influxdbmcp, systemd-Sandbox)
   ├─ BearerAuthMiddleware      Token-Prüfung, HTTPS-Pflicht, /healthz
   ├─ MCP SDK Streamable HTTP   stateless, JSON-Antworten, Host-/Origin-Prüfung (DNS-Rebinding)
   ├─ server.py                 19 Tools, Resources, Prompts, Tool-Logging
   ├─ service.py                Abfragebau, Limits, Analytik, Semantik
   │    ├─ influxql.py          Validator + Quoting
   │    ├─ analytics.py         zeitgewichtete Mittel, Zustandsdauern, Lücken
   │    └─ semantic.py          measurements.yaml / building.yaml, Vorschläge
   └─ influx.py                 httpx2, GET /query (chunked, Zeilenlimit, Timeout), TLS mit eigener CA
        │  HTTPS, Basic Auth (READ-only Benutzer)
        ▼
 InfluxDB 1.x  (Datenbank stats4lox)

 LoxBerry-Weboberfläche (htmlauth, LoxBerry-Login)
   index.php + js/app.js ──fetch──▶ ajax.php ──proc_open (ohne Shell)──▶ venv/bin/python -m influxdbmcp <befehl>
                                                                        (JSON über stdin/stdout)
```

## Komponenten

- **Python-Paket `bin/influxdbmcp`**: eine Codebasis für Dienst (`serve`) und Verwaltungs-CLI. Die PHP-Seiten
  enthalten keine Fachlogik; sie rufen die CLI mit einer festen Befehlsliste auf. So gibt es genau eine
  Implementierung für Verbindungstest, Scan, Vorschläge, Import/Export usw.
- **Konfiguration** als Dateien (JSON für Einstellungen, YAML für das versionierbare semantische Modell), atomar
  geschrieben (temporäre Datei + `rename`) mit expliziten Dateirechten. Token- und YAML-Dateien werden bei Änderung
  (mtime) automatisch neu geladen.
- **Analytik** in reinen Funktionen (`analytics.py`), gut testbar. Aggregationen werden soweit möglich in InfluxDB
  (`GROUP BY time`, `MEAN`, `MEDIAN`, `STDDEV`, `PERCENTILE`, `INTEGRAL`, `ELAPSED` …) berechnet; nur die
  zeitgewichtete Auswertung mit Haltewert-Semantik erfolgt im Dienst auf begrenzten Rohdaten.

## Entscheidungen

| # | Entscheidung | Begründung |
|---|---|---|
| 1 | Offizielles MCP Python SDK **2.4.0** (`MCPServer`), Streamable HTTP, `stateless_http`, `json_response` | aktuelles, gepflegtes SDK; FastMCP-Klasse wurde in v2 entfernt. Zustandslos = robust bei Neustarts, keine Sitzungsverwaltung |
| 2 | Kein InfluxDB-Clientpaket, sondern `httpx2` direkt | `influxdb-python` ist archiviert, der v2-Client zielt auf Flux. `httpx2` ist bereits Abhängigkeit des SDK |
| 3 | Bearer-Token statt OAuth | siehe [CONFIGURATION.md](CONFIGURATION.md#authentifizierung-bearer-token-statt-oauth); keine eigene Kryptographie – nur `secrets`, `hashlib`, `hmac.compare_digest` |
| 4 | Eigener Systembenutzer `influxdbmcp` | der Dienst kann LoxBerry-Systemkonfiguration (Miniserver-Zugangsdaten) und andere Plugins nicht lesen; Fallback auf `loxberry`, falls der Benutzer die Programmdateien nicht lesen kann |
| 5 | systemd-Hardening inkl. `TemporaryFileSystem` über `config`, `data`, `log` von LoxBerry | nur die eigenen Plugin-Ordner sind sichtbar. Automatisches Kompatibilitätsprofil, falls Mount-Namespaces nicht verfügbar sind |
| 6 | Apache-Proxy über `conf-available` + `a2enconf`, Test vor Reload, Rollback | gleiche Konvention wie andere LoxBerry-MCP-Plugins; beeinträchtigt bei Fehlern den Webserver nicht |
| 7 | Zeitgewichtung standardmäßig „step“ (Sample-and-Hold) | Loxone-Werte sind Zustandswerte, die bis zur nächsten Änderung gelten; Stats4Lox schreibt periodisch (Grabber) oder ereignisbasiert (MQTT) |
| 8 | PHP leitet JSON unverändert weiter | `json_decode(…, true)` würde `{}` in `[]` umwandeln (im UI-Test gefunden) |
| 9 | Abhängigkeiten als Hash-gepinnte Lock-Datei, nur Wheels | reproduzierbar, keine Compiler auf der LoxBerry nötig |

## Repository-Struktur

Siehe [AGENTS.md](../AGENTS.md#layout). Das Repository ist zugleich Plugin-Wurzel; `tools/build_plugin.py`
packt nur die für LoxBerry relevanten Dateien.

## Lizenzen

Das Plugin steht unter MIT. Laufzeitabhängigkeiten (aus `bin/requirements.lock`):

| Paket | Lizenz | Paket | Lizenz |
|---|---|---|---|
| mcp, mcp-types 2.4.0 | MIT | pydantic, pydantic-core | MIT |
| starlette | BSD-3-Clause | uvicorn | BSD-3-Clause |
| httpx2, httpcore2 | BSD-3-Clause | anyio | MIT |
| sse-starlette | BSD-3-Clause | python-multipart | Apache-2.0 |
| pyyaml | MIT | cryptography | Apache-2.0 OR BSD-3-Clause |
| cffi | MIT-0 | pycparser | BSD-3-Clause |
| pyjwt | MIT | jsonschema, jsonschema-specifications, referencing | MIT |
| rpds-py | MIT | attrs | MIT |
| opentelemetry-api | Apache-2.0 | typing-extensions | PSF-2.0 |
| typing-inspection, annotated-types | MIT | idna, click | BSD-3-Clause |
| h11 | MIT | truststore | MIT |

Alle sind mit der MIT-Lizenz des Plugins vereinbar. Fremder Quellcode wurde nicht übernommen. Das Plugin
[LoxBerry-Plugin-MCP-Server](https://github.com/Miraculix2050/LoxBerry-Plugin-MCP-Server) (Apache-2.0) wurde nur
hinsichtlich Architekturkonventionen (systemd-Unit in `postroot`, Apache `conf-available`, Upgrade-Backup)
betrachtet.

## Quellen der Recherche

- LoxBerry Plugin-Entwicklung: <https://wiki.loxberry.de/entwickler/plugin_fur_den_loxberry_entwickeln_ab_version_1x/start>,
  `sbin/plugininstall.pl` und `libs/phplib/loxberry_system.php` im LoxBerry-Repository
- Stats4Lox-NG 1.0.4: <https://github.com/mschlenstedt/LoxBerry-Plugin-Stats4Lox-NG>
- MCP-Spezifikation 2025-11-25 (Transports, Security Best Practices): <https://modelcontextprotocol.io>
- MCP Python SDK: <https://github.com/modelcontextprotocol/python-sdk>
- InfluxDB 1.x API und InfluxQL: <https://docs.influxdata.com/influxdb/v1/>

Wichtig: Laut Dokumentation erlaubt `GET /query` nur `SELECT`/`SHOW`. Mit InfluxDB 1.12.4 wurde jedoch
festgestellt, dass schreibende Anweisungen über GET **trotzdem ausgeführt** werden (nur mit
Deprecation-Warnung). Das Plugin verlässt sich deshalb nicht darauf, sondern auf Validator und Rechteprüfung.
