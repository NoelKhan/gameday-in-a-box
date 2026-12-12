"""Fault injectors. Each has inject(), recover() and, for faults that move over time, tick(now).

The runner calls tick() from its poll loop and sleeps until next_due(), so a crash loop is driven
by the same clock as the assertions (and replays deterministically in tests).
"""

from __future__ import annotations

from collections.abc import Callable

from .clients import Docker, Toxiproxy
from .scenario import Fault

TOXIC_NAME = "gameday"
Log = Callable[[str, str], None]


class Injector:
    describe = ""

    def inject(self, now: float) -> None:
        pass

    def recover(self, now: float) -> None:
        pass

    def tick(self, now: float) -> None:
        pass

    def next_due(self) -> float | None:
        return None


class Latency(Injector):
    def __init__(self, tp: Toxiproxy, proxy: str, latency_ms: int, jitter_ms: int = 0):
        self.tp, self.proxy, self.latency, self.jitter = tp, proxy, int(latency_ms), int(jitter_ms)
        self.describe = f"toxiproxy latency +{self.latency}ms (jitter {self.jitter}ms) on proxy {proxy}"

    def inject(self, now):
        self.tp.remove_toxic(self.proxy, TOXIC_NAME)  # leftovers from an aborted run
        self.tp.add_toxic(self.proxy, TOXIC_NAME, "latency", {"latency": self.latency, "jitter": self.jitter})

    def recover(self, now):
        self.tp.remove_toxic(self.proxy, TOXIC_NAME)


class ProxyDown(Injector):
    def __init__(self, tp: Toxiproxy, proxy: str):
        self.tp, self.proxy = tp, proxy
        self.describe = f"toxiproxy proxy {proxy} disabled (dependency refuses connections, API answers 5xx)"

    def inject(self, now):
        self.tp.set_enabled(self.proxy, False)

    def recover(self, now):
        self.tp.set_enabled(self.proxy, True)


class CrashLoop(Injector):
    """Kill the container, start it again after down_for, kill it again after up_for, and so on."""

    def __init__(self, docker: Docker, container: str, down_for: float, up_for: float, log: Log):
        self.docker, self.container = docker, container
        self.down_for, self.up_for, self.log = down_for, up_for, log
        self.describe = f"crash loop on container {container}: killed, {down_for:g}s down, {up_for:g}s up, repeat"
        self.down = False
        self.due: float | None = None
        self.kills = 0

    def _kill(self, now):
        self.docker.kill(self.container)
        self.kills += 1
        self.down, self.due = True, now + self.down_for
        self.log("fault", f"killed {self.container} (#{self.kills})")

    def _start(self, now):
        self.docker.start(self.container)
        self.down, self.due = False, now + self.up_for
        self.log("fault", f"restarted {self.container}")

    def inject(self, now):
        self._kill(now)

    def tick(self, now):
        if self.due is None or now + 1e-6 < self.due:
            return
        if self.down:
            self._start(now)
        else:
            self._kill(now)

    def recover(self, now):
        self.due = None
        if self.down:
            self.docker.start(self.container)
            self.down = False
            self.log("recovery", f"restarted {self.container} for good")

    def next_due(self):
        return self.due


def build(fault: Fault, tp: Toxiproxy, docker: Docker, log: Log) -> Injector:
    p = fault.params
    if fault.type == "latency":
        return Latency(tp, p["proxy"], p["latency_ms"], p.get("jitter_ms", 0))
    if fault.type == "proxy_down":
        return ProxyDown(tp, p["proxy"])
    if fault.type == "crash_loop":
        return CrashLoop(docker, p["container"], p["down_for"], p["up_for"], log)
    raise ValueError(fault.type)
