# gameday-in-a-box

Chaos drills for [streamlab](https://github.com/NoelKhan/streamlab) that **prove the alerts fire**.

A Compose overlay puts Toxiproxy, Prometheus, Alertmanager and Grafana around streamlab's own
stack. A YAML scenario injects one fault (Postgres latency, a dependency that refuses connections,
a crash-looping API) and asserts things like "the availability page reaches Alertmanager within
90 seconds and clears within 150 seconds of recovery". Every run writes a timeline and a markdown
report with time to detect (TTD), time to recover (TTR) and a postmortem draft.

"How do you know your alerts work?" gets a measured answer instead of "we wrote them carefully".

## What the drills measured

These are real runs on a laptop (Docker Desktop, 6 GB), with the alert windows compressed x20
(drill mode, see below). The full reports are in [docs/examples/](docs/examples/).

| Scenario         | Fault                                      | Alert                                 | TTD | TTR | Result |
| ---------------- | ------------------------------------------ | ------------------------------------- | --- | --- | ------ |
| `dependency-5xx` | Toxiproxy disables the Postgres proxy      | `SLOErrorBudgetBurnPage` availability | 20s | 95s | pass   |
| `db-latency`     | +800 ms on every Postgres reply            | `SLOErrorBudgetBurnPage` latency      | 60s | 85s | pass   |
| `api-crash-loop` | API container killed every 10 s (4 s down) | `StreamlabApiCrashLooping`            | 30s | 55s | pass   |

The first `dependency-5xx` run **failed**, and that was the useful part: the page kept firing
for about 95 s after the database came back, while the scenario allowed 90 s. The slow pair of
the multi-window alert (6h/30m in production, 18m/90s in drill mode) cannot clear until its short
window has no errors in it. In production that is roughly 30 minutes of "still paging" after a
fix. The scenario now allows 150 s, and the recording of the failed run is kept as a test
([tests/test_replay.py](tests/test_replay.py)).

[docs/alert-review.md](docs/alert-review.md) shows how to predict these times before a drill and
how to review an alert from its report.

Other things the drills showed:

- A crash-looping API stops exporting metrics, so the SLO alerts go **quiet** exactly when they are
  needed. Only a target-health alert catches it, which is why `config/rules/gameday.rules.yml` exists.
- The ticket alerts fire as a side effect of both SLO drills. The timeline records this
  noise, so you can decide whether it is acceptable.

## Quick start

You need Docker (about 1 GB free for the lean stack), Python 3.10+ and a streamlab checkout
**next to this folder**:

```
workspace/
  streamlab/          git clone https://github.com/NoelKhan/streamlab
  gameday-in-a-box/   this repo
```

Set `STREAMLAB_DIR` if your streamlab checkout lives elsewhere. Only `make up`, `make drill(s)` and
the full `ci/run.sh` need it; the fast CI and the tests run without streamlab or Docker.

```bash
make venv PYTHON=python3.12                     # .venv with the runner (any Python 3.10+)
make up                                         # builds the streamlab API image the first time
make drill SCENARIO=scenarios/dependency-5xx.yaml
make down                                       # removes containers and volumes
make drills                                     # all three scenarios on a fresh stack, then down
```

While the stack is up: API <http://127.0.0.1:18080>, Prometheus <http://127.0.0.1:19090>,
Alertmanager <http://127.0.0.1:19093>, Grafana <http://127.0.0.1:13001> (anonymous viewer; admin
password `gameday`, set `GAMEDAY_GRAFANA_PASSWORD` to change it). The ports are chosen so that a
running streamlab dev stack is left alone.

Each run writes `runs/<time>-<scenario>/`:

- `report.md`: verdict, alert table (pending, firing, notified, TTD, TTR against their budgets),
  load per phase, timeline and a postmortem draft
- `timeline.json`: the same as data
- `api-recording.jsonl` (with `--record`): every Prometheus, Alertmanager, Grafana and Toxiproxy
  exchange, replayable with `gameday run --replay`

Options: `--timeout-scale 2` doubles every deadline, `--narrative` asks a local Ollama model for a
narrative paragraph (default `hf.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF:Q4_K_M`, override with
`GAMEDAY_OLLAMA_MODEL`), `--no-grafana` skips annotations. With `GAMEDAY_PROFILES=logs make up`
Loki starts as well, and `GAMEDAY_LOKI_URL=http://127.0.0.1:13100` pushes each timeline into it.

## A scenario

```yaml
name: dependency-5xx
description: The database refuses connections; GET /api/videos fails with 500s.
load: { rps: 10, path: /api/videos }
baseline: 30s # healthy traffic first; an expected alert firing here aborts the run
fault:
  type: proxy_down # or latency (latency_ms, jitter_ms) or crash_loop (container, down_for, up_for)
  proxy: postgres
  hold_max: 2m # the fault is removed as soon as every alert fired, or after this
expect:
  - alert: SLOErrorBudgetBurnPage
    labels: { slo: streamlab-api-availability }
    fires_within: 90s # fault start -> active in Alertmanager
    resolves_within: 150s # fault removed -> gone from Alertmanager and not firing in Prometheus
  - alert: SLOErrorBudgetBurnTicket # optional: an alert that must NOT reach Alertmanager
    labels: { slo: streamlab-api-availability }
    fires_within: 60s # watched this long after fault start; the fault stays on until then
    quiet: true
```

`up_query` (default `up{job="streamlab-api"}`) is the PromQL that must equal 1 before a run starts.
Other packages can add fault types: `scenario.parse(doc, fault_types={...})` passes their
parameters through, and they build their own injectors
(llm-gameday does this for Ollama and Toxiproxy toxics).

A run goes **settle** (Prometheus and Alertmanager ready, API scraped as up, none of the expected
alerts active from an earlier drill) → **baseline** under load → **fault** (Grafana annotation
opened) → **recovery** (annotation closed) → **verdict**. A run that cannot settle, or whose
alert fires before any fault (a false positive), is `aborted`, not passed. The fault is always
removed, even if the runner crashes.

Exit codes: 0 pass, 1 fail, 2 aborted.

## How it fits together

```
          load (runner threads) ─────────────┐
                                             ▼
  gameday runner ──► Toxiproxy :18474 ──► [ toxiproxy ] ──► postgres        (streamlab compose)
        │  docker kill/start ───────────► [ api ] ──────────┘
        │                                    │ /metrics every 5s
        ├── /api/v1/alerts ◄──── [ gd-prometheus ] drill rules (slo-compiler x20) + gameday.rules.yml
        ├── /api/v2/alerts ◄──── [ gd-alertmanager ] group_wait 5s, null receiver
        └── annotations ───────► [ gd-grafana ] slo-compiler error-budget dashboards
```

- **The overlay** ([compose.gameday.yaml](compose.gameday.yaml)) is used as
  `docker compose -f ../streamlab/infra/compose.yaml -f compose.gameday.yaml` (see
  [scripts/stack.sh](scripts/stack.sh)). It doesn't change streamlab. It points the API's
  `DATABASE_URL` at Toxiproxy, moves the published ports and swaps the API healthcheck to
  `/healthz` (the lean profile leaves SeaweedFS out). The compose project is called `gameday`.
- **Alerts** come from [slo-compiler](https://github.com/NoelKhan/slo-compiler) (a companion
  project that compiles OpenSLO-style YAML into tested burn-rate rules), run on [slo/streamlab.yaml](slo/streamlab.yaml). Its production output is committed in
  `config/rules/slo/`, and `gameday rules` writes drill copies to `config/rules/drill/`. The
  generated Grafana dashboards are in `config/grafana/dashboards/`. So the repo works without
  slo-compiler installed; `make rules` regenerates everything when it is installed.
- **Detection** is the first poll (every 5 s) that finds the alert active in Alertmanager, because
  that is when a person would be told. The Prometheus pending and firing times are reported too,
  so you can see whether the time went to the rule's `for`, the windows, or Alertmanager.

### Drill mode

Real burn-rate alerts use windows from 5 minutes to 30 days and `for: 2m`, so a real drill would
take hours. Drill mode divides every range selector, `for` and `keep_firing_for` by 20 (5m → 15s, 1h → 3m,
6h → 18m, `for: 2m` → 6s), and Prometheus scrapes and evaluates every 5 s. The burn-rate thresholds
are unchanged, so the alert logic is the one you ship, on a faster clock. Recording rule names keep
their production suffix (`slo:sli_error:ratio_rate5m` covers 15 s in drill mode), because they are
slo-compiler's output contract. Multiply drill TTD/TTR by about 20 to estimate production times.

## CI

`ci/run.sh --fast` (the pre-push gate and GitHub Actions) runs ruff, validates the scenarios,
checks the drill rules match the committed slo-compiler output, runs `promtool check rules` when
promtool is around, and runs the tests. The tests replay **recordings of real drills** on a fake
clock (`tests/fixtures/*.jsonl`), so the runner, the assertions and the report run against real
Prometheus and Alertmanager API responses with no Docker. Scripted fakes cover what the
recordings don't: an alert that never fires, a false positive during the baseline, a stack that
never settles, Grafana being down, and a runner crash in the middle of a fault.

`ci/run.sh` (full) adds the `drill` stage. It runs `dependency-5xx` for real with every deadline
doubled, on a fresh stack that is always torn down. It skips cleanly when Docker, streamlab or 2 GB
of Docker memory are missing.

## Honest limits

- Times are measured by polling, so they are accurate to about 5 s. Drill mode is a model of
  production timing, not a measurement of it.
- One API instance, one endpoint under load (`GET /api/videos`), traffic from the runner itself.
  There is no k6 and no realistic mix yet.
- The crash-loop alert is hand-written at drill scale. It is not generated or compressed.
- Alertmanager has a null receiver: the drill proves the alert reaches Alertmanager, not that a
  page reaches a phone.
- The Ollama narrative from a 1.5B model is a rough first draft at best. It is labelled as such
  and is off by default.
- The latency scenario depends on `GET /api/videos` making a database round trip, as it does in
  streamlab today.

## Layout

```
compose.gameday.yaml   the overlay       scenarios/       the three drills
config/                prometheus, alertmanager, toxiproxy, grafana, rules (slo, drill, gameday)
slo/streamlab.yaml     SLO source        src/gameday/     runner, faults, clients, drill, report
scripts/stack.sh       up/down           tests/           unit + replay tests, recorded fixtures
ci/run.sh, ci/drill.sh local CI          docs/examples/   reports from real drills
```

## Contributing

Issues and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md) and the
[code of conduct](CODE_OF_CONDUCT.md). [ROADMAP.md](ROADMAP.md) lists the v2 ideas.

## Licence

MIT. See [LICENSE](LICENSE).
