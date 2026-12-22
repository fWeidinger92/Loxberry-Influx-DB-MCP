# Sicherheit

## Schutzziele

1. Kein MCP-Client kann Daten verändern, Smart-Home-Geräte steuern, Befehle ausführen oder andere Systeme erreichen.
2. Nur autorisierte Clients erhalten Lesezugriff, und nur auf die konfigurierte Datenbank.
3. Zugangsdaten gelangen nie an Clients oder in Logs.
4. Die LoxBerry und vorhandene Dienste (InfluxDB, Stats4Lox, Grafana, Apache) werden nicht beeinträchtigt.

## Read-only in mehreren unabhängigen Schichten

| Schicht | Mechanismus | Test |
|---|---|---|
| Tool-Design | Es gibt kein Tool zum Schreiben/Steuern; alle Tools sind als `readOnlyHint` annotiert. Keine Verbindung zum Miniserver, keine Shell | `test_server_http.py` |
| Abfragebau | Identifier/Strings ausschließlich über `quote_ident`/`quote_string`, Zeiten und Dauern validiert und normalisiert | `test_influxql.py`, `test_timeutil.py` |
| InfluxQL-Validator | eigener Tokenizer (Strings, Identifier, Regex, Division korrekt unterschieden); genau **eine** Anweisung; nur `SELECT` und erlaubte `SHOW`-Varianten; verbotene Schlüsselwörter überall (`INTO`, `DROP`, `DELETE`, `INSERT`, `CREATE`, `ALTER`, `GRANT`, `REVOKE`, `KILL`, `SET`, …); Kommentare verboten; `ON <db>` und `db.rp.measurement` nur für die konfigurierte Datenbank; Measurement-Allow/Deny-Listen (Regex in `FROM` dann verboten), Unterabfragen werden mitgeprüft | 79 Validator-Tests |
| Datenbankrechte | Dienst prüft vor jeder Nutzung: `SHOW USERS` muss scheitern (kein Admin) **und** eine **leere** Schreibanfrage muss mit 403 abgewiesen werden (kein WRITE). Sonst verweigert der Dienst jede Abfrage | Integrationstests mit echten Admin-/Writer-/Reader-Benutzern |
| InfluxDB | READ-Recht nur auf `stats4lox` | Integrationstest: `DROP`, `SELECT INTO`, `CREATE`, `DELETE` und Fremd-DB-Zugriffe am Validator vorbei → von InfluxDB abgewiesen |

Hinweis: `GET /query` wird verwendet, ist aber **keine** Sicherheitsgrenze – InfluxDB 1.12.4 führt schreibende
Anweisungen über GET mit einer Deprecation-Warnung aus (im Test nachgewiesen).

Die leere Schreibanfrage (`POST /write` ohne Inhalt) ist die einzige POST-Anfrage an InfluxDB. Sie kann keine Daten
schreiben, auch wenn der Benutzer Schreibrechte hätte (getestet: 204 ohne Datenänderung bzw. 403).

## Authentifizierung und Transport

- Bearer-Token, 256 Bit Zufall (`secrets.token_urlsafe(32)`), Präfix `imcp_`. Gespeichert wird nur `SHA-256(token)`;
  Vergleich mit `hmac.compare_digest`. Ein schneller Hash ist ausreichend, da Token nicht erratbar sind.
- Jede Anfrage außer `/healthz` benötigt ein gültiges Token, sonst `401` + `WWW-Authenticate: Bearer`.
  Fehlversuche werden (rate-begrenzt) protokolliert.
- Widerruf einzelner oder aller Token wirkt sofort (Datei-Neuladen bei Änderung).
- HTTPS-Pflicht: Apache setzt `X-InfluxDBMCP-Scheme` anhand der tatsächlichen Verbindung und überschreibt
  Client-Werte; ohne `https` antwortet der Dienst mit 403 (End-to-End-Test inkl. Spoofing-Versuch).
- DNS-Rebinding/Origin: Host-Header muss in der Allow-List stehen (Hostname, `.local`, FQDN, lokale IPs, eigene
  Einträge) → sonst `421`; ein vorhandener `Origin`-Header muss explizit erlaubt sein → sonst `403`.
- Der Dienst bindet nur an `127.0.0.1`. Keine Token-Weitergabe an InfluxDB (eigene Zugangsdaten).
- InfluxDB-Verbindung: HTTPS mit Zertifikatsprüfung (Hostname + Kette). Bei gesetzter CA wird ausschließlich dieser
  CA vertraut. Das Stats4Lox-Zertifikat enthält keinen Hostnamen (Subject nur `C/ST/L/O`); in diesem Fall wird es gepinnt:
  Nur ein Server mit genau diesem Zertifikat und dem zugehörigen privaten Schlüssel wird akzeptiert (getestet: ein
  Zertifikat mit identischem Subject, aber anderem Schlüssel wird abgewiesen). Der Hostnamenvergleich entfällt nur dann. Keine Proxy-Umgebungsvariablen (`trust_env=False`), keine Redirects. Der Dienst verbindet sich nur
  mit dem konfigurierten Host – Clients können keine Ziele angeben.

## Ressourcenlimits

- Abfrage-Timeout (Standard 30 s) über das gesamte Streaming; bei Überschreitung wird die HTTP-Verbindung
  geschlossen. **Einschränkung:** Ein client-seitiger Abbruch garantiert nicht, dass InfluxDB die Abfrage sofort
  beendet (`KILL QUERY` erfordert Admin-Rechte). Für harte Grenzen empfiehlt sich in der InfluxDB-Konfiguration
  `[coordinator] query-timeout`, `max-select-point`, `max-select-series` – das Plugin verändert die
  InfluxDB-Konfiguration bewusst nicht.
- Ergebniszeilen begrenzt (chunked Streaming, Abbruch nach dem Limit), Rohpunkte für Zeitgewichtung begrenzt,
  maximal 5 000 Buckets, 20 Serien pro Aufruf, 2 parallele Abfragen, Anfragekörper ≤ 1 MB, Abfragetext ≤ 8 000 Zeichen,
  maximaler Zeitraum konfigurierbar.
- systemd: `MemoryMax=300M`, `TasksMax=64`.

## Zugangsdaten und Dateien

- Passwort in `secrets.json` (0640, Gruppe `influxdbmcp`), nie in Antworten der Weboberfläche oder an MCP-Clients.
  Eine Verschlüsselung mit einem Schlüssel auf demselben Gerät würde keinen echten Schutz bieten; der Schutz
  erfolgt über Dateirechte und den eigenen Dienstbenutzer.
- Logs: Autorisierungs-Header werden nie protokolliert; zusätzlich entfernt ein Redaktionsfilter alles, was wie
  Token oder Passwort aussieht. Ende-zu-Ende-Test prüft, dass weder Token noch Passwort in Logs landen.
- CA-Upload weist Dateien mit privaten Schlüsseln ab.

## Weboberfläche

- Geschützt durch die LoxBerry-Anmeldung (`htmlauth`).
- `ajax.php`: nur POST, `Content-Type: application/json`, eigener Header `X-Requested-With: influxdbmcp`,
  `Origin` muss (falls vorhanden) zum Host passen → schützt ohne Sitzungen gegen CSRF. Feste Befehlsliste,
  Aufruf per `proc_open` mit Argument-Array (keine Shell).
- Alle dynamischen Inhalte werden als Textknoten eingefügt (kein `innerHTML`) → keine XSS über Measurement-Namen.
- `sudoers` erlaubt dem LoxBerry-Benutzer nur `systemctl start|stop|restart|enable --now|disable --now
  influxdbmcp.service`.

## systemd-Sandbox

`NoNewPrivileges`, leere Capabilities, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`,
Kernel-/Cgroup-/Clock-Schutz, `RestrictNamespaces`, `SystemCallFilter=@system-service` (ohne privilegierte, Mount-,
Debug-Aufrufe), `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK`, `ProtectProc=invisible` und
`TemporaryFileSystem` über `config`, `data` und `log` von LoxBerry, sodass nur die eigenen Plugin-Ordner sichtbar
sind. Fällt der Start mit einem Namespace-Fehler aus, installiert `postroot.sh` automatisch ein
Kompatibilitätsprofil (nur die Mount-Isolation wird gelockert).

## Bekannte Grenzen / Restrisiken

- Wer ein gültiges Token besitzt, kann alle (erlaubten) Messreihen lesen – Token wie Passwörter behandeln.
- Ein KI-Agent erhält Gebäudedaten; prüfen Sie, welchem Anbieter Ihr MCP-Client Daten übermittelt.
- Die Plugin-Installation läuft teilweise als root (LoxBerry-Konzept). Die Skripte verändern nur eigene Dateien,
  die eigene Apache-Konfiguration, drei Apache-Module (aktivieren), die eigene systemd-Unit und den eigenen Benutzer.
- LoxBerry setzt bei manchen Wartungsfunktionen Besitzrechte zurück; `fix-permissions.sh` korrigiert sie bei jedem
  Dienststart.
