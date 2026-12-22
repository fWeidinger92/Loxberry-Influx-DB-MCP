# InfluxDB MCP – LoxBerry-Plugin

Ein LoxBerry-Plugin, das KI-Agenten (GitHub Copilot in VS Code, Claude Code und andere MCP-Clients) über das
[Model Context Protocol](https://modelcontextprotocol.io) **ausschließlich lesenden** Zugriff auf die historischen
Gebäudedaten in InfluxDB 1.x (z. B. aus [Stats4Lox](https://wiki.loxberry.de/plugins/statistics_4_loxone/start))
gibt – zusammen mit einer fachlichen Beschreibung des Gebäudes und der Messwerte.

*English summary: read-only MCP server for InfluxDB 1.x on LoxBerry. Agents can explore the database, compute
time-weighted statistics, state durations and data gaps, and read a semantic model of the building. No control of
the smart home, no writes. MIT licensed.*

> Status: **0.1.0 – erste Version, noch nicht auf einer echten LoxBerry verifiziert.** Siehe
> [Test auf der eigenen LoxBerry](docs/TESTING_ON_LOXBERRY.md) und die offenen Punkte unten.

## Funktionen

- **MCP-Server** (Streamable HTTP, offizielles Python MCP SDK 2.4) nur auf `127.0.0.1:8766`, veröffentlicht über
  Apache unter `https://<loxberry>/plugins/influxdbmcp/mcp`.
- **19 Tools** zur Strukturerkundung, Zeitreihen- und Statistikabfrage, zeitgewichteten Auswertung
  (Sample-and-Hold), Zustandsdauern, Datenlücken, Periodenvergleich, validiertem InfluxQL sowie zum Gebäude- und
  Messwertkontext. 7 MCP-Prompts für typische Analysen, MCP-Resources für Gebäude und Messwertkatalog.
  → [MCP-Tool-Dokumentation](docs/MCP_TOOLS.md)
- **Semantisches Datenmodell** in versionierbaren YAML-Dateien (Import/Export JSON/YAML), automatische
  Zuordnungsvorschläge, die nie ungeprüft als „bestätigt“ gespeichert werden.
  → [Messwertzuordnung](docs/MEASUREMENT_MAPPING.md)
- **Weboberfläche** (Deutsch/Englisch): Dashboard, Datenbank, MCP & Zugriff (Token, Client-Konfigurationen),
  Messwerte, Gebäude, Diagnose.
- **Sicherheit**: mehrstufiger Read-only-Schutz (InfluxQL-Validator + Laufzeitprüfung, dass der InfluxDB-Benutzer
  weder Admin- noch Schreibrechte hat), Bearer-Token, HTTPS-Pflicht, DNS-Rebinding-/Origin-Schutz, TLS-Prüfung mit
  eigener CA, eigener Systembenutzer, systemd-Sandbox. → [Sicherheit](docs/SECURITY.md)

## Schnellstart

1. Auf dem InfluxDB-Host einen Lesebenutzer anlegen (als InfluxDB-Admin):
   ```sql
   CREATE USER mcp_readonly WITH PASSWORD '<langes-zufälliges-passwort>'
   GRANT READ ON stats4lox TO mcp_readonly
   ```
2. Plugin-ZIP in LoxBerry unter *System → Plugin-Verwaltung* installieren
   (Build: `python tools/build_plugin.py` → `dist/`).
3. Im Plugin: **Datenbank** → „Stats4Lox erkennen“, Passwort eintragen, „Stats4Lox-Zertifikat verwenden“,
   „Verbindung testen“, Speichern, Dienst neu starten.
4. **MCP & Zugriff** → Token erstellen und die angezeigte Client-Konfiguration in VS Code bzw. Claude Code
   übernehmen.
5. **Messwerte** → Datenbank einlesen, Vorschläge prüfen und bestätigen; **Gebäude** beschreiben.

Details: [Installation](docs/INSTALL.md) · [Konfiguration](docs/CONFIGURATION.md) ·
[Fehlerbehebung](docs/TROUBLESHOOTING.md) · [Beispiel-Prompts](docs/PROMPTS.md)

## Dokumentation

| Dokument | Inhalt |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | Voraussetzungen, Installation, Update, Deinstallation |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Alle Einstellungen, Dateien, Client-Konfiguration |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Architektur, Entscheidungen, verwendete Lizenzen |
| [docs/SECURITY.md](docs/SECURITY.md) | Bedrohungsmodell und Schutzmaßnahmen |
| [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md) | Alle Tools, Resources und Prompts |
| [docs/MEASUREMENT_MAPPING.md](docs/MEASUREMENT_MAPPING.md) | Semantisches Modell und Zuordnung |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Fehlerbilder und Lösungen |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Anleitung für Plugin-Entwickler, Tests, Release |
| [docs/TESTING_ON_LOXBERRY.md](docs/TESTING_ON_LOXBERRY.md) | Testanleitung für die eigene LoxBerry |
| [docs/PROMPTS.md](docs/PROMPTS.md) | Wiederverwendbare Analyse-Prompts |
| [AGENTS.md](AGENTS.md) | Hinweise für KI-Agenten, die an diesem Repository arbeiten |

## Getestete Umgebung und offene Punkte

Lokal automatisiert getestet (siehe [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)):

- Python 3.13 (Windows) und 3.14 (Linux x86_64); Wheels aller Abhängigkeiten für **Linux aarch64** und x86_64 mit
  Python 3.11–3.13 per Resolver geprüft.
- Echte **InfluxDB OSS 1.12.4** mit HTTPS (eigene CA), Authentifizierung, Lese-/Schreib-/Admin-Benutzern.
- Echter **Apache 2.4.66** als Reverse Proxy mit der Plugin-Konfiguration (HTTP und HTTPS).
- Installations-, Update- und Deinstallationsskripte gegen einen nachgebildeten LoxBerry-Verzeichnisbaum.
- Weboberfläche mit PHP 8.5 und nachgebildetem LoxBerry-SDK im Browser.

**Nicht verifiziert** (nur auf einer echten LoxBerry möglich): LoxBerry-Plugin-Installer selbst, systemd-Sandbox
auf Debian 13/ARM64, Zusammenspiel mit dem LoxBerry-Apache und jQuery-Mobile-Layout, Stats4Lox-Autoerkennung mit
echten Dateien, Verhalten bei sehr großen Datenbanken auf dem Raspberry Pi. Siehe
[docs/TESTING_ON_LOXBERRY.md](docs/TESTING_ON_LOXBERRY.md).

## Lizenz

MIT – siehe [LICENSE](LICENSE). Es wurde kein Fremdcode übernommen; das Plugin
[LoxBerry-Plugin-MCP-Server](https://github.com/Miraculix2050/LoxBerry-Plugin-MCP-Server) (Apache-2.0) diente nur
als Architekturreferenz. Lizenzen der Abhängigkeiten: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#lizenzen).
