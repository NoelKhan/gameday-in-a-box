"""Background load: a few threads calling one API path at a target rate, counting outcomes per phase."""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from collections import Counter


class NullLoad:
    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def set_phase(self, phase: str) -> None:
        pass

    def summary(self) -> dict:
        return {}


class HttpLoad:
    def __init__(self, url: str, rps: float, workers: int = 4, timeout: float = 5.0):
        self.url, self.rps, self.workers, self.timeout = url, rps, workers, timeout
        self.phase = "baseline"
        self.counts: dict[str, Counter] = {}
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.threads: list[threading.Thread] = []

    def set_phase(self, phase: str) -> None:
        self.phase = phase

    def _one(self) -> str:
        try:
            with urllib.request.urlopen(self.url, timeout=self.timeout) as r:
                return f"{r.status // 100}xx"
        except urllib.error.HTTPError as e:
            return f"{e.code // 100}xx"
        except Exception:  # noqa: BLE001 - refused, reset, timeout: all count as "error"
            return "error"

    def _work(self) -> None:
        gap = self.workers / self.rps if self.rps > 0 else 1.0
        while not self.stopping.is_set():
            t = time.monotonic()
            outcome = self._one()
            with self.lock:
                self.counts.setdefault(self.phase, Counter())[outcome] += 1
            self.stopping.wait(max(0.0, gap - (time.monotonic() - t)))

    def start(self) -> None:
        for _ in range(self.workers):
            th = threading.Thread(target=self._work, daemon=True)
            th.start()
            self.threads.append(th)

    def stop(self) -> None:
        self.stopping.set()
        for th in self.threads:
            th.join(timeout=self.timeout + 1)

    def summary(self) -> dict:
        with self.lock:
            return {phase: dict(c) for phase, c in self.counts.items()}
