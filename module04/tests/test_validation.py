import asyncio

import httpx
import pytest
from pydantic import ValidationError
from sklearn.ensemble import RandomForestRegressor
from sklearn.feature_extraction import DictVectorizer

from mlops_zoomcamp.replay import bundle
from module04.api import TaxiTrip, app, predict


@pytest.mark.parametrize("zone", [0, -1, 2**63, 1.5, True, "161"])
def test_zone_must_be_a_positive_int64(zone):
    with pytest.raises(ValidationError):
        TaxiTrip(PULocationID=zone, DOLocationID=141, trip_distance=3.5)


def test_replay_accepts_distance_limit():
    trip = TaxiTrip(PULocationID=161, DOLocationID=141, trip_distance=100)
    assert trip.trip_distance == 100


@pytest.mark.parametrize(
    "distance", [0, -1, 100.01, True, "3.5", "Infinity", float("inf"), float("nan")]
)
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

    model = RandomForestRegressor(n_estimators=1).fit([[1, 3.5]], [18.61])
    monkeypatch.setattr(model, "predict", score)
    pipeline = bundle(encoder, model)
    monkeypatch.setattr(app.state, "model", pipeline, raising=False)
    trip = TaxiTrip(PULocationID=161, DOLocationID=141, trip_distance=3.5)
    assert predict(trip).duration_minutes == 18.61


def test_incompatible_package_preserves_existing_files(monkeypatch, tmp_path):
    from module04 import package_model

    candidate = tmp_path / "candidate"
    candidate.mkdir()
    (candidate / "model.bin").write_bytes(b"new")
    stored = tmp_path / "installed"
    (stored / "bundle").mkdir(parents=True)
    live = stored / "bundle/model.bin"
    live.write_bytes(b"existing")
    monkeypatch.setattr(
        package_model.mlflow.artifacts,
        "download_artifacts",
        lambda **kw: str(candidate),
    )

    def incompatible(path):
        raise ValueError("Encoder mapping differs")

    monkeypatch.setattr(package_model, "load_replay", incompatible)
    with pytest.raises(ValueError, match="Encoder mapping"):
        package_model.install("2", stored)
    assert live.read_bytes() == b"existing"
