# Run from the repository root. Keep each model's Python environment isolated.
PYTHON ?= python3.12
export UV_CACHE_DIR ?= $(CURDIR)/.venvs/uv-cache
UV := .venvs/tools/bin/uv
GREEN := .venvs/green/bin
BATCH := .venvs/batch/bin
MONITORING := .venvs/monitoring/bin
GROUPS := green monitoring batch
SOURCES := ci conftest.py infrastructure/platform infrastructure/delivery src tests module01 module02 module03 module04 module05 module06

.PHONY: setup $(addprefix setup-,$(GROUPS)) check deps lint typecheck test model compare-features \
        live-api live-pipeline live-monitoring live-batch notebook-green notebook-batch ci-api ci-batch \
        observability-up observability-down live-observability replay-monitoring live-replay test-replay-db \
        incident-drill test-alerts test-canary platform-tools platform-up platform-verify platform-down \
        green-up green-drill green-scale security-check yellow-check yellow-migration check-workloads test-workloads \
        recovery-drill

setup: $(addprefix setup-,$(GROUPS))

$(UV):
	$(PYTHON) -m venv .venvs/tools
	.venvs/tools/bin/python -m pip install --disable-pip-version-check uv==0.14.0

$(addprefix setup-,$(GROUPS)): setup-%: $(UV)
	UV_PROJECT_ENVIRONMENT=.venvs/$* $(UV) sync --locked --python $(PYTHON) --group $*

notebook-green notebook-batch: notebook-%: $(UV)
	UV_PROJECT_ENVIRONMENT=.venvs/notebook-$* $(UV) sync --locked --python $(PYTHON) --group $* --group notebook

check: deps lint typecheck check-workloads test

export WORKLOAD_PATH ?= workloads

check-workloads: setup-green
	$(GREEN)/python -m ci.workload check -- "$$WORKLOAD_PATH"

test-workloads: setup-green
	$(GREEN)/python -m ci.workload check --helm -- "$$WORKLOAD_PATH"
	$(GREEN)/python -m pytest -q tests/test_workloads.py tests/test_green_rollout.py tests/test_image_policy.py

deps: setup
	$(UV) pip check --python $(GREEN)/python
	$(UV) pip check --python $(MONITORING)/python
	$(UV) pip check --python $(BATCH)/python

lint: setup-green
	$(GREEN)/ruff check $(SOURCES)
	$(GREEN)/ruff format --check $(SOURCES)

typecheck: setup-green
	$(GREEN)/mypy

test: setup
	$(GREEN)/python -m pytest -q tests module02/tests module03/tests module04/tests
	$(MONITORING)/python -m pytest -q module05/tests
	$(BATCH)/python -m pytest -q module06/homework/tests

model:
	bash module06/scripts/fetch_model.sh

compare-features: setup-green
	$(GREEN)/python -m module02.compare_features

live-api: setup-green
	$(GREEN)/python -m pytest -q -m integration module04/tests

live-pipeline: setup-green
	bash module03/run_checks.sh --live

live-monitoring: setup-monitoring
	bash module05/run_checks.sh --live

replay-monitoring: setup-green setup-monitoring
	$(MONITORING)/python -m module05.src.seasonal
	@set -e; run=$$($(GREEN)/python -m module05.src.replay score); \
	echo "Replay run $$run"; \
	$(GREEN)/python -m module05.src.replay labels --run "$$run" --as-of 2024-04-03; \
	$(MONITORING)/python -m module05.src.check_replay --run "$$run"

live-replay: setup-monitoring
	$(MONITORING)/python -m module05.src.check_replay

test-replay-db: setup-green
	$(GREEN)/python -m pytest -q -m integration tests/test_replay.py

live-batch: setup-batch model
	$(MAKE) -f module06/Makefile integration

ci-api: setup-green
	bash ci/test_api.sh

ci-batch: setup-batch model
	bash ci/test_batch.sh

observability-up:
	docker compose -f infrastructure/observability/compose.yaml up -d

observability-down:
	docker compose -f infrastructure/observability/compose.yaml down

live-observability: setup-batch model
	$(BATCH)/python -m module05.src.check_runtime

incident-drill: setup-green
	@env -i PATH="$(PATH)" HOME="$(HOME)" NO_PROXY=localhost,127.0.0.1 \
		MLFLOW_DISABLE_TELEMETRY=true MLFLOW_DISABLE_AGENT_HINT=1 \
		MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR=false TAXI_MODEL_NAME=green-incident \
		$(GREEN)/python -m module05.src.incident

test-alerts:
	docker run --rm --network none --entrypoint promtool \
		-v "$(CURDIR)/infrastructure/observability:/etc/prometheus:ro" -w /etc/prometheus \
		prom/prometheus:v3.5.0 test rules objectives.test.yml

test-canary: setup-green
	$(GREEN)/python infrastructure/delivery/check_analysis.py

platform-tools:
	bash infrastructure/platform/tools.sh

platform-up platform-verify platform-down: platform-tools
	bash infrastructure/platform/platform.sh $(@:platform-%=%)

green-up: setup-green platform-up
	bash infrastructure/platform/platform.sh controllers
	bash infrastructure/platform/platform.sh green

security-check: setup-green platform-tools
	bash infrastructure/platform/platform.sh security

recovery-drill: setup-green platform-tools
	bash infrastructure/platform/platform.sh recovery

yellow-check: test-workloads setup-batch model platform-tools
	bash module06/scripts/check_cluster.sh

yellow-migration: setup-green setup-batch model
	bash module06/scripts/check_migration.sh

green-drill: setup-green
green-drill green-scale: platform-tools
	bash infrastructure/platform/platform.sh $(@:green-%=%)
