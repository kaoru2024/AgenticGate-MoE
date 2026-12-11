# AgenticGate-MoE - Windows-friendly make targets (run from the repo root).
PY := .venv/Scripts/python.exe

.PHONY: help install test lint bank selftest doctor engine-up engine-down gateway mock smoke compose-lint helm-lint clean

help:
	@echo "install      create venv and install the project"
	@echo "test         run the offline test suite"
	@echo "lint         ruff check"
	@echo "bank         validate the 50-task bank"
	@echo "selftest     gold/anti-gold proof for every task"
	@echo "doctor       environment + model inventory report"
	@echo "engine-up    start the default engine (16 GB guard)"
	@echo "engine-down  stop the engine"
	@echo "gateway      run the gateway on :7070"
	@echo "mock         run the deterministic mock engine on :8099"
	@echo "smoke        doctor + task bank validation"

install:
	uv venv .venv
	uv pip install --python $(PY) -e ".[dev]"

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check .

bank:
	$(PY) -m eval_harness.cli bank validate

selftest:
	$(PY) -m eval_harness.cli bank selftest

doctor:
	$(PY) -m eval_harness.cli doctor

engine-up:
	$(PY) -m eval_harness.cli engine start --config configs/engine/llama-iq4xs-hybrid.yaml

engine-down:
	$(PY) -m eval_harness.cli engine stop --config configs/engine/llama-iq4xs-hybrid.yaml

gateway:
	$(PY) -m gateway --config configs/gateway.yaml

mock:
	$(PY) scripts/mock_engine.py --port 8099

smoke: doctor bank

compose-lint:
	docker compose -f deploy/compose/docker-compose.yml --env-file deploy/compose/.env.example config -q

helm-lint:
	helm lint deploy/helm/agenticgate

clean:
	$(PY) -c "import shutil; shutil.rmtree('results', ignore_errors=True)"
