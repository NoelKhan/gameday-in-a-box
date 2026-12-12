# gameday-in-a-box. Needs a streamlab checkout next to this folder (or STREAMLAB_DIR).
PYTHON ?= python3
PY ?= .venv/bin/python
SLO_COMPILER ?= .venv/bin/slo-compiler
SCENARIO ?= scenarios/dependency-5xx.yaml

.PHONY: venv rules rules-check up down drill drills test ci ci-fast

venv:
	$(PYTHON) -m venv .venv && .venv/bin/pip install -q -e '.[dev]'

# Recompile the SLO rules with slo-compiler (pip install git+https://github.com/NoelKhan/slo-compiler),
# keep its production output in config/rules/slo, then write the drill-mode copies.
rules:
	rm -rf .data/slo-out
	$(SLO_COMPILER) compile slo/streamlab.yaml -o .data/slo-out
	rm -f config/rules/slo/*.rules.yml config/grafana/dashboards/*.json
	cp .data/slo-out/rules/*.rules.yml config/rules/slo/
	cp .data/slo-out/dashboards/*.json config/grafana/dashboards/
	$(PY) -m gameday rules

rules-check:
	$(PY) -m gameday rules --check

up:
	scripts/stack.sh up

down:
	scripts/stack.sh down

# One drill against a running stack: make drill SCENARIO=scenarios/db-latency.yaml
drill:
	$(PY) -m gameday run $(SCENARIO) --record

# Every scenario on a fresh stack, torn down afterwards
drills:
	scripts/stack.sh up
	rc=0; for s in scenarios/*.yaml; do $(PY) -m gameday run $$s --record || rc=1; done; scripts/stack.sh down; exit $$rc

test:
	$(PY) -m pytest -q

ci:
	ci/run.sh

ci-fast:
	ci/run.sh --fast
