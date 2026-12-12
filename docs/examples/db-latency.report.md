# Gameday: db-latency - PASS

Postgres answers 800 ms late (a Toxiproxy latency toxic between the API and the database). GET /api/videos now takes over a second, so the latency SLO (99% under 500 ms) burns its budget far faster than 14.4x and must page.

|                 |                                                          |
| --------------- | -------------------------------------------------------- |
| Fault           | toxiproxy latency +800ms (jitter 50ms) on proxy postgres |
| Started         | 2026-12-12 13:50:27 UTC                                  |
| Fault injected  | 2026-12-12 13:50:57 UTC                                  |
| Fault removed   | 2026-12-12 13:51:57 UTC                                  |
| Fault duration  | 60s                                                      |
| Verdict         | **PASS**: every alert fired and cleared                  |
| Time resolution | 5s (poll interval)                                       |

## Alerts

Time to detect (TTD) runs from fault start to the first poll that finds the alert active in Alertmanager. Time to recover (TTR) runs from fault removal to the first poll where it is gone from Alertmanager and no longer firing in Prometheus.

| Alert                                                 | Pending | Firing | Notified | TTD (budget) | TTR (budget) | Result                          |
| ----------------------------------------------------- | ------- | ------ | -------- | ------------ | ------------ | ------------------------------- |
| `SLOErrorBudgetBurnPage{slo="streamlab-api-latency"}` | +50s    | +60s   | +60s     | 60s (90s)    | 85s (150s)   | pass: fired and cleared in time |

## Load

| Phase    | Requests | 2xx | 4xx | 5xx | Errors |
| -------- | -------- | --- | --- | --- | ------ |
| baseline | 300      | 300 | 0   | 0   | 0      |
| fault    | 296      | 296 | 0   | 0   | 0      |
| recovery | 849      | 849 | 0   | 0   | 0      |

## Timeline

Offsets are from fault injection.

| Offset | Kind     | Event                                                                                         |
| ------ | -------- | --------------------------------------------------------------------------------------------- |
| -30s   | phase    | scenario db-latency                                                                           |
| -30s   | alert    | Alertmanager: SLOErrorBudgetBurnTicket[slo=streamlab-api-availability,severity=ticket] active |
| -30s   | phase    | settled: API up, expected alerts quiet                                                        |
| -30s   | phase    | baseline for 30s under load (10 rps)                                                          |
| +0s    | fault    | injected: toxiproxy latency +800ms (jitter 50ms) on proxy postgres                            |
| +50s   | alert    | Prometheus: SLOErrorBudgetBurnPage{slo="streamlab-api-latency"} pending                       |
| +60s   | alert    | Alertmanager: SLOErrorBudgetBurnPage[slo=streamlab-api-latency,severity=page] active          |
| +60s   | alert    | Prometheus: SLOErrorBudgetBurnPage{slo="streamlab-api-latency"} firing                        |
| +60s   | alert    | detected SLOErrorBudgetBurnPage{slo="streamlab-api-latency"} after 60s                        |
| +60s   | recovery | fault removed                                                                                 |
| +65s   | alert    | Alertmanager: SLOErrorBudgetBurnTicket[slo=streamlab-api-latency,severity=ticket] active      |
| +145s  | alert    | Alertmanager: SLOErrorBudgetBurnPage[slo=streamlab-api-latency,severity=page] cleared         |
| +145s  | alert    | resolved SLOErrorBudgetBurnPage{slo="streamlab-api-latency"} 85s after recovery               |
| +145s  | phase    | verdict: pass (every alert fired and cleared)                                                 |

Grafana annotations: 5, 6 (tag `gameday`).

## Postmortem draft

### Summary

A planned drill injected: toxiproxy latency +800ms (jitter 50ms) on proxy postgres. The first alert reached Alertmanager after 60s; the last cleared 85s after the fault was removed. Verdict: pass.

### Impact

_Who or what was affected and for how long (see the load table above)._

### Detection

_Did the right alert fire? Was it fast enough for the user impact? Was anything noisy?_

### Response and recovery

_What would the on-call person do with this alert and its runbook? Would it have worked?_

### Root cause

Injected on purpose: toxiproxy latency +800ms (jitter 50ms) on proxy postgres.

### What went well / what to improve

-

### Action items

| Action | Owner | Due |
| ------ | ----- | --- |
|        |       |     |
