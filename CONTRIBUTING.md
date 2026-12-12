# Contributing to gameday-in-a-box

Issues and pull requests are welcome. Accepted pull requests may be applied upstream and synced
back, so your commit can land with a different hash. Please follow the
[code of conduct](CODE_OF_CONDUCT.md).

## Setup and checks

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
ci/run.sh --fast      # ruff, scenario validation, drill-rule staleness, promtool (if found), replay tests
ci/run.sh             # + one real drill on the overlay stack (needs Docker and a streamlab checkout)
```

The fast stage never touches Docker: it replays recordings of real drills (`tests/fixtures/*.jsonl`).
If you change a scenario's timings or the runner's polling, record new fixtures with
`make up && make drill SCENARIO=... && make down` and copy the run's `api-recording.jsonl` into
`tests/fixtures/`.

Don't edit `config/rules/slo/` or `config/rules/drill/` by hand: change `slo/streamlab.yaml` and
run `make rules` (needs [slo-compiler](https://github.com/NoelKhan/slo-compiler) installed in the venv).
