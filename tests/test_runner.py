from fakes import make_runner, scenario

from gameday.faults import CrashLoop
from gameday.load import NullLoad


def test_alert_fires_and_clears_in_time():
    runner, stack, _, _ = make_runner(scenario())
    r = runner.run()
    o = r.outcomes[0]
    assert r.verdict == "pass", r.reason
    assert o.ttd == 20 and o.ttr == 30
    assert o.pending_at - r.fault_at == 10 and o.prom_firing_at - r.fault_at == 20
    assert r.recovered_at - r.fault_at == 20  # the fault is lifted as soon as every alert fired
    kinds = [e.kind for e in r.events]
    assert kinds.index("fault") < kinds.index("recovery")


def test_alert_that_never_fires_fails_and_the_fault_is_held_to_its_budget():
    runner, stack, _, _ = make_runner(scenario())
    stack.never_fire = True
    r = runner.run()
    assert r.verdict == "fail"
    assert "never fired within 60s" in r.outcomes[0].reason
    assert r.recovered_at - r.fault_at == 60
    assert stack.recovered_at is not None  # the fault was still removed


def test_slow_detection_fails():
    runner, stack, _, _ = make_runner(
        scenario(expect=[{"alert": "A", "labels": {"slo": "s1"}, "fires_within": "15s", "resolves_within": "60s"}])
    )
    stack.firing_after = 40
    r = runner.run()
    assert r.verdict == "fail" and "never fired within 15s" in r.reason


def test_alert_that_does_not_clear_fails():
    runner, stack, _, _ = make_runner(scenario())
    stack.never_clear = True
    r = runner.run()
    assert r.verdict == "fail"
    assert "still active 60s after recovery" in r.outcomes[0].reason
    assert r.outcomes[0].ttd == 20


def test_label_mismatch_is_not_a_detection():
    runner, stack, _, _ = make_runner(
        scenario(expect=[{"alert": "A", "labels": {"slo": "other"}, "fires_within": "30s", "resolves_within": "30s"}])
    )
    r = runner.run()
    assert r.verdict == "fail" and r.outcomes[0].notified_at is None


def test_alert_already_firing_aborts_before_any_fault():
    runner, stack, _, _ = make_runner(scenario())
    stack.firing_from_start = True
    r = runner.run()
    assert r.verdict == "aborted" and "did not settle" in r.reason and "alerts still active" in r.reason
    assert stack.fault_at is None


def test_api_not_scraped_aborts():
    runner, stack, _, _ = make_runner(scenario())
    stack.up = 0
    r = runner.run()
    assert r.verdict == "aborted" and "not scraped as up" in r.reason


def test_false_positive_during_baseline_aborts():
    runner, stack, clock, _ = make_runner(scenario())
    original = stack.state

    def state():
        # quiet while settling, then fires on its own during the baseline
        return "firing" if clock.now() - stack.t0 > 5 else original()

    stack.state = state
    r = runner.run()
    assert r.verdict == "aborted" and "false positive" in r.reason and stack.fault_at is None


def test_grafana_outage_does_not_fail_the_drill():
    runner, stack, _, _ = make_runner(scenario())
    stack.grafana_down = True
    r = runner.run()
    assert r.verdict == "pass"
    assert any("annotation skipped" in e.text for e in r.events)


def test_annotations_mark_fault_start_end_and_recovery():
    runner, stack, _, _ = make_runner(scenario())
    r = runner.run()
    calls = [(m, b) for s, m, _u, b in stack.requests if s == "grafana"]
    assert [m for m, _ in calls] == ["POST", "PATCH", "POST"]
    assert "fault" in calls[0][1]["tags"] and "timeEnd" in calls[1][1]
    assert len(r.annotations) == 2


def test_fault_is_removed_even_when_the_runner_crashes():
    runner, stack, _, _ = make_runner(scenario())

    def boom():
        raise RuntimeError("bug")

    runner.recover = boom
    try:
        runner.run()
    except RuntimeError:
        pass
    assert stack.recovered_at is not None


def test_crash_loop_kills_and_restarts_on_schedule():
    s = scenario(
        fault={"type": "crash_loop", "container": "c1", "down_for": "4s", "up_for": "6s"},
        expect=[{"alert": "A", "labels": {"slo": "s1"}, "fires_within": "30s", "resolves_within": "60s"}],
    )
    runner, stack, clock, docker = make_runner(s)
    stack.never_fire = True
    events = []
    inj = CrashLoop(docker, "c1", 4, 6, lambda k, t: events.append((clock.now(), t)))
    runner.injector = inj
    runner.load = NullLoad()
    r = runner.run()
    assert r.verdict == "fail"
    starts = [t - r.fault_at for t, text in events if text.startswith("restarted c1") and "good" not in text]
    kills = [t - r.fault_at for t, text in events if text.startswith("killed")]
    assert kills[:3] == [0, 10, 20] and starts[:3] == [4, 14, 24]
    assert docker.calls[-1] == ["docker", "start", "c1"]  # left running after recovery
