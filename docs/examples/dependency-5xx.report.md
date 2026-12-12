# Gameday: dependency-5xx - PASS

The database refuses connections (the Toxiproxy proxy is disabled). Every GET /api/videos fails with a 500, so the availability SLO (99.9%) must page and clear once the database is back.

|                 |                                                                                     |
| --------------- | ----------------------------------------------------------------------------------- |
| Fault           | toxiproxy proxy postgres disabled (dependency refuses connections, API answers 5xx) |
| Started         | 2026-12-12 13:47:56 UTC                                                             |
| Fault injected  | 2026-12-12 13:48:26 UTC                                                             |
| Fault removed   | 2026-12-12 13:48:46 UTC                                                             |
| Fault duration  | 20s                                                                                 |
| Verdict         | **PASS**: every alert fired and cleared                                             |
| Time resolution | 5s (poll interval)                                                                  |

## Alerts

Time to detect (TTD) runs from fault start to the first poll that finds the alert active in Alertmanager. Time to recover (TTR) runs from fault removal to the first poll where it is gone from Alertmanager and no longer firing in Prometheus.

| Alert                                                      | Pending | Firing | Notified | TTD (budget) | TTR (budget) | Result                          |
| ---------------------------------------------------------- | ------- | ------ | -------- | ------------ | ------------ | ------------------------------- |
| `SLOErrorBudgetBurnPage{slo="streamlab-api-availability"}` | +10s    | +20s   | +20s     | 20s (90s)    | 95s (150s)   | pass: fired and cleared in time |

## Load

| Phase    | Requests | 2xx | 4xx | 5xx | Errors |
| -------- | -------- | --- | --- | --- | ------ |
| baseline | 300      | 300 | 0   | 0   | 0      |
| fault    | 196      | 0   | 0   | 196 | 0      |
| recovery | 943      | 943 | 0   | 0   | 0      |

## Timeline

Offsets are from fault injection.

| Offset | Kind     | Event                                                                                         |
| ------ | -------- | --------------------------------------------------------------------------------------------- |
| -30s   | phase    | scenario dependency-5xx                                                                       |
| -30s   | alert    | Alertmanager: SLOErrorBudgetBurnTicket[slo=streamlab-api-availability,severity=ticket] active |
| -30s   | phase    | settled: API up, expected alerts quiet                                                        |
| -30s   | phase    | baseline for 30s under load (10 rps)                                                          |
| +0s    | fault    | injected: toxiproxy proxy postgres disabled (dependency refuses connections, API answers 5xx) |
| +10s   | alert    | Prometheus: SLOErrorBudgetBurnPage{slo="streamlab-api-availability"} pending                  |
| +20s   | alert    | Alertmanager: SLOErrorBudgetBurnPage[slo=streamlab-api-availability,severity=page] active     |
| +20s   | alert    | Prometheus: SLOErrorBudgetBurnPage{slo="streamlab-api-availability"} firing                   |
| +20s   | alert    | detected SLOErrorBudgetBurnPage{slo="streamlab-api-availability"} after 20s                   |
| +20s   | recovery | fault removed                                                                                 |
| +115s  | alert    | Alertmanager: SLOErrorBudgetBurnPage[slo=streamlab-api-availability,severity=page] cleared    |
| +115s  | alert    | resolved SLOErrorBudgetBurnPage{slo="streamlab-api-availability"} 95s after recovery          |
| +115s  | phase    | verdict: pass (every alert fired and cleared)                                                 |

Grafana annotations: 3, 4 (tag `gameday`).

## Postmortem draft

### Summary

A planned drill injected: toxiproxy proxy postgres disabled (dependency refuses connections, API answers 5xx). The first alert reached Alertmanager after 20s; the last cleared 95s after the fault was removed. Verdict: pass.

### Impact

_Who or what was affected and for how long (see the load table above)._

### Detection

_Did the right alert fire? Was it fast enough for the user impact? Was anything noisy?_

### Response and recovery

_What would the on-call person do with this alert and its runbook? Would it have worked?_

### Root cause

Injected on purpose: toxiproxy proxy postgres disabled (dependency refuses connections, API answers 5xx).

### What went well / what to improve

-

### Action items

| Action | Owner | Due |
| ------ | ----- | --- |
|        |       |     |
