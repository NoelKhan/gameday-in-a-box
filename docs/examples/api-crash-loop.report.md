# Gameday: api-crash-loop - PASS

The API container is killed, restarted 4 s later, killed again 6 s after that, and so on. A crash-looping API stops exporting metrics, so the SLO alerts go quiet; the target-health alert (StreamlabApiCrashLooping in config/rules/gameday.rules.yml) must catch it.

|                 |                                                                       |
| --------------- | --------------------------------------------------------------------- |
| Fault           | crash loop on container gameday-api-1: killed, 4s down, 6s up, repeat |
| Started         | 2026-12-12 13:53:23 UTC                                               |
| Fault injected  | 2026-12-12 13:53:53 UTC                                               |
| Fault removed   | 2026-12-12 13:54:23 UTC                                               |
| Fault duration  | 30s                                                                   |
| Verdict         | **PASS**: every alert fired and cleared                               |
| Time resolution | 5s (poll interval)                                                    |

## Alerts

Time to detect (TTD) runs from fault start to the first poll that finds the alert active in Alertmanager. Time to recover (TTR) runs from fault removal to the first poll where it is gone from Alertmanager and no longer firing in Prometheus.

| Alert                                               | Pending | Firing | Notified | TTD (budget) | TTR (budget) | Result                          |
| --------------------------------------------------- | ------- | ------ | -------- | ------------ | ------------ | ------------------------------- |
| `StreamlabApiCrashLooping{service="streamlab-api"}` | +20s    | +30s   | +30s     | 30s (90s)    | 55s (120s)   | pass: fired and cleared in time |

## Load

| Phase    | Requests | 2xx | 4xx | 5xx | Errors |
| -------- | -------- | --- | --- | --- | ------ |
| baseline | 300      | 300 | 0   | 0   | 0      |
| fault    | 296      | 171 | 0   | 0   | 125    |
| recovery | 547      | 543 | 0   | 0   | 4      |

## Timeline

Offsets are from fault injection.

| Offset | Kind     | Event                                                                                         |
| ------ | -------- | --------------------------------------------------------------------------------------------- |
| -30s   | phase    | scenario api-crash-loop                                                                       |
| -30s   | alert    | Alertmanager: SLOErrorBudgetBurnTicket[slo=streamlab-api-availability,severity=ticket] active |
| -30s   | alert    | Alertmanager: SLOErrorBudgetBurnTicket[slo=streamlab-api-latency,severity=ticket] active      |
| -30s   | phase    | settled: API up, expected alerts quiet                                                        |
| -30s   | phase    | baseline for 30s under load (10 rps)                                                          |
| +0s    | fault    | killed gameday-api-1 (#1)                                                                     |
| +0s    | fault    | injected: crash loop on container gameday-api-1: killed, 4s down, 6s up, repeat               |
| +4s    | fault    | restarted gameday-api-1                                                                       |
| +10s   | fault    | killed gameday-api-1 (#2)                                                                     |
| +14s   | fault    | restarted gameday-api-1                                                                       |
| +20s   | alert    | Prometheus: StreamlabApiCrashLooping{service="streamlab-api"} pending                         |
| +20s   | fault    | killed gameday-api-1 (#3)                                                                     |
| +24s   | fault    | restarted gameday-api-1                                                                       |
| +30s   | alert    | Alertmanager: StreamlabApiCrashLooping[severity=page] active                                  |
| +30s   | alert    | Prometheus: StreamlabApiCrashLooping{service="streamlab-api"} firing                          |
| +30s   | alert    | detected StreamlabApiCrashLooping{service="streamlab-api"} after 30s                          |
| +30s   | fault    | killed gameday-api-1 (#4)                                                                     |
| +30s   | recovery | restarted gameday-api-1 for good                                                              |
| +30s   | recovery | fault removed                                                                                 |
| +85s   | alert    | Alertmanager: StreamlabApiCrashLooping[severity=page] cleared                                 |
| +85s   | alert    | resolved StreamlabApiCrashLooping{service="streamlab-api"} 55s after recovery                 |
| +85s   | phase    | verdict: pass (every alert fired and cleared)                                                 |

Grafana annotations: 7, 8 (tag `gameday`).

## Postmortem draft

### Summary

A planned drill injected: crash loop on container gameday-api-1: killed, 4s down, 6s up, repeat. The first alert reached Alertmanager after 30s; the last cleared 55s after the fault was removed. Verdict: pass.

### Impact

_Who or what was affected and for how long (see the load table above)._

### Detection

_Did the right alert fire? Was it fast enough for the user impact? Was anything noisy?_

### Response and recovery

_What would the on-call person do with this alert and its runbook? Would it have worked?_

### Root cause

Injected on purpose: crash loop on container gameday-api-1: killed, 4s down, 6s up, repeat.

### What went well / what to improve

-

### Action items

| Action | Owner | Due |
| ------ | ----- | --- |
|        |       |     |
