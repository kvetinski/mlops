"""Duration and encoding rules for the original taxi notebooks."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

import pandas as pd


def duration_minutes(
    frame: pd.DataFrame, fleet: Literal["green", "yellow"]
) -> pd.Series[float]:
    prefix = "lpep" if fleet == "green" else "tpep"
    delta = frame[f"{prefix}_dropoff_datetime"] - frame[f"{prefix}_pickup_datetime"]
    return delta.dt.total_seconds() / 60


def valid_duration(minutes: pd.Series[float]) -> pd.Series[bool]:
    return minutes.between(1, 60).fillna(False)


def yellow_locations(trips: pd.DataFrame) -> Iterator[dict[str, str]]:
    """Use separate categories for the two zones in the Module 1 baseline."""
    for pickup, dropoff in zip(
        trips["PULocationID"], trips["DOLocationID"], strict=True
    ):
        yield {"PULocationID": str(pickup), "DOLocationID": str(dropoff)}


def yellow_batch_trips(frame: pd.DataFrame) -> pd.DataFrame:
    """Apply the course scorer's missing-location convention, preserving ride IDs."""
    minutes = duration_minutes(frame, "yellow")
    valid = valid_duration(minutes)
    trips = frame.loc[valid].copy()
    trips["duration"] = minutes[valid]
    for column in ("PULocationID", "DOLocationID"):
        trips[column] = trips[column].fillna(-1).astype(int).astype(str)
    return trips
