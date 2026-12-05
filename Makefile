# HDFC MF FAQ Assistant. Recipe lines are indented with TABs.
SHELL := /bin/bash
VENV ?= .venv
PY ?= $(VENV)/bin/python
PYTEST ?= $(PY) -m pytest
RUFF ?= $(PY) -m ruff
BOOTSTRAP_PY ?= $(shell command -v python3.11 || command -v python3)
OFFLINE ?=

.DEFAULT_GOAL := help

.PHONY: help setup check-env load discover chunk embed export serving-assets ingest check-retrieval tune-threshold ask serve serve-files golden eval smoke-llm refresh \
	test test-network lint gate-0 gate-1 gate-2 gate-3 gate-4 gate-5 gate-6 gate-7 gate-8

help: ## Show targets
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

setup: ## Create venv, install dependencies, cache the embedding model and the serving model
	$(BOOTSTRAP_PY) -m venv $(VENV)
	$(PY) -m pip install --disable-pip-version-check -r requirements-build.txt -r requirements-dev.txt
	$(PY) scripts/fetch_model.py
	$(PY) scripts/fetch_serving_assets.py

check-env: ## Which required hosts are reachable; is a Groq key set
	$(PY) scripts/check_env.py

load: ## Phase 1: load the five allowlisted pages (OFFLINE=1 re-parses data/raw)
	$(PY) -m ingest.load $(if $(OFFLINE),--offline,)

discover: ## Phase 1: analyse the pages and refresh docs/source_schema.md (OFFLINE=1: no network)
	$(PY) scripts/discover_source.py --all $(if $(OFFLINE),--offline,)

chunk: ## Phase 2: chunk the processed documents into data/chunks.jsonl
	$(PY) -m ingest.chunk

embed: ## Phase 3: embed the chunks into ChromaDB (rebuilds and verifies the index)
	$(PY) -m ingest.embed

export: ## Phase 8: export the Chroma index to serving/index, the files the serving path reads (CHECK=1: only check)
	$(PY) scripts/export_serving.py $(if $(CHECK),--check,)

serving-assets: ## Phase 8: fetch the ONNX model and tokenizer into serving/model, checked by SHA-256
	$(PY) scripts/fetch_serving_assets.py

sanity: ## Phase 3: ten fixed queries against the index (informational)
	$(PY) scripts/sanity_retrieval.py

ingest: load chunk embed export ## Phases 1-3 in order, then the export the serving path reads

check-retrieval: ## Phase 4: run the golden questions through prepare + retrieve against the targets
	$(PY) scripts/check_retrieval.py

tune-threshold: ## Phase 4: score distributions and a suggested MIN_SIM (EMBED=normalized|raw to compare)
	$(PY) scripts/tune_threshold.py $(if $(EMBED),--embed $(EMBED),)

serve: ## Phase 6: run the API and the chat page at http://127.0.0.1:8000 (NO_LLM=1: facts only; ARGS="--port 9000")
	HF_HUB_OFFLINE=1 $(PY) -m app.main $(if $(NO_LLM),--no-llm,) $(ARGS)

golden: ## Phase 7: rebuild eval/golden.jsonl from the loaded pages (CHECK=1: only check that it is current)
	$(PY) scripts/build_golden.py $(if $(CHECK),--check,)

serve-files: ## Phase 8: serve the way Vercel does, from the files and the ONNX model (NO_LLM=1: facts only)
	HF_HUB_OFFLINE=1 VECTOR_BACKEND=files $(PY) -m app.main $(if $(NO_LLM),--no-llm,) $(ARGS)

eval: ## Phase 7: the golden-set evaluation; writes eval/report.md and report.json (NO_LLM=1: facts only)
	$(PY) eval/run_eval.py --out eval/ $(if $(NO_LLM),--no-llm,)

ask: ## Phase 5: one question through the whole pipeline: make ask Q="Expense ratio of HDFC Mid Cap Fund?" [NO_LLM=1]
	$(PY) -m app.pipeline $(if $(NO_LLM),--no-llm,) "$(Q)"

smoke-llm: ## Phase 5: five real questions against Groq (needs GROQ_API_KEY and api.groq.com)
	$(PY) scripts/smoke_llm.py

refresh: ingest eval ## Reload the pages, rebuild the index, re-run the evaluation (stops if a page's figures changed: make golden)

test: ## Run the offline test suite
	$(PYTEST) -q

test-network: ## Also run tests marked 'network'
	$(PYTEST) -q --run-network

lint: ## ruff lint and format check
	$(RUFF) check .
	$(RUFF) format --check .

gate-0: ## Phase 0 exit gate
	$(RUFF) check .
	$(PYTEST) -q
	$(PY) scripts/check_env.py

gate-1: ## Phase 1 exit gate
	$(RUFF) check .
	$(PYTEST) tests/test_sources.py tests/test_fetch.py tests/test_extract.py tests/test_load.py tests/test_discover.py -q
	$(PY) -m ingest.load --check

gate-2: ## Phase 2 exit gate (also re-checks that a second run reproduces the files exactly)
	$(RUFF) check .
	$(PYTEST) tests/test_text.py tests/test_tokenizer.py tests/test_aliases.py tests/test_chunk.py tests/test_fixtures.py -q
	$(PY) -m ingest.chunk
	$(PY) -m ingest.chunk --check

gate-3: ## Phase 3 exit gate: rebuild and verify the index, then ask the ten sanity questions
	$(RUFF) check .
	$(PYTEST) tests/test_chroma.py tests/test_offline.py tests/test_embed.py tests/test_sanity_retrieval.py -q
	$(PY) -m ingest.embed
	$(PY) -m ingest.embed --check
	$(PY) scripts/sanity_retrieval.py

gate-4: ## Phase 4 exit gate: the existing index is sound, tests pass, the golden targets are met
	$(RUFF) check .
	$(PYTEST) tests/test_text.py tests/test_aliases.py tests/test_query_prep.py tests/test_retrieve.py tests/test_retrieval_eval.py -q
	$(PY) -m ingest.embed --check
	$(PY) scripts/check_retrieval.py

gate-5: ## Phase 5 exit gate: tests, then the real pipeline on the real pages with no model
	$(RUFF) check .
	$(PYTEST) tests/test_guardrails.py tests/test_router.py tests/test_prompts.py tests/test_llm.py tests/test_llm_sdk.py tests/test_fallback.py tests/test_generate.py tests/test_compose.py tests/test_corpus.py tests/test_pipeline.py tests/test_check_pipeline.py tests/test_smoke_llm.py -q
	$(PY) -m ingest.embed --check
	$(PY) scripts/check_pipeline.py

gate-6: ## Phase 6 exit gate: unit tests, the demo prompts on the real app, then the browser tests
	$(RUFF) check .
	$(PYTEST) tests/test_api.py tests/test_ratelimit.py tests/test_runtime.py tests/test_schemas.py tests/test_ui_assets.py tests/test_demo.py tests/test_check_demo.py tests/test_compose.py tests/test_logging.py -q
	$(PY) -m ingest.embed --check
	$(PY) scripts/check_demo.py
	$(PYTEST) tests/e2e -q -m e2e

gate-7: ## Phase 7 exit gate: lint, every test, the golden set is current, every target is met, the browser tests
	$(RUFF) check .
	$(RUFF) format --check .
	$(PYTEST) -q
	$(PY) -m ingest.embed --check
	$(PY) scripts/build_golden.py --check
	$(PY) eval/run_eval.py --out eval/
	$(PYTEST) tests/e2e -q -m e2e

gate-8: ## Phase 8 exit gate: the serving path equals the built one, the Vercel files agree, a clean Python 3.12 runs it
	$(RUFF) check .
	$(RUFF) format --check .
	$(PY) scripts/fetch_serving_assets.py --check
	$(PY) scripts/export_serving.py --check
	$(PYTEST) -q
	$(PY) scripts/check_slim_runtime.py
	VECTOR_BACKEND=files $(PY) eval/run_eval.py --no-llm --out /tmp/hdfc-mf-faq-files-eval
	VECTOR_BACKEND=files $(PY) scripts/check_retrieval.py
	VECTOR_BACKEND=files $(PYTEST) tests/e2e -q -m e2e
