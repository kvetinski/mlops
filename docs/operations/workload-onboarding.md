# Onboard an API or scheduled job

[Documentation](../README.md) · [Contract](../../ci/workload.py) · [Chart](../../infrastructure/delivery/chart) · [Conformance suite](../../tests/test_workloads.py)

A workload release is one JSON file. A team owns the container, model, input contract and recovery instructions. The platform checks the declaration and renders Kubernetes resources. The [Green lab](runbooks/green-rollout.md) uses Argo CD and the [Yellow lab](runbooks/yellow-batch.md) applies a suspended CronJob. Adding a file runs validation only.

## Try both paths locally

Use Python 3.12, GNU Make, Helm and a checkout of this repository. The draft and failure examples below also use jq. Setup needs network access once. These checks run without a cluster, a registry login or model files.

```bash
make setup-green
UV_OFFLINE=1 make test-workloads
.venvs/green/bin/python -m ci.workload render workloads/green.json
.venvs/green/bin/python -m ci.workload render workloads/yellow.json
.venvs/green/bin/python -m ci.workload render workloads/templates/batch.json
```

Expect one Rollout, one AnalysisTemplate, one autoscaler and three Services for Green. Yellow and the generic batch template each render a suspended CronJob. The template has illustrative image and model values. Green and Yellow use sample owners and previously measured local digests. The live commands bind fresh build outputs in ignored directories.

## Create a release

1. Copy the [online example](../../workloads/green.json) or [batch template](../../workloads/templates/batch.json) to `workloads/<name>.json`. Choose a unique lowercase name that starts with a letter. Use digits and single internal hyphens as needed. The name must match the filename and fit in 52 characters.
2. Set the owning team, a repository runbook and a unique release label. Record the exact tested image manifest digest and model identity. Replace every example value, including the repository, command arguments and resource sizes. Keep credentials out of these files.
3. Use the table below to choose the workload policy. Confirm the image implements the required signals. Keep a batch schedule suspended until its inputs, outputs, failure handling and permissions have been checked.
4. Run `make check-workloads` for the whole catalog. Run `make test-workloads` with Helm to check the generated pods, Services, schedules and analysis. Review the rendered diff with the owner. Attach the test evidence and known-good release to the change.

For a practice run, these commands create an ignored draft and test it separately. The draft still uses the synthetic batch template. It is safe to render locally.

```bash
mkdir -p build/workloads
jq '.name = "monthly-demo" | .release = "trial-1"' \
  workloads/templates/batch.json > build/workloads/monthly-demo.json
WORKLOAD_PATH=build/workloads/monthly-demo.json make test-workloads
.venvs/green/bin/python -m ci.workload render build/workloads/monthly-demo.json
```

## Contract for `taxi.local/v1`

| Fields | Required behavior |
| --- | --- |
| `kind`, `name`, `owner`, `runbook` | Choose `online` or `batch`. Provide a team slug and an existing Markdown file under `docs/operations/runbooks/`. Describe diagnosis and recovery there. |
| `repository`, `digest`, `release` | Use a registry host and repository path without a tag, a `sha256:` manifest digest with 64 lowercase hex characters, and a release label. Pods receive the digest as `TAXI_RELEASE`. |
| `model` | Supply a name, positive numeric version as a string, versioned contract such as `duration-v1`, and a 64-character lowercase SHA-256 fingerprint. The model version belongs to that workload. The image must compare the expected identity in `TAXI_EXPECTED_MODEL` with the package it actually loads. |
| Optional `secretRefs` | Map up to 16 `WORKLOAD_` environment names to a local Secret `name` and `key`. Use uppercase letters, digits and underscores after the prefix, starting with a letter. The chart uses required `secretKeyRef` entries. Keep values out of arguments, logs and Git. |
| `resources` | Declare positive integer `cpuMillis` and `memoryMiB` under both `requests` and `limits`. Each request must fit its limit. Check memory with the loaded model and reserve capacity for surge pods. |
| `telemetry` | Emit JSON events with a trace ID. Online services expose Prometheus metrics. Batch jobs emit a completion event with status and release, including on failure. The chart records these expectations in pod annotations. |
| Online `rollout` | Use canary delivery, at least two replicas, a maximum at least as large as the minimum, and a CPU target of 1–100%. The first weight must provide at least one replica at minimum scale and stay at or below 50%. Require at least 100 predictions and 99% good responses. |
| Batch `schedule` and `args` | Pass an argument array to the image entrypoint. Use five numeric cron fields in `Etc/UTC` with single spaces, wildcards, ranges or steps. Sunday is 0. Forbid overlaps, set a deadline of 1–86,400 seconds and allow 0–3 retries. Explicitly set `suspend`. |
| Optional batch `dataClaim` | Chart 0.3.0 mounts a pre-provisioned, namespace-local claim at `/data` with group 10001. Use a slug for the name. Omit for jobs without a volume. Review access to the entire claim, ownership and retention before deployment. |

The validator rejects unknown versions, extra or duplicate keys, incompatible fields, missing values and invalid combinations. Its [Pydantic definitions](../../ci/workload.py) are the source for editor schema generation. Cross-field rules, calendar validity and runbook existence still require the validator.

```bash
mkdir -p build/workloads
.venvs/green/bin/python -m ci.workload schema > build/workloads/v1.schema.json
```

### Check failure behavior

Use an intentionally invalid tag. The command must exit nonzero with a digest error before Helm runs.

```bash
mkdir -p build/workloads
jq '.digest = "latest"' workloads/green.json > build/workloads/invalid.json
.venvs/green/bin/python -m ci.workload render build/workloads/invalid.json
```

## CI and deployment

Build the image to run as UID 10001 with all capabilities dropped. The platform disables API token mounting. Review the [namespace budget and network rules](runbooks/workload-security.md) before choosing replica counts or storage endpoints. The batch example needs the `token` key of a namespace-local Secret named `batch-storage`. Provision each required Secret separately or remove the example reference. Restart consumers after rotating environment values. The platform grants no storage access by default.

The repository [checks](../../.github/workflows/checks.yml) call a [read-only workflow](../../.github/workflows/workloads.yml). It discovers all JSON files under `workloads/`, including templates. Run the same suite on a directory or one release from another workflow in this repository.

```yaml
jobs:
  validate:
    uses: ./.github/workflows/workloads.yml
    with:
      path: workloads/green.json
```

A successful check establishes that the declared values reach the rendered resources. It cannot prove ownership, pullability, accuracy or actual telemetry emission. Before enabling a workload, verify the artifact provenance, test the image against its reference input, confirm the destination namespace and inspect runtime signals. Keep the last validated release available for recovery.

- **Online** images serve HTTP on port 8000 with `/livez`, `/readyz` and `/metrics`. Configure Prometheus discovery with the workload name as the job and the Rollouts pod hash as `revision`. The analysis uses `taxi_prediction_slo_total` with a `good` outcome. Green already has [discovery](../../infrastructure/platform/manifests/prometheus.yml) and an [Argo CD Application](../../infrastructure/delivery/application.yaml). Its publisher replaces the example digest, release label and fingerprint with the local build values. The API verifies its loaded package before readiness. See the [abort and recovery drill](runbooks/green-rollout.md).
- **Batch** images must select a deterministic partition, verify the model, write idempotent output and report the outcome. Test a single job in isolation before enabling the schedule. After a failure, suspend new runs, check active jobs, verify the last completed partition and restore the previous release before retrying. The [Yellow drill](runbooks/yellow-batch.md) exercises the same [Module 6 scorer](../../module06/README.md) with a mounted partition. Use its [migration procedure](runbooks/yellow-batch.md#check-a-contract-migration) when updating the chart or consumers.
