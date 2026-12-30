"""Verify the boundary between the local builder, publisher and Pod admission."""

import json
import stat

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ci.image_policy import ImagePolicy
from ci.workload import ROOT, V1, load

GREEN = load(ROOT / "workloads/green.json")
BATCH = load(ROOT / "workloads/templates/batch.json")
REVISION = "1" * 40
NS = "taxi-green"
POLICY = ROOT / "infrastructure/platform/policy"


@pytest.fixture
def policy(tmp_path):
    (tmp_path / "taxi-lab-control-plane.id").write_text("d" * 64)
    return ImagePolicy(tmp_path)


def decisions(policy):
    return [json.loads(line) for line in policy.log.read_text().splitlines()]


@pytest.mark.parametrize(
    ("spec", "namespace"),
    [
        (GREEN, NS),
        (BATCH, "taxi-yellow"),
        (load(ROOT / "workloads/yellow.json"), "taxi-yellow"),
    ],
)
def test_signed_build_can_be_released_again_and_audited(policy, spec, namespace):
    policy.evaluate("sign", namespace, spec, REVISION)
    assert stat.S_IMODE(policy.key.stat().st_mode) == 0o600
    release = spec.model_copy(update={"release": "promoted"})
    grant = policy.evaluate("verify", namespace, release, REVISION)
    policy.evaluate("published", namespace, release, REVISION, "2" * 40)
    sign, verify, published = decisions(policy)
    assert sign["statement"] == verify["statement"] == published["statement"]
    assert grant == {
        "data": {sign["statement"]: f"{namespace}/{spec.repository}@{spec.digest}"}
    }
    assert verify["decision"] == "allow"
    assert published["release"] == "promoted" and published["commit"] == "2" * 40
    assert published["subject"]["model"] == spec.model.model_dump()
    # Keep parameters, key material and Secret references out of the audit stream.
    assert "secretRefs" not in policy.log.read_text()
    assert "WORKLOAD_STORAGE_TOKEN" not in policy.log.read_text()
    assert policy.key.read_bytes().hex() not in policy.log.read_text()


@pytest.mark.parametrize(
    "change",
    [
        {"digest": "sha256:" + "e" * 64},
        {"repository": "example.org/other"},
        {"name": "alternate"},
        {"owner": "other"},
        {"model": {**GREEN.model.model_dump(), "version": "9"}},
        {"model": {**GREEN.model.model_dump(), "sha256": "0" * 64}},
    ],
)
def test_mismatched_build_cannot_get_a_grant(policy, change):
    policy.evaluate("sign", NS, GREEN, REVISION)
    changed = V1.validate_python({**GREEN.model_dump(), **change})
    with pytest.raises(ValueError, match="signature"):
        policy.evaluate("verify", NS, changed, REVISION)
    assert decisions(policy)[-1]["decision"] == "deny"


def test_verification_never_creates_a_signer_or_replaces_missing_keys(policy):
    with pytest.raises(ValueError, match="signature"):
        policy.evaluate("verify", NS, GREEN, REVISION)
    assert not policy.key.exists()
    policy.evaluate("sign", NS, GREEN, REVISION)
    policy.key.unlink()
    policy.evaluate("verify", NS, GREEN, REVISION)
    with pytest.raises(FileNotFoundError):
        policy.evaluate("sign", NS, GREEN, REVISION)


def test_scope_and_pinned_signer_are_required(policy):
    policy.evaluate("sign", NS, GREEN, REVISION)
    for namespace, revision in [("taxi-yellow", REVISION), (NS, "3" * 40)]:
        with pytest.raises(ValueError, match="signature"):
            policy.evaluate("verify", namespace, GREEN, revision)
    policy.public.write_bytes(
        Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    )
    with pytest.raises(ValueError, match="signature"):
        policy.evaluate("verify", NS, GREEN, REVISION)
    with pytest.raises(ValueError, match="pinned key"):
        policy.evaluate("sign", NS, GREEN, REVISION)


def test_invalid_signature_rejected_and_recorded(policy):
    policy.evaluate("sign", NS, GREEN, REVISION)
    (signature,) = policy.audit.glob("*.sig")
    signature.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="signature"):
        policy.evaluate("verify", NS, GREEN, REVISION)
    assert [r["decision"] for r in decisions(policy)] == ["allow", "deny"]


def test_grant_removal_retains_evidence_for_the_failed_build(policy):
    policy.evaluate("sign", NS, GREEN, REVISION)
    policy.evaluate("revoked", NS, GREEN, REVISION)
    signed, removed = decisions(policy)
    assert removed["decision"] == "revoke"
    assert signed["statement"] == removed["statement"]
    assert (policy.audit / (signed["statement"] + ".sig")).is_file()


def test_scope_matches_only_the_restricted_workload_namespaces():
    namespaces = yaml.safe_load_all(
        (POLICY.parent / "manifests/namespaces.yaml").read_text()
    )
    workloads = {
        ns["metadata"]["name"]: ns["metadata"]["labels"]
        for ns in namespaces
        if ns["metadata"]["labels"]["taxi.local/role"] == "workload"
    }
    assert set(workloads) == {"taxi-green", "taxi-yellow"}
    for labels in workloads.values():
        assert labels["pod-security.kubernetes.io/enforce"] == "restricted"
        assert labels["pod-security.kubernetes.io/enforce-version"] == "v1.36"


def test_admission_fails_closed_and_covers_all_container_types():
    grants, policy, binding = yaml.safe_load_all((POLICY / "images.yaml").read_text())
    config = policy["spec"]
    assert config["failurePolicy"] == "Fail"
    assert grants["data"] == {"initialized": "true"}
    assert binding["spec"]["paramRef"] == {
        **grants["metadata"],
        "parameterNotFoundAction": "Deny",
    }
    assert binding["spec"]["policyName"] == policy["metadata"]["name"]
    assert "Deny" in binding["spec"]["validationActions"]
    scope = config["matchConstraints"]
    assert scope["namespaceSelector"]["matchLabels"] == {"taxi.local/role": "workload"}
    (rule,) = scope["resourceRules"]
    assert set(rule["operations"]) == {"CREATE", "UPDATE"}
    assert set(rule["resources"]) == {"pods", "pods/ephemeralcontainers"}
    for kind in ("containers", "initContainers", "ephemeralContainers"):
        assert (
            f"object.spec.{kind}.map(c, c.image)"
            in config["variables"][0]["expression"]
        )


def test_workload_policy_does_not_grant_runtime_access():
    resources = list(yaml.safe_load_all((POLICY / "workload.yaml").read_text()))
    accounts = [r for r in resources if r["kind"] == "ServiceAccount"]
    assert {r["metadata"]["name"] for r in accounts} == {"taxi-reader", "taxi-runtime"}
    assert all(not r["automountServiceAccountToken"] for r in accounts)
    (binding,) = [r for r in resources if r["kind"].endswith("Binding")]
    assert binding["subjects"] == [{"kind": "ServiceAccount", "name": "taxi-reader"}]
    (role,) = [r for r in resources if r["kind"].endswith("Role")]
    assert all(set(rule["verbs"]) == {"get", "list", "watch"} for rule in role["rules"])
    assert {item for rule in role["rules"] for item in rule["resources"]} == {
        "pods",
        "rollouts",
        "analysisruns",
    }
    policies = {
        r["metadata"]["name"]: r["spec"]
        for r in resources
        if r["kind"] == "NetworkPolicy"
    }
    assert policies["default-deny"] == {
        "podSelector": {},
        "policyTypes": ["Ingress", "Egress"],
    }
    assert policies["serve-http"]["ingress"][0]["ports"] == [
        {"protocol": "TCP", "port": 8000}
    ]
    assert policies["probe-http"]["egress"][0]["to"] == [
        {"podSelector": {"matchLabels": {"taxi.local/role": "online"}}}
    ]
