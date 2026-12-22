# Fehlerbehebung

Erste Schritte: *Diagnose* → alle Prüfungen ausführen und das Dienstprotokoll ansehen. Auf der Konsole
(Pfade für eine Standardinstallation von LoxBerry):

```bash
sudo systemctl status influxdbmcp.service
sudo journalctl -u influxdbmcp.service -n 100
tail -n 100 "$LBHOMEDIR/log/plugins/influxdbmcp/service.log"
curl -s http://127.0.0.1:8766/healthz        # {"status": "ok"}
```

## InfluxDB-Verbindung

| Symptom | Ursache | Lösung |
|---|---|---|
| „InfluxDB requires a login … no password is configured“ | Stats4Lox setzt `ping-auth-enabled = true`: auch `/ping` verlangt eine Anmeldung, es ist aber kein Passwort gespeichert | Passwort des Lesebenutzers eintragen. „Verbindung testen“ verwendet das eingegebene, sonst das gespeicherte Passwort |
| „InfluxDB rejected the login of user …“ | Benutzer/Passwort falsch oder Benutzer nicht angelegt | Passwort prüfen; als InfluxDB-Admin `SHOW USERS` ausführen und den Benutzer ggf. anlegen ([INSTALL.md](INSTALL.md)) |
| „TLS certificate verification failed“ | selbstsigniertes InfluxDB-Zertifikat unbekannt | *Datenbank → Stats4Lox-Zertifikat verwenden* oder CA hochladen |
| „TLS certificate does not match the configured host name“ mit Stats4Lox | Das Stats4Lox-Zertifikat enthält **keinen** Hostnamen (weder CN noch SAN) | *Stats4Lox-Zertifikat verwenden*, Hostnamenprüfung auf „Automatisch“: Das Zertifikat wird dann gepinnt (ab 0.1.2) |
| „TLS certificate does not match the configured host name“ | Host passt nicht zu CN/SAN | *Diagnose → TLS* zeigt die Namen im Zertifikat; einen davon als Host eintragen |
| „TLS handshake failed … plain HTTP“ | InfluxDB spricht HTTP | Protokoll auf HTTP stellen (nur im lokalen Netz) oder HTTPS in InfluxDB aktivieren |
| „Connection refused“ | InfluxDB läuft nicht / falscher Port | `systemctl status influxdb`, Port prüfen |
| „… has ADMIN privileges … refuses to operate“ | Admin-Benutzer konfiguriert oder InfluxDB-Authentifizierung deaktiviert | eigenen READ-Benutzer anlegen ([INSTALL.md](INSTALL.md)); `auth-enabled = true` in InfluxDB |
| „… has WRITE privilege …“ | Benutzer hat `ALL`/`WRITE` | `REVOKE ALL ON stats4lox FROM mcp_readonly` und `GRANT READ ON stats4lox TO mcp_readonly` |
| „Query exceeded the time limit“ | Zeitraum zu groß / Raspberry Pi ausgelastet | Zeitraum verkürzen, `get_aggregated_values` mit größerem Intervall, Timeout erhöhen |
| `truncated: true` | Zeilenlimit erreicht | Aggregation nutzen oder Limit (*Datenbank → Maximale Ergebniszeilen*) erhöhen |
| „Measurement … has several fields“ | Feld nicht angegeben | `field` angeben oder Metadaten mit Feld anlegen |
| Zeiten um 1–2 h verschoben | Zeitzone | *MCP & Zugriff → Zeitzone*; Eingaben ohne Offset gelten in dieser Zeitzone |

## MCP-Clients

| Symptom | Ursache | Lösung |
|---|---|---|
| HTTP 401 | Token fehlt, falsch oder widerrufen | neues Token erstellen; Header `Authorization: Bearer <token>` prüfen |
| HTTP 403 „HTTPS required“ | Aufruf über `http://` | `https://` verwenden |
| HTTP 403 ohne Text | Browser-Origin nicht erlaubt | Origin unter *MCP & Zugriff* eintragen (nur für Browser-Clients nötig) |
| HTTP 421 | Hostname/IP nicht in der Host-Allow-List (DNS-Rebinding-Schutz) | unter *Zusätzlich erlaubte Hostnamen* eintragen, Dienst neu starten |
| Zertifikatsfehler zur LoxBerry | LoxBerry-Zertifikat selbstsigniert | Zertifikat dem Client bekannt machen (`NODE_EXTRA_CA_CERTS`) |
| HTTP 502/503 | Dienst läuft nicht | Dienst starten, Protokoll prüfen |
| HTTP 404 unter `/plugins/influxdbmcp/mcp` | Apache-Konfiguration nicht aktiv | `ls /etc/apache2/conf-enabled/influxdbmcp.conf`; Plugin neu installieren; Installationslog auf `<ERROR>` prüfen |

## Dienst, Installation und Weboberfläche

| Symptom | Ursache | Lösung |
|---|---|---|
| Dienst startet nicht, `status=226/NAMESPACE` | Kernel/Container unterstützt Sandbox-Mounts nicht | wird bei der Installation automatisch erkannt (Kompatibilitätsprofil); sonst Plugin neu installieren |
| Dienst startet nicht, „Permission denied“ | LoxBerry hat Besitzrechte zurückgesetzt | Dienst neu starten (`fix-permissions.sh` läuft vor jedem Start) |
| Weboberfläche: „Python environment not found“ | venv fehlt (Installation abgebrochen) | Plugin neu installieren; Internetzugang prüfen |
| Weboberfläche: „Backend error“ | Python-Fehler | das Apache-/PHP-Fehlerlog der LoxBerry enthält die letzten Zeilen der Fehlermeldung |
| Installation: „Installing Python dependencies failed“ | kein Internet / PyPI nicht erreichbar / Architektur ohne Wheels | Netzwerk prüfen; nur aarch64/x86_64 werden unterstützt |
| Installationswarnung „HARDCODED PATH'S“ | Version 0.1.0 | auf ≥ 0.1.1 aktualisieren |
