"""Green Taxi completed-trip contract and the two evaluation populations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_datetime64_dtype, is_numeric_dtype

from mlops_zoomcamp.features import MAX_DISTANCE_MILES
from mlops_zoomcamp.trips import duration_minutes, valid_duration

PICKUP = "lpep_pickup_datetime"
DROPOFF = "lpep_dropoff_datetime"
PU = "PULocationID"
DO = "DOLocationID"
DISTANCE = "trip_distance"
CONTRACT_VERSION = "green-v1"
DEFAULT_TRAIN_MONTH = "2023-01"


def shift_month(month: str, offset: int) -> str:
    """Use calendar months and reject ambiguous dates before constructing paths."""
    if len(month) != 7 or datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
        raise ValueError(f"Expected YYYY-MM, got {month!r}")
    return str(pd.Period(month, freq="M") + offset)


def window(train_month: str) -> dict[str, str]:
    return {
        split: shift_month(train_month, offset)
        for offset, split in enumerate(("train", "val", "test"))
    }


SPLITS = window(DEFAULT_TRAIN_MONTH)


@dataclass
class GreenMonth:
    pickup: pd.DataFrame
    replay: pd.DataFrame
    reasons: dict[str, int]
    total: int

    def counts(self) -> dict[str, object]:
        return {
            "rows": self.total,
            "pickup_rows": len(self.pickup),
            "replay_rows": len(self.replay),
            "excluded_from_pickup": self.total - len(self.pickup),
            "excluded_from_replay": self.total - len(self.replay),
            "violations": self.reasons,
        }


def validate_schema(raw: pd.DataFrame) -> None:
    if not raw.columns.is_unique:
        raise ValueError("Duplicate column names")
    missing = sorted({PICKUP, DROPOFF, PU, DO, DISTANCE} - set(raw.columns))
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}")
    for column in (PICKUP, DROPOFF):
        if not is_datetime64_dtype(raw[column].dtype):
            raise ValueError(f"{column} must be a timezone-naive local timestamp")
    for column in (PU, DO, DISTANCE):
        dtype = raw[column].dtype
        if is_bool_dtype(dtype) or not is_numeric_dtype(dtype) or dtype.kind == "c":
            raise ValueError(f"{column} must be numeric")


def _input_failures(raw: pd.DataFrame, month: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Validate completed rides without conditioning on their eventual duration."""
    validate_schema(raw)
    start = pd.Timestamp(datetime.strptime(month, "%Y-%m"))
    end = start + pd.offsets.MonthBegin()
    pickup, dropoff = raw[PICKUP], raw[DROPOFF]
    distance = raw[DISTANCE]

    def invalid_zone(column: str) -> pd.Series[bool]:
        zone = raw[column]
        return zone.notna() & ((zone <= 0) | (zone >= 2**63) | (zone % 1 != 0))

    shared = {
        "missing_pickup_time": pickup.isna(),
        "missing_dropoff_time": dropoff.isna(),
        "pickup_outside_month": (pickup < start) | (pickup >= end),
        "missing_pickup_zone": raw[PU].isna(),
        "invalid_pickup_zone": invalid_zone(PU),
    }
    finite = np.isfinite(distance)
    replay_only = {
        "missing_dropoff_zone": raw[DO].isna(),
        "invalid_dropoff_zone": invalid_zone(DO),
        "missing_distance": distance.isna(),
        "nonfinite_distance": distance.notna() & ~finite,
        "zero_distance": distance == 0,
        "negative_distance": finite & (distance < 0),
        "distance_over_limit": finite & (distance > MAX_DISTANCE_MILES),
    }
    return (
        pd.DataFrame(shared, index=raw.index).fillna(False),
        pd.DataFrame(replay_only, index=raw.index).fillna(False),
    )


def replay_inputs(raw: pd.DataFrame, month: str) -> pd.DataFrame:
    """Keep completed events with usable inputs, even before labels arrive."""
    shared, extra = _input_failures(raw, month)
    ok = ~shared.any(axis=1) & ~extra.any(axis=1)
    return raw.loc[ok, [PU, DO, DISTANCE]].astype(
        {PU: "int64", DO: "int64", DISTANCE: "float64"}
    )


def validate_month(
    raw: pd.DataFrame, month: str, *, require_label_by_month_end: bool = False
) -> GreenMonth:
    """Count overlapping failures on raw rows, then apply each exclusion once."""
    shared, extra = _input_failures(raw, month)
    minutes = duration_minutes(raw, "green")
    shared["duration_outside_1_60"] = minutes.notna() & ~valid_duration(minutes)
    if require_label_by_month_end:
        end = pd.Timestamp(month + "-01") + pd.offsets.MonthBegin()
        shared["label_unavailable_at_cutoff"] = raw[DROPOFF] >= end
    pickup_ok = ~shared.any(axis=1)
    failures = pd.concat([shared, extra], axis=1)
    replay_ok = ~failures.any(axis=1)
    # Explicit allowlists prevent completed-trip columns from reaching pickup features.
    cohort = raw.loc[pickup_ok, [PU, PICKUP]].copy()
    cohort["duration"] = minutes[pickup_ok]
    replay = raw.loc[replay_ok, [PU, DO, DISTANCE, PICKUP]].copy()
    replay["duration"] = minutes[replay_ok]
    for frame in (cohort, replay):
        frame[PU] = frame[PU].astype("int64")
    replay[DO] = replay[DO].astype("int64")
    return GreenMonth(
        cohort,
        replay,
        {str(name): int(mask.sum()) for name, mask in failures.items()},
        len(raw),
    )


def load_month(path: Path, split: str, *, month: str | None = None) -> GreenMonth:
    """Assign the month from the split specification, never from observed data."""
    if month is None:
        month = SPLITS[split]
    if not path.is_file():
        raise FileNotFoundError(f"Missing {split} data for {month}: {path}")
    raw = pd.read_parquet(path)
    return validate_month(raw, month, require_label_by_month_end=split != "test")
