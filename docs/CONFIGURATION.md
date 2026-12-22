# Konfiguration

Alle Einstellungen werden über die Weboberfläche gepflegt (*LoxBerry → Plugins → InfluxDB MCP*). Gespeichert wird in
`/opt/loxberry/config/plugins/influxdbmcp/`. Änderungen an `settings.json` erfordern einen Neustart des Dienstes
(Schaltfläche erscheint nach dem Speichern). Token, `building.yaml` und `measurements.yaml` werden ohne Neustart
neu eingelesen.

## Dateien

| Datei | Inhalt | Rechte |
|---|---|---|
| `settings.json` | Verbindung, Limits, MCP-Optionen, Logging | 0640 `loxberry:influxdbmcp` |
| `secrets.json` | InfluxDB-Passwort | 0640 `loxberry:influxdbmcp` |
| `tokens.json` | SHA-256-Hashes der Zugriffstoken | 0640 |
| `ca.crt` | optionales CA-Zertifikat (PEM) | 0640 |
| `measurements.yaml` | semantische Messwert-Metadaten | 0640 |
| `building.yaml` | Gebäudebeschreibung | 0640 |

Laufzeitstatus (letzte Abfrage, Zähler, letzter Fehler): `/opt/loxberry/data/plugins/influxdbmcp/state/status.json`.
Dienstprotokoll: `/opt/loxberry/log/plugins/influxdbmcp/service.log` (rotiert, Standard 3 × 2 MB).

## Datenbank

| Einstellung | Standard | Hinweis |
|---|---|---|
| Protokoll | `https` | HTTP nur in abgeschotteten Netzen; die Diagnose warnt |
| Host | `localhost` | muss zum Zertifikat passen (Stats4Lox-Zertifikat: in der Regel `localhost`; *Diagnose → TLS* zeigt CN/SAN) |
| Port | `8086` | |
| Datenbank | `stats4lox` | Zugriffe auf andere Datenbanken werden blockiert |
| Benutzer / Passwort | `mcp_readonly` | nur READ-Recht; das Passwort wird nie an Clients oder die Weboberfläche zurückgegeben |
| Zertifikat prüfen | an | Abschalten nur zu Testzwecken (Warnung in UI und Log) |
| CA-Zertifikat | System | *Stats4Lox-Zertifikat verwenden* übernimmt `config/plugins/stats4lox/influxdb/influxdb-selfsigned.crt`; Upload eigener PEM-Dateien möglich (private Schlüssel werden abgewiesen). Ist eine CA gesetzt, wird **nur** ihr vertraut |
| Hostnamenprüfung | automatisch | `auto`: Hostname wird geprüft – außer das CA-Zertifikat ist ein einzelnes selbstsigniertes Zertifikat **ohne** CN/SAN (so erzeugt es Stats4Lox). Dann wird genau dieses Zertifikat gepinnt; die Kettenprüfung bleibt aktiv, nur der (unmögliche) Namensvergleich entfällt. `on`: immer prüfen. `off`: nur zusammen mit CA-Zertifikat erlaubt |
| Abfrage-Timeout | 30 s | client-seitig; siehe [SECURITY.md](SECURITY.md#ressourcenlimits) |
| Maximale Ergebniszeilen | 10 000 | darüber wird abgeschnitten (`truncated: true` + Hinweis) |
| Maximale Rohpunkte | 200 000 | für zeitgewichtete Auswertungen |
| Parallele Abfragen | 2 | schützt den Raspberry Pi |
| Erlaubte/gesperrte Messreihen | – | reguläre Ausdrücke (vollständiger Treffer), eine pro Zeile |
| Admin-/Schreibrechte verweigern | an | Abschalten nicht empfohlen |

## MCP & Zugriff

| Einstellung | Standard | Hinweis |
|---|---|---|
| Dienst aktivieren | an | aktiviert/deaktiviert die systemd-Unit |
| Öffentliche Basis-URL | Hostname | nur für die Anzeige/Client-Konfiguration, z. B. `https://loxberry.fritz.box` |
| Zusätzliche Hostnamen | – | Host-Header, unter denen der Endpoint erreichbar sein soll (Hostname, `.local`, IP-Adressen werden automatisch erlaubt) |
| Jeden Host akzeptieren | aus | deaktiviert den DNS-Rebinding-Schutz |
| Erlaubte Origins | – | nur für Browser-basierte Clients; native Clients senden keinen Origin |
| HTTPS erzwingen | an | Anfragen über `http://` werden mit 403 abgewiesen |
| Zeitzone | `Europe/Berlin` | Ausgabe- und Eingabezeiten ohne Offset, Tagesgrenzen bei Aggregation |
| Log-Level / Abfragen protokollieren | INFO / an | |

Der interne Port ist fest `8766` (in `settings.json` änderbar; danach ist eine Neuinstallation erforderlich, weil
die Apache-Konfiguration als root erzeugt wird).

### Token

Ein Token pro Client erstellen (Name z. B. „VS Code Laptop“). Das Token wird **nur einmal** angezeigt; gespeichert
wird nur sein Hash. Widerruf wirkt sofort, ohne Neustart. „Zuletzt verwendet“ wird vom Dienst protokolliert.

### VS Code / GitHub Copilot

`.vscode/mcp.json` (oder Benutzer-`mcp.json`), VS Code fragt das Token beim ersten Start ab und speichert es sicher:

```json
{
  "inputs": [
    {"type": "promptString", "id": "influxdbmcp-token", "description": "InfluxDB MCP token", "password": true}
  ],
  "servers": {
    "loxberry-influxdb": {
      "type": "http",
      "url": "https://loxberry/plugins/influxdbmcp/mcp",
      "headers": {"Authorization": "Bearer ${input:influxdbmcp-token}"}
    }
  }
}
```

### Claude Code

```bash
export INFLUXDBMCP_TOKEN='imcp_...'
claude mcp add --transport http loxberry-influxdb https://loxberry/plugins/influxdbmcp/mcp \
  --header "Authorization: Bearer $INFLUXDBMCP_TOKEN"
```

oder projektbezogen `.mcp.json` (Token aus der Umgebungsvariablen, nicht einchecken):

```json
{"mcpServers": {"loxberry-influxdb": {"type": "http", "url": "https://loxberry/plugins/influxdbmcp/mcp",
  "headers": {"Authorization": "Bearer ${INFLUXDBMCP_TOKEN}"}}}}
```

### Selbstsigniertes LoxBerry-Zertifikat

Node-basierte Clients (VS Code, Claude Code) vertrauen dem LoxBerry-Zertifikat nur, wenn es auf dem Client
bekannt ist: Zertifikat exportieren und z. B. `NODE_EXTRA_CA_CERTS=/pfad/loxberry.crt` setzen oder dem
Betriebssystem-Zertifikatsspeicher hinzufügen. Die Zertifikatsprüfung im Client **nicht** abschalten.

## Authentifizierung: Bearer-Token statt OAuth

Geprüft wurde auch standardkonformes MCP-OAuth (RFC 9728 Protected Resource Metadata). Für einen Ein-Personen-
Heimserver ohne vorhandenen Identity-Provider wäre ein eigener Autorisierungsserver nötig (zusätzliche
Angriffsfläche, eigene Krypto-/Sitzungsverwaltung). VS Code und Claude Code unterstützen statische
`Authorization`-Header vollständig. Deshalb: zufällige 256-Bit-Token (`secrets.token_urlsafe`), Hash-Speicherung,
Widerruf je Client, `401` mit `WWW-Authenticate: Bearer`. Siehe [ARCHITECTURE.md](ARCHITECTURE.md#entscheidungen).
