"""Scenario files: one fault, the alerts it must raise, and how fast they must fire and clear."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .drill import parse_duration

FAULT_TYPES = {"latency", "proxy_down", "crash_loop"}
DEFAULT_UP_QUERY = 'up{job="streamlab-api"}'


class ScenarioError(ValueError):
    pass


@dataclass
class Expectation:
    alert: str
    labels: dict
    fires_within: float  # seconds from fault start
    resolves_within: float  # seconds from recovery
    quiet: bool = False  # the alert must NOT reach Alertmanager while the fault is on (fires_within = watch time)

    @property
    def key(self) -> str:
        sel = ",".join(f'{k}="{v}"' for k, v in sorted(self.labels.items()))
        return f"{self.alert}{{{sel}}}" if sel else self.alert


@dataclass
class Fault:
    type: str
    params: dict
    hold_max: float  # the fault is removed when every alert fired, or after this long


@dataclass
class Scenario:
    name: str
    description: str
    fault: Fault
    expect: list[Expectation]
    baseline: float = 30.0
    settle_max: float = 180.0
    load_rps: float = 10.0
    load_path: str = "/api/videos"
    poll: float = 5.0
    tags: list[str] = field(default_factory=list)
    source: str = ""
    up_query: str = DEFAULT_UP_QUERY  # PromQL that must equal 1 before the drill starts (target scraped as up)

    def scaled(self, factor: float) -> Scenario:
        """A copy with every deadline multiplied by factor (generous windows for CI)."""
        if factor == 1:
            return self
        exp = [
            Expectation(e.alert, e.labels, e.fires_within * factor, e.resolves_within * factor, e.quiet)
            for e in self.expect
        ]
        fault = Fault(self.fault.type, self.fault.params, self.fault.hold_max * factor)
        return Scenario(
            self.name,
            self.description,
            fault,
            exp,
            self.baseline,
            self.settle_max * factor,
            self.load_rps,
            self.load_path,
            self.poll,
            self.tags,
            self.source,
            self.up_query,
        )


def _dur(value, where: str) -> float:
    try:
        return parse_duration(str(value))
    except ValueError as e:
        raise ScenarioError(f"{where}: {e}") from None


def parse(doc: dict, source: str = "", fault_types: set[str] | frozenset[str] = frozenset()) -> Scenario:
    """Parse a scenario mapping. `fault_types` adds fault types that another package injects
    (llm-gameday's, for example); their parameters are passed through unchecked."""
    if not isinstance(doc, dict):
        raise ScenarioError("scenario must be a mapping")
    for k in ("name", "fault", "expect"):
        if k not in doc:
            raise ScenarioError(f"missing key: {k}")
    f = doc["fault"]
    ftype = f.get("type")
    known = FAULT_TYPES | set(fault_types)
    if ftype not in known:
        raise ScenarioError(f"fault.type must be one of {sorted(known)}, got {ftype!r}")
    params = {k: v for k, v in f.items() if k not in ("type", "hold_max")}
    if ftype in ("latency", "proxy_down") and "proxy" not in params:
        raise ScenarioError(f"fault {ftype} needs proxy")
    if ftype == "latency" and "latency_ms" not in params:
        raise ScenarioError("fault latency needs latency_ms")
    if ftype == "crash_loop":
        params.setdefault("container", "gameday-api-1")
        params["down_for"] = _dur(params.get("down_for", "4s"), "fault.down_for")
        params["up_for"] = _dur(params.get("up_for", "6s"), "fault.up_for")
    if not doc["expect"]:
        raise ScenarioError("expect must list at least one alert")
    expect = []
    for i, e in enumerate(doc["expect"]):
        quiet = bool(e.get("quiet", False))
        if "alert" not in e or "fires_within" not in e or ("resolves_within" not in e and not quiet):
            raise ScenarioError(f"expect[{i}] needs alert, fires_within and resolves_within")
        expect.append(
            Expectation(
                str(e["alert"]),
                dict(e.get("labels", {})),
                _dur(e["fires_within"], f"expect[{i}].fires_within"),
                _dur(e.get("resolves_within", "0s"), f"expect[{i}].resolves_within"),
                quiet,
            )
        )
    if all(e.quiet for e in expect):
        raise ScenarioError("expect needs at least one alert that must fire (quiet: false)")
    longest = max(e.fires_within for e in expect)
    hold = _dur(f.get("hold_max", "0s"), "fault.hold_max") or longest
    load = doc.get("load", {})
    return Scenario(
        name=str(doc["name"]),
        description=str(doc.get("description", "")).strip(),
        fault=Fault(ftype, params, max(hold, longest)),
        expect=expect,
        baseline=_dur(doc.get("baseline", "30s"), "baseline"),
        settle_max=_dur(doc.get("settle_max", "3m"), "settle_max"),
        load_rps=float(load.get("rps", 10)),
        load_path=str(load.get("path", "/api/videos")),
        poll=_dur(doc.get("poll", "5s"), "poll"),
        tags=list(doc.get("tags", [])),
        source=source,
        up_query=str(doc.get("up_query", DEFAULT_UP_QUERY)),
    )


def load(path: Path, fault_types: set[str] | frozenset[str] = frozenset()) -> Scenario:
    return parse(yaml.safe_load(Path(path).read_text()), str(path), fault_types)
