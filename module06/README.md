# Module 6 — Engineering Best Practices

[Documentation](../docs/README.md) · [Batch contract](../docs/governance/data-contracts.md#yellow-taxi-batch) · [Runtime decision](../docs/decisions/002-environment-isolation.md)

**Project:** DataTalksClub MLOps Zoomcamp 2025 — NYC Yellow Taxi Duration Prediction  
**Scope:** Unit testing, regression testing, S3 integration, code quality, pre-commit, GitHub Actions, Docker packaging, and Terraform with a **local** S3 emulator.

This module scores Yellow Taxi data with the pretrained model from the [Module 4 exercise](../module04/README.md#yellow-taxi-batch-exercise). Both local CLIs use the [same scorer](../src/mlops_zoomcamp/yellow_batch.py) and batch dependency group. The separate homework base image ships its own model.

## Architecture

```text
                         GitHub Actions
                   lint / tests / integration
                              |
                    Terraform (local only)
                              |
       Parquet fixtures -> LocalStack S3 bucket
                              |
                     batch.py (Python)
                  prepare -> encode -> predict
                              |
                Parquet + manifest to LocalStack S3
                              |
                     integration assertions
```

Offline tests exercise feature transformations and real Parquet files with a tiny estimator. The [integration test](homework/integration_test.py) uploads populated and empty fixtures to S3, executes the scorer and verifies both outputs. Terraform provisions a disposable LocalStack bucket for the CI integration job. The Docker image packages the same batch scorer with the verified course model and locked runtime dependencies.

## Repository structure

```text
module06/
├── README.md                         # This is the only README for Module 6
├── Makefile                          # Local development commands
├── .pre-commit-config.yaml           # Git hooks
├── Dockerfile.batch                  # Reproducible batch image
├── homework/
│   ├── batch.py                      # Refactored batch scorer
│   ├── integration_test.py           # End-to-end S3 test
│   ├── compose.localstack.yaml       # LocalStack S3 emulator
│   ├── model.sha256                  # Pinned course model digest
│   └── tests/                        # Unit tests
├── scripts/
│   ├── fetch_model.sh                # Download and verify the pinned binary
│   ├── build_image.sh                # Minimal Docker build context
│   └── verify_local.sh               # Final local verification
└── terraform/
    ├── versions.tf
    ├── main.tf
    ├── variables.tf
    └── .terraform.lock.hcl            # Provider selections

.github/workflows/module06-ci.yml    # CI and optional GHCR release
```

The workflow calls [the shared checks](../.github/workflows/checks.yml) and [the batch test script](../ci/test_batch.sh) from the repository root.

The [Yellow workload](../workloads/yellow.json) runs the same scorer in the optional [Kubernetes lab](../docs/operations/runbooks/yellow-batch.md). Use `make yellow-migration` to test reader compatibility locally or `make yellow-check` after `make green-up` to test the deployed image. The lab passes `--data-dir /data` to select `/data/in/YYYY-MM.parquet` and `/data/out/YYYY-MM.parquet`. This option takes precedence over the input and output pattern variables.

## Prerequisites

Use Linux, GNU Make and Python 3.12 with `venv`. Docker with Compose is needed for the S3 emulator and image. Install Terraform CLI 1.6 or newer for the infrastructure exercise. Run commands from the repository root.

```bash
make setup-batch
make model
```

The [root lock](../uv.lock) pins scikit-learn 1.5.0 and includes boto3 in the container runtime. `make model` fetches [the course model at a fixed revision](scripts/fetch_model.sh) only if missing. It verifies [the checked-in digest](homework/model.sha256) before installing the file in `module04/homework/`. An unexpected digest stops the command and preserves the existing file. Investigate before loading any unexpected pickle. Ordinary unit tests do not need the binary.

## Quality and regression testing

```bash
make -f module06/Makefile format       # Applies Ruff fixes intentionally
make -f module06/Makefile check        # Lint + format check + unit tests
make -f module06/Makefile hooks-install  # Optional repository-wide Ruff hooks
make -f module06/Makefile hooks-check
```

Two local runs over March 2023 at the same output path produced byte-identical Parquet and manifest files. Every ride ID and prediction matched the saved Module 4 and Module 6 outputs.

| March 2023 regression metric | Verified result |
| ---------------------------- | --------------: |
| Input rows                   |       3,403,766 |
| Excluded by duration         |          87,550 |
| Predictions                  |       3,316,216 |
| Mean minutes                 |         14.2039 |
| Std. dev. minutes            |          6.2475 |

To repeat the large March run, ensure `module04/homework/data/yellow_tripdata_2023-03.parquet` exists, then run the scorer and verifier.

```bash
.venvs/batch/bin/python module06/homework/batch.py 2023 3
.venvs/batch/bin/python module06/homework/batch.py 2023 3 --verify
```

## Verify a batch output

The scorer writes `module06/homework/output/yellow_tripdata_2023-03_predictions.parquet` followed by `yellow_tripdata_2023-03_predictions.parquet.manifest.json`. The same suffix applies to S3 keys. The [manifest](../docs/architecture/data-flow.md#yellow-taxi-batch) records what was scored, the model and runtime used, exclusions, output hash and summary statistics.

Use `--verify` with the same partition and output path. It reads the manifest and Parquet without loading the original data or model. It checks that provenance fields are present and hashes are well formed. It also checks the partition, output path, bytes, SHA-256, [schema](../docs/governance/data-contracts.md#yellow-taxi-batch), row counts, unique partition-prefixed IDs, finite predictions and summary statistics. A successful check establishes internal consistency. Compare the recorded input and model hashes against the intended sources to establish which run you have.

| Situation | Expected result or recovery |
| --- | --- |
| Empty input with the required columns or no eligible trips | A typed zero-row file and a manifest with null mean and standard deviation. The scorer hashes the model file and skips deserialization and inference. |
| Missing file or required column, duplicate ride ID or invalid prediction | Scoring fails before publication. Check the input and model. Previous outputs can still exist. |
| Missing manifest or a mismatch after interruption | Stop consumption. Check that no writer is active, rerun scoring for the intended partition and verify again. |

**Use one writer per output path.** Each local file is replaced atomically. S3 uses two object writes. The Parquet and manifest can become visible at different times on either backend. Use distinct destinations to retain multiple runs. The scorer reads one partition into memory.

## LocalStack S3 integration

The legacy pinned LocalStack image is used only for the coursework. Newer authenticated LocalStack versions require an auth token; do not commit tokens. This Compose configuration uses Linux `network_mode: host` because Docker bridge port-forwarding failed on the development workstation when the VPN was enabled. It binds the gateway to `127.0.0.1:4566`.

```bash
docker compose -f module06/homework/compose.localstack.yaml up -d
curl --noproxy '*' -fsS http://127.0.0.1:4566/_localstack/health
make live-batch
```

The S3 endpoint is **required to be loopback** in the integration script, so the test cannot accidentally send records to a real AWS endpoint.

Both the Python CLI and the Module 6 image passed the populated January and empty February checks on loopback LocalStack.

| Check                            |        Actual value |
| -------------------------------- | ------------------: |
| January input rows               |                   4 |
| Valid rows after duration filter |                   2 |
| Mean predicted duration          |     18.1386 minutes |
| Std. dev.                        |      5.0585 minutes |
| Prediction sum                   | **36.2773 minutes** |
| End-to-end verification          |          **Passed** |

The January fixture retains two rows with durations within 1–60 minutes. The February check also compares the empty output schema to January’s. Set `INPUT_FILE_PATTERN`, `OUTPUT_FILE_PATTERN` and `S3_ENDPOINT_URL` for S3-compatible paths. For standalone scoring, keep the endpoint explicit to avoid using the AWS SDK defaults.

## Terraform — Infrastructure as Code

Terraform provisions one disposable **LocalStack-only** S3 bucket. The AWS provider is configured with fake credentials, region `us-east-1`, an explicit loopback S3 endpoint and credential/metadata validation disabled. **Never use this configuration against a real AWS account.**

```bash
make -f module06/Makefile tf-validate
make -f module06/Makefile tf-plan
make -f module06/Makefile tf-apply
terraform -chdir=module06/terraform output bucket_name
```

Expected bucket: `nyc-duration-iac`. This is intentionally distinct from the original integration test's default `nyc-duration` bucket.

Test the actual Terraform-created bucket:

```bash
S3_BUCKET=nyc-duration-iac \
S3_ENDPOINT_URL=http://127.0.0.1:4566 \
make -f module06/Makefile integration
```

`terraform init` produces `module06/terraform/.terraform.lock.hcl`. **Commit the provider lockfile** for reproducible future installations; never commit `.terraform/`, `terraform.tfstate*`, secret values, or plan files. Terraform state is retained only on the developer's machine in this example.

When finished, optionally destroy the disposable bucket **before** shutting down LocalStack:

```bash
make -f module06/Makefile tf-destroy
docker compose -f module06/homework/compose.localstack.yaml down
```

**Caveat:** The Terraform example provisions an S3 bucket for integration testing, not real AWS Kinesis/Lambda/ECR infrastructure. The latter requires AWS credentials, deployment decisions, and production security design beyond a free local course implementation.

## Container packaging

The build script creates a minimal temporary Docker context containing `batch.py`, the shared scoring, trip and telemetry modules, the root project manifest and lock, and the checksummed course model. It avoids sending the repository's large datasets to the Docker daemon.

Scoring and verification emit separate JSON events on stderr. The build records a source revision by default. Set `TAXI_RELEASE` to the deployed manifest digest at launch to [trace a job to its image](../docs/operations/runbooks/runtime.md#diagnose-a-failed-job).

```bash
bash module06/scripts/build_image.sh
make -f module06/Makefile image-smoke
# With LocalStack running on Linux, run real S3 scoring in the image.
make -f module06/Makefile image-integration
```

If Docker build networking requires the earlier host-network workaround:

```bash
DOCKER_BUILD_NETWORK=host bash module06/scripts/build_image.sh
```

The container uses Python 3.12, a non-root user, and the locked runtime dependencies. The CLI accepts a year and a month; point input and output paths to mounted directories or S3 when running actual batch predictions.

## CI/CD — GitHub Actions

The [delivery workflow](../.github/workflows/module06-ci.yml) runs the [shared offline and API checks](../.github/workflows/checks.yml) alongside the batch job. The batch job tests a single image by its Docker ID, scans its exported archive with Syft and compares the installed Python environment with `uv.lock`. A change to the image, inventory or integration results blocks promotion.

Use `make ci-batch` for an isolated test with automatic cleanup. The [release runbook](../docs/operations/runbooks/batch-release.md) explains the evidence files, independent approval and promotion by digest. The [local prerequisites](../CONTRIBUTING.md#test-the-delivery-workflow) include Skopeo.

## One-command local verification

Start LocalStack and install Terraform first. This command applies Terraform to the local emulator.

```bash
bash module06/scripts/verify_local.sh
```

This runs lint, format check, unit tests, Terraform validation, Terraform apply, LocalStack integration, Docker build and containerized S3 scoring. It intentionally leaves the local S3 emulator and Terraform state available for examination. It does **not** commit or push anything.

2025 assignment: https://github.com/DataTalksClub/mlops-zoomcamp/blob/main/cohorts/2025/06-best-practices/homework.md
