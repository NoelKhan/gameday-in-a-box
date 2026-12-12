"""A scripted stand-in for Prometheus, Alertmanager, Grafana and Toxiproxy on a fake clock.

Each test describes alert state as functions of the time since the fault (or since start), and the
fake answers with the same JSON shapes the real APIs return.
"""

from __future__ import annotations

import json

from gameday.clients import Alertmanager, Docker, Grafana, Prometheus, Toxiproxy
from gameday.faults import build
from gameday.runner import Runner
from gameday.scenario import parse
from gameday.transport import FakeClock, Response, TransportError

LABELS = {"slo": "s1", "severity": "page", "service": "api"}


class FakeStack:
    def __init__(self, clock: FakeClock):
        self.clock = clock
        self.t0 = clock.now()
        self.fault_at: float | None = None
        self.recovered_at: float | None = None
        self.pending_after = 10.0  # seconds after fault
        self.firing_after = 20.0
        self.clear_after = 30.0  # seconds after recovery
        self.never_fire = False
        self.never_clear = False
        self.firing_from_start = False
        self.up = 1
        self.grafana_down = False
        self.requests: list[tuple] = []

    def state(self) -> str | None:
        now = self.clock.now()
        if self.firing_from_start:
            return "firing"
        if self.fault_at is None or self.never_fire:
            return None
        if self.recovered_at is not None:
            if self.never_clear or now - self.recovered_at < self.clear_after:
                return "firing" if now - self.fault_at >= self.firing_after else None
            return None
        dt = now - self.fault_at
        if dt >= self.firing_after:
            return "firing"
        if dt >= self.pending_after:
            return "pending"
        return None

    def request(self, service, method, url, body=None, headers=None):
        self.requests.append((service, method, url, body))
        path = url.split("://", 1)[-1].split("/", 1)[-1]
        st = self.state()
        if service == "prometheus" and path.startswith("-/ready"):
            return Response(200, "ready")
        if service == "alertmanager" and path.startswith("-/ready"):
            return Response(200, "OK")
        if service == "prometheus" and path.startswith("api/v1/alerts"):
            alerts = (
                []
                if st is None
                else [{"labels": {"alertname": "A", **LABELS}, "state": st, "activeAt": "2026-12-12T00:00:00Z"}]
            )
            return Response(200, json.dumps({"status": "success", "data": {"alerts": alerts}}))
        if service == "prometheus" and path.startswith("api/v1/query"):
            return Response(
                200,
                json.dumps(
                    {
                        "status": "success",
                        "data": {
                            "resultType": "vector",
                            "result": [{"metric": {"job": "streamlab-api"}, "value": [0, str(self.up)]}],
                        },
                    }
                ),
            )
        if service == "alertmanager" and path.startswith("api/v2/alerts"):
            alerts = (
                []
                if st != "firing"
                else [{"labels": {"alertname": "A", **LABELS}, "status": {"state": "active"}, "startsAt": "x"}]
            )
            return Response(200, json.dumps(alerts))
        if service == "grafana":
            if self.grafana_down:
                raise TransportError("grafana: connection refused")
            return Response(200, json.dumps({"id": len(self.requests)}))
        if service == "toxiproxy":
            if method == "POST" and body == {"enabled": False}:
                self.fault_at = self.clock.now()
            elif method == "POST" and body == {"enabled": True}:
                self.recovered_at = self.clock.now()
            return Response(200, "{}")
        raise AssertionError(f"unexpected request {service} {method} {url}")


def scenario(**over):
    doc = {
        "name": "t",
        "baseline": "20s",
        "settle_max": "30s",
        "fault": {"type": "proxy_down", "proxy": "postgres"},
        "expect": [{"alert": "A", "labels": {"slo": "s1"}, "fires_within": "60s", "resolves_within": "60s"}],
    }
    doc.update(over)
    return parse(doc)


def make_runner(s, grafana=True):
    clock = FakeClock()
    stack = FakeStack(clock)
    tp = Toxiproxy(stack, "http://tp")
    docker = Docker(dry=True)
    holder = {}
    injector = build(s.fault, tp, docker, lambda k, t: holder["r"].log(k, t))
    runner = Runner(
        s,
        Prometheus(stack, "http://prom"),
        Alertmanager(stack, "http://am"),
        Grafana(stack, "http://grafana" if grafana else ""),
        injector,
        clock,
        echo=lambda _m: None,
    )
    holder["r"] = runner
    return runner, stack, clock, docker
