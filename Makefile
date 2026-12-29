# Run from the repository root. Keep each model's Python environment isolated.
PYTHON ?= python3.12
export UV_CACHE_DIR ?= $(CURDIR)/.venvs/uv-cache
UV := .venvs/tools/bin/uv
GREEN := .venvs/green/bin
BATCH := .venvs/batch/bin
MONITORING := .venvs/monitoring/bin
GROUPS := green monitoring batch
SOURCES := ci conftest.py src tests module01 module02 module03 module04 module05 module06

.PHONY: setup $(addprefix setup-,$(GROUPS)) check deps lint typecheck test model compare-features \
        live-api live-pipeline live-monitoring live-batch notebook-green notebook-batch ci-api ci-batch \
        observability-up observability-down live-observability

setup: $(addprefix setup-,$(GROUPS))

$(UV):
	$(PYTHON) -m venv .venvs/tools
	.venvs/tools/bin/python -m pip install --disable-pip-version-check uv==0.14.0

$(addprefix setup-,$(GROUPS)): setup-%: $(UV)
	UV_PROJECT_ENVIRONMENT=.venvs/$* $(UV) sync --locked --python $(PYTHON) --group $*

notebook-green notebook-batch: notebook-%: $(UV)
	UV_PROJECT_ENVIRONMENT=.venvs/notebook-$* $(UV) sync --locked --python $(PYTHON) --group $* --group notebook

check: deps lint typecheck test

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
