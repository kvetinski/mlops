"""Release checks use tiny local fixtures, a fresh SQLite registry and no live services."""

import asyncio
from types import SimpleNamespace

import mlflow
import numpy as np
import pandas as pd
import pytest
from mlflow import MlflowClient
from sklearn.ensemble import RandomForestRegressor
from sklearn.feature_extraction import DictVectorizer

from mlops_zoomcamp import registry
from mlops_zoomcamp.config import HPO_EXPERIMENT, MODEL_NAME
from mlops_zoomcamp.green_data import CONTRACT_VERSION, SPLITS
from mlops_zoomcamp.registry import load_replay, log_replay, uri
from mlops_zoomcamp.replay import (
    EXAMPLE,
    INPUTS,
    bundle,
    encoder_digest,
    replay_records,
    validate_bundle,
)
from module02 import release
from module02.preprocess_data import prepare_replay
from module02.study import checked_audit, ranked_trials, study_tags
from module04 import api, package_model


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(release, "LOCK_DIR", tmp_path / "locks")
    for name in ("MLFLOW_RUN_ID", "MLFLOW_EXPERIMENT_ID", "MLFLOW_EXPERIMENT_NAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    monkeypatch.setenv("MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR", "false")
    database = f"sqlite:///{tmp_path}/test.db"
    old_tracking, old_registry = mlflow.get_tracking_uri(), mlflow.get_registry_uri()
    mlflow.set_tracking_uri(database)
    mlflow.set_registry_uri(database)
    try:
        yield MlflowClient()
    finally:
        mlflow.set_registry_uri(old_registry)
        mlflow.set_tracking_uri(old_tracking)


def test_scoped_selection_excludes_other_studies_failed_and_stale_trials(client):
    experiment = client.create_experiment(HPO_EXPERIMENT)
    audit = {"contract": CONTRACT_VERSION}
    tags = study_tags(audit)
    parent = client.create_run(experiment, tags={**tags, "purpose": "tuning"})
    study = parent.info.run_id

    def trial(score, status="FINISHED", **overrides):
        child = client.create_run(
            experiment, tags={**tags, "mlflow.parentRunId": study, **overrides}
        )
        client.log_metric(child.info.run_id, "rmse", score)
        client.set_terminated(child.info.run_id, status)
        return child.info.run_id

    trial(0.1, "FAILED")
    trial(0.2, audit_sha256="old")
    trial(0.3, data_contract="old")
    trial(0.4, **{"mlflow.parentRunId": "another-parent"})
    valid = trial(4.9)
    with pytest.raises(ValueError, match="completed tuning"):
        ranked_trials(client, study, audit)
    client.set_terminated(study)
    assert [r.info.run_id for r in ranked_trials(client, study, audit)] == [valid]
    with pytest.raises(ValueError, match="completed tuning"):
        ranked_trials(client, study, {**audit, "changed": True})


def test_bundle_roundtrip_and_offline_service(client, tmp_path, monkeypatch):
    for month in SPLITS.values():
        start = pd.Timestamp(month + "-01")
        pd.DataFrame(
            {
                "lpep_pickup_datetime": [start, start],
                "lpep_dropoff_datetime": start + pd.to_timedelta([10, 15], unit="m"),
                "PULocationID": [161, 162 if month == SPLITS["train"] else 1],
                "DOLocationID": [141, 142],
                "trip_distance": [3.5, 1.2],
            }
        ).to_parquet(tmp_path / f"green_tripdata_{month}.parquet")
    output = tmp_path / "output"
    prepare_replay(tmp_path, output)
    audit = checked_audit(output)
    encoder = DictVectorizer()
    raw = pd.concat(
        [EXAMPLE, EXAMPLE.assign(PULocationID=162, DOLocationID=142, trip_distance=1.2)]
    )
    X = encoder.fit_transform(replay_records(raw))
    model = RandomForestRegressor(n_estimators=2, random_state=42).fit(X, [10, 15])
    expected = model.predict(X)
    experiment = client.create_experiment("registry")
    with mlflow.start_run(experiment_id=experiment):
        model_uri = log_replay(encoder, model, audit)
        version = mlflow.register_model(model_uri, MODEL_NAME).version
    restored, metadata = load_replay(uri(version))
    monkeypatch.setattr(registry, "MODEL_VERSION", "")
    release.switch(client, None, str(version))
    assert registry.selected_version(client) == str(version)
    monkeypatch.setattr(registry, "MODEL_VERSION", "17")
    assert registry.selected_version(client) == "17"
    assert metadata["encoder_sha256"] == encoder_digest(encoder)
    np.testing.assert_allclose(restored.predict(raw), expected)
    np.testing.assert_allclose(
        mlflow.pyfunc.load_model(uri(version)).predict(raw), expected
    )
    assert (
        release.compare({"candidate": version}, tmp_path)["scores"]["2023-02"][
            "candidate"
        ]["unseen"]["rows"]
        == 1
    )

    other = DictVectorizer().fit(replay_records(raw.assign(PULocationID=3)))
    with pytest.raises(ValueError, match="Encoder mapping"):
        validate_bundle(bundle(other, model), metadata)
    with pytest.raises(ValueError, match="Feature code"):
        validate_bundle(restored, {**metadata, "feature_code_sha256": "changed"})

    (output / "dv.pkl").write_bytes(b"mismatched")
    with pytest.raises(ValueError, match="dv.pkl differs"):
        checked_audit(output)
    directory = tmp_path / "serving"
    package_model.install(version, directory)
    monkeypatch.setattr(api, "ARTIFACTS_DIR", directory)
    monkeypatch.setattr(
        mlflow,
        "get_logged_model",
        lambda **kw: pytest.fail("Startup attempted registry access"),
    )

    async def check_startup():
        async with api.lifespan(api.app):
            assert api.health()["model"] == uri(version)
            identity = api.model_metadata()
            assert (
                identity.run_id
                == client.get_model_version(MODEL_NAME, str(version)).run_id
            )
            assert identity.contract == CONTRACT_VERSION
            assert len(identity.sha256) == 64
            trip = api.TaxiTrip(**EXAMPLE.to_dict("records")[0])
            assert api.predict(trip).duration_minutes == pytest.approx(expected[0])

    asyncio.run(check_startup())

    (tmp_path / "green_tripdata_2023-02.parquet").write_bytes(b"changed")
    with pytest.raises(ValueError, match="val data differs"):
        release.compare({"candidate": version}, tmp_path)


def test_validation_guardrails_and_segments():
    frame = pd.concat([EXAMPLE, EXAMPLE]).assign(duration=[9, 13])

    def predict(data):
        assert list(data) == INPUTS
        return [10, 11]

    model = SimpleNamespace(predict=predict)
    scores = release.segment_scores(model, frame, np.array([True, False]))
    assert scores["seen"] == {"rows": 1, "rmse_minutes": 1}
    assert scores["unseen"] == {"rows": 1, "rmse_minutes": 2}
    with pytest.raises(ValueError, match="empty unseen"):
        release.segment_scores(model, frame, np.ones(2, dtype=bool))
    with pytest.raises(ValueError, match="finite prediction"):
        release.segment_scores(
            SimpleNamespace(predict=lambda x: [1, np.nan]),
            frame,
            np.array([True, False]),
        )
    assert release.rejection_reasons({"candidate": scores}) == []
    assert release.rejection_reasons({"candidate": scores, "champion": scores})
    weak = dict(scores, overall={"rmse_minutes": 5.6})
    assert release.rejection_reasons({"candidate": weak})
    regressed = dict(
        scores, overall={"rmse_minutes": 1.1}, unseen={"rmse_minutes": 2.11}
    )
    reasons = release.rejection_reasons({"candidate": regressed, "champion": scores})
    assert len(reasons) == 1 and "unseen" in reasons[0]
    at_limit = dict(regressed, unseen={"rmse_minutes": 2.1})
    assert not release.rejection_reasons({"candidate": at_limit, "champion": scores})


def test_alias_recheck_and_lost_response(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "LOCK_DIR", tmp_path)
    state = {"champion": "2", "previous": "1"}

    def set_alias(name, alias, target):
        if alias == "champion":
            raise TimeoutError
        state[alias] = target

    client = SimpleNamespace(
        get_registered_model=lambda name: SimpleNamespace(aliases=state),
        set_registered_model_alias=set_alias,
    )
    with pytest.raises(ValueError, match="aliases changed"):
        release.switch(client, "1", "3")
    with pytest.raises(TimeoutError):
        release.switch(client, "2", "3")
    assert state == {"champion": "2", "previous": "1"}

    def write_then_timeout(name, alias, target):
        state[alias] = target
        if alias == "champion":
            raise TimeoutError

    client.set_registered_model_alias = write_then_timeout
    with pytest.raises(TimeoutError):
        release.switch(client, "2", "3")
    assert state == {"champion": "3", "previous": "2"}

    client.set_registered_model_alias = lambda name, alias, target: state.update(
        {alias: target}
    )
    client.delete_registered_model_alias = lambda name, alias: state.pop(alias)
    monkeypatch.setattr(release, "load_replay", lambda source: None)
    release.switch(client, "3", "2", rollback=True)
    assert state == {"champion": "2"}
