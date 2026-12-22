import pytest

from influxdbmcp.analytics import find_gaps, merge_empty_buckets, state_durations, time_weighted_mean

H = 3600.0


def test_step_mean_not_biased_by_sample_density():
    # 0 for 20h, then 100 for 4h but sampled 40 times
    pts = [(0.0, 0.0)] + [(20 * H + k * 60, 100.0) for k in range(40)]
    r = time_weighted_mean(pts, 0, 24 * H)
    assert r["time_weighted_mean"] == pytest.approx(100 * 4 / 24)
    assert r["coverage_ratio"] == 1.0
    arithmetic = sum(v for _, v in pts) / len(pts)
    assert arithmetic > 90  # the naive mean would be badly wrong


def test_step_mean_uses_prior_value_at_start():
    pts = [(10 * H, 0.0)]
    r = time_weighted_mean(pts, 0, 20 * H, prior=(-5 * H, 50.0))
    assert r["time_weighted_mean"] == pytest.approx(25.0)
    r2 = time_weighted_mean(pts, 0, 20 * H)  # no prior: first 10h unknown
    assert r2["time_weighted_mean"] == 0.0
    assert r2["unknown_seconds"] == pytest.approx(10 * H)


def test_max_gap_limits_hold():
    pts = [(0.0, 10.0), (10 * H, 20.0)]
    r = time_weighted_mean(pts, 0, 12 * H, max_gap=H)
    assert r["covered_seconds"] == pytest.approx(2 * H)
    assert r["time_weighted_mean"] == pytest.approx(15.0)


def test_linear_mean():
    pts = [(0.0, 0.0), (10.0, 10.0)]
    r = time_weighted_mean(pts, 0, 10, method="linear")
    assert r["time_weighted_mean"] == pytest.approx(5.0)


def test_invalid_range():
    with pytest.raises(ValueError):
        time_weighted_mean([], 10, 10)


def test_state_durations_compressor():
    day = 24 * H
    pts = [(0, 0.0), (6 * H, 1.0), (8 * H, 0.0), (18 * H, 1.0), (19.5 * H, 0.0)]
    r = state_durations(pts, 0, day, labels={"1": "on", "0": "off"})
    by = {s["state"]: s for s in r["states"]}
    assert by["1"]["seconds"] == pytest.approx(3.5 * H)
    assert by["1"]["entries"] == 2
    assert by["1"]["label"] == "on"
    assert by["1"]["longest_seconds"] == pytest.approx(2 * H)
    assert by["0"]["seconds"] == pytest.approx(20.5 * H)
    assert r["transitions"] == 4


def test_state_durations_strings_and_unknown():
    pts = [(H, "Heizen"), (3 * H, "Standby")]
    r = state_durations(pts, 0, 4 * H)
    assert r["unknown_seconds"] == pytest.approx(H)
    assert {s["state"] for s in r["states"]} == {"Heizen", "Standby"}


def test_find_gaps():
    ts = [0, 300, 600, 600 + 6 * H, 600 + 6 * H + 300]
    g = find_gaps(ts, 0, 600 + 6 * H + 600, threshold=900)
    assert g["gap_count"] == 1
    assert g["longest_gap_seconds"] == pytest.approx(6 * H)


def test_merge_empty_buckets():
    b = [(0, 5), (10, 0), (20, 0), (30, 3), (40, 0)]
    assert merge_empty_buckets(b, 10) == [(10, 30), (40, 50)]
