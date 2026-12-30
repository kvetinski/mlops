# Verify workload access and image approvals

[Documentation](../../README.md) · [Threat model](../../governance/threat-model.md) · [Green rollout](green-rollout.md) · [Checks](../../../infrastructure/delivery/security.sh)

Run these commands from the repository root on a trusted host. Use the [Green prerequisites](green-rollout.md#start-the-lab). Start with a fresh disposable lab if the existing build predates signing. Preserve needed evidence and volumes before [teardown](local-platform.md#tear-down).

```bash
make test-workloads
make green-up
make security-check
```

The first command checks the contracts, rendered Pod templates and local signature verifier without Docker. The live check requires a healthy baseline. It samples 100 predictions, tests authorization using impersonated service accounts and saves `security.log` in the printed `build/delivery/run.*/` directory. Look for `Verified workload security controls`. A denial must match the specific expected reason. A broken API server or DNS lookup fails the check.

| Check | Expected result |
| --- | --- |
| Reader in Green or Yellow | Can list its own Pods. Cannot create Pods or read Secrets. The Green reader cannot list Yellow Pods. |
| Runtime and discovery | Runtime cannot list Pods, read Secrets or patch image approvals. The observability identity can list Green Pods only across the two workloads. |
| Image policy | The signed digest passes in Green. Its mutable tag, an unsigned digest, an unsigned init or ephemeral container and the same Green digest in Yellow fail server dry runs. Altering the packaged model fingerprint fails host verification. |
| Resources and privileges | A four-CPU request exceeds the namespace budget. Privilege escalation fails Pod Security admission. |
| Network and Secrets | The client resolves and connects to Green. Shared MLflow is healthy before and after a blocked connection. A second Pod receives a temporary key through the chart's required Secret reference without a mounted API token. The check deletes the test Pods and Secret. |

Each namespace allows eight Pods, requests totaling three CPUs and 4 GiB of memory, and limits totaling eight CPUs and 8 GiB. Budget for a maximum of four Green replicas, a surge Pod and the test clients. Policy installation alone does not prove traffic isolation. Run the live test after changing the network plugin.

## Trace a release

```bash
taxi_kubectl() {
  build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig --context kind-taxi-lab "$@"
}
taxi_kubectl -n taxi-green get quota,networkpolicy,rolebinding
taxi_kubectl get validatingadmissionpolicy signed-images.taxi.local -o yaml
taxi_kubectl -n taxi-platform get configmap approved-images -o json | jq .data
audit="build/platform/audit/$(cat build/platform/taxi-lab-control-plane.id)"
jq -c '[.time,.action,.decision,.release,.subject.image,.subject.model.sha256,.commit]' "$audit/decisions.jsonl"
```

The host records signing, verification, publication and grant removal. A Green `published` event identifies the in-cluster Git commit. Check Argo CD health and the current ReplicaSet separately. The [Yellow drill](yellow-batch.md) records signing and verification, then saves the directly applied CronJob in `build/yellow.*/cron.json`. It also checks that Green denies the approved Yellow image.

Match the statement ID to its detached `.sig` file and the public key `signer.pub`. A deliberate `policy-probe` denial comes from the changed fingerprint test. Kubernetes dry-run results from `make security-check` are in `security.log`. The local lab does not collect a general Kubernetes API audit log.

Run `make green-drill` to test a signed fault image. After recovery, expect a `revoked` event and a denied dry run for that digest. The stable image must stay approved. If interrupted while the fault image is active, first restore service using the [rollout runbook](green-rollout.md#inspect-and-recover). Inspect the grant list before resuming the lab.

## Respond to an unexpected result

- **Missing or invalid signature.** Stop publication. Compare the fixture, model, owner, build revision, public key and local release records. Never sign an existing registry entry to silence a failure. If the key or audit directory is lost, recreate the disposable lab and rebuild from a reviewed checkout.
- **Unexpected permission or connectivity.** Stop the drill and inspect the namespace labels, RoleBindings, the admission binding, policy parameters and `kube-system` kindnet logs. Verify that the policy engine started. Reapply the platform from reviewed files and repeat the entire check. Treat unexpected access as a failed check even if the API is healthy.
- **Suspected compromise.** Stop using the lab. Preserve the evidence needed for review, rotate any exposed credentials and destroy the disposable environment. Rebuild with a fresh signer. Do not copy `build/platform/image-signing.key`, the kubeconfig, or Secret values into evidence bundles.

`make platform-down` removes the lab and its private signing key. The per-cluster public evidence directory and delivery logs remain under ignored `build/`. Use the saved directory name after teardown because the active cluster ID file is removed.
