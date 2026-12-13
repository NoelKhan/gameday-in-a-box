"""Quiet expectations (an alert that must not fire), a configurable up query and extra fault types.

llm-gameday uses all three: its drills show which SLO pages and which stays silent on the same fault.
"""

import pytest
from fakes import make_runner, scenario

from gameday import report
from gameday import scenario as scen

LOUD = {"alert": "A", "labels": {"slo": "s1"}, "fires_within": "60s", "resolves_within": "60s"}


def test_quiet_alert_that_stays_quiet_passes_and_holds_the_fault_for_its_window():
    s = scenario(expect=[LOUD, {"alert": "B", "fires_within": "45s", "quiet": True}])
    runner, _, _, _ = make_runner(s)
    r = runner.run()
    assert r.verdict == "pass", r.reason
    quiet = r.outcomes[1]
    assert quiet.quiet and quiet.passed and quiet.ttd is None and "stayed quiet" in quiet.reason
    assert r.recovered_at - r.fault_at >= 45  # A fired at 20s, but B is watched until 45s
    md = report.render(r.to_dict())
    assert "(must stay quiet)" in md and "watched 45s" in md


def test_quiet_alert_that_fires_fails():
    s = scenario(expect=[LOUD, {"alert": "A", "labels": {"service": "api"}, "fires_within": "30s", "quiet": True}])
    runner, _, _, _ = make_runner(s)
    r = runner.run()
    assert r.verdict == "fail"
    assert "must stay quiet" in r.outcomes[1].reason
    assert r.outcomes[0].passed  # the loud one still fired and cleared


def test_a_scenario_needs_at_least_one_loud_alert():
    with pytest.raises(scen.ScenarioError, match="at least one alert that must fire"):
        scenario(expect=[{"alert": "B", "fires_within": "30s", "quiet": True}])


def test_up_query_defaults_to_streamlab_and_can_be_set():
    assert scenario().up_query == 'up{job="streamlab-api"}'
    s = scenario(up_query='up{job="llm-gateway"}')
    assert s.up_query == 'up{job="llm-gateway"}' and s.scaled(2).up_query == s.up_query
    runner, stack, _, _ = make_runner(s)
    runner.run()
    assert any("llm-gateway" in str(r[2]) for r in stack.requests if r[0] == "prometheus")


def test_extra_fault_types_are_accepted_only_when_named():
    doc = {"name": "x", "fault": {"type": "ollama_evict", "model": "m"}, "expect": [LOUD]}
    with pytest.raises(scen.ScenarioError, match="fault.type"):
        scen.parse(doc)
    s = scen.parse(doc, fault_types={"ollama_evict"})
    assert s.fault.type == "ollama_evict" and s.fault.params == {"model": "m"}
