"""Deterministic synthetic test data in Stats4Lox style (no real building data).

Writes InfluxDB line protocol to stdout. Window: 2026-01-05T00:00:00Z .. 2026-01-12T00:00:00Z.
"""

from __future__ import annotations

import math
import sys
from datetime import UTC, datetime

T0 = int(datetime(2026, 1, 5, tzinfo=UTC).timestamp())
DAY = 86400


def esc(s: str) -> str:
    return s.replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")


def esc_measurement(s: str) -> str:
    return s.replace(" ", "\\ ").replace(",", "\\,")


def line(measurement: str, tags: dict[str, str], fields: dict[str, object], ts: int) -> str:
    tag_s = "".join(f",{esc(k)}={esc(v)}" for k, v in sorted(tags.items()))
    parts = []
    for k, v in fields.items():
        if isinstance(v, bool):
            parts.append(f"{esc(k)}={'true' if v else 'false'}")
        elif isinstance(v, int):
            parts.append(f"{esc(k)}={v}i")
        elif isinstance(v, float):
            parts.append(f"{esc(k)}={v!r}")
        else:
            parts.append(f'{esc(k)}="{v}"')
    return f"{esc_measurement(measurement)}{tag_s} {','.join(parts)} {ts}000000000"


def main() -> None:
    out = []
    base = {"source": "grabber", "msno": "1"}
    # Periodic room temperature every 5 minutes, 7 days, with a 6h outage on day 3.
    for i in range(7 * 288):
        ts = T0 + i * 300
        if T0 + 2 * DAY + 6 * 3600 <= ts < T0 + 2 * DAY + 12 * 3600:
            continue
        v = round(21.0 + 1.0 * math.sin(2 * math.pi * (ts - T0) / DAY), 3)
        out.append(line("Wohnzimmer Temperatur", {**base, "name": "Temperatur Wohnzimmer", "room": "Wohnzimmer",
                                                  "category": "Heizung", "type": "InfoOnlyAnalog"},
                        {"Default": v}, ts))
    # Event-based valve: 0 % for 20h, 100 % for 4h every day -> step mean 16.6667 %.
    # Many redundant samples during the 'on' phase bias the arithmetic mean.
    for d in range(7):
        out.append(line("Wohnzimmer Stellwert Ventil", {"source": "mqttlive", "room": "Wohnzimmer"},
                        {"Default": 0.0}, T0 + d * DAY))
        for k in range(40):
            out.append(line("Wohnzimmer Stellwert Ventil", {"source": "mqttlive", "room": "Wohnzimmer"},
                            {"Default": 100.0}, T0 + d * DAY + 20 * 3600 + k * 60))
    # Compressor: on 06:00-08:00 and 18:00-19:30 daily -> 3.5h on per day, 2 starts per day.
    for d in range(7):
        day = T0 + d * DAY
        for t, v in ((0, 0.0), (6 * 3600, 1.0), (8 * 3600, 0.0), (18 * 3600, 1.0), (19 * 3600 + 1800, 0.0)):
            out.append(line("Waermepumpe Verdichter", {"source": "mqttlive", "category": "Heizung"},
                            {"Default": v}, day + t))
    # Multi-field room controller (Loxone IRoomControllerV2 outputs).
    for i in range(7 * 24):
        ts = T0 + i * 3600
        out.append(line("Raumregler Bad", {**base, "room": "Bad", "type": "IRoomControllerV2"},
                        {"tempActual": round(22.5 + (i % 3) * 0.1, 2), "tempTarget": 23.0}, ts))
    # String field and an integer field.
    for d in range(7):
        out.append(line("Heizung Status", {"source": "grabber"}, {"Default": "Heizen" if d % 2 else "Standby"},
                        T0 + d * DAY))
        out.append(line("Zaehler Strom", {"source": "grabber", "type": "Meter"}, {"Default": 1000 + d * 12},
                        T0 + d * DAY))
    # Measurement name requiring quoting.
    out.append(line('Weird "Name", with=chars', {"source": "grabber"}, {"Default": 1.0}, T0))
    sys.stdout.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
