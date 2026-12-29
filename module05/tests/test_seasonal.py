"""Check calendar matching and replay reconciliation without a model or a database."""

import json
from pathlib import Path

import pandas as pd
import pytest

from mlops_zoomcamp.green_data import DISTANCE, DO, DROPOFF, PICKUP, PU

pytest.importorskip("evidently")
from module05.src.check_replay import check_days, check_drift
from module05.src.collect_drift import FEATURES
from module05.src.seasonal import comparisons, verify_measurements


@pytest.fixture
def files():
    frames = {}
    for month in ("2023-01", "2023-03", "2024-03"):
        started = pd.date_range(month + "-01", periods=31)
        frames[month] = pd.DataFrame(
            {
                PICKUP: started,
                DROPOFF: started + pd.Timedelta(minutes=10),
                PU: 3,
                DO: 4,
                DISTANCE: 3.0,
                "fare_amount": 14.0,
            }
        )
    return frames


def test_only_original_reference_retains_out_of_period_trips(files):
    for frame in files.values():
        frame.loc[31] = frame.iloc[0]
        frame.loc[31, PICKUP] = pd.Timestamp("2008-12-31")
    counts = {}
    for name, reference, current in comparisons(files):
        assert all(current[PICKUP].dt.year == 2024)
        if name == "jan-all":
            assert len(reference) == 32
        else:
            assert all(reference[PICKUP].dt.year == 2023)
            assert set(reference[PICKUP].dt.weekday >= 5) == set(
                current[PICKUP].dt.weekday >= 5
            )
            assert len(set(current[PICKUP].dt.weekday >= 5)) == 1
        counts[name] = counts.get(name, 0) + len(current)
    assert counts == {"jan-all": 31, "jan-matched": 31, "mar-matched": 31}


def test_missing_matched_population_does_not_fall_back(files):
    january = files["2023-01"]
    files["2023-01"] = january[january[PICKUP].dt.weekday < 5]
    with pytest.raises(ValueError, match="No matched reference"):
        list(comparisons(files))


def test_drift_key_includes_baseline_and_checks_population(files):
    rows = [
        (day, name, feature, 1, len(reference), 0.3)
        for name, reference, current in comparisons(files)
        for day in current["trip_day"]
        for feature in FEATURES
    ]
    check_drift(files, rows)
    with pytest.raises(ValueError, match="Missing"):
        check_drift(files, rows[:-1])
    with pytest.raises(ValueError, match="Unexpected"):
        check_drift(files, rows + [rows[-1]])
    with pytest.raises(ValueError, match="counts"):
        check_drift(files, [(*rows[0][:4], 999, 0.3)])


def test_empty_and_incomplete_error_comparisons_fail_final_check(files):
    rows = [
        (day, 1, 0, 0, 1, 1, 3.0, 0.1)
        for month in ("2023-03", "2024-03")
        for day in files[month][PICKUP].dt.date
    ]
    check_days(files, rows)
    with pytest.raises(ValueError, match="Missing matched"):
        check_days(files, rows[:-1] + [(*rows[-1][:-1], None)])
    with pytest.raises(ValueError, match="pending=1"):
        check_days(files, [(rows[0][0], 1, 1, 0, 0, 1, None, None), *rows[1:]])


def test_retry_keeps_roundoff_but_rejects_changed_scores_or_flags():
    key = (pd.Timestamp("2024-03-01").date(), "jan-all", PU)
    rows = [(*key, "psi", 0.2, 0.2, 1, 31)]
    verify_measurements(rows, [(*key, 0.2 + 1e-16, 1, 31)])
    for changed in (0.2 - 1e-16, 0.21):
        with pytest.raises(ValueError, match="Changed drift"):
            verify_measurements(rows, [(*key, changed, 1, 31)])


def test_dashboard_keeps_drift_and_error_independent():
    path = Path(__file__).resolve().parents[1] / "dashboards/green_replay_v1.json"
    dashboard = json.loads(path.read_text())
    assert dashboard["uid"] == "green-replay-v1"
    for panel in dashboard["panels"]:
        query = panel["targets"][0]["rawSql"]
        assert "${run:sqlstring}" in query
        if "replay_v1.drift" in query:
            assert "method = 'psi'" in query and "threshold = 0.2" in query
            assert "baseline" in query
        else:
            assert "baseline" not in query
            assert "replay_v1.daily" in query or "replay_v1.comparison" in query
