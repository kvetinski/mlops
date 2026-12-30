# Release a Yellow Taxi batch image

[Documentation](../../README.md) / Operations · [Workflow](../../../.github/workflows/module06-ci.yml) · [Local prerequisites](../../../CONTRIBUTING.md#test-the-delivery-workflow) · [Batch contract](../../governance/data-contracts.md#yellow-taxi-batch)

The release unit is one Linux batch image. Preserve its **manifest digest** in the deployment record. The Docker ID identifies the image configuration. The registry manifest also identifies the layers. A rebuild from the same revision can produce a different manifest.

Pass that manifest digest as `TAXI_RELEASE` at launch. [Job traces and logs](runtime.md#diagnose-a-failed-job) then carry the same identifier as the release record. The image itself contains the source revision, since the manifest digest is available only after the build.

## Check a candidate locally

Run from the repository root after [setup](../../../CONTRIBUTING.md#first-checkout).

```bash
UV_OFFLINE=1 make check
make ci-api
make ci-batch
```

| Gate | Evidence to inspect |
| --- | --- |
| Offline | Data eligibility, schema and model compatibility, segment thresholds, recovery, QA and [delivery policy tests](../../../tests/test_delivery.py). |
| Workloads | The [shared suite](../workload-onboarding.md) checks the workload catalog and verifies the rendered Helm resources. It runs without deployment credentials. |
| Green replay | The [fixture](../../../ci/green_fixture.py) trains on synthetic trips, checks validation segments and registers a pipeline in temporary SQLite. The [HTTP check](../../../ci/test_api.sh) verifies its run ID and reference prediction inside the API image. This fixture cannot establish real-world accuracy. Only the batch image is eligible for publication. |
| Infrastructure | [Terraform](../../../module06/terraform) must reject an invalid bucket, create the requested loopback LocalStack bucket and produce a second plan with no changes. A missing bucket fails the release test. |
| Batch | [Integration](../../../module06/homework/integration_test.py) runs the image by ID, compares two retained predictions with the pinned model and verifies populated and empty Parquet outputs. |
| Inventory | [Syft](https://oss.anchore.com/docs/guides/sbom/scan-targets/) scans the exported archive into a CycloneDX software bill of materials (SBOM). The [policy](../../../ci/evidence.py) compares the Python distributions under `/workspace/.venv` with the applicable locked batch requirements. Missing, unexpected and changed versions fail the job. |

The SBOM also lists other container components. The automated comparison covers the application Python environment only. It does not assess known vulnerabilities. The provenance is unsigned. Its integrity depends on the trusted workflow and the proof passed directly between jobs.

## Inspect the evidence

Use the directory printed by `make ci-batch`. For the following example, set `out` to that path. The commands inspect local evidence and simulate a changed archive in an isolated directory. They require no login.

```bash
out=build/batch.REPLACE_ME
jq '{revision, dirty, manifest, image_id, model_sha256, locked_runtime}' "$out/provenance.json"
jq '{prediction_sum, rows: .fixture.output.rows, empty: .empty.output.rows}' "$out/integration.json"
proof=$(sha256sum "$out/provenance.json" | cut -d' ' -f1)
.venvs/batch/bin/python -m ci.evidence verify "$out" "$proof"

# Reuse the original proof. A successful verification here would be a failure.
(
  set -eu
  trial=$(mktemp -d)
  trap 'rm -rf "$trial"' EXIT
  cp "$out"/*.json "$trial/"
  printf 'changed' > "$trial/image.tar"
  if .venvs/batch/bin/python -m ci.evidence verify "$trial" "$proof" >"$trial/log" 2>&1; then
    exit 1
  fi
  grep -F 'image.tar differs from the build job' "$trial/log"
)
```

Computing a local proof checks consistency only. In CI the test job sends the SHA-256 of `provenance.json` separately from the uploaded files. The record binds the Git revision, workflow run, lock and build inputs, model digest, test results, SBOM and archive. Review the fixture's contract, input hash and runtime in `integration.json`. The test data measures regression behavior only.

## Request and approve publication

1. A repository administrator configures the [GitHub environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments) named `batch-release`. Restrict deployment to `main`, require reviewers and prevent self-review. If review rules are unavailable, keep publication disabled. Ensure the repository has write access to its GHCR package.
2. Dispatch **Taxi checks and batch delivery** on `main` with `publish_image` enabled. A push, pull request, other ref or rerun cannot publish. Use a fresh dispatch for a new attempt.
3. Review the digest in the job summary and download `batch-evidence` within 30 days. Match the intended revision, model, runtime and test outcomes. Reject unexpected changes. The archive is kept for seven days on release requests. Approve only while it is available.
4. The publish job reads the [run's review history](https://docs.github.com/en/rest/actions/workflow-runs#get-the-review-history-for-a-workflow-run) and requires another person to approve this environment. Missing approval, an incomplete job or a changed artifact blocks delivery. Only this job can write packages.
5. [Skopeo](https://manpages.debian.org/unstable/skopeo/skopeo-copy.1.en.html) copies the tested archive to `ghcr.io/<owner>/<repo>:module06-<commit>` with digest preservation. The job compares the reported digest and copies by that digest to `:module06`. Use the resulting `ghcr.io/<owner>/<repo>@sha256:…` in deployments.

## Recover a failed release

- **Test or inventory failure.** Inspect the first failed check. Verify the pinned model and lock, fix the cause and rerun the checks. Preserve the previous deployment.
- **Approval or evidence failure.** Check the reviewer, environment and artifact expiry. Start a fresh dispatch after correcting the problem. Keep the original evidence for investigation.
- **Interrupted registry transfer.** Inspect both tags against the recorded digest. The revision tag may have been written before the moving tag changed. If the release is unsuitable, point consumers to the previous known-good digest and repeat the [batch verification](../../../module06/README.md#verify-a-batch-output) on a separate output key. Releasing an image does not change existing deployments.
