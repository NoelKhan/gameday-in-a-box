"""Replay real drills (recorded against the live overlay stack) through the runner on a fake clock.

The recordings in tests/fixtures/ are the api-recording.jsonl files of real runs (`gameday run --record`).
They pin the Prometheus and Alertmanager API shapes and the timings the drills actually measured.
"""

import pytest
from conftest import FIXTURES, SCENARIOS

from gameday import report
from gameday import scenario as scen
from gameday.clients import Alertmanager, Docker, Grafana, Prometheus, Toxiproxy
from gameday.faults import build
from gameday.runner import Runner
from gameday.transport import FakeClock, ReplayTransport


def replay(fixture, s):
    clock = FakeClock()
    t = ReplayTransport.load(FIXTURES / fixture, clock)
    docker = Docker(dry=True)
    holder = {}
    inj = build(s.fault, Toxiproxy(t, "http://x"), docker, lambda k, m: holder["r"].log(k, m))
    runner = Runner(
        s,
        Prometheus(t, "http://x"),
        Alertmanager(t, "http://x"),
        Grafana(t, "http://x"),
        inj,
        clock,
        echo=lambda _m: None,
    )
    holder["r"] = runner
    return runner.run(), t, docker


@pytest.mark.parametrize(
    "fixture,name,ttd,ttr",
    [
        ("dependency-5xx-pass.jsonl", "dependency-5xx", 20, 95),
        ("db-latency-pass.jsonl", "db-latency", 60, 85),
        ("api-crash-loop-pass.jsonl", "api-crash-loop", 30, 55),
    ],
)
def test_recorded_drills_pass_with_the_measured_timings(fixture, name, ttd, ttr):
    s = scen.load(SCENARIOS / f"{name}.yaml")
    r, _, _ = replay(fixture, s)
    assert r.verdict == "pass", r.reason
    o = r.outcomes[0]
    assert o.ttd == pytest.approx(ttd, abs=5.5)
    assert o.ttr == pytest.approx(ttr, abs=5.5)
    md = report.render(r.to_dict())
    assert f"# Gameday: {name} - PASS" in md


def test_recorded_crash_loop_drives_docker():
    r, _, docker = replay("api-crash-loop-pass.jsonl", scen.load(SCENARIOS / "api-crash-loop.yaml"))
    verbs = [c[1] for c in docker.calls]
    assert verbs[0] == "kill" and verbs[-1] == "start" and verbs.count("kill") >= 3
    assert all(c[2] == "gameday-api-1" for c in docker.calls)


def test_the_6h_30m_pair_bounds_clear_time():
    """The first real drill failed: 90s was too tight to clear. The 6h/30m pair's short window is 90s
    in drill mode, so the page keeps firing ~90s after recovery. Scenarios now allow 150s."""
    s = scen.load(SCENARIOS / "dependency-5xx.yaml")
    tight = scen.Scenario(
        s.name,
        s.description,
        s.fault,
        [scen.Expectation(e.alert, e.labels, e.fires_within, 90) for e in s.expect],
        s.baseline,
        s.settle_max,
        s.load_rps,
        s.load_path,
        s.poll,
    )
    r, _, _ = replay("dependency-5xx-slow-clear.jsonl", tight)
    assert r.verdict == "fail"
    assert "still active 90s after recovery" in r.reason
    assert r.outcomes[0].ttd == pytest.approx(25, abs=5.5)


def test_noise_from_other_alerts_lands_in_the_timeline():
    r, _, _ = replay("db-latency-pass.jsonl", scen.load(SCENARIOS / "db-latency.yaml"))
    texts = [e.text for e in r.events if e.kind == "alert"]
    assert any("SLOErrorBudgetBurnTicket" in t for t in texts)
