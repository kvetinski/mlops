"""Compare the same daily population against mixed and matched references."""

import math

import pandas as pd

from mlops_zoomcamp.green_data import PICKUP
from module05.src.collect_drift import METHOD, THRESHOLD, collect, normalize_features
from module05.src.replay_store import connect, initialize, snapshot

BASELINES = {"jan-all": "2023-01", "jan-matched": "2023-01", "mar-matched": "2023-03"}


def in_month(frame, month):
    dates = frame[PICKUP].dt.to_period("M")
    return frame.loc[dates == pd.Period(month)].copy()


def comparisons(frames):
    current = in_month(frames["2024-03"], "2024-03")
    current["trip_day"] = current[PICKUP].dt.date
    if current.empty:
        raise ValueError("No March 2024 pickup dates")
    for baseline, month in BASELINES.items():
        reference = frames[month]
        if baseline == "jan-all":
            # Match the original 68,211-row course baseline, including date outliers.
            yield baseline, reference, current
            continue
        reference = in_month(reference, month)
        for weekend, days in current.groupby(current[PICKUP].dt.weekday >= 5):
            matched = reference.loc[(reference[PICKUP].dt.weekday >= 5) == weekend]
            if matched.empty:
                raise ValueError(
                    f"No matched reference for {baseline}, weekend={weekend}"
                )
            yield baseline, matched, days


def measurements(frames):
    for baseline, reference, current in comparisons(frames):
        for day, n, metrics in collect(normalize_features(reference), current, None):
            for feature, score, _ in metrics:
                yield (
                    day,
                    baseline,
                    feature,
                    METHOD,
                    THRESHOLD,
                    score,
                    n,
                    len(reference),
                )


def store(conn, dataset, hashes, rows):
    initialize(conn, dataset, hashes)
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO replay_v1.drift
               (dataset_id, day, baseline, feature, method, threshold, score, current_rows, reference_rows)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (dataset_id, day, baseline, feature, method, threshold) DO NOTHING""",
            [(dataset, *row) for row in rows],
        )
        cur.execute(
            """SELECT day, baseline, feature, score, current_rows, reference_rows
               FROM replay_v1.drift
               WHERE dataset_id = %s AND method = %s AND threshold = %s""",
            (dataset, METHOD, THRESHOLD),
        )
        verify_measurements(rows, cur.fetchall())


def verify_measurements(rows, stored):
    """Keep the original values on retries. Categorical PSI can vary by roundoff."""
    previous = {
        (day, base, feature): (score, n, ref)
        for day, base, feature, score, n, ref in stored
    }
    for day, base, feature, _, threshold, score, n, ref in rows:
        old, old_n, old_ref = previous.pop((day, base, feature))
        if (
            (n, ref) != (old_n, old_ref)
            or not math.isclose(old, score, rel_tol=0, abs_tol=1e-12)
            or (old >= threshold) != (score >= threshold)
        ):
            raise ValueError(f"Changed drift measurement for {day} {base} {feature}")
    if previous:
        raise ValueError("Stored drift rows are missing from this replay")


def main():
    dataset, hashes, frames = snapshot()
    rows = list(measurements(frames))
    with connect() as conn:
        store(conn, dataset, hashes, rows)
    print(f"Stored {len(rows)} daily PSI measurements for dataset {dataset}")


if __name__ == "__main__":
    main()
