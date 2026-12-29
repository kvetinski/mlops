"""Read-only reconciliation of a completed replay with the local taxi files."""

import argparse
import math
import os

from mlops_zoomcamp.green_data import PICKUP, replay_inputs, validate_month
from module05.src.collect_drift import FEATURES, METHOD, THRESHOLD
from module05.src.replay import MONTHS
from module05.src.replay_store import connect, snapshot
from module05.src.seasonal import comparisons


def check_drift(frames, rows):
    expected = {}
    for baseline, reference, current in comparisons(frames):
        for day, n in current.groupby("trip_day").size().items():
            for feature in FEATURES:
                expected[day, baseline, feature] = n, len(reference)
    if len(expected) != 31 * 3 * len(FEATURES):
        raise ValueError("Incomplete March drift calendar")
    for day, baseline, feature, n, ref_n, score in rows:
        if expected.pop((day, baseline, feature), None) != (n, ref_n):
            raise ValueError(
                f"Unexpected drift measurement or counts for {day} {baseline} {feature}"
            )
        if not math.isfinite(score) or score < 0:
            raise ValueError("Invalid drift measurement")
    if expected:
        raise ValueError(f"Missing {len(expected)} drift measurements")


def check_days(frames, rows):
    expected = {}
    for month in MONTHS:
        raw = frames[month]
        inputs = replay_inputs(raw, month)
        scored = raw.loc[inputs.index, PICKUP].dt.date.value_counts()
        labeled = validate_month(raw, month).replay[PICKUP].dt.date.value_counts()
        for day, n in scored.items():
            expected[day] = n, labeled.get(day, 0)
    if len(expected) != 62:
        raise ValueError("Expected both March pickup calendars")
    for day, n, pending, excluded, labeled, known, rmse, change in rows:
        if (
            pending
            or expected.pop(day, None) != (n, labeled)
            or n != excluded + labeled
        ):
            raise ValueError(f"Incomplete replay for {day}, pending={pending}")
        if (
            not 0 <= known <= n
            or not labeled
            or rmse is None
            or not math.isfinite(rmse)
        ):
            raise ValueError(f"Invalid coverage or error for {day}")
        if day.year == 2024 and (change is None or not math.isfinite(change)):
            raise ValueError(f"Missing matched error for {day}")
    if expected:
        raise ValueError(f"Missing {len(expected)} replay days")


def verify(conn, dataset, frames, requested):
    runs = conn.execute(
        """SELECT run_id, model_uri, model_sha256 FROM replay_v1.runs
           WHERE dataset_id = %s AND (%s::text IS NULL OR run_id = %s)""",
        (dataset, requested, requested),
    ).fetchall()
    if len(runs) != 1:
        raise ValueError(
            "Expected one matching replay. Check the files and set REPLAY_RUN_ID"
        )
    run, uri, sha = runs[0]
    drift = conn.execute(
        """SELECT day, baseline, feature, current_rows, reference_rows, score
           FROM replay_v1.drift WHERE dataset_id = %s AND method = %s AND threshold = %s""",
        (dataset, METHOD, THRESHOLD),
    ).fetchall()
    check_drift(frames, drift)
    days = conn.execute(
        """SELECT d.day, d.predictions, d.pending, d.excluded, d.labeled, d.known, d.rmse, c.rmse_change
           FROM replay_v1.daily d LEFT JOIN replay_v1.comparison c USING (run_id, day, segment)
           WHERE d.run_id = %s AND d.segment = 'overall'""",
        (run,),
    ).fetchall()
    check_days(frames, days)
    print(
        f"Verified {uri} ({sha}) on {len(days)} days and {len(drift)} PSI measurements"
    )
    for segment, n, labeled, rmse in conn.execute(
        """SELECT segment, sum(predictions), sum(labeled),
                  sqrt(sum(squared_error) / nullif(sum(labeled), 0))
           FROM replay_v1.comparison WHERE run_id = %s GROUP BY segment ORDER BY segment""",
        (run,),
    ):
        print(f"{segment}: {n} scored, {labeled} labeled, RMSE {rmse} minutes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default=os.getenv("REPLAY_RUN_ID"))
    args = parser.parse_args()
    dataset, _, frames = snapshot()
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify(conn, dataset, frames, args.run)


if __name__ == "__main__":
    main()
