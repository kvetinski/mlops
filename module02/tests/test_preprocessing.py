import numpy as np
import pandas as pd
from sklearn.feature_extraction import DictVectorizer

from mlops_zoomcamp.features import green_features
from mlops_zoomcamp.green_data import load_month
from module02.preprocess_data import preprocess


def test_green_training_and_serving_records_agree(tmp_path):
    pickup = pd.Timestamp("2023-01-02 12:00")
    raw = pd.DataFrame(
        {
            "PULocationID": [161] * 4,
            "DOLocationID": [141] * 4,
            "trip_distance": [3.5] * 4,
            "lpep_pickup_datetime": pickup,
            "lpep_dropoff_datetime": pickup
            + pd.to_timedelta([59, 60, 3600, 3601], unit="s"),
        }
    )
    path = tmp_path / "trips.parquet"
    raw.to_parquet(path)
    data = load_month(path, "train").replay
    assert data["duration"].tolist() == [1.0, 60.0]

    matrix, encoder = preprocess(data, DictVectorizer(), fit_dv=True)
    record = green_features(161, 141, 3.5)
    assert record == {"PU_DO": "161_141", "trip_distance": 3.5}
    np.testing.assert_array_equal(
        matrix.toarray(), encoder.transform([record, record]).toarray()
    )
    assert "PU_DO" not in data
    unseen = data.assign(DOLocationID="200")
    actual, _ = preprocess(unseen, encoder)
    np.testing.assert_array_equal(actual.toarray(), [[0.0, 3.5], [0.0, 3.5]])
