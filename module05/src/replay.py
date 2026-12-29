"""Score completed trips and ingest delayed outcomes in separate transactions."""

import argparse
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

import numpy as np

from mlops_zoomcamp.green_data import (
    CONTRACT_VERSION,
    DROPOFF,
    PICKUP,
    SPLITS,
    replay_inputs,
)
from mlops_zoomcamp.provenance import digest
from mlops_zoomcamp.trips import duration_minutes, valid_duration
from module05.src.replay_store import connect, initialize, snapshot

MONTHS = ("2023-03", "2024-03")
DELAY = timedelta(days=1)


def verify_window(details, hashes):
    if details["format"] == "legacy":
        # Historical course packages have no machine-readable training window.
        return
    if details.get("periods") != SPLITS:
        raise ValueError("Use a January 2023 model with March 2023 held out")
    for split in ("train", "test"):
        if details["inputs"][split] != hashes[SPLITS[split]]:
            raise ValueError(f"Replay data differs from the registered {split} input")


def events(raw, month, file_hash):
    inputs = replay_inputs(raw, month)
    if inputs.empty:
        raise ValueError(f"No scoreable trips for {month}")
    # Physical row position in one immutable file distinguishes identical trips.
    keys = [uuid5(NAMESPACE_URL, f"green/{file_hash}/{i}") for i in inputs.index]
    return inputs, keys


def predictions(raw, month, file_hash, model, metadata):
    from module04.api import ReplayTrip, keyed_prediction_id

    inputs, keys = events(raw, month, file_hash)
    estimates = np.asarray(model.predict(inputs), dtype=float)
    if estimates.shape != (len(inputs),) or not np.isfinite(estimates).all():
        raise ValueError("Expected one finite prediction per trip")
    vocabulary = model.named_steps["encoder"].vocabulary_
    days = raw.loc[inputs.index, PICKUP].dt.date
    for key, day, row, estimate in zip(
        keys, days, inputs.to_dict("records"), estimates, strict=True
    ):
        trip = ReplayTrip(**row)
        route = f"PU_DO={trip.PULocationID}_{trip.DOLocationID}"
        yield (
            key,
            keyed_prediction_id(key, trip, metadata),
            day,
            route in vocabulary,
            float(estimate),
        )


def outcomes(raw, month, file_hash, as_of):
    inputs, keys = events(raw, month, file_hash)
    completed = raw.loc[inputs.index]
    available = completed[DROPOFF] + DELAY
    minutes = duration_minutes(completed, "green")
    for key, at, value, valid in zip(
        keys, available, minutes, valid_duration(minutes), strict=True
    ):
        if at <= as_of:
            yield key, at.to_pydatetime(), float(value) if valid else None


def score(conn, dataset, hashes, frames, model, metadata):
    run = digest([dataset, metadata.uri, metadata.sha256, CONTRACT_VERSION])
    initialize(conn, dataset, hashes)
    conn.execute(
        """INSERT INTO replay_v1.runs
           (run_id, dataset_id, model_uri, model_sha256, mlflow_run_id, model_format, contract)
           VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (run_id) DO NOTHING""",
        (
            run,
            dataset,
            metadata.uri,
            metadata.sha256,
            metadata.run_id,
            metadata.format,
            CONTRACT_VERSION,
        ),
    )
    conn.execute("SELECT 1 FROM replay_v1.runs WHERE run_id = %s FOR UPDATE", (run,))
    conn.execute(
        "CREATE TEMP TABLE scored (LIKE replay_v1.predictions INCLUDING ALL) ON COMMIT DROP"
    )
    with conn.cursor().copy("COPY scored FROM STDIN") as copy:
        for month in MONTHS:
            for row in predictions(
                frames[month], month, hashes[month], model, metadata
            ):
                copy.write_row((run, *row))
    conn.execute(
        "INSERT INTO replay_v1.predictions SELECT * FROM scored ON CONFLICT (run_id, ride_id) DO NOTHING"
    )
    # Do not silently accept different estimates or stale rows under the same identity.
    if conn.execute(
        """SELECT EXISTS (SELECT * FROM replay_v1.predictions WHERE run_id = %s
                          EXCEPT SELECT * FROM scored)""",
        (run,),
    ).fetchone()[0]:
        raise ValueError("Predictions changed for the same model and dataset")
    conn.execute("DROP TABLE pg_temp.scored")
    return run


def deliver(conn, run, dataset, hashes, frames, as_of):
    if as_of.tzinfo is not None:
        raise ValueError("Use a timezone-naive local cutoff")
    record = conn.execute(
        "SELECT dataset_id, label_cutoff FROM replay_v1.runs WHERE run_id = %s FOR UPDATE",
        (run,),
    ).fetchone()
    if not record or record[0] != dataset:
        raise ValueError("Score these input files first or check the replay run ID")
    if record[1] and as_of < record[1]:
        raise ValueError("Cannot move the label cutoff backwards")
    conn.execute(
        "CREATE TEMP TABLE delivered (LIKE replay_v1.outcomes INCLUDING ALL) ON COMMIT DROP"
    )
    with conn.cursor().copy("COPY delivered FROM STDIN") as copy:
        for month in MONTHS:
            for row in outcomes(frames[month], month, hashes[month], as_of):
                copy.write_row((run, *row))
    inserted = conn.execute(
        """INSERT INTO replay_v1.outcomes SELECT * FROM delivered
           ON CONFLICT (run_id, ride_id) DO NOTHING"""
    ).rowcount
    if conn.execute(
        """SELECT EXISTS (SELECT * FROM replay_v1.outcomes WHERE run_id = %s
                          EXCEPT SELECT * FROM delivered)""",
        (run,),
    ).fetchone()[0]:
        raise ValueError("Existing outcomes disagree with this delivery")
    conn.execute("DROP TABLE pg_temp.delivered")
    conn.execute(
        "UPDATE replay_v1.runs SET label_cutoff = %s WHERE run_id = %s", (as_of, run)
    )
    return inserted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("score")
    labels = commands.add_parser("labels")
    labels.add_argument("--run", required=True)
    labels.add_argument("--as-of", required=True, type=datetime.fromisoformat)
    args = parser.parse_args()
    data = snapshot()
    if args.action == "score":
        from module04.api import load_package_with_details

        model, metadata, details = load_package_with_details()
        verify_window(details, data[1])
        with connect() as conn:
            run = score(conn, *data, model, metadata)
        print(run)
    else:
        with connect() as conn:
            added = deliver(conn, args.run, *data, args.as_of)
        print(f"Added {added} outcomes through {args.as_of}")


if __name__ == "__main__":
    main()
