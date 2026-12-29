from datetime import date

import pandas as pd
import pytest


def test_identical_data_has_no_daily_drift():
    # The Green environment can discover this suite without installing Evidently.
    pytest.importorskip("evidently")
    from module05.src.collect_drift import FEATURES, collect, normalize_features

    day = date(2024, 3, 1)
    trips = pd.DataFrame(
        {
            "PULocationID": [1, 2] * 50,
            "DOLocationID": [3, 4] * 50,
            "trip_distance": [i / 10 for i in range(100)],
            "fare_amount": range(100),
            "trip_day": day,
        }
    )
    [(actual_day, rows, metrics)] = collect(normalize_features(trips), trips, day)
    assert (actual_day, rows) == (day, len(trips))
    assert [name for name, _, _ in metrics] == FEATURES
    for _, value, drifted in metrics:
        assert value == pytest.approx(0)
        assert not drifted
