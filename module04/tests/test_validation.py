import asyncio
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from sklearn.feature_extraction import DictVectorizer

from module04.api import TaxiTrip, app, predict


@pytest.mark.parametrize("distance", [0, -1, "Infinity", float("inf"), float("nan")])
def test_distance_must_be_positive_and_finite(distance):
    with pytest.raises(ValidationError):
        TaxiTrip(PULocationID=161, DOLocationID=141, trip_distance=distance)


@pytest.mark.parametrize("value", ["1e999", "NaN", "Infinity", '"Infinity"'])
def test_non_finite_json_returns_a_serializable_error(value):
    async def submit():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            body = (
                '{"PULocationID":161,"DOLocationID":141,"trip_distance":' + value + "}"
            )
            return await client.post(
                "/predict", content=body, headers={"Content-Type": "application/json"}
            )

    response = asyncio.run(submit())
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "trip_distance"]


def test_prediction_uses_fitted_route_and_distance(monkeypatch):
    encoder = DictVectorizer().fit([{"PU_DO": "161_141", "trip_distance": 0.0}])

    def score(matrix):
        assert matrix.toarray().tolist() == [[1.0, 3.5]]
        return [18.61]

    monkeypatch.setattr(app.state, "dv", encoder, raising=False)
    monkeypatch.setattr(
        app.state, "model", SimpleNamespace(predict=score), raising=False
    )
    trip = TaxiTrip(PULocationID=161, DOLocationID=141, trip_distance=3.5)
    assert predict(trip).duration_minutes == 18.61
