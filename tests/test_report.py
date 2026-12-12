import json

from fakes import make_runner, scenario

from gameday import report
from gameday.transport import Response, TransportError


def result(**over):
    runner, stack, _, _ = make_runner(scenario())
    d = runner.run().to_dict()
    d["load"] = {"baseline": {"2xx": 200}, "fault": {"5xx": 150, "error": 3}, "recovery": {"2xx": 90}}
    d.update(over)
    return d


def test_report_has_alert_table_timeline_and_postmortem():
    md = report.render(result())
    assert md.startswith("# Gameday: t - PASS")
    assert '| `A{slo="s1"}` | +10s | +20s | +20s | 20s (60s) | 30s (60s) | pass: fired and cleared in time |' in md
    assert "| fault | 153 | 0 | 0 | 150 | 3 |" in md
    for heading in ("## Timeline", "## Postmortem draft", "### Impact", "### Action items"):
        assert heading in md
    assert "after 20s; the last cleared 30s after" in md


def test_report_for_a_failed_run_shows_the_reason():
    runner, stack, _, _ = make_runner(scenario())
    stack.never_fire = True
    md = report.render(runner.run().to_dict())
    assert "FAIL" in md and "never fired within 60s" in md and "| - (60s) |" in md


def test_write_creates_timeline_and_report(tmp_path):
    tl, md = report.write(tmp_path / "run", result(), narrative="It went fine.")
    data = json.loads(tl.read_text())
    assert data["version"] == 1 and data["verdict"] == "pass" and data["outcomes"][0]["ttd"] == 20
    assert "### Narrative (drafted by a local model, check it)" in md.read_text()


class StubOllama:
    def __init__(self, resp=None, error=False):
        self.resp, self.error, self.body = resp, error, None

    def request(self, service, method, url, body=None, headers=None):
        self.body = body
        if self.error:
            raise TransportError("refused")
        return self.resp


def test_narrative_uses_only_run_facts():
    stub = StubOllama(Response(200, json.dumps({"response": "Two paragraphs."})))
    assert report.narrative(stub, "http://o", "m", result()) == "Two paragraphs."
    assert stub.body["model"] == "m" and stub.body["stream"] is False
    assert '"ttd": 20' in stub.body["prompt"] and "no invented facts" in stub.body["prompt"]


def test_narrative_is_skipped_when_ollama_is_missing():
    assert report.narrative(StubOllama(error=True), "http://o", "m", result()) is None
    assert report.narrative(StubOllama(Response(404, "model not found")), "http://o", "m", result()) is None


def test_push_loki_sends_one_stream_with_every_event():
    stub = StubOllama(Response(204, ""))
    r = result()
    assert report.push_loki(stub, "http://loki", r) is True
    (stream,) = stub.body["streams"]
    assert stream["stream"] == {"job": "gameday", "scenario": "t", "verdict": "pass"}
    assert len(stream["values"]) == len(r["events"]) and stream["values"][0][0].isdigit()
    assert report.push_loki(StubOllama(error=True), "http://loki", r) is False
