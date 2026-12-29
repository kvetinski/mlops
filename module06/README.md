# Module 6 — Engineering Best Practices

[Documentation](../docs/README.md) · [Batch contract](../docs/governance/data-contracts.md#yellow-taxi-batch) · [Runtime decision](../docs/decisions/002-environment-isolation.md)

**Project:** DataTalksClub MLOps Zoomcamp 2025 — NYC Yellow Taxi Duration Prediction  
**Scope:** Unit testing, regression testing, S3 integration, code quality, pre-commit, GitHub Actions, Docker packaging, and Terraform with a **local** S3 emulator.

This module scores Yellow Taxi data with the pretrained model from the [Module 4 exercise](../module04/README.md#yellow-taxi-batch-exercise). Both scorers use the same batch dependency group.

## Architecture

```text
                         GitHub Actions
                   lint / tests / integration
                              |
                    Terraform (local only)
                              |
   four-row Parquet fixture -> LocalStack S3 bucket
                              |
                     batch.py (Python)
                  prepare -> encode -> predict
                              |
                output Parquet to LocalStack S3
                              |
                     integration assertions
```

At the unit layer, pure feature transformations are tested with `pytest` without S3. At the integration layer, `integration_test.py` uploads a four-row fixture, executes the real scoring CLI, reads the generated S3 Parquet output, and validates prediction values. Terraform provisions a disposable LocalStack bucket for the CI integration job. The Docker image packages the same batch scorer with the verified course model and locked runtime dependencies.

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

The GitHub Actions workflow is at the **repository root**, where GitHub detects it; it is not nested in `module06/`.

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

Eight batch unit tests passed locally. The historical March 2023 regression provides a reference for the full dataset.

| March 2023 regression metric | Verified result |
| ---------------------------- | --------------: |
| Predictions                  |       3,316,216 |
| Mean minutes                 |         14.2039 |
| Std. dev. minutes            |          6.2475 |

To repeat the large March run, ensure `module04/homework/data/yellow_tripdata_2023-03.parquet` exists, then run:

```bash
.venvs/batch/bin/python module06/homework/batch.py 2023 3
```

The tests use tiny in-memory fixtures by default; the large regression job is intentionally separate.

## LocalStack S3 integration

The legacy pinned LocalStack image is used only for the coursework. Newer authenticated LocalStack versions require an auth token; do not commit tokens. This Compose configuration uses Linux `network_mode: host` because Docker bridge port-forwarding failed on the development workstation when the VPN was enabled. It binds the gateway to `127.0.0.1:4566`.

```bash
docker compose -f module06/homework/compose.localstack.yaml up -d
curl --noproxy '*' -fsS http://127.0.0.1:4566/_localstack/health
make live-batch
```

The S3 endpoint is **required to be loopback** in the integration script, so the test cannot accidentally send records to a real AWS endpoint.

The local Python scorer and the built image each passed the fixture against a separate loopback LocalStack bucket.

| Check                            |        Actual value |
| -------------------------------- | ------------------: |
| Input fixture uploaded           |         3,277 bytes |
| Valid rows after duration filter |                   2 |
| Mean predicted duration          |     18.1386 minutes |
| Std. dev.                        |      5.0585 minutes |
| Prediction sum                   | **36.2773 minutes** |
| End-to-end verification          |          **Passed** |

The small fixture contains four rows; only two have durations within 1–60 minutes. The uploaded-byte count varies with PyArrow versions. The scorer supports `INPUT_FILE_PATTERN`, `OUTPUT_FILE_PATTERN`, and `S3_ENDPOINT_URL` for S3-compatible paths.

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

The build script creates a minimal temporary Docker context containing only `batch.py`, the root project manifest and lock, and the checksummed course model. It avoids sending the repository's large datasets to the Docker daemon.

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

The [repository workflow](../.github/workflows/checks.yml) checks all six modules. The [batch workflow](../.github/workflows/module06-ci.yml) adds the following checks when batch code or shared dependencies change.

1. Install the batch group, run Ruff and unit tests, and verify the course model.
2. Build the image, start LocalStack, and provision the test bucket with Terraform.
3. Run the container against S3 and compare the output to the model’s expected predictions.
4. On a manual workflow dispatch with `publish_image=true`, transfer the tested image to the publish job and push it to GHCR. Ordinary pushes and pull requests do not publish.

## One-command local verification

Start LocalStack and install Terraform first. This command applies Terraform to the local emulator.

```bash
bash module06/scripts/verify_local.sh
```

This runs lint, format check, unit tests, Terraform validation, Terraform apply, LocalStack integration, Docker build and containerized S3 scoring. It intentionally leaves the local S3 emulator and Terraform state available for examination. It does **not** commit or push anything.

2025 assignment: https://github.com/DataTalksClub/mlops-zoomcamp/blob/main/cohorts/2025/06-best-practices/homework.md
