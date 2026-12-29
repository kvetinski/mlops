"""Green replay contracts with a tiny deterministic estimator and optional PostgreSQL."""

import json
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import psycopg
import pytest

from mlops_zoomcamp.green_data import DISTANCE, DO, DROPOFF, PICKUP, PU, SPLITS
from module04 import api
from module05.src import replay
from module05.src.segment_guard import compare_runs


def trips(year=2024):
    # Identical inputs, a new route, an invalid duration and two ineligible requests.
    start = pd.Timestamp(f"{year}-03-01 12:00")
    return pd.DataFrame(
        {
            PICKUP: start,
            DROPOFF: start + pd.to_timedelta([10, 12, 15, 61, 5, 1], unit="m"),
            PU: [1, 1, 5, 1, 0, 1],
            DO: 2,
            DISTANCE: [2.0, 2.0, 3.0, 4.0, 1.0, 101.0],
            "fare_amount": 42.0,
        }
    )


@pytest.fixture
def package():
    def estimate(frame):
        assert list(frame) == [PU, DO, DISTANCE]
        return np.full(len(frame), 10.0)

    model = SimpleNamespace(
        predict=estimate,
        named_steps={"encoder": SimpleNamespace(vocabulary_={"PU_DO=1_2": 0})},
    )
    metadata = api.ModelMetadata(
        name="fixture",
        version="1",
        uri="models:/fixture/1",
        format="green-replay-v1",
        contract="green-v1",
        run_id="training",
        sha256="a" * 64,
    )
    return model, metadata


def test_replay_reuses_api_identity_and_keeps_distinct_events(package, monkeypatch):
    rows = list(replay.predictions(trips(), "2024-03", "file", *package))
    assert len(rows) == len({r[1] for r in rows}) == 4
    assert [r[3] for r in rows] == [True, True, False, True]
    assert rows == list(replay.predictions(trips(), "2024-03", "file", *package))
    other = list(replay.predictions(trips(), "2024-03", "other", *package))
    assert other[0][:2] != rows[0][:2]
    model, metadata = package
    monkeypatch.setattr(api.app.state, "model", model, raising=False)
    monkeypatch.setattr(api.app.state, "metadata", metadata, raising=False)
    trip = api.ReplayTrip(PULocationID=1, DOLocationID=2, trip_distance=2)
    response = api.predict_v1(trip, rows[0][0])
    assert response.prediction_id == rows[0][1]
    assert response.duration_minutes == rows[0][-1]


def test_deliver_at_boundary_and_keep_rejected_labels_separate():
    raw = trips()

    def labels(cutoff):
        return list(
            replay.outcomes(raw, "2024-03", "file", datetime.fromisoformat(cutoff))
        )

    assert not labels("2024-03-02T12:09:59")
    (first,) = labels("2024-03-02T12:10")
    assert first[2] == 10
    assert [r[2] for r in labels("2024-03-03")] == [10, 12, 15, None]
    raw.loc[0, DROPOFF] = pd.NaT
    assert [r[2] for r in labels("2024-03-03")] == [12, 15, None]


@pytest.mark.parametrize("values", [[1], [0, 1, 2, np.inf], [np.nan] * 4])
def test_broken_predictions_stop_replay(package, values):
    model, metadata = package
    model.predict = lambda _: values
    with pytest.raises(ValueError, match="finite"):
        list(replay.predictions(trips(), "2024-03", "file", model, metadata))


def test_registered_model_must_have_the_expected_holdout():
    hashes = {"2023-01": "train", "2023-03": "test"}
    details = {
        "format": "green-replay-v1",
        "periods": SPLITS,
        "inputs": {"train": "train", "test": "test"},
    }
    replay.verify_window(details, hashes)
    with pytest.raises(ValueError, match="held out"):
        replay.verify_window({**details, "periods": {}}, hashes)
    with pytest.raises(ValueError, match="test input"):
        replay.verify_window(details, {**hashes, "2023-03": "replaced"})


@pytest.mark.integration
def test_segment_guard_uses_previous_routes_even_if_candidate_knows_them(package):
    hashes = {"2023-01": "jan", "2023-03": "mar", "2024-03": "current"}
    frames = {
        month: pd.concat([trips(int(month[:4]))] * 20, ignore_index=True)
        for month in ("2023-03", "2024-03")
    }
    data = "paired-dataset", hashes, frames
    model, metadata = package
    candidate = SimpleNamespace(
        predict=lambda frame: np.where(frame[PU] == 1, 11.0, 9.0),
        named_steps={
            "encoder": SimpleNamespace(vocabulary_={"PU_DO=1_2": 0, "PU_DO=5_2": 1})
        },
    )
    with psycopg.connect(os.environ["REPLAY_TEST_DATABASE_URL"]) as conn:
        with conn.transaction(force_rollback=True):
            old = replay.score(conn, *data, model, metadata)
            new = replay.score(
                conn, *data, candidate, metadata.model_copy(update={"sha256": "c" * 64})
            )
            for run in (old, new):
                replay.deliver(conn, run, *data, datetime(2024, 4, 3))
            report = compare_runs(conn, old, new)
            assert report["segments"]["unseen"]["labels"] == 20
            assert report["segments"]["unseen"]["change"] == 1
            assert report["segments"]["seen"]["change"] < 0
            assert "unseen" in report["regressions"]
            assert report["status"] == "regression"
            with pytest.raises(ValueError, match="two different"):
                compare_runs(conn, old, old)
            with pytest.raises(ValueError, match="same dataset"):
                compare_runs(conn, old, "missing")


@pytest.mark.integration
def test_replay_database(package):
    hashes = {"2023-01": "jan", "2023-03": "mar", "2024-03": "current"}
    frames = {"2023-03": trips(2023), "2024-03": trips()}
    frames["2023-03"].loc[2, DROPOFF] -= pd.Timedelta(minutes=2)
    data = "test-dataset", hashes, frames
    cutoff = datetime(2024, 3, 2, 12, 12)
    with psycopg.connect(os.environ["REPLAY_TEST_DATABASE_URL"]) as conn:
        with conn.transaction(force_rollback=True):
            run = replay.score(conn, *data, *package)
            assert run == replay.score(conn, *data, *package)
            assert replay.deliver(conn, run, *data, cutoff) == 6
            assert replay.deliver(conn, run, *data, cutoff) == 0

            def read():
                return conn.execute(
                    """SELECT predictions, labeled, pending, excluded, known, rmse, rmse_change
                    FROM replay_v1.comparison WHERE run_id=%s AND segment='overall'""",
                    (run,),
                ).fetchone()

            assert read() == (4, 2, 2, 0, 3, pytest.approx(2**0.5), None)
            with pytest.raises(ValueError, match="backwards"):
                replay.deliver(conn, run, *data, datetime(2024, 3, 1))
            with pytest.raises(ValueError, match="input files"):
                replay.deliver(conn, run, "different", hashes, frames, cutoff)
            complete = datetime(2024, 3, 3)
            assert replay.deliver(conn, run, *data, complete) == 2
            assert read() == (
                4,
                3,
                0,
                1,
                3,
                pytest.approx((29 / 3) ** 0.5),
                pytest.approx((29 / 3) ** 0.5 - (13 / 3) ** 0.5),
            )
            assert conn.execute(
                "SELECT rmse_change FROM replay_v1.comparison WHERE segment='unseen' AND run_id=%s",
                (run,),
            ).fetchone() == (2.0,)
            model, metadata = package
            other = replay.score(
                conn, *data, model, metadata.model_copy(update={"sha256": "b" * 64})
            )
            assert run != other
            assert conn.execute(
                "SELECT count(*) FROM replay_v1.comparison WHERE run_id=%s AND labeled=0 AND rmse IS NULL",
                (other,),
            ).fetchone() == (3,)
            assert compare_runs(conn, run, other)["pending"] == 4
            replay.deliver(conn, other, *data, complete)
            report = compare_runs(conn, run, other)
            assert report["excluded"] == 1
            assert report["segments"]["overall"]["labels"] == 3
            assert report["status"] == "insufficient"
            with conn.transaction(force_rollback=True):
                conn.execute(
                    "UPDATE replay_v1.outcomes SET actual=9 WHERE run_id=%s", (other,)
                )
                with pytest.raises(ValueError, match="Outcome mismatch"):
                    compare_runs(conn, run, other)
            with conn.transaction(force_rollback=True):
                conn.execute(
                    "UPDATE replay_v1.predictions SET day=day+1 WHERE run_id=%s",
                    (other,),
                )
                with pytest.raises(ValueError, match="Unpaired rides"):
                    compare_runs(conn, run, other)
            # Check each checked-in Grafana query against real PostgreSQL.
            dashboard = json.loads(
                Path("module05/dashboards/green_replay_v1.json").read_text()
            )
            for panel in dashboard["panels"]:
                sql = (
                    panel["targets"][0]["rawSql"]
                    .replace("${run:sqlstring}", "%s")
                    .replace("${baseline:sqlstring}", "'jan-all'")
                    .replace("$__timeFilter(day::timestamp)", "true")
                )
                conn.execute(sql, (run,))
            model.predict = lambda frame: np.full(len(frame), 9.0)
            with pytest.raises(ValueError, match="Predictions changed"):
                replay.score(conn, *data, *package)
