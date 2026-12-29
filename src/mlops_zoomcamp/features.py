"""The input record used by the Green Taxi DictVectorizer."""

from datetime import datetime
from typing import TypedDict

# Same threshold as the unusually long trip flag in Module 5.
MAX_DISTANCE_MILES = 100


class GreenFeatures(TypedDict):
    PU_DO: str
    trip_distance: float


def green_features(
    pickup: int | str, dropoff: int | str, distance: float
) -> GreenFeatures:
    return {"PU_DO": f"{pickup}_{dropoff}", "trip_distance": distance}


def pickup_features(pickup: int, started_at: datetime) -> dict[str, str]:
    """Only fields observable when the meter starts, in local wall time."""
    if pickup <= 0 or started_at.tzinfo is not None:
        raise ValueError("Expected a positive pickup ID and a naive local pickup time")
    return {
        "pickup_zone": str(pickup),
        "pickup_hour": str(started_at.hour),
        "pickup_weekday": str(started_at.weekday()),
    }
