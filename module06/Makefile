# All targets are invoked from repository root:
# make -f module06/Makefile check
SHELL := /bin/bash
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
BIN := .venvs/batch/bin
DOCKER_IMAGE ?= taxi-batch:module06
TARGET := module06/homework
TF_DIR := module06/terraform

.PHONY: format lint format-check test integration check hooks-install hooks-check tf-fmt tf-init tf-validate tf-plan tf-apply tf-destroy image-build image-smoke image-integration

format:
	cd "$(ROOT)" && $(BIN)/ruff check --fix $(TARGET)
	cd "$(ROOT)" && $(BIN)/ruff format $(TARGET)

lint:
	cd "$(ROOT)" && $(BIN)/ruff check $(TARGET)

format-check:
	cd "$(ROOT)" && $(BIN)/ruff format --check $(TARGET)

test:
	cd "$(ROOT)" && $(BIN)/python -m pytest -q module06/homework/tests

integration:
	sha256sum --check module06/homework/model.sha256
	cd "$(ROOT)" && S3_ENDPOINT_URL="$${S3_ENDPOINT_URL:-http://127.0.0.1:4566}" $(BIN)/python module06/homework/integration_test.py

check: lint format-check test

hooks-install:
	cd "$(ROOT)" && $(BIN)/pre-commit install --config module06/.pre-commit-config.yaml

hooks-check:
	cd "$(ROOT)" && $(BIN)/pre-commit run --config module06/.pre-commit-config.yaml --all-files

tf-fmt:
	cd "$(ROOT)" && terraform -chdir=$(TF_DIR) fmt -check -recursive

tf-init:
	cd "$(ROOT)" && terraform -chdir=$(TF_DIR) init -input=false

tf-validate: tf-init tf-fmt
	cd "$(ROOT)" && terraform -chdir=$(TF_DIR) validate

tf-plan: tf-validate
	cd "$(ROOT)" && terraform -chdir=$(TF_DIR) plan -input=false

tf-apply: tf-validate
	cd "$(ROOT)" && terraform -chdir=$(TF_DIR) apply -input=false -auto-approve

tf-destroy:
	cd "$(ROOT)" && terraform -chdir=$(TF_DIR) destroy -input=false -auto-approve

image-build:
	cd "$(ROOT)" && bash module06/scripts/build_image.sh

image-integration:
	BATCH_IMAGE="$(DOCKER_IMAGE)" $(MAKE) -f module06/Makefile integration

image-smoke:
	docker run --rm "$${DOCKER_IMAGE:-taxi-batch:module06}" --help
