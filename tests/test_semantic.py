import pytest

from influxdbmcp.semantic import (
    Building,
    MeasurementCatalog,
    Room,
    SeriesMeta,
    export_document,
    import_building,
    import_catalog,
    load_catalog,
    save_catalog,
    suggest_for_series,
    suggestion_to_meta,
)


@pytest.mark.parametrize(
    "measurement,field,ftype,tags,sample,expected",
    [
        ("Wohnzimmer Stellwert Ventil", "Default", "float", {}, {"min": 0, "max": 100}, "heating_valve_setpoint"),
        ("Ventil Ist-Position Bad", "Default", "float", {}, {"min": 0, "max": 100}, "heating_valve_position"),
        ("Heizanforderung Kind", "Default", "float", {}, {"min": 0, "max": 1}, "heating_demand"),
        ("Heizausgang Bad", "Default", "float", {}, {"min": 0, "max": 1}, "heating_switch_output"),
        ("Vorlauftemperatur", "Default", "float", {}, None, "flow_temperature"),
        ("Rücklauf", "Default", "float", {}, None, "return_temperature"),
        ("Außentemperatur", "Default", "float", {}, None, "outside_temperature"),
        ("Raumregler Bad", "tempActual", "float", {"type": ["IRoomControllerV2"]}, None, "room_temperature"),
        ("Raumregler Bad", "tempTarget", "float", {}, None, "target_temperature"),
        ("WP Verdichter", "Default", "float", {}, {"min": 0, "max": 1}, "compressor_state"),
        ("Batterie SoC", "Default", "float", {}, None, "battery_soc"),
        ("CO2 Büro", "Default", "float", {}, None, "co2"),
        ("Luftfeuchte Bad", "Default", "float", {}, None, "humidity"),
        ("Fenster Kind", "Default", "float", {}, {"min": 0, "max": 1}, "window_state"),
        ("PV Leistung", "Default", "float", {}, None, "photovoltaic_power"),
    ],
)
def test_suggestions(measurement, field, ftype, tags, sample, expected):
    s = suggest_for_series(measurement, field, ftype, tags, sample)
    assert s["semantic_type"] == expected
    assert s["mapping_status"] != "confirmed"


def test_suggestion_uses_room_tag_and_source():
    b = Building(rooms=[Room(id="wz", name="Wohnzimmer")])
    s = suggest_for_series("Temp", "Default", "float", {"room": ["Wohnzimmer"], "source": ["mqttlive"]}, None, b)
    assert s["room"] == "wz"
    assert s["recording_mode"] == "event"
    meta = suggestion_to_meta(s)
    assert meta.mapping_status == "suspected"
    assert meta.source == "suggestion"


def test_unknown_suggestion_is_unknown():
    s = suggest_for_series("xyz123", "Default", "float")
    assert s["semantic_type"] == "" and s["mapping_status"] == "unknown"
    assert suggestion_to_meta(s).mapping_status == "unknown"


def test_catalog_roundtrip_yaml_and_json(tmp_path):
    cat = MeasurementCatalog(series=[SeriesMeta(measurement="Wohnzimmer Temperatur", field="Default",
                                                unit="°C", states={0: "aus"}, mapping_status="confirmed")])
    p = tmp_path / "measurements.yaml"
    save_catalog(cat, p)
    loaded = load_catalog(p)
    assert loaded.series[0].unit == "°C"
    assert loaded.series[0].states == {"0": "aus"}
    assert loaded.series[0].id == "Wohnzimmer Temperatur.Default"
    for fmt in ("yaml", "json"):
        text = export_document(loaded, fmt)
        again = import_catalog(text, fmt)
        assert again.series[0].model_dump() == loaded.series[0].model_dump()


def test_catalog_import_merge_and_validation():
    existing = MeasurementCatalog(series=[SeriesMeta(measurement="a"), SeriesMeta(measurement="b", unit="W")])
    merged = import_catalog('[{"measurement": "b", "unit": "kW"}, {"measurement": "c"}]', existing=existing)
    assert [s.id for s in merged.series] == ["a", "b", "c"]
    assert merged.get("b").unit == "kW"
    with pytest.raises(ValueError):
        import_catalog("series: [{measurement: a, mapping_status: sure}]")
    with pytest.raises(ValueError):
        import_catalog("series: [{measurement: a, unknown_key: 1}]")


def test_yaml_import_is_safe():
    with pytest.raises(Exception):  # noqa: B017 - safe_load refuses python object tags
        import_building("!!python/object/apply:os.system ['echo hi']")


def test_building_find_room():
    b = import_building("rooms:\n  - id: wz\n    name: Wohnzimmer\n    aliases: [Living Room]\n")
    assert b.find_room("wohnzimmer").id == "wz"
    assert b.find_room("Living Room").id == "wz"
    assert b.find_room("Küche") is None
