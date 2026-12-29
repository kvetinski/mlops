"""Versioned inputs and database schema shared by the two isolated Python environments."""

import os
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pandas as pd
import psycopg

from mlops_zoomcamp.provenance import digest

MODULE = Path(__file__).resolve().parents[1]
SOURCES = {
    month: MODULE.parent / folder / "data" / f"green_tripdata_{month}.parquet"
    for month, folder in (
        ("2023-01", "module02"),
        ("2023-03", "module02"),
        ("2024-03", "module05"),
    )
}


def connect():
    dsn = os.getenv("MONITORING_DATABASE_URL")
    if not dsn:
        raise SystemExit("Set MONITORING_DATABASE_URL to your local PostgreSQL DSN")
    return psycopg.connect(dsn, connect_timeout=10)


def snapshot():
    # Read each file once to bind the hashes and row positions to the exact bytes scored.
    files = {month: path.read_bytes() for month, path in SOURCES.items()}
    hashes = {month: sha256(data).hexdigest() for month, data in files.items()}
    frames = {
        month: pd.read_parquet(BytesIO(data)).reset_index(drop=True)
        for month, data in files.items()
    }
    return digest(hashes), hashes, frames


def initialize(conn, dataset, hashes):
    # Don't replace live views or lock readers while an existing run is scoring.
    if conn.execute("SELECT to_regclass('replay_v1.comparison')").fetchone()[0] is None:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('replay_v1'))")
        conn.execute((MODULE / "sql/replay_v1.sql").read_text())
    conn.execute(
        """INSERT INTO replay_v1.datasets (dataset_id, january_2023, march_2023, march_2024)
           VALUES (%s, %s, %s, %s) ON CONFLICT (dataset_id) DO NOTHING""",
        (dataset, hashes["2023-01"], hashes["2023-03"], hashes["2024-03"]),
    )
