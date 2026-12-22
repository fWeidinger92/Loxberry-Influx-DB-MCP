# Installation

## Voraussetzungen

| | Erforderlich | Getestet / Ziel |
|---|---|---|
| LoxBerry | ≥ 3.0 | Ziel: LoxBerry auf Debian 13 (Trixie) – *auf echter LoxBerry noch nicht verifiziert* |
| Architektur | aarch64 oder x86_64 | Wheels für beide geprüft; armv7l wird **nicht** unterstützt (keine Wheels für `cryptography`/`pydantic-core` garantiert) |
| Python | ≥ 3.11 mit `python3-venv` | 3.13.5 (Ziel), lokal getestet mit 3.13 und 3.14 |
| InfluxDB | OSS 1.x mit HTTP-API | 1.12.4 (Integrationstests) |
| Netzwerk | Internetzugang während der Installation (PyPI) | |

Docker wird nicht benötigt. Globale Python-Pakete werden nicht verändert: Alle Abhängigkeiten landen in
`/opt/loxberry/bin/plugins/influxdbmcp/venv` und werden aus `bin/requirements.lock` mit SHA-256-Hashes und
ausschließlich als Binär-Wheels installiert.

## 1. Lesebenutzer in InfluxDB anlegen

Das Plugin übernimmt **keine** administrativen Zugangsdaten und verweigert den Betrieb mit Admin- oder
Schreibrechten. Melden Sie sich als InfluxDB-Admin an (z. B. mit der `influx`-CLI auf der LoxBerry; die
Admin-Zugangsdaten von Stats4Lox stehen in dessen Plugin-Einstellungen) und legen Sie einen eigenen Benutzer an:

```sql
CREATE USER mcp_readonly WITH PASSWORD '<langes-zufälliges-passwort>'
GRANT READ ON stats4lox TO mcp_readonly
SHOW GRANTS FOR mcp_readonly
```

`SHOW GRANTS` muss genau eine Zeile `stats4lox | READ` zeigen. Beispiel mit der CLI bei Stats4Lox-HTTPS:

```bash
influx -ssl -unsafeSsl -host localhost -username <admin> -password '<admin-passwort>'
```

(`-unsafeSsl` betrifft nur diesen einmaligen Admin-Aufruf; das Plugin selbst prüft Zertifikate.)

## 2. Plugin installieren

1. ZIP bauen (`python tools/build_plugin.py`) oder ein Release-ZIP verwenden.
2. LoxBerry → *System → Plugin-Verwaltung* → ZIP hochladen → *Installieren*.

Die Installation

- prüft Python ≥ 3.11 (`preinstall.sh`) und installiert `python3-venv` (`dpkg/apt`),
- erstellt das venv und installiert die gepinnten Abhängigkeiten (`postinstall.sh`, dauert auf einem
  Raspberry Pi einige Minuten),
- legt bei der Erstinstallation `settings.json` an und übernimmt – falls Stats4Lox installiert ist – Protokoll,
  Host, Port und Datenbankname aus `config/plugins/stats4lox/stats4lox.json` (**ohne** Zugangsdaten),
- legt den Systembenutzer `influxdbmcp` an, setzt Berechtigungen, installiert
  `/etc/systemd/system/influxdbmcp.service`,
- aktiviert `proxy`, `proxy_http`, `headers`, installiert `/etc/apache2/conf-available/influxdbmcp.conf`, testet
  die Apache-Konfiguration (`apache2ctl configtest`) und nimmt die Änderung bei einem Fehler automatisch zurück,
- startet den Dienst (`postroot.sh`).

Das Installationsprotokoll zeigt alle Schritte mit `<OK>`, `<WARNING>`, `<ERROR>`.

## 3. Einrichten

Siehe [CONFIGURATION.md](CONFIGURATION.md). Kurz: *Datenbank* → Passwort, Zertifikat (Stats4Lox-Zertifikat
übernehmen), Verbindung testen, Speichern → *Dienst neu starten* → *Diagnose* → Berechtigungen prüfen →
*MCP & Zugriff* → Token erstellen.

## Update

**Automatisch über LoxBerry:** *System → Plugin-Verwaltung* → bei *InfluxDB MCP*  LoxBerry löscht dabei die Plugin-Ordner; `preupgrade.sh`
sichert deshalb vorher `config/plugins/influxdbmcp` (Einstellungen, Passwort, Token-Hashes, CA-Zertifikat,
`building.yaml`, `measurements.yaml`) und den Laufzeitstatus, `postinstall.sh` stellt sie wieder her. Das venv wird
neu aufgebaut. Der Dienst wird vor dem Update gestoppt und danach neu gestartet.

Empfehlung: vor jedem Update *Messwerte → Exportieren* und *Gebäude → Exportieren* ausführen und die Dateien
versionieren.

## Deinstallation

*Plugin-Verwaltung → Deinstallieren*. `uninstall/uninstall` entfernt

- den Dienst und die systemd-Unit (inkl. eventuellem Kompatibilitäts-Drop-in),
- die Apache-Konfiguration `influxdbmcp.conf` (mit Konfigurationstest vor dem Reload),
- den Systembenutzer `influxdbmcp`.

LoxBerry entfernt anschließend die Plugin-Ordner und die sudoers-Datei. **Nicht** verändert werden: InfluxDB,
dessen Daten und Benutzer (der Benutzer `mcp_readonly` bleibt bestehen – bei Bedarf manuell mit
`DROP USER mcp_readonly` löschen), Stats4Lox, Grafana. Die Apache-Module `proxy`/`proxy_http`/`headers` bleiben
aktiv, weil andere Dienste sie verwenden können.
