"""The input record used by the Green Taxi DictVectorizer."""

from typing import TypedDict


class GreenFeatures(TypedDict):
    PU_DO: str
    trip_distance: float


def green_features(
    pickup: int | str, dropoff: int | str, distance: float
) -> GreenFeatures:
    return {"PU_DO": f"{pickup}_{dropoff}", "trip_distance": distance}
