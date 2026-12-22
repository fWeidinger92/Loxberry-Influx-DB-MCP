# Test auf der eigenen LoxBerry

Diese Anleitung ist für Ihre Zielinstallation (LoxBerry, Debian 13, ARM64, Python 3.13.5, InfluxDB 1.12.4,
Stats4Lox, HTTPS auf 8086, Datenbank `stats4lox`, Benutzer `mcp_readonly`). **Es wird nichts automatisch auf Ihrer
LoxBerry ausgeführt** – alle Schritte führen Sie selbst aus. Keiner der Schritte verändert InfluxDB-Daten.

## 0. Vorbereitung (empfohlen)

- LoxBerry-Backup bzw. SD-Karten-Image erstellen.
- Prüfen, dass der Benutzer `mcp_readonly` nur READ hat (als InfluxDB-Admin): `SHOW GRANTS FOR mcp_readonly`
  → genau `stats4lox | READ`.
- Paket bauen (auf dem Entwicklungsrechner): `python tools/build_plugin.py` → `dist/loxberry-plugin-influxdbmcp-0.1.0.zip`
  (SHA-256 in der `.sha256`-Datei).

## 1. Installation

1. *System → Plugin-Verwaltung* → ZIP installieren. Installationslog beobachten: keine `<ERROR>`-Zeilen; erwartet
   werden u. a. „Python environment ready“, „systemd unit installed (… user influxdbmcp …)“,
   „Apache reverse proxy enabled“.
2. Falls `<WARNING> Dedicated account cannot access …` erscheint, läuft der Dienst als `loxberry` (funktioniert,
   aber weniger isoliert) – bitte melden.
3. Falls „compatibility profile“ erscheint, ist die Mount-Isolation nicht verfügbar – bitte melden.

## 2. Einrichtung über die Weboberfläche

1. *Datenbank*: „Stats4Lox / InfluxDB erkennen“ → Werte prüfen (erwartet `https`, `localhost`, `8086`,
   `stats4lox`). Benutzer `mcp_readonly` + Passwort, „Stats4Lox-Zertifikat verwenden“, „Verbindung testen“ →
   „Verbindung erfolgreich“. Speichern → „Dienst jetzt neu starten“.
2. *Diagnose*: „Datenbankberechtigungen prüfen“ → vier grüne Haken (read, not_admin, other_databases, no_write).
   „TLS-Konfiguration prüfen“ → verifiziert, Zertifikatsnamen notieren.
3. *MCP & Zugriff*: Token „Test“ erstellen und kopieren. *Diagnose* → Token eintragen → „MCP-Verbindungstest“ →
   alle Prüfungen grün (Dienst lokal, Proxy erzwingt Token, initialize + 19 Tools).
4. *Übersicht*: Dienst `active / enabled`, InfluxDB verbunden, Anzahl Messreihen plausibel.
5. *Messwerte*: „Datenbank einlesen“ (Dauer notieren), Vorschläge stichprobenartig prüfen, einige als vermutet
   speichern, eine Reihe bearbeiten und bestätigen. Export YAML herunterladen.
6. *Gebäude*: Räume und Anlagen anlegen, speichern, exportieren.

## 3. Automatische Prüfung auf dem Gerät (nur lesend)

```bash
scp tests/loxberry/verify_installation.sh loxberry@loxberry:/tmp/
ssh loxberry@loxberry
sudo bash /tmp/verify_installation.sh 'imcp_…Token…'
```

Das Skript prüft Dienst, Benutzer, Sandbox (verborgene LoxBerry-Systemkonfiguration), Bindung an 127.0.0.1,
Dateirechte, Apache-Konfiguration, 401 ohne Token, HTTP-Ablehnung, Datenbankrechte, TLS und – mit Token – einen
vollständigen MCP-Aufruf inkl. Abweisung von `DROP DATABASE`. Ausgabe bitte bei Problemen mitschicken.

## 4. Client-Test

- VS Code: Konfiguration aus *MCP & Zugriff* in `.vscode/mcp.json`, Server starten, Token eingeben. Ggf.
  LoxBerry-Zertifikat dem Client bekannt machen (siehe [CONFIGURATION.md](CONFIGURATION.md)).
- Im Chat z. B.: „Welche Messreihen gibt es zur Heizung? Prüfe die Datenverfügbarkeit der Raumtemperaturen der
  letzten 7 Tage.“ Oder einen Prompt aus [PROMPTS.md](PROMPTS.md).
- Claude Code: `claude mcp add …` (siehe Konfiguration), dann `/mcp` → Status „connected“.

## 5. Update- und Deinstallationstest

1. Konfiguration ändern (Gebäude, Messwerte, Token), dann dasselbe ZIP erneut installieren (Update). Erwartung:
   Einstellungen, Passwort, Token, Gebäude und Metadaten unverändert; Token funktioniert weiter.
2. Deinstallation (optional, am Ende): Danach dürfen `/etc/systemd/system/influxdbmcp.service`,
   `/etc/apache2/conf-*/influxdbmcp.conf` und der Benutzer `influxdbmcp` nicht mehr existieren; Stats4Lox und
   Grafana funktionieren unverändert; `SHOW MEASUREMENTS` in InfluxDB unverändert.

## Tests, die nur auf einer echten LoxBerry möglich sind

| Test | Warum nicht lokal |
|---|---|
| Installation über den LoxBerry-Plugin-Installer (Hook-Reihenfolge, Rechte, Pfad-Mapping, `dpkg/apt`, sudoers) | Installer nur auf LoxBerry; lokal mit nachgebildetem Baum und Stubs getestet |
| systemd-Sandbox (`TemporaryFileSystem`, Benutzer `influxdbmcp`, Rechte unter `/opt/loxberry`) auf Debian 13/ARM64 | kein systemd/root in der Testumgebung; Unit nur mit `systemd-analyze verify` geprüft |
| Zusammenspiel mit dem LoxBerry-Apache (vhosts, HTTPS-Zertifikat, LoxBerry-Auth) | lokal mit eigenem Apache 2.4.66 und identischem Snippet getestet |
| Weboberfläche im echten LoxBerry-Layout (jQuery Mobile, Navigation, Sprache aus `general.json`) | lokal mit Stub-SDK getestet |
| Stats4Lox-Erkennung mit echten Dateien und echtem selbstsignierten Zertifikat | lokal mit nachgebildeten Dateien |
| Performance/Ressourcen auf dem Raspberry Pi mit Ihrer Datenmenge | keine Produktivdaten in Tests |
| ARM64-Laufzeit (Installation der aarch64-Wheels) | lokal nur Resolver-Prüfung der Wheels |
| VS Code / Claude Code gegen den echten Endpoint inkl. LoxBerry-Zertifikat | erfordert Ihr Netzwerk |
