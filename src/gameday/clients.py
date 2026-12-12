"""Thin API clients for Prometheus, Alertmanager, Grafana and Toxiproxy, plus Docker via the CLI."""

from __future__ import annotations

import base64
import subprocess
import urllib.parse
from dataclasses import dataclass, field

from .transport import Transport, TransportError


@dataclass
class Alert:
    name: str
    labels: dict
    state: str  # pending | firing (Prometheus) or active (Alertmanager)
    since: str | None = None  # activeAt / startsAt as reported by the API

    def matches(self, name: str, labels: dict) -> bool:
        return self.name == name and all(self.labels.get(k) == v for k, v in labels.items())


class ApiError(RuntimeError):
    pass


def _ok(resp, what: str):
    if resp.status >= 300:
        raise ApiError(f"{what}: HTTP {resp.status}: {resp.body[:200]}")
    return resp.json()


class Prometheus:
    def __init__(self, transport: Transport, base: str):
        self.t, self.base = transport, base.rstrip("/")

    def alerts(self) -> list[Alert]:
        data = _ok(self.t.request("prometheus", "GET", f"{self.base}/api/v1/alerts"), "prometheus alerts")
        out = []
        for a in data["data"]["alerts"]:
            labels = dict(a["labels"])
            out.append(Alert(labels.pop("alertname", ""), labels, a["state"], a.get("activeAt")))
        return out

    def query(self, promql: str) -> list[dict]:
        q = urllib.parse.urlencode({"query": promql})
        data = _ok(self.t.request("prometheus", "GET", f"{self.base}/api/v1/query?{q}"), "prometheus query")
        return data["data"]["result"]

    def scalar(self, promql: str) -> float | None:
        result = self.query(promql)
        if not result:
            return None
        return float(result[0]["value"][1])

    def ready(self) -> bool:
        try:
            return self.t.request("prometheus", "GET", f"{self.base}/-/ready").status == 200
        except TransportError:
            return False


class Alertmanager:
    def __init__(self, transport: Transport, base: str):
        self.t, self.base = transport, base.rstrip("/")

    def alerts(self) -> list[Alert]:
        url = f"{self.base}/api/v2/alerts?active=true&silenced=false&inhibited=false"
        data = _ok(self.t.request("alertmanager", "GET", url), "alertmanager alerts")
        out = []
        for a in data:
            labels = dict(a["labels"])
            state = a.get("status", {}).get("state", "active")
            out.append(Alert(labels.pop("alertname", ""), labels, state, a.get("startsAt")))
        return [a for a in out if a.state == "active"]

    def ready(self) -> bool:
        try:
            return self.t.request("alertmanager", "GET", f"{self.base}/-/ready").status == 200
        except TransportError:
            return False


class Grafana:
    """Annotations only. Failures are reported but never fail a drill (Grafana is optional)."""

    def __init__(self, transport: Transport, base: str | None, user: str = "admin", password: str = ""):
        self.t, self.base = transport, (base or "").rstrip("/")
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}"}

    @property
    def enabled(self) -> bool:
        return bool(self.base)

    def annotate(self, time_ms: int, text: str, tags: list[str]) -> int | None:
        body = {"time": time_ms, "text": text, "tags": tags}
        resp = self.t.request("grafana", "POST", f"{self.base}/api/annotations", body, self.headers)
        return _ok(resp, "grafana annotate").get("id")

    def end_region(self, annotation_id: int, time_end_ms: int, text: str) -> None:
        body = {"timeEnd": time_end_ms, "text": text}
        url = f"{self.base}/api/annotations/{annotation_id}"
        _ok(self.t.request("grafana", "PATCH", url, body, self.headers), "grafana annotation update")


class Toxiproxy:
    def __init__(self, transport: Transport, base: str):
        self.t, self.base = transport, base.rstrip("/")

    def proxies(self) -> dict:
        return _ok(self.t.request("toxiproxy", "GET", f"{self.base}/proxies"), "toxiproxy proxies")

    def set_enabled(self, proxy: str, enabled: bool) -> None:
        url = f"{self.base}/proxies/{proxy}"
        _ok(self.t.request("toxiproxy", "POST", url, {"enabled": enabled}), f"toxiproxy enable={enabled}")

    def add_toxic(
        self, proxy: str, name: str, type_: str, attributes: dict, stream: str = "downstream", toxicity: float = 1.0
    ) -> None:
        body = {"name": name, "type": type_, "stream": stream, "toxicity": toxicity, "attributes": attributes}
        _ok(self.t.request("toxiproxy", "POST", f"{self.base}/proxies/{proxy}/toxics", body), "add toxic")

    def remove_toxic(self, proxy: str, name: str) -> None:
        resp = self.t.request("toxiproxy", "DELETE", f"{self.base}/proxies/{proxy}/toxics/{name}")
        if resp.status not in (200, 204, 404):
            raise ApiError(f"remove toxic: HTTP {resp.status}: {resp.body[:200]}")


@dataclass
class Docker:
    """`docker kill` / `docker start` on one container. `dry` records the calls instead (tests)."""

    dry: bool = False
    calls: list[list[str]] = field(default_factory=list)

    def run(self, *args: str) -> None:
        cmd = ["docker", *args]
        self.calls.append(cmd)
        if self.dry:
            return
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise ApiError(f"{' '.join(cmd)}: {proc.stderr.strip()}")

    def kill(self, container: str) -> None:
        self.run("kill", container)

    def start(self, container: str) -> None:
        self.run("start", container)
