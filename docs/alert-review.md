# Reviewing an alert with a drill

A drill report says whether one alert fired and cleared in time. This page is the checklist for
turning that into a decision about the alert, and shows how to predict the drill's numbers
before you run it, so a surprising result stands out.

## Predict first

slo-compiler's [burn-rate maths](https://github.com/NoelKhan/slo-compiler/blob/main/docs/burn-rate-maths.md)
gives the time a window pair takes to fire: `factor x budget x long window / error ratio`. Drill
mode divides every window and every `for` by 20 and keeps the thresholds, so divide the
production times by 20 as well. Then add what drill mode does not compress: a 5 s scrape, a 5 s
rule evaluation, Alertmanager's 5 s `group_wait` and the runner's 5 s poll.

Worked example, `dependency-5xx` (every request fails, availability SLO at 99.9%):

| step                          | production   | drill (/20) | measured in the example report   |
| ----------------------------- | ------------ | ----------- | -------------------------------- |
| 1h/5m pair crosses 1.44%      | 52 s         | 2.6 s       |                                  |
| 6h/30m pair crosses 0.6%      | 2.2 min      | 6.5 s       |                                  |
| alert pending (first eval)    |              | 5-10 s      | +10 s                            |
| `for` (2m / 6 s) then firing  | about 3 min  | 11-16 s     | +20 s, notified in the same poll |
| clear: 30m short window empty | about 30 min | about 90 s  | 95 s after recovery              |

The clearing time is set by the slower page pair: the 20-second fault was long enough to trip
6h/30m, so the page stays until its 30-minute window (90 s in drill mode) has no errors in it.
The first run allowed 90 s and failed on exactly that. Predicting it would have set the budget
right the first time.

## Checklist

For each alert a scenario covers, the report and timeline should let you tick all of these.

**It fires**

- [ ] It reached Alertmanager within the scenario's `fires_within`, and the TTD is close to the
      prediction. Much slower means the selector, the windows or the `for` are not what you think.
- [ ] Pending, firing and notified times are in the order you expect. A long gap between pending
      and firing is the `for`; a gap between firing and notified is Alertmanager grouping.

**It clears**

- [ ] It left Alertmanager within `resolves_within`, and the TTR matches the slowest pair that
      fired. On-call needs to know that a page can outlive the fix by a whole short window.

**It is quiet when it should be**

- [ ] Nothing fired in the baseline (a false positive aborts the run, so a `pass` proves this).
- [ ] Alerts that must not reach a person are listed as `quiet: true` expectations, so noise is
      asserted, not just noticed in the timeline.
- [ ] Any other alert in the timeline is either expected or written down. In the example runs the
      ticket alert is often already active from an earlier drill; decide whether that is fine.

**It still works when the metrics stop**

- [ ] There is an alert for "no data": a crashed API exports nothing, and ratio alerts go quiet
      (`api-crash-loop` shows this). Check that `up` or a crash-loop rule covers the same service.

**A person can act on it**

- [ ] `severity` routes it to the right place: `page` for "act now", `ticket` for "within a working day".
- [ ] It has a `runbook_url`, and the runbook's first step uses the queries that show the
      fault the drill injected (streamlab's is `docs/runbooks/api-availability.md`).
- [ ] The summary names the service and the SLO, so two firing alerts are told apart at a glance.
- [ ] Alertmanager groups it by `alertname` and `slo` (as `config/alertmanager.yml` does), so
      one incident is one notification, not one per evaluation or per instance.

## What a failed check means

| finding                                    | likely cause                                               | change                                            |
| ------------------------------------------ | ---------------------------------------------------------- | ------------------------------------------------- |
| fires much later than predicted            | selector matches less traffic than intended                | check the SLO file's selectors against `/metrics` |
| never fires, fault visible in load table   | the SLI does not see the failure (e.g. the error is a 200) | change the SLI, not the threshold                 |
| clears later than the budget, as predicted | the slow page pair tripped                                 | widen `resolves_within`, tell on-call             |
| fires in the baseline                      | leftover alert from an earlier drill, or real noise        | let the stack settle; otherwise fix the alert     |
| goes quiet during the fault                | no metrics while the target is down                        | add or check the target-health alert              |

Lowering a burn-rate threshold to make a drill pass is almost always wrong: it makes the alert
page on errors that are inside the budget.
