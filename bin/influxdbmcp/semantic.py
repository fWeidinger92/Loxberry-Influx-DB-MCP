"""Semantic data model: measurement metadata and building description.

Stored separately from InfluxDB in versionable YAML files in the config directory.
Automatic suggestions are never stored as ``confirmed``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .config import atomic_write, config_dir

MappingStatus = Literal["confirmed", "suspected", "unknown"]
RecordingMode = Literal["periodic", "event", "unknown"]
DataType = Literal["float", "integer", "boolean", "string", "unknown"]

SEMANTIC_TYPES: dict[str, str] = {
    "room_temperature": "Measured room air temperature (actual value)",
    "target_temperature": "Room temperature set point (target value of the room controller)",
    "heating_valve_position": "ACTUAL heating valve position / actuator feedback (%)",
    "heating_valve_setpoint": "REQUESTED valve position / actuator command sent by the controller (%)",
    "heating_demand": "Heating demand / heating request of a room or circuit (analog or boolean, not a valve position)",
    "heating_switch_output": "Binary switching output for a heating actuator (on/off, e.g. thermal actuator relay)",
    "cooling_demand": "Cooling demand / request",
    "outside_temperature": "Outdoor air temperature",
    "flow_temperature": "Heating flow (supply) temperature",
    "return_temperature": "Heating return temperature",
    "flow_target_temperature": "Flow temperature set point (heating curve output)",
    "dhw_temperature": "Domestic hot water storage temperature",
    "buffer_temperature": "Buffer storage temperature",
    "compressor_state": "Heat pump compressor on/off state",
    "compressor_modulation": "Heat pump compressor modulation / frequency (%)",
    "heat_pump_mode": "Heat pump operating mode (heating, DHW, defrost, off ...)",
    "heat_output": "Thermal power output (kW)",
    "heat_energy": "Thermal energy (kWh, counter)",
    "electrical_power": "Electrical power (W/kW)",
    "energy_consumption": "Electrical energy consumption (kWh, counter or per interval)",
    "energy_feed_in": "Energy fed into the grid",
    "grid_power": "Grid import/export power",
    "photovoltaic_power": "Photovoltaic generation power",
    "photovoltaic_energy": "Photovoltaic generated energy",
    "battery_soc": "Battery state of charge (%)",
    "battery_power": "Battery charge/discharge power",
    "humidity": "Relative humidity (%)",
    "co2": "CO2 concentration (ppm)",
    "voc": "Volatile organic compounds / air quality index",
    "window_state": "Window/door contact state (open/closed/tilted)",
    "presence": "Presence / motion",
    "shading_position": "Blind / shading position (%)",
    "ventilation_level": "Ventilation unit fan stage / flow level",
    "brightness": "Illuminance (lux)",
    "wind_speed": "Wind speed",
    "rain": "Rain sensor / precipitation",
    "solar_radiation": "Global solar radiation",
    "pump_state": "Circulation pump state",
    "mixer_position": "Mixing valve position",
    "operating_mode": "Generic operating mode",
    "status": "Generic status / fault indicator",
    "other": "Other / not classified",
}

CATEGORIES = ["heating", "cooling", "heat_pump", "hot_water", "ventilation", "climate", "energy",
              "photovoltaic", "battery", "weather", "shading", "lighting", "security", "other"]


class Relation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(description="e.g. setpoint_of, controls, measured_by, feeds, same_room, part_of")
    target: str = Field(description="id of the related series or system")
    description: str = ""


class SeriesMeta(BaseModel):
    """Metadata for one time series (measurement + field + optional tag filter)."""

    model_config = ConfigDict(extra="forbid")

    id: str = ""
    measurement: str
    field: str = ""
    tags: dict[str, str] = Field(default_factory=dict)
    display_name: str = ""
    description: str = ""
    room: str = ""
    floor: str = ""
    system: str = ""
    category: str = ""
    unit: str = ""
    data_type: DataType = "unknown"
    min_value: float | None = None
    max_value: float | None = None
    scale_factor: float | None = None
    states: dict[str, str] = Field(default_factory=dict)
    expected_interval: str = ""
    recording_mode: RecordingMode = "unknown"
    semantic_type: str = ""
    relations: list[Relation] = Field(default_factory=list)
    notes: str = ""
    mapping_status: MappingStatus = "unknown"
    source: Literal["manual", "suggestion", "import"] = "manual"

    @field_validator("states", mode="before")
    @classmethod
    def _states(cls, v: Any) -> Any:
        if v is None or v == []:
            return {}
        if isinstance(v, dict):
            return {str(k): str(val) for k, val in v.items()}
        return v

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v: Any) -> Any:
        if v is None or v == []:
            return {}
        if isinstance(v, dict):
            return {str(k): str(val) for k, val in v.items()}
        return v

    def key(self) -> str:
        return series_key(self.measurement, self.field, self.tags)

    def model_post_init(self, _ctx: Any) -> None:
        if not self.id:
            self.id = self.key()


def series_key(measurement: str, field: str = "", tags: dict[str, str] | None = None) -> str:
    key = measurement + ("." + field if field else "")
    if tags:
        key += "[" + ",".join(f"{k}={v}" for k, v in sorted(tags.items())) + "]"
    return key


class MeasurementCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = 1
    series: list[SeriesMeta] = Field(default_factory=list)

    def find(self, measurement: str, field: str | None = None) -> list[SeriesMeta]:
        return [s for s in self.series if s.measurement == measurement and (field is None or s.field in ("", field))]

    def get(self, series_id: str) -> SeriesMeta | None:
        for s in self.series:
            if s.id == series_id:
                return s
        return None

    def upsert(self, meta: SeriesMeta) -> None:
        for i, s in enumerate(self.series):
            if s.id == meta.id:
                self.series[i] = meta
                return
        self.series.append(meta)

    def remove(self, series_id: str) -> bool:
        before = len(self.series)
        self.series = [s for s in self.series if s.id != series_id]
        return len(self.series) != before


class Floor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    level: int | None = None
    notes: str = ""


class Room(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    floor: str = ""
    area_m2: float | None = None
    volume_m3: float | None = None
    usage: str = ""
    heating: str = Field(default="", description="e.g. floor heating, radiator, none")
    target_temperature: float | None = None
    orientation: str = ""
    aliases: list[str] = Field(default_factory=list, description="alternative names, e.g. Loxone room names")
    notes: str = ""


class System(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    type: str = Field(default="other", description="heat_pump, heating_circuit, buffer_storage, hot_water, "
                      "ventilation, photovoltaic, battery, boiler, solar_thermal, meter, other")
    manufacturer: str = ""
    model: str = ""
    rooms: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""

    @field_validator("parameters", mode="before")
    @classmethod
    def _params(cls, v: Any) -> Any:
        return {} if v is None or v == [] else v


class SystemRelation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    target: str
    type: str = Field(default="feeds", description="feeds, supplies, controls, part_of, charges, ...")
    description: str = ""


class BuildingInfo(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str = ""
    type: str = ""
    construction: str = ""
    year_built: int | None = None
    renovation: str = ""
    heated_area_m2: float | None = None
    insulation_standard: str = ""
    location: str = ""
    climate_notes: str = ""
    heating_summary: str = ""
    hot_water: str = ""
    ventilation: str = ""
    photovoltaic: str = ""
    battery: str = ""
    special_features: str = ""
    notes: str = ""


class Building(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = 1
    building: BuildingInfo = Field(default_factory=BuildingInfo)
    floors: list[Floor] = Field(default_factory=list)
    rooms: list[Room] = Field(default_factory=list)
    systems: list[System] = Field(default_factory=list)
    relations: list[SystemRelation] = Field(default_factory=list)

    def find_room(self, name_or_id: str) -> Room | None:
        needle = _norm(name_or_id)
        for r in self.rooms:
            if _norm(r.id) == needle or _norm(r.name) == needle or needle in (_norm(a) for a in r.aliases):
                return r
        return None


def _norm(s: str) -> str:
    s = s.lower().strip()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "", s)


# ---------------------------------------------------------------- persistence

def _load_yaml(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    return yaml.safe_load(text) or {}


def load_catalog(path: Path | None = None) -> MeasurementCatalog:
    return MeasurementCatalog.model_validate(_load_yaml(path or config_dir() / "measurements.yaml"))


def save_catalog(cat: MeasurementCatalog, path: Path | None = None) -> None:
    atomic_write(path or config_dir() / "measurements.yaml", dump_yaml(_dump(cat)), mode=0o640)


def load_building(path: Path | None = None) -> Building:
    return Building.model_validate(_load_yaml(path or config_dir() / "building.yaml"))


def save_building(b: Building, path: Path | None = None) -> None:
    atomic_write(path or config_dir() / "building.yaml", dump_yaml(_dump(b)), mode=0o640)


def _dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json", exclude_defaults=False)


def dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120)


def parse_document(text: str, fmt: str = "auto") -> Any:
    """Parse JSON or YAML import data (safe loader only)."""
    if len(text) > 5_000_000:
        raise ValueError("Import file too large")
    if fmt == "json" or (fmt == "auto" and text.lstrip().startswith(("{", "["))):
        return json.loads(text)
    return yaml.safe_load(text)


def export_document(model: BaseModel, fmt: str = "yaml") -> str:
    data = _dump(model)
    if fmt == "json":
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    return dump_yaml(data)


def import_catalog(text: str, fmt: str = "auto", merge: bool = True,
                   existing: MeasurementCatalog | None = None) -> MeasurementCatalog:
    data = parse_document(text, fmt)
    if isinstance(data, list):
        data = {"series": data}
    try:
        incoming = MeasurementCatalog.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Invalid measurement metadata: {exc}") from exc
    if not merge or existing is None:
        return incoming
    result = existing.model_copy(deep=True)
    for s in incoming.series:
        result.upsert(s)
    return result


def import_building(text: str, fmt: str = "auto") -> Building:
    try:
        return Building.model_validate(parse_document(text, fmt))
    except ValidationError as exc:
        raise ValueError(f"Invalid building description: {exc}") from exc


# ---------------------------------------------------------------- suggestions

# (semantic_type, category, unit, regex on combined text) - evaluated in order.
# Text is the normalized combination of measurement, field, and Stats4Lox tags (name,
# description, type, category). Order matters: specific rules first.
_RULES: list[tuple[str, str, str, str]] = [
    ("heating_valve_setpoint", "heating", "%",
     r"(stellwert|ventil.*(soll|anford|request|command|vorgabe))|((soll|request|command).*ventil)|valve.*(target|setpoint|command)"),
    ("heating_valve_position", "heating", "%", r"(ventil|valve|stellantrieb|actuator).*(ist|actual|pos|position|feedback|rueckmeld)|\bpos\b.*ventil"),
    ("heating_switch_output", "heating", "", r"(heizausgang|heizen.*ausgang|stellantrieb|heating.*output|\bqh\b|thermischer?antrieb)"),
    ("heating_demand", "heating", "", r"(heizanforderung|heatingdemand|heizbedarf|heating.*(demand|request)|anforderung.*heiz)"),
    ("cooling_demand", "cooling", "", r"(kuehlanforderung|coolingdemand|cooling.*(demand|request))"),
    ("flow_target_temperature", "heating", "°C", r"(vorlauf.*soll|soll.*vorlauf|flow.*(target|setpoint)|heizkurve)"),
    ("flow_temperature", "heating", "°C", r"(vorlauf|flowtemp|flow.*temp|supply.*temp)"),
    ("return_temperature", "heating", "°C", r"(ruecklauf|return.*temp)"),
    ("dhw_temperature", "hot_water", "°C", r"(warmwasser|brauchwasser|trinkwasser|\bww\b|dhw|hotwater|boiler.*temp)"),
    ("buffer_temperature", "heating", "°C", r"(puffer|buffer)"),
    ("outside_temperature", "weather", "°C", r"(aussen|outdoor|outside|ausen)temp|aussentemperatur|temp.*(aussen|outdoor|outside)"),
    ("target_temperature", "heating", "°C", r"(solltemp|temp.*soll|target.*temp|temptarget|setpoint|komforttemp)"),
    ("compressor_state", "heat_pump", "", r"(verdichter|kompressor|compressor)(?!.*(modul|freq|leistung))"),
    ("compressor_modulation", "heat_pump", "%", r"(verdichter|kompressor|compressor).*(modul|freq|drehzahl)"),
    ("heat_pump_mode", "heat_pump", "", r"(waermepumpe|heatpump|wp).*(modus|mode|betriebsart|status)"),
    ("battery_soc", "battery", "%", r"(\bsoc\b|ladezustand|stateofcharge|batterie.*(%|prozent|level))"),
    ("battery_power", "battery", "W", r"(batterie|battery|akku).*(leistung|power|lade)"),
    ("photovoltaic_power", "photovoltaic", "W", r"(\bpv\b|photovoltaik|photovoltaic|solar|wechselrichter|inverter).*(leistung|power|erzeug|ertrag)?"),
    ("grid_power", "energy", "W", r"(netz|grid).*(bezug|einspeis|leistung|power)"),
    ("energy_consumption", "energy", "kWh", r"(energie|energy|verbrauch|zaehler|meter|kwh|consumption)"),
    ("electrical_power", "energy", "W", r"(leistung|power|watt|\bkw\b)"),
    ("co2", "climate", "ppm", r"(co2|kohlendioxid|carbon)"),
    ("voc", "climate", "", r"(voc|luftqualitaet|airquality)"),
    ("humidity", "climate", "%", r"(feuchte|feuchtigkeit|humid|\brh\b)"),
    ("window_state", "security", "", r"(fenster|window|tuer|door|kontakt|contact)"),
    ("shading_position", "shading", "%", r"(jalousie|rollladen|raffstore|beschattung|shading|blind|markise)"),
    ("ventilation_level", "ventilation", "", r"(lueftung|ventilation|kwl|luefter|fan)"),
    ("presence", "security", "", r"(praesenz|presence|bewegung|motion)"),
    ("brightness", "weather", "lx", r"(helligkeit|brightness|lux)"),
    ("wind_speed", "weather", "km/h", r"(wind)"),
    ("rain", "weather", "", r"(regen|rain|niederschlag)"),
    ("solar_radiation", "weather", "W/m²", r"(strahlung|radiation|globalstrahlung)"),
    ("pump_state", "heating", "", r"(pumpe|pump)"),
    ("mixer_position", "heating", "%", r"(mischer|mixer)"),
    ("room_temperature", "heating", "°C", r"(raumtemp|temp.*(ist|actual)|tempactual|temperatur|temperature|\btemp\b)"),
]

_LOXONE_TYPE_HINTS = {
    "iroomcontroller": ("heating", None),
    "iroomcontrollerv2": ("heating", None),
    "jalousie": ("shading", "shading_position"),
    "centraljalousie": ("shading", "shading_position"),
    "meter": ("energy", None),
    "energymanager2": ("energy", None),
    "presencedetector": ("security", "presence"),
    "ventilation": ("ventilation", None),
    "heatmixer": ("heating", "mixer_position"),
    "climatecontroller": ("heating", None),
}

# Typical Loxone room controller output names exported by Stats4Lox (field names).
_LOXONE_FIELD_HINTS = {
    "tempactual": "room_temperature",
    "temptarget": "target_temperature",
    "tr": "room_temperature",
    "humidityactual": "humidity",
    "co2": "co2",
}


def _text_norm(s: str) -> str:
    s = s.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[_\-./]+", " ", s)


def suggest_for_series(
    measurement: str,
    field: str,
    field_type: str = "",
    tags: dict[str, list[str]] | None = None,
    sample: dict[str, Any] | None = None,
    building: Building | None = None,
) -> dict[str, Any]:
    """Heuristic mapping suggestion for one series. Never returns ``confirmed``."""
    tags = tags or {}
    tag_text = " ".join(v[0] for k, v in tags.items() if v and k in ("name", "description", "type", "category"))
    text = _text_norm(f"{measurement} {field} {tag_text}")
    compact = text.replace(" ", "")
    reasons: list[str] = []
    sem = ""
    category = ""
    unit = ""

    fhint = _LOXONE_FIELD_HINTS.get(field.lower())
    if fhint:
        sem = fhint
        reasons.append(f"Loxone output name '{field}'")
    if not sem:
        for stype, cat, u, pattern in _RULES:
            if re.search(pattern, text) or re.search(pattern, compact):
                sem, category, unit = stype, cat, u
                reasons.append(f"name matches rule for {stype}")
                break
    if sem and not category:
        for stype, cat, u, _p in _RULES:
            if stype == sem:
                category, unit = cat, u
                break

    ltype = _text_norm((tags.get("type") or [""])[0]).replace(" ", "")
    if ltype in _LOXONE_TYPE_HINTS:
        cat, stype = _LOXONE_TYPE_HINTS[ltype]
        category = category or cat
        if stype and not sem:
            sem = stype
        reasons.append(f"Loxone control type '{tags['type'][0]}'")

    data_type = {"float": "float", "integer": "integer", "boolean": "boolean", "string": "string"}.get(field_type, "unknown")
    states: dict[str, str] = {}
    if sample:
        mn, mx = sample.get("min"), sample.get("max")
        if data_type in ("float", "integer") and mn is not None and mx is not None:
            if mn >= 0 and mx <= 1 and sem in ("", "heating_demand", "heating_switch_output", "compressor_state",
                                                   "window_state", "pump_state", "presence"):
                data_type = "boolean" if data_type == "float" else data_type
                reasons.append("values only within 0..1 (binary signal)")
                states = {"0": "off", "1": "on"}
                if sem == "window_state":
                    states = {"0": "closed", "1": "open"}
            if sem in ("heating_valve_position", "heating_valve_setpoint") and mx <= 1.0 and mn >= 0:
                reasons.append("valve values within 0..1 - check whether the unit is a fraction rather than %")
                unit = ""

    room = ""
    room_tag = (tags.get("room") or [""])[0]
    if room_tag:
        r = building.find_room(room_tag) if building else None
        room = r.id if r else room_tag
        reasons.append(f"Stats4Lox room tag '{room_tag}'" + (" matched building room" if r else ""))
    if not category and (tags.get("category") or [""])[0]:
        category = _text_norm(tags["category"][0]).strip().replace(" ", "_")

    source_tag = (tags.get("source") or [""])[0]
    recording = "unknown"
    if source_tag == "mqttlive":
        recording = "event"
        reasons.append("source=mqttlive (event-based)")
    elif source_tag == "grabber":
        recording = "periodic"
        reasons.append("source=grabber (periodic polling)")

    display = (tags.get("description") or tags.get("name") or [measurement])[0] or measurement
    confidence = 0.2
    if sem:
        confidence += 0.4
    if fhint or ltype in _LOXONE_TYPE_HINTS:
        confidence += 0.2
    if room:
        confidence += 0.1
    return {
        "measurement": measurement,
        "field": field,
        "display_name": display if field in ("", "Default", "value") else f"{display} ({field})",
        "semantic_type": sem,
        "category": category,
        "unit": unit,
        "data_type": data_type,
        "room": room,
        "recording_mode": recording,
        "states": states,
        "confidence": round(min(confidence, 0.9), 2),
        "reasons": reasons,
        "mapping_status": "suspected" if sem else "unknown",
    }


def suggestion_to_meta(s: dict[str, Any]) -> SeriesMeta:
    """Convert a suggestion into metadata with status ``suspected`` (never ``confirmed``)."""
    return SeriesMeta(
        measurement=s["measurement"],
        field=s.get("field", ""),
        display_name=s.get("display_name", ""),
        room=s.get("room", ""),
        category=s.get("category", ""),
        unit=s.get("unit", ""),
        data_type=s.get("data_type", "unknown"),
        states=s.get("states", {}),
        recording_mode=s.get("recording_mode", "unknown"),
        semantic_type=s.get("semantic_type", ""),
        notes="Automatic suggestion: " + "; ".join(s.get("reasons", [])),
        mapping_status="suspected" if s.get("mapping_status") != "unknown" else "unknown",
        source="suggestion",
    )
