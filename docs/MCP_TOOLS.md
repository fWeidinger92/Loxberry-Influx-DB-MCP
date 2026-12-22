# MCP-Tools, Resources und Prompts

Endpoint: `https://<loxberry>/plugins/influxdbmcp/mcp` (Streamable HTTP, zustandslos, JSON-Antworten).
Alle Tools sind schreibgeschützt (`readOnlyHint: true`, `destructiveHint: false`, `openWorldHint: false`).
Antworten sind JSON-Text; Zeitstempel werden in der konfigurierten Zeitzone als ISO 8601 ausgegeben.

**Zeitangaben** (`start`, `end`): ISO 8601 (`2026-01-15`, `2026-01-15T06:00`, `2026-01-15T06:00:00Z`), relativ
(`-7d`, `now-24h`, `now-1h30m`; Einheiten s, m/min, h, d, w, mo=30d, y=365d) oder Anker (`today`, `yesterday`,
`start_of_week`, `start_of_month`, `start_of_year`). Ohne Offset gilt die konfigurierte Zeitzone.
`end` ist exklusiv. **Serien** werden als `{"measurement": "...", "field": "...", "tags": {"room": "Bad"}}`
angegeben; `field` ist optional, wenn die Messreihe nur ein Feld, ein dokumentiertes Feld oder `Default` hat.

## Datenbankstruktur

| Tool | Zweck | Wichtige Parameter |
|---|---|---|
| `list_measurements` | Alle Messreihen (paginiert) mit Zuordnungsstatus `confirmed`/`suspected`/`unknown`/`unmapped` | `search`, `mapping_status`, `limit`, `offset` |
| `describe_measurement` | Felder mit Typ, erster/letzter Zeitstempel, letzter Wert, Tag-Keys, Beispiel-Tag-Werte, Serienanzahl, Semantik | `measurement` |
| `get_database_schema` | Retention Policies und je Messreihe Felder, Tags, Semantik (paginiert) | `search`, `limit`, `offset` |
| `list_field_keys` | Felder und Datentypen (eine oder alle Messreihen) | `measurement?` |
| `list_tag_keys` | Tag-Keys (eine oder alle Messreihen) | `measurement?` |
| `list_tag_values` | Werte eines Tags mit Anzahl betroffener Messreihen | `tag_key`, `measurement?`, `limit` |
| `get_data_availability` | Abdeckung, leere Zeiträume, Lücken (Schwelle konfigurierbar), Abtastintervall, Regelmäßigkeit (periodisch vs. ereignisbasiert) und Interpretationshinweis | `measurement`, `field?`, `start` (Std. -7d), `end`, `interval`, `gap_threshold`, `tags` |

## Messwerte und Zeitreihen

| Tool | Zweck | Wichtige Parameter |
|---|---|---|
| `get_latest_values` | Letzter Wert, Zeitstempel, Alter (veraltete Sensoren), Zustandsbezeichnung | `measurements` **oder** `room`/`semantic_type`, `field`, `lookback` (Std. 30d) |
| `get_time_series` | Rohpunkte (begrenzt, `truncated`-Hinweis) | `measurement`, `field`, `start` (Std. -24h), `end`, `limit`, `order`, `group_by_tags`, `tags` |
| `get_aggregated_values` | Serverseitige Aggregation je Zeitintervall; Buckets ≥ 1 h in lokaler Zeitzone | `interval` (Std. 1h), `aggregations`: `mean, median, min, max, count, sum, stddev, first, last, spread, mode, pNN, integral_hours, integral_seconds, time_weighted_mean, state_durations`; `fill`: `none, null, previous, linear, 0`; `group_by_tags` |
| `get_statistics` | Für bis zu 20 Serien: Anzahl, Min/Max mit Zeitpunkt, Mittelwert, Median, Standardabweichung, Spannweite, erster/letzter Wert, **zeitgewichteter Mittelwert** mit Abdeckung, **Zustandsdauern** bei diskreten Signalen, optionale Perzentile | `series`, `start`, `end`, `time_weighted`, `method` (`step`/`linear`/`auto`), `max_gap`, `percentiles` |
| `get_state_durations` | Dauer je Zustand, Eintritte (z. B. Verdichterstarts), längste Dauer, Wechsel | `measurement`, `field`, `start`, `end`, `max_gap`, `tags` |
| `compare_periods` | Statistik derselben Serien in 2–6 Zeiträumen mit absoluter/prozentualer Änderung zur ersten Periode | `series`, `periods: [{label, start, end}]` |
| `query_influxql` | Validierte, freie Leseabfrage (nur eine `SELECT`- oder erlaubte `SHOW`-Anweisung, nur diese Datenbank) | `query`, `max_rows` |

### Zeitgewichtung und unregelmäßige Daten

- `step` (Sample-and-Hold): Jeder Wert gilt bis zum nächsten Punkt. Der letzte Wert **vor** `start` wird
  berücksichtigt, damit der Zustand am Beginn bekannt ist (`state_at_start_known`). Standard für Loxone-Daten.
- `linear`: Trapezregel zwischen Punkten (für kontinuierliche, periodisch abgetastete Analogwerte).
- `auto`: `linear` nur bei dokumentiert periodischen Temperatur-/Feuchte-/CO2-Reihen, sonst `step`.
- `max_gap`: Werte werden höchstens so lange gehalten; längere Lücken zählen als `unknown_seconds`. Standard bei
  dokumentiert periodischen Reihen: 3 × `expected_interval`.
- Der arithmetische `mean` wird zusätzlich ausgegeben, aber mit Hinweis auf die Verzerrung.
- Sehr viele Rohpunkte (> „Maximale Rohpunkte“): Näherung über `INTEGRAL()` mit Hinweis.

## Semantik

| Tool | Zweck |
|---|---|
| `get_house_context` | Gebäude, Stockwerke, Räume, Anlagen, Zusammenhänge, Dokumentationsstand der Messwerte |
| `get_room_context` | Raumdetails, Stockwerk, versorgende Anlagen, alle Messreihen des Raums (Id, Name oder Alias) |
| `get_measurement_description` | Bedeutung, Einheit, Datentyp, Wertebereich, Skalierung, Zustände, Aufzeichnungsart, semantischer Typ (mit Erklärung), Beziehungen, Status; plus Raum- und Anlagendetails |
| `get_measurements_by_category` | Filter nach Kategorie, semantischem Typ, Raum, Anlage, Status; liefert verfügbare Kategorien/Typen |
| `get_related_measurements` | explizite Beziehungen (beide Richtungen) und implizite (gleicher Raum, gleiche Anlage) |

## Resources

| URI | Inhalt |
|---|---|
| `influxdbmcp://building` | wie `get_house_context` |
| `influxdbmcp://rooms/{room}` | wie `get_room_context` |
| `influxdbmcp://catalog` | alle dokumentierten Messreihen |
| `influxdbmcp://semantic-types` | Liste der semantischen Typen mit Bedeutung |
| `influxdbmcp://guide` | Nutzungsleitfaden (auch als Server-`instructions`) |

## Prompts

`building_analysis`, `heating_optimization`, `room_valve_analysis` (`room`, `period`), `heat_pump_analysis`,
`energy_optimization`, `indoor_climate_analysis`, `weekly_monitoring` – Volltext in [PROMPTS.md](PROMPTS.md).

## Fehler und Limits

Fehler werden als Tool-Ergebnis mit `isError: true` und verständlicher Meldung zurückgegeben (z. B. unbekanntes
Feld mit Liste der vorhandenen Felder, abgewiesene Abfrage mit Grund, Timeout mit Empfehlung). Abgeschnittene
Ergebnisse tragen `truncated: true` und einen `hint`.
