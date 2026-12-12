"""gameday CLI: rules, validate, run, report."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import drill, report
from . import scenario as scen
from .clients import Alertmanager, Docker, Grafana, Prometheus, Toxiproxy
from .faults import build
from .load import HttpLoad, NullLoad
from .runner import Runner
from .transport import FakeClock, HttpTransport, RealClock, RecordingTransport, ReplayTransport

ROOT = Path(__file__).resolve().parents[2]


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def cmd_rules(a) -> int:
    src, dst = Path(a.src), Path(a.dst)
    if a.check:
        stale = drill.check_dir(src, dst, a.factor)
        if stale:
            print(f"drill rules out of date: {', '.join(stale)} (run `make rules`)", file=sys.stderr)
            return 1
        print(f"drill rules up to date ({dst})")
        return 0
    for p in drill.compress_dir(src, dst, a.factor):
        print(f"wrote {p}")
    return 0


def cmd_validate(a) -> int:
    rc = 0
    for f in a.files:
        try:
            s = scen.load(Path(f))
            print(f"ok   {f}: {s.name}, fault {s.fault.type}, {len(s.expect)} expectation(s)")
        except (scen.ScenarioError, OSError) as e:
            print(f"FAIL {f}: {e}", file=sys.stderr)
            rc = 1
    return rc


def cmd_run(a) -> int:
    s = scen.load(Path(a.scenario)).scaled(a.timeout_scale)
    if a.replay:
        clock = FakeClock()
        transport = ReplayTransport.load(Path(a.replay), clock)
        docker, load = Docker(dry=True), NullLoad()
    else:
        clock = RealClock()
        transport = HttpTransport()
        docker = Docker()
        api = env("GAMEDAY_API_URL", "http://127.0.0.1:18080")
        load = NullLoad() if a.no_load else HttpLoad(api + s.load_path, s.load_rps)
    if a.record:
        transport = RecordingTransport(transport, clock)
    prom = Prometheus(transport, env("GAMEDAY_PROMETHEUS_URL", "http://127.0.0.1:19090"))
    am = Alertmanager(transport, env("GAMEDAY_ALERTMANAGER_URL", "http://127.0.0.1:19093"))
    grafana_url = "" if a.no_grafana else env("GAMEDAY_GRAFANA_URL", "http://127.0.0.1:13001")
    grafana = Grafana(transport, grafana_url, "admin", env("GAMEDAY_GRAFANA_PASSWORD", "gameday"))
    tp = Toxiproxy(transport, env("GAMEDAY_TOXIPROXY_URL", "http://127.0.0.1:18474"))

    runner: Runner
    injector = build(s.fault, tp, docker, lambda kind, text: runner.log(kind, text))
    runner = Runner(s, prom, am, grafana, injector, clock, load)
    result = runner.run().to_dict()

    stamp = datetime.fromtimestamp(result["started_at"], tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_dir = Path(a.out) / f"{stamp}-{s.name}"
    text = None
    if a.narrative:
        text = report.narrative(
            HttpTransport(timeout=300), env("OLLAMA_URL", "http://127.0.0.1:11434"), a.model, result
        )
        print("narrative: " + ("written" if text else "Ollama not reachable, skipped"))
    tl, md = report.write(run_dir, result, text)
    loki = env("GAMEDAY_LOKI_URL", "")
    if loki and not a.replay:
        print("loki: " + ("timeline pushed" if report.push_loki(HttpTransport(), loki, result) else "unreachable"))
    if a.record and isinstance(transport, RecordingTransport):
        transport.save(run_dir / "api-recording.jsonl")
    print(f"timeline: {tl}\nreport:   {md}")
    return {"pass": 0, "fail": 1}.get(result["verdict"], 2)


def cmd_report(a) -> int:
    run_dir = Path(a.run_dir)
    result = json.loads((run_dir / "timeline.json").read_text())
    result.pop("version", None)
    text = None
    if a.narrative:
        text = report.narrative(
            HttpTransport(timeout=300), env("OLLAMA_URL", "http://127.0.0.1:11434"), a.model, result
        )
    _, md = report.write(run_dir, result, text)
    print(md)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gameday", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("rules", help="compress slo-compiler rules into drill-mode rules")
    r.add_argument("--src", default=str(ROOT / "config/rules/slo"))
    r.add_argument("--dst", default=str(ROOT / "config/rules/drill"))
    r.add_argument("--factor", type=int, default=20)
    r.add_argument("--check", action="store_true", help="fail if the drill rules are stale")
    r.set_defaults(fn=cmd_rules)

    v = sub.add_parser("validate", help="check scenario files")
    v.add_argument("files", nargs="+")
    v.set_defaults(fn=cmd_validate)

    model = env("GAMEDAY_OLLAMA_MODEL", "hf.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF:Q4_K_M")
    u = sub.add_parser("run", help="run one drill against the overlay stack")
    u.add_argument("scenario")
    u.add_argument("--out", default=str(ROOT / "runs"))
    u.add_argument("--timeout-scale", type=float, default=1.0, help="multiply every deadline (CI uses 2)")
    u.add_argument("--record", action="store_true", help="save every API exchange to api-recording.jsonl")
    u.add_argument("--replay", help="replay an api-recording.jsonl on a fake clock instead of live APIs")
    u.add_argument("--no-load", action="store_true")
    u.add_argument("--no-grafana", action="store_true")
    u.add_argument("--narrative", action="store_true", help="ask a local Ollama model for a narrative")
    u.add_argument("--model", default=model)
    u.set_defaults(fn=cmd_run)

    p = sub.add_parser("report", help="re-render report.md from a run's timeline.json")
    p.add_argument("run_dir")
    p.add_argument("--narrative", action="store_true")
    p.add_argument("--model", default=model)
    p.set_defaults(fn=cmd_report)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
