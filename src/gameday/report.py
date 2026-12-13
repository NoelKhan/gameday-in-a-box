"""timeline.json and report.md for a drill, plus an optional Ollama-written narrative."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .transport import Transport, TransportError


def _ts(t: float | None) -> str:
    if t is None:
        return "-"
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _secs(v: float | None) -> str:
    return "-" if v is None else f"{v:.0f}s"


def _offset(t: float | None, base: float | None) -> str:
    if t is None or base is None:
        return "-"
    return f"{t - base:+.0f}s"


def timeline(result: dict) -> dict:
    """The run as data: what was injected, when, what fired and cleared, and the verdict."""
    return {"version": 1, **result}


def render(result: dict, narrative: str | None = None) -> str:
    r = result
    base = r["fault_at"] or r["started_at"]
    verdict = r["verdict"].upper()
    lines = [
        f"# Gameday: {r['scenario']} - {verdict}",
        "",
        r["description"] or "",
        "",
        "| | |",
        "|---|---|",
        f"| Fault | {r['fault']} |",
        f"| Started | {_ts(r['started_at'])} |",
        f"| Fault injected | {_ts(r['fault_at'])} |",
        f"| Fault removed | {_ts(r['recovered_at'])} |",
        f"| Fault duration | {_secs((r['recovered_at'] - r['fault_at']) if r['recovered_at'] and r['fault_at'] else None)} |",  # noqa: E501
        f"| Verdict | **{verdict}**: {r['reason']} |",
        f"| Time resolution | {r['poll']:g}s (poll interval) |",
        "",
        "## Alerts",
        "",
        "Time to detect (TTD) runs from fault start to the first poll that finds the alert active in "
        "Alertmanager. Time to recover (TTR) runs from fault removal to the first poll where it is gone "
        "from Alertmanager and no longer firing in Prometheus.",
        "",
        "| Alert | Pending | Firing | Notified | TTD (budget) | TTR (budget) | Result |",
        "|---|---|---|---|---|---|---|",
    ]
    for o in r["outcomes"]:
        if o.get("quiet"):
            lines.append(
                f"| `{o['key']}` (must stay quiet) | {_offset(o['pending_at'], base)} "
                f"| {_offset(o['prom_firing_at'], base)} | {_offset(o['notified_at'], base)} "
                f"| {_secs(o['ttd'])} (watched {o['fires_within']:g}s) | - "
                f"| {'pass' if o['passed'] else 'FAIL'}: {o['reason']} |"
            )
            continue
        lines.append(
            f"| `{o['key']}` | {_offset(o['pending_at'], base)} | {_offset(o['prom_firing_at'], base)} "
            f"| {_offset(o['notified_at'], base)} | {_secs(o['ttd'])} ({o['fires_within']:g}s) "
            f"| {_secs(o['ttr'])} ({o['resolves_within']:g}s) | {'pass' if o['passed'] else 'FAIL'}: {o['reason']} |"
        )
    if r.get("load"):
        lines += ["", "## Load", "", "| Phase | Requests | 2xx | 4xx | 5xx | Errors |", "|---|---|---|---|---|---|"]
        for phase in ("baseline", "fault", "recovery"):
            c = r["load"].get(phase)
            if not c:
                continue
            total = sum(c.values())
            lines.append(
                f"| {phase} | {total} | {c.get('2xx', 0)} | {c.get('4xx', 0)} | {c.get('5xx', 0)} "
                f"| {c.get('error', 0)} |"
            )
    lines += [
        "",
        "## Timeline",
        "",
        "Offsets are from fault injection.",
        "",
        "| Offset | Kind | Event |",
        "|---|---|---|",
    ]
    for e in r["events"]:
        lines.append(f"| {_offset(e['t'], base)} | {e['kind']} | {e['text'].replace('|', '/')} |")
    if r.get("annotations"):
        lines += ["", f"Grafana annotations: {', '.join(str(a) for a in r['annotations'])} (tag `gameday`)."]
    lines += ["", "## Postmortem draft", ""]
    if narrative:
        lines += ["### Narrative (drafted by a local model, check it)", "", narrative.strip(), ""]
    detected = [o for o in r["outcomes"] if o["ttd"] is not None and not o.get("quiet")]
    ttd = min((o["ttd"] for o in detected), default=None)
    ttr = max((o["ttr"] for o in detected if o["ttr"] is not None), default=None)
    lines += [
        "### Summary",
        "",
        f"A planned drill injected: {r['fault']}. The first alert reached Alertmanager after {_secs(ttd)}; "
        f"the last cleared {_secs(ttr)} after the fault was removed. Verdict: {r['verdict']}.",
        "",
        "### Impact",
        "",
        "_Who or what was affected and for how long (see the load table above)._",
        "",
        "### Detection",
        "",
        "_Did the right alert fire? Was it fast enough for the user impact? Was anything noisy?_",
        "",
        "### Response and recovery",
        "",
        "_What would the on-call person do with this alert and its runbook? Would it have worked?_",
        "",
        "### Root cause",
        "",
        f"Injected on purpose: {r['fault']}.",
        "",
        "### What went well / what to improve",
        "",
        "- ",
        "",
        "### Action items",
        "",
        "| Action | Owner | Due |",
        "|---|---|---|",
        "| | | |",
        "",
    ]
    return "\n".join(lines)


def write(run_dir: Path, result: dict, narrative: str | None = None) -> tuple[Path, Path]:
    run_dir.mkdir(parents=True, exist_ok=True)
    tl = run_dir / "timeline.json"
    tl.write_text(json.dumps(timeline(result), indent=2) + "\n")
    md = run_dir / "report.md"
    md.write_text(render(result, narrative))
    return tl, md


NARRATIVE_PROMPT = """You are writing the narrative section of a blameless postmortem for a planned chaos drill.
Use only the facts below. Write 2 short paragraphs: what was injected and what users saw, then how
fast detection and recovery were and whether that is good enough. No headings, no invented facts.

Facts (JSON):
{facts}
"""


def narrative(transport: Transport, base: str, model: str, result: dict) -> str | None:
    """Ask a local Ollama model for a narrative. Returns None when Ollama is not reachable."""
    facts = {k: result[k] for k in ("scenario", "fault", "verdict", "reason", "load")}
    facts["alerts"] = [{k: o[k] for k in ("key", "ttd", "ttr", "passed", "reason")} for o in result["outcomes"]]
    body = {
        "model": model,
        "prompt": NARRATIVE_PROMPT.format(facts=json.dumps(facts, indent=1)),
        "stream": False,
        "options": {"temperature": 0.2},
    }
    try:
        resp = transport.request("ollama", "POST", f"{base.rstrip('/')}/api/generate", body)
    except TransportError:
        return None
    if resp.status != 200:
        return None
    return (resp.json() or {}).get("response") or None


def push_loki(transport: Transport, base: str, result: dict) -> bool:
    """Push the timeline to Loki (stream {job="gameday", scenario=...}). Returns False when unreachable."""
    values = [[str(int(e["t"] * 1e9)), f"{e['kind']}: {e['text']}"] for e in result["events"]]
    body = {
        "streams": [
            {
                "stream": {"job": "gameday", "scenario": result["scenario"], "verdict": result["verdict"]},
                "values": values,
            }
        ]
    }
    try:
        resp = transport.request("loki", "POST", f"{base.rstrip('/')}/loki/api/v1/push", body)
    except TransportError:
        return False
    return resp.status in (200, 204)
