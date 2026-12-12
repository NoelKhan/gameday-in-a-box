import pytest
from conftest import SCENARIOS

from gameday import scenario as scen


def test_shipped_scenarios_are_valid():
    names = {scen.load(p).name for p in SCENARIOS.glob("*.yaml")}
    assert names == {"db-latency", "dependency-5xx", "api-crash-loop"}


def base(**over):
    doc = {
        "name": "x",
        "fault": {"type": "proxy_down", "proxy": "postgres"},
        "expect": [{"alert": "A", "fires_within": "1m", "resolves_within": "2m"}],
    }
    doc.update(over)
    return doc


def test_defaults_and_durations():
    s = scen.parse(base())
    assert s.baseline == 30 and s.poll == 5 and s.load_path == "/api/videos"
    assert s.expect[0].fires_within == 60 and s.expect[0].resolves_within == 120
    assert s.fault.hold_max == 60  # defaults to the longest fires_within


def test_hold_max_never_shorter_than_a_detection_budget():
    s = scen.parse(base(fault={"type": "proxy_down", "proxy": "p", "hold_max": "10s"}))
    assert s.fault.hold_max == 60


@pytest.mark.parametrize(
    "doc,msg",
    [
        (base(fault={"type": "meteor"}), "fault.type"),
        (base(fault={"type": "latency", "proxy": "p"}), "latency_ms"),
        (base(fault={"type": "proxy_down"}), "needs proxy"),
        (base(expect=[]), "at least one"),
        (base(expect=[{"alert": "A"}]), "fires_within"),
        (base(expect=[{"alert": "A", "fires_within": "soon", "resolves_within": "1m"}]), "fires_within"),
        ({"name": "x"}, "missing key"),
    ],
)
def test_rejects_bad_scenarios(doc, msg):
    with pytest.raises(scen.ScenarioError, match=msg):
        scen.parse(doc)


def test_expectation_key_is_a_selector():
    s = scen.parse(
        base(expect=[{"alert": "A", "labels": {"slo": "s", "b": "1"}, "fires_within": "1m", "resolves_within": "1m"}])
    )
    assert s.expect[0].key == 'A{b="1",slo="s"}'


def test_scaled_multiplies_every_deadline():
    s = scen.parse(base()).scaled(2)
    assert s.expect[0].fires_within == 120 and s.expect[0].resolves_within == 240
    assert s.fault.hold_max == 120 and s.settle_max == 360 and s.baseline == 30
