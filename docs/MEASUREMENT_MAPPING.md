# Anleitung zur Messwertzuordnung

Rohdaten allein sagen einem KI-Agenten wenig: Ist `Wohnzimmer Stellwert` die tatsächliche Ventilstellung oder die
Anforderung des Raumreglers? In Prozent oder 0–1? Ändert sich der Wert periodisch oder nur bei Änderung? Das
semantische Modell beantwortet diese Fragen und wird über die MCP-Tools bereitgestellt.

## Stats4Lox-Datenstruktur (Annahmen, Stand Stats4Lox-NG 1.0.4)

- Datenbank `stats4lox`, Retention Policy `autogen` (optional Downsampling in weitere Policies).
- **Measurement** = in Stats4Lox konfigurierter Name der Statistik.
- **Felder** = Loxone-Ausgänge des Bausteins, z. B. `Default`, `Pos`, `Tr`, `tempActual`, `tempTarget`.
- **Tags** (falls vorhanden): `name`, `description`, `uuid`, `type` (Loxone-Bausteintyp), `category`, `room`,
  `msno`, `source` (`grabber` = periodische Abfrage, `mqttlive` = ereignisbasiert, `import` = historische
  Miniserver-Statistik).

Prüfen Sie die tatsächliche Struktur Ihrer Installation mit *Messwerte → Datenbank einlesen*.

## Ablauf

1. **Gebäude beschreiben** (*Gebäude*): Stockwerke, Räume (mit Aliassen wie den Loxone-Raumnamen), Anlagen
   (Wärmepumpe, Heizkreise, Puffer, Lüftung, PV, Batterie) und deren Zusammenhänge. Raum-Ids werden für die
   Zuordnung verwendet.
2. **Datenbank einlesen** (*Messwerte*): zeigt alle Measurement/Feld-Kombinationen, Typ, Tags, letzten Wert (30 Tage)
   und einen **Vorschlag** (kursiv, mit Begründung im Tooltip). Nicht zugeordnete Reihen sind hervorgehoben.
3. **Vorschläge übernehmen**: Reihen auswählen → „Vorschläge … speichern“. Sie werden als **vermutet**
   (`suspected`) gespeichert, nie als bestätigt.
4. **Prüfen und ergänzen** (*Bearbeiten*): Beispielwerte ansehen, Einheit, Wertebereich, Skalierungsfaktor,
   Zustandsbedeutungen (`0=geschlossen`, `1=offen`), erwartetes Intervall, Aufzeichnungsart, Raum, Anlage,
   Beziehungen und Hinweise pflegen.
5. **Bestätigen**: Status „bestätigt“ setzen (einzeln oder „Auswahl bestätigen“).
6. **Exportieren** (YAML/JSON) und versionieren.

## Felder einer Messreihe

| Feld | Bedeutung |
|---|---|
| `measurement`, `field`, `tags` | technische Identifikation; `tags` filtert eine bestimmte Serie (z. B. `source=grabber`) |
| `id` | eindeutige Kennung, Standard `measurement.field[tag=wert]`; Ziel von Beziehungen |
| `display_name`, `description` | Anzeigename und Beschreibung |
| `room`, `floor`, `system`, `category` | Raum-, Stockwerk-, Anlagen-Id aus der Gebäudebeschreibung; Kategorie |
| `unit`, `data_type`, `min_value`, `max_value`, `scale_factor` | Einheit, Typ, plausibler Bereich, Faktor (Rohwert × Faktor = Einheit) |
| `states` | Bedeutung einzelner Werte |
| `expected_interval`, `recording_mode` | z. B. `5m`; `periodic`, `event` oder `unknown` – beeinflusst Lückenerkennung und Zeitgewichtung |
| `semantic_type` | siehe unten |
| `relations` | Liste `{type, target, description}`, z. B. `controls_room_of`, `setpoint_of`, `measured_by` |
| `notes` | zusätzliche Hinweise |
| `mapping_status` | `confirmed` (von Ihnen geprüft), `suspected` (vermutet/automatisch), `unknown` |
| `source` | `manual`, `suggestion`, `import` |

## Semantische Typen (Auswahl)

| Typ | Bedeutung |
|---|---|
| `room_temperature` / `target_temperature` | Raum-Ist- / Solltemperatur |
| `heating_valve_position` | **tatsächliche** Ventilstellung (Rückmeldung des Stellantriebs) |
| `heating_valve_setpoint` | **angeforderte** Ventilstellung (Stellwert des Reglers) |
| `heating_demand` | Heizanforderung eines Raums/Kreises (keine Ventilstellung) |
| `heating_switch_output` | **binärer Schaltausgang** für einen thermischen Stellantrieb (an/aus) |
| `outside_temperature`, `flow_temperature`, `return_temperature`, `flow_target_temperature` | Außen-, Vorlauf-, Rücklauf-, Vorlaufsolltemperatur |
| `compressor_state`, `compressor_modulation`, `heat_pump_mode` | Wärmepumpe |
| `electrical_power`, `energy_consumption`, `grid_power`, `photovoltaic_power`, `battery_soc` | Energie |
| `humidity`, `co2`, `voc`, `window_state`, `presence` | Raumklima, Fenster, Präsenz |

Die vollständige Liste liefert die Resource `influxdbmcp://semantic-types` bzw. die Auswahlliste im Editor.

## Wie die Vorschläge entstehen

Regeln (`bin/influxdbmcp/semantic.py`) werten Measurement-Name, Feldname und Stats4Lox-Tags (`name`,
`description`, `type`, `category`, `room`, `source`) aus, deutsch und englisch (z. B. *Stellwert*, *Ventil … Ist*,
*Heizanforderung*, *Vorlauf*, *Verdichter*, *SoC*). Zusätzlich: Loxone-Ausgangsnamen (`tempActual`, `tempTarget`),
Bausteintypen (`IRoomControllerV2`, `Jalousie`, `Meter` …), Wertebereich 0–1 (binär) und `source`
(`mqttlive` → ereignisbasiert, `grabber` → periodisch). Jeder Vorschlag enthält Begründungen und eine grobe
Konfidenz. Vorschläge können falsch sein – deshalb der Status „vermutet“.

## Beispiel `measurements.yaml`

```yaml
version: 1
series:
  - measurement: Wohnzimmer Temperatur
    field: Default
    display_name: Raumtemperatur Wohnzimmer
    room: wohnzimmer
    system: hk1
    category: heating
    semantic_type: room_temperature
    unit: °C
    data_type: float
    expected_interval: 5m
    recording_mode: periodic
    mapping_status: confirmed
  - measurement: Wohnzimmer Stellwert
    field: Default
    semantic_type: heating_valve_setpoint
    unit: '%'
    min_value: 0
    max_value: 100
    recording_mode: event
    relations:
      - {type: controls_room_of, target: Wohnzimmer Temperatur.Default}
    mapping_status: suspected
```

Import (*Importieren*): JSON oder YAML, wahlweise zusammenführen (gleiche `id` wird ersetzt) oder ersetzen.
Ungültige Dateien (unbekannte Felder, falscher Status) werden mit Fehlermeldung abgewiesen.
