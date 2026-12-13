"""The drill runner: settle, baseline, inject, watch alerts fire, recover, watch them clear.

Times come from the runner's own polls (resolution = the poll interval). Detection is the first poll
where Alertmanager holds the alert as active, because that is when a human would be notified.
Prometheus pending/firing times are kept too, so the report can show where the time went.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .clients import Alert, Alertmanager, ApiError, Grafana, Prometheus
from .faults import Injector
from .load import NullLoad
from .scenario import Expectation, Scenario
from .transport import Clock, TransportError


@dataclass
class Event:
    t: float  # unix seconds
    kind: str  # phase | fault | recovery | alert | note | error
    text: str


@dataclass
class Outcome:
    key: str
    alert: str
    labels: dict
    fires_within: float
    resolves_within: float
    quiet: bool = False
    pending_at: float | None = None
    prom_firing_at: float | None = None
    notified_at: float | None = None  # first poll with the alert active in Alertmanager
    resolved_at: float | None = None
    ttd: float | None = None
    ttr: float | None = None
    passed: bool = False
    reason: str = ""


@dataclass
class Result:
    scenario: str
    description: str
    fault: str
    verdict: str = "aborted"  # pass | fail | aborted
    reason: str = ""
    started_at: float = 0.0
    fault_at: float | None = None
    recovered_at: float | None = None
    finished_at: float = 0.0
    poll: float = 5.0
    outcomes: list[Outcome] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    load: dict = field(default_factory=dict)
    annotations: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class Aborted(RuntimeError):
    pass


def _matching(alerts: list[Alert], e: Expectation, state: str | None = None) -> bool:
    return any(a.matches(e.alert, e.labels) and (state is None or a.state == state) for a in alerts)


def _akey(a: Alert) -> str:
    extra = ",".join(f"{k}={a.labels[k]}" for k in ("slo", "severity") if k in a.labels)
    return f"{a.name}[{extra}]" if extra else a.name


class Runner:
    def __init__(
        self,
        scenario: Scenario,
        prom: Prometheus,
        am: Alertmanager,
        grafana: Grafana,
        injector: Injector,
        clock: Clock,
        load=None,
        echo=print,
    ):
        self.s, self.prom, self.am, self.grafana = scenario, prom, am, grafana
        self.injector, self.clock = injector, clock
        self.load = load or NullLoad()
        self.echo = echo
        self.result = Result(scenario.name, scenario.description, injector.describe, poll=scenario.poll)
        self.result.outcomes = [
            Outcome(e.key, e.alert, e.labels, e.fires_within, e.resolves_within, e.quiet) for e in scenario.expect
        ]
        self._seen_am: set[str] = set()
        self._injected = False
        self._annotation: int | None = None

    # ---- helpers -------------------------------------------------------------------------------
    def log(self, kind: str, text: str) -> None:
        t = self.clock.now()
        self.result.events.append(Event(t, kind, text))
        base = self.result.fault_at or self.result.started_at
        self.echo(f"[{t - base:+7.1f}s] {kind:<8} {text}")

    def _poll(self) -> tuple[list[Alert], list[Alert]] | None:
        try:
            prom, am = self.prom.alerts(), self.am.alerts()
        except (TransportError, ApiError) as e:
            self.log("error", f"poll failed: {e}")
            return None
        now_keys = {_akey(a) for a in am}
        for k in sorted(now_keys - self._seen_am):
            self.log("alert", f"Alertmanager: {k} active")
        for k in sorted(self._seen_am - now_keys):
            self.log("alert", f"Alertmanager: {k} cleared")
        self._seen_am = now_keys
        return prom, am

    def _sleep_until(self, deadline: float) -> None:
        now = self.clock.now()
        nxt = min(now + self.s.poll, deadline)
        due = self.injector.next_due()
        if due is not None:
            nxt = min(nxt, max(due, now))
        self.clock.sleep(max(nxt - now, 0))

    def _annotate(self, text: str, tags: list[str]) -> int | None:
        if not self.grafana.enabled:
            return None
        try:
            aid = self.grafana.annotate(int(self.clock.now() * 1000), text, ["gameday", self.s.name, *tags])
            if aid is not None:
                self.result.annotations.append(aid)
            return aid
        except (TransportError, ApiError) as e:
            self.log("note", f"Grafana annotation skipped: {e}")
            return None

    # ---- phases --------------------------------------------------------------------------------
    def settle(self) -> None:
        """Wait for Prometheus, Alertmanager and a scraped API, with none of the expected alerts active."""
        deadline = self.clock.now() + self.s.settle_max
        last = "Prometheus or Alertmanager not ready"
        while True:
            if self.prom.ready() and self.am.ready():
                polled = self._poll()
                if polled:
                    prom, am = polled
                    busy = [e.key for e in self.s.expect if _matching(prom, e) or _matching(am, e)]
                    try:
                        up = self.prom.scalar(self.s.up_query)
                    except (TransportError, ApiError):
                        up = None
                    if up != 1:
                        last = f"target not scraped as up ({self.s.up_query} = {up})"
                    elif busy:
                        last = f"alerts still active from earlier: {', '.join(busy)}"
                    else:
                        self.log("phase", "settled: target up, expected alerts quiet")
                        return
            if self.clock.now() >= deadline:
                raise Aborted(f"did not settle within {self.s.settle_max:g}s: {last}")
            self._sleep_until(deadline)

    def baseline(self) -> None:
        self.load.set_phase("baseline")
        self.log("phase", f"baseline for {self.s.baseline:g}s under load ({self.s.load_rps:g} rps)")
        end = self.clock.now() + self.s.baseline
        while self.clock.now() < end:
            self._sleep_until(end)
            polled = self._poll()
            if polled:
                prom, am = polled
                noisy = [e.key for e in self.s.expect if _matching(am, e) or _matching(prom, e, "firing")]
                if noisy:
                    raise Aborted(f"expected alerts fired before any fault (false positive): {', '.join(noisy)}")

    def fault(self) -> None:
        self.load.set_phase("fault")
        t0 = self.clock.now()
        self.result.fault_at = t0
        self._injected = True
        self.injector.inject(t0)
        self.log("fault", f"injected: {self.injector.describe}")
        self._annotation = self._annotate(f"fault: {self.injector.describe}", ["fault"])
        hold_until = t0 + self.s.fault.hold_max
        pending = list(zip(self.s.expect, self.result.outcomes, strict=True))
        loud = [o for e, o in pending if not e.quiet]
        # Quiet expectations are watched for their whole window, so the fault stays on until it ends.
        quiet_until = max((t0 + e.fires_within for e in self.s.expect if e.quiet), default=t0)
        while True:
            now = self.clock.now()
            if (all(o.notified_at is not None for o in loud) and now >= quiet_until) or now >= hold_until:
                break
            self.injector.tick(now)
            self._sleep_until(hold_until)
            polled = self._poll()
            if not polled:
                continue
            prom, am = polled
            now = self.clock.now()
            for e, o in pending:
                if o.pending_at is None and _matching(prom, e):
                    o.pending_at = now
                    self.log("alert", f"Prometheus: {e.key} pending")
                if o.prom_firing_at is None and _matching(prom, e, "firing"):
                    o.prom_firing_at = now
                    self.log("alert", f"Prometheus: {e.key} firing")
                if o.notified_at is None and _matching(am, e):
                    o.notified_at = now
                    o.ttd = now - t0
                    what = "fired (expected quiet)" if e.quiet else "detected"
                    self.log("alert", f"{what} {e.key} after {o.ttd:.0f}s")

    def recover(self) -> None:
        self.load.set_phase("recovery")
        t1 = self.clock.now()
        self.injector.recover(t1)
        self._injected = False
        self.result.recovered_at = t1
        self.log("recovery", "fault removed")
        if self._annotation is not None:
            try:
                self.grafana.end_region(self._annotation, int(t1 * 1000), f"fault: {self.injector.describe}")
            except (TransportError, ApiError) as e:
                self.log("note", f"Grafana annotation end skipped: {e}")
        self._annotate("recovery: fault removed", ["recovery"])
        fired = [
            (e, o)
            for e, o in zip(self.s.expect, self.result.outcomes, strict=True)
            if o.notified_at is not None and not e.quiet
        ]
        if not fired:
            return
        deadline = t1 + max(e.resolves_within for e, _ in fired)
        while any(o.resolved_at is None for _, o in fired) and self.clock.now() < deadline:
            self._sleep_until(deadline)
            polled = self._poll()
            if not polled:
                continue
            prom, am = polled
            now = self.clock.now()
            for e, o in fired:
                if o.resolved_at is None and not _matching(am, e) and not _matching(prom, e, "firing"):
                    o.resolved_at = now
                    o.ttr = now - t1
                    self.log("alert", f"resolved {e.key} {o.ttr:.0f}s after recovery")

    def judge(self) -> None:
        for e, o in zip(self.s.expect, self.result.outcomes, strict=True):
            if e.quiet:
                o.passed = o.notified_at is None
                o.reason = (
                    f"stayed quiet for {o.fires_within:g}s, as expected"
                    if o.passed
                    else f"fired after {o.ttd:.0f}s but must stay quiet"
                )
            elif o.notified_at is None:
                o.reason = f"never fired within {o.fires_within:g}s"
            elif o.ttd > o.fires_within + 1e-6:
                o.reason = f"fired after {o.ttd:.0f}s, budget {o.fires_within:g}s"
            elif o.resolved_at is None:
                o.reason = f"still active {o.resolves_within:g}s after recovery"
            elif o.ttr > o.resolves_within + 1e-6:
                o.reason = f"cleared after {o.ttr:.0f}s, budget {o.resolves_within:g}s"
            else:
                o.passed = True
                o.reason = "fired and cleared in time"
        failed = [o for o in self.result.outcomes if not o.passed]
        self.result.verdict = "fail" if failed else "pass"
        self.result.reason = "; ".join(f"{o.key}: {o.reason}" for o in failed) or "every alert fired and cleared"

    def run(self) -> Result:
        self.result.started_at = self.clock.now()
        self.log("phase", f"scenario {self.s.name}")
        self.load.start()
        try:
            self.settle()
            self.baseline()
            self.fault()
            self.recover()
            self.judge()
        except Aborted as e:
            self.result.verdict = "aborted"
            self.result.reason = str(e)
            self.log("error", f"aborted: {e}")
        finally:
            if self._injected:
                try:
                    self.injector.recover(self.clock.now())
                    self.log("recovery", "fault removed (cleanup)")
                except Exception as e:  # noqa: BLE001 - report and keep going: never leave a fault behind silently
                    self.log("error", f"cleanup failed, remove the fault by hand: {e}")
            self.load.stop()
            self.result.load = self.load.summary()
            self.result.finished_at = self.clock.now()
        self.log("phase", f"verdict: {self.result.verdict} ({self.result.reason})")
        return self.result
