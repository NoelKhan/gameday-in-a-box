"""HTTP transport with record and replay.

Every API call the runner makes (Prometheus, Alertmanager, Grafana, Toxiproxy) goes through a
Transport. A live drill can record each exchange with its time offset; the fast CI stage replays a
recording against a fake clock, so the whole runner, assertions and report are tested without Docker.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class Response:
    status: int
    body: str

    def json(self):
        return json.loads(self.body) if self.body else None


class TransportError(RuntimeError):
    pass


class Clock(Protocol):
    def now(self) -> float:
        pass

    def sleep(self, seconds: float) -> None:
        pass


class RealClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class FakeClock:
    """Starts at `start` and moves only when sleep() is called."""

    def __init__(self, start: float = 1_800_000_000.0):
        self.t = start

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(seconds, 0)


class Transport(Protocol):
    def request(
        self, service: str, method: str, url: str, body: object | None = None, headers: dict | None = None
    ) -> Response:
        pass


def _path_of(url: str) -> str:
    # drop scheme and host: recordings must not depend on ports or hostnames
    if "://" in url:
        url = url.split("://", 1)[1]
        url = "/" + url.split("/", 1)[1] if "/" in url else "/"
    return url


class HttpTransport:
    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    def request(self, service, method, url, body=None, headers=None) -> Response:
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return Response(resp.status, resp.read().decode())
        except urllib.error.HTTPError as e:
            return Response(e.code, e.read().decode(errors="replace"))
        except (urllib.error.URLError, OSError) as e:
            raise TransportError(f"{service} {method} {url}: {e}") from e


class RecordingTransport:
    """Wraps a transport and keeps every exchange with its offset from `t0` (seconds)."""

    def __init__(self, inner: Transport, clock: Clock):
        self.inner = inner
        self.clock = clock
        self.t0 = clock.now()
        self.entries: list[dict] = []

    def request(self, service, method, url, body=None, headers=None) -> Response:
        t = round(self.clock.now() - self.t0, 3)
        entry = {"t": t, "service": service, "method": method, "path": _path_of(url)}
        try:
            resp = self.inner.request(service, method, url, body, headers)
        except TransportError as e:
            entry["error"] = str(e)
            self.entries.append(entry)
            raise
        entry.update(status=resp.status, body=resp.body)
        self.entries.append(entry)
        return resp

    def save(self, path: Path) -> None:
        with path.open("w") as f:
            for e in self.entries:
                f.write(json.dumps(e, sort_keys=True) + "\n")


class ReplayTransport:
    """Answers each request with the latest recorded response for the same service, method and path
    whose offset is not after the current (fake) time. Requests with no recording raise.

    `slack` absorbs the request latency of the live run: the fake clock does not move while a request
    is in flight, so the recorded answer to a poll is a few milliseconds "later" than the replayed poll.
    It must stay below the poll interval."""

    def __init__(self, entries: list[dict], clock: Clock, slack: float = 1.0):
        self.clock = clock
        self.slack = slack
        self.t0 = clock.now()
        self.by_key: dict[tuple, list[dict]] = {}
        for e in sorted(entries, key=lambda e: e["t"]):
            self.by_key.setdefault((e["service"], e["method"], e["path"]), []).append(e)
        self.calls: list[tuple] = []

    @classmethod
    def load(cls, path: Path, clock: Clock) -> ReplayTransport:
        lines = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        return cls(lines, clock)

    def request(self, service, method, url, body=None, headers=None) -> Response:
        path = _path_of(url)
        t = self.clock.now() - self.t0
        self.calls.append((round(t, 3), service, method, path))
        candidates = self.by_key.get((service, method, path))
        if not candidates:
            raise TransportError(f"no recording for {service} {method} {path}")
        chosen = candidates[0]
        for e in candidates:
            if e["t"] <= t + self.slack:
                chosen = e
            else:
                break
        if "error" in chosen:
            raise TransportError(chosen["error"])
        return Response(chosen["status"], chosen["body"])
