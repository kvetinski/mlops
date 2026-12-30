import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sklearn.ensemble import RandomForestRegressor
from sklearn.feature_extraction import DictVectorizer

from mlops_zoomcamp.replay import bundle
from module04 import api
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


@pytest.mark.parametrize("field", ["name", "version", "contract", "sha256"])
def test_mismatched_workload_refuses_startup(monkeypatch, field):
    identity = dict(name="demo", version="1", contract="demo-v1", sha256="a" * 64)
    metadata = api.ModelMetadata(
        **identity, uri="models:/demo/1", format="green-replay-v1", run_id="example"
    )
    monkeypatch.setattr(api, "load_package", lambda: (object(), metadata))
    monkeypatch.setenv("TAXI_EXPECTED_MODEL", json.dumps({**identity, field: "wrong"}))

    async def exercise():
        async with api.lifespan(app):
            pytest.fail("The wrong model became ready")

    with pytest.raises(ValueError, match="workload specification"):
        asyncio.run(exercise())


def test_probes_and_model_lifecycle(monkeypatch):
    model = SimpleNamespace(predict=lambda _: [12.0])
    metadata = api.ModelMetadata(
        name="test",
        version="1",
        uri="models:/test/1",
        format="green-replay-v1",
        contract="green-v1",
        run_id="example",
        sha256="1" * 64,
    )
    monkeypatch.setattr(api, "load_package", lambda: (model, metadata))
    trip = api.ReplayTrip(PULocationID=161, DOLocationID=141, trip_distance=3.5)

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            assert (await client.get("/livez")).status_code == 200
            assert (await client.get("/readyz")).status_code == 503
            with pytest.raises(HTTPException) as error:
                api.predict_v1(trip)
            assert error.value.status_code == 503
            async with api.lifespan(app):
                assert (await client.get("/readyz")).status_code == 200
                assert api.health() == {"status": "ok", "model": metadata.uri}
                key = uuid4()
                one = api.predict_v1(trip, key)
                assert one == api.predict_v1(trip, key)
                assert one.model == metadata and one.duration_minutes == 12.0
                assert (
                    api.predict_v1(trip).prediction_id
                    != api.predict_v1(trip).prediction_id
                )
                app.state.metadata = metadata.model_copy(update={"sha256": "2" * 64})
                assert api.predict_v1(trip, key).prediction_id != one.prediction_id
            assert (await client.get("/readyz")).status_code == 503

    asyncio.run(exercise())


@pytest.mark.parametrize("value", [[float("nan")], [float("inf")], [], [4, 5]])
def test_unusable_prediction_is_not_returned(monkeypatch, value):
    monkeypatch.setattr(
        app.state, "model", SimpleNamespace(predict=lambda _: value), raising=False
    )
    with pytest.raises(HTTPException) as error:
        predict(TaxiTrip(PULocationID=1, DOLocationID=2, trip_distance=1))
    assert error.value.status_code == 503


def test_body_limit_counts_chunks_even_without_content_length():
    async def stream():
        yield b" " * api.MAX_BODY_BYTES
        yield b"{}"

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            for path in ("/predict", "/v1/predict"):
                headers = {"content-type": "application/json"}
                assert (
                    await client.post(path, content=stream(), headers=headers)
                ).status_code == 413
                data = b"{}".ljust(api.MAX_BODY_BYTES)
                assert (
                    await client.post(path, content=data, headers=headers)
                ).status_code == 422

    asyncio.run(exercise())
