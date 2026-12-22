# Beispiel-Prompts / Example prompts

Diese Prompts stehen in MCP-Clients auch direkt als **MCP-Prompts** zur Verfügung (z. B. in VS Code über
`/` im Chat bzw. in Claude Code über `/mcp__loxberry-influxdb__<name>`). Sie sind auf Englisch formuliert,
der Agent antwortet in der Sprache der Nutzerin bzw. des Nutzers. Die Datei wird mit
`python tools/gen_prompt_docs.py` aus `bin/influxdbmcp/prompts.py` erzeugt – bitte nicht manuell ändern.

## Complete building analysis (`building_analysis`)

Holistic technical analysis of the building over a period.

Argumente: `period`

```text
Perform a complete technical analysis of the building for the period the last 30 days. Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

1. Summarise the building, rooms and technical systems from the house context.
2. Check data availability and quality for all important series (gaps, outages, implausible values).
3. Analyse room temperatures vs. set points per room, heating valve/demand behaviour, heat generation (heat pump: run times, cycling, flow/return temperatures), energy consumption and PV/battery if present.
4. Analyse indoor climate (humidity, CO2) where available.
5. List anomalies with evidence (series, time, values) and rank optimisation opportunities by expected benefit and effort. Separate confirmed findings from hypotheses.
```

## Heating optimisation (`heating_optimization`)

Heating curve, set points, hydraulic balancing indicators.

Argumente: `period`

```text
Analyse the heating system for the period the last 30 days and propose optimisations. Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

- Relate flow temperature (and flow set point) to outside temperature (heating curve). Aggregate per hour or day and estimate the effective curve.
- For every room compare time-weighted room temperature with target temperature and the valve position / heating demand. Rooms whose valves are almost always fully open while missing the target indicate under-supply; rooms with nearly closed valves and over-temperature indicate over-supply or an excessive curve. Flag patterns indicating poor hydraulic balancing.
- Check whether the heating curve could be lowered: is there a room that is the limiting factor?
- Distinguish actual valve position, requested valve position, heating demand and binary outputs.
- Output concrete, cautious recommendations (e.g. curve offset/slope steps) and how to verify them.
```

## Room temperature and valve analysis (`room_valve_analysis`)

Detailed analysis of one room (temperature, target, valve, demand, windows).

Argumente: `room`, `period`

```text
Analyse room Wohnzimmer for the period the last 30 days. Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

Use get_room_context to find the room's series. Compute time-weighted temperature statistics, deviation from the target temperature per day, valve position statistics and duty cycle, heating demand duration, window open durations and their effect on temperature and valve. Identify overshoot, slow response, night setback behaviour and valve saturation (always 0% or 100%). Give findings and recommendations.
```

## Heat pump analysis (`heat_pump_analysis`)

Run times, cycling, temperatures, efficiency indicators.

Argumente: `period`

```text
Analyse the heat pump for the period the last 30 days. Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

Determine compressor run time and number of starts per day (get_state_durations, entries), average run duration, cycling (short cycles < 10 min), flow/return temperatures and spread, operation modes (heating, DHW, defrost), electrical power/energy and heat output if available (estimate COP/SCOP only when both electrical and thermal energy exist). Relate everything to the outside temperature. Recommend measures against cycling or high flow temperatures.
```

## Energy optimisation (`energy_optimization`)

Consumption, PV self-consumption, battery, load shifting.

Argumente: `period`

```text
Analyse the energy flows for the period the last 30 days. Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

Determine consumption per day/week (counter deltas via max-min or spread per interval, or integral of power via integral_hours), base load at night, large consumers, PV generation, feed-in, self-consumption and autarky, battery cycles and state of charge range. Identify load-shifting potential (e.g. heat pump or hot water into PV surplus hours) and quantify it.
```

## Indoor climate analysis (`indoor_climate_analysis`)

Temperature, humidity, CO2 and ventilation per room.

Argumente: `period`

```text
Analyse the indoor climate for the period the last 30 days. Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

Per room: time share within comfort ranges (temperature 20-23 °C living / 17-20 °C sleeping unless the building context says otherwise, relative humidity 40-60 %, CO2 < 1000 ppm), peaks and their times, mould risk indicators (persistently high humidity at low temperature), ventilation behaviour and window openings. Recommend ventilation or set-point changes.
```

## Weekly technical building monitoring (`weekly_monitoring`)

Weekly check for faults, outages and deviations from the previous week.

Argumente: `period`

```text
Perform the weekly technical monitoring for the last 7 days and compare with the previous 7 days (compare_periods). Use the InfluxDB MCP tools. Start with get_house_context and list_measurements, use the semantic metadata (get_measurements_by_category, get_measurement_description, get_related_measurements) to find the relevant series, then check data quality with get_data_availability before drawing conclusions. Prefer time-weighted means (get_statistics with time_weighted=true) over arithmetic means for event-based data and state durations (get_state_durations) for on/off signals. Treat metadata with mapping_status 'suspected' or 'unknown' as unverified and say so. State assumptions, data gaps and uncertainty explicitly. Do not suggest changes you cannot justify with data. Answer in the language of the user.

Report: data outages (get_data_availability), sensors with stale values (get_latest_values age), rooms missing their targets, unusual heat pump cycling, unusual energy consumption, battery/PV anomalies and any implausible values. Produce a short traffic-light summary (OK / watch / action needed) followed by details with evidence.
```
