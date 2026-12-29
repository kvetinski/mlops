"""Exercise budget boundaries, missing coverage and matched post-release cohorts."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from mlops_zoomcamp.green_data import shift_month
from module04.api import service_outcome
from module05.src.objectives import due_slots, evaluate, read_events, service_budget
from module05.src.segment_guard import compare_pairs

NOW = datetime(2024, 3, 1, 12, tzinfo=UTC)


def completed(slot, **changes):
    event = dict(
        event="green-training",
        scheduled_for=slot.isoformat(),
        lag_months=2,
        timestamp=(slot + timedelta(hours=6)).isoformat(),
        partition=shift_month(slot.strftime("%Y-%m"), -5),
        outcome="succeeded",
        input_lag_days=0,
    )
    return {**event, **changes}


def test_closed_months_count_missing_slots_once_including_leap_year():
    slots = due_slots(NOW)
    assert slots[-1] == NOW - timedelta(hours=6)
    assert due_slots(NOW - timedelta(seconds=1))[-1].month == 2
    events = [completed(slot) for slot in slots]
    assert evaluate(events, NOW, 2)["freshness"]["remaining"] == 1
    partial = events[:-1] + [events[0], completed(slots[-1], outcome="failed")]
    assert evaluate(partial, NOW, 2)["freshness"]["remaining"] == 0
    assert evaluate(partial + [events[-1]], NOW, 2)["freshness"]["remaining"] == 1
    assert evaluate(events, NOW, 0)["freshness"]["bad"] == 12


def test_late_stale_manual_and_wrong_window_cannot_cover_a_missed_run():
    slots = due_slots(NOW)
    events = [completed(slot) for slot in slots[:-2]]
    for slot in slots[-2:]:
        events.extend(
            [
                completed(slot, input_lag_days=1),
                completed(slot, partition="2020-01"),
                completed(
                    slot, timestamp=(slot + timedelta(hours=6, seconds=1)).isoformat()
                ),
                {
                    "event": "green-training",
                    "outcome": "succeeded",
                    "partition": "2023-10",
                },
            ]
        )
    result = evaluate(events, NOW, 2)["freshness"]
    assert result["status"] == "breach" and result["remaining"] == -1
    assert result["missed_slots"] == [s.isoformat() for s in slots[-2:]]


def test_service_errors_are_counted_once_and_bad_requests_excluded():
    assert service_outcome(422, 0.5) is None
    assert service_outcome(503, 0.5) == "error"
    assert service_outcome(200, 0.1) == "good"
    assert service_outcome(200, 0.10001) == "slow"
    assert service_budget({})["status"] == "no_data"
    assert service_budget({"good": 99, "slow": 1})["status"] == "met"
    assert service_budget({"good": 98, "error": 1})["status"] == "breach"
    assert service_budget({"good": 98, "error": 1, "slow": 1})["remaining"] == -1
    with pytest.raises(ValueError):
        service_budget({"slow": -1})


def test_only_completed_attempts_inside_hour_count():
    event = dict(
        service="green-replay",
        service_outcome="good",
        trace_id="same",
        span_id="one",
        timestamp=NOW.isoformat(),
    )
    events = [
        event,
        event,
        {**event, "span_id": "two", "service_outcome": "error"},
        {
            **event,
            "span_id": "old",
            "timestamp": (NOW - timedelta(hours=1)).isoformat(),
        },
        {
            **event,
            "span_id": "future",
            "timestamp": (NOW + timedelta(seconds=1)).isoformat(),
        },
        {"service": "green-replay", "status": 413},
    ]
    assert evaluate(events, NOW, 0)["service"]["outcomes"] == {"good": 1, "error": 1}
    with pytest.raises(ValueError, match="Conflicting"):
        evaluate([event, {**event, "service_outcome": "error"}], NOW, 0)


def test_mixed_logs_and_offset_cutoff(tmp_path):
    training = tmp_path / "training.log"
    api = tmp_path / "api.log"
    training.write_text(
        "Starting training\n"
        + "".join(json.dumps(completed(slot)) + "\n" for slot in due_slots(NOW))
    )
    api.write_text(
        json.dumps(
            dict(
                service="green-replay",
                service_outcome="good",
                trace_id="trace",
                span_id="span",
                timestamp=NOW.isoformat(),
            )
        )
    )
    cutoff = datetime.fromisoformat("2024-03-01T15:00:00+03:00")
    report = evaluate(read_events([api, training, api]), cutoff, 2)
    assert report["service"]["total"] == 1
    assert report["freshness"]["missed_slots"] == []
    assert report["as_of"] == NOW.isoformat()
    with pytest.raises(ValueError, match="aware"):
        evaluate([], datetime(2024, 3, 1), 2)


def test_degradation_hidden_by_an_improved_overall_score():
    rows = [(True, 12, 10, True, 10)] * 80 + [(False, 20, 22, True, 20)] * 20
    result = compare_pairs(rows)
    assert result["regressions"] == ["unseen"]
    assert result["segments"]["overall"]["change"] < 0
    assert result["segments"]["unseen"]["change"] == 2
    assert result["status"] == "regression"
    assert compare_pairs(rows[:-1])["status"] == "insufficient"
    assert (
        compare_pairs(rows + [(False, 1, 1, False, None)])["status"] == "insufficient"
    )
    assert compare_pairs(rows + [(False, 1, 1, True, None)])["excluded"] == 1
    assert compare_pairs([])["status"] == "insufficient"


def test_regression_requires_more_than_the_threshold():
    rows = [(True, 11, 11.1, True, 10)] * 20 + [(False, 10, 10, True, 10)] * 20
    assert compare_pairs(rows)["status"] == "clear"
    with pytest.raises(ValueError, match="Nonfinite"):
        compare_pairs([(True, 1, float("nan"), True, 10)])
