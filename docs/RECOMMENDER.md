# Rightsizing recommender (phase 1, read-only)

Status: **verified once against a real Prometheus (cAdvisor + kube-state-metrics) in the local lab** (docs/LAB.md), and by unit tests plus a mock Prometheus. **Not validated on real workloads over real time**: the defaults below are untuned. On a real GKE cluster (docs/LAB.md result 12) a backtest over 100 minutes of constant synthetic traffic found the defaults never exceeded (about 15 % CPU and 18 % memory waste); that is too short and too regular to tune them, so they were not changed.
Design and rationale: [ADR-0001](adr/0001-read-only-rightsizing-recommender.md). Applying a recommendation is a separate, policy-gated step ([ADR-0002](adr/0002-policy-gated-execution-with-rollback.md), docs/SAFETY.md). The recommendation CRD and its opt-in applier exist since ADR-0003 ([ADR-0003](adr/0003-recommendation-crd-and-opt-in-applier.md)).

It cannot change a cluster: `internal/recommend` is pure and `cmd/recommend` has no Kubernetes client.

## Run

```bash
go run ./cmd/recommend --prometheus-url http://prometheus:9090 --namespace shop --workload api --container app --window 168h
```

Needs Prometheus with cAdvisor (`container_cpu_usage_seconds_total`, `container_memory_working_set_bytes`, `container_cpu_cfs_*`) and
kube-state-metrics (`kube_pod_container_*`). If kube-state-metrics is missing the command **fails** instead of guessing. Pods are matched by naming
convention (`name-<hash>-<hash>` Deployment, `name-<n>` StatefulSet). Use `--now` to make a run reproducible.
Exit 0 = recommendation or abstention; exit 1 = no data, Prometheus down, bad input.
`--hpa-on-cpu`, `--vpa-auto`, `--excluded` are passed by hand to `cmd/recommend`, which has no Kubernetes client; `rightsize plan` reads them from the cluster.
`--help` prints the flags and exits 0. Settings that are not finite numbers (`NaN`, `Inf`) are refused.

## Method (v1, untuned)

Samples are all (pod, step) values in the window. Percentiles use linear interpolation; NaN, Inf and negatives are dropped.

| Resource | Target | Rounding |
|---|---|---|
| CPU request | `p95 x (1 + 0.15)` | up to 10m, clamped to [min, max] |
| Memory request | `p99 working set x (1 + 0.20)` | up to 1 MiB, clamped to [min, max] |

* A difference below 10% is `NoChange`. A decrease is capped at 50% of the current request per step. A missing request is reported as `Increase`.
* Limits are never lowered; a limit below the new request is raised to it; an unset limit stays unset.
* **Abstain** (both resources, with reasons) when: fewer than 200 samples, window under 24 h, metrics older than 15 min, window inverted, all samples zero,
  workload excluded, VPA Auto owns the requests.
* **Decreases are refused** (increases still allowed) on: SLO breached (only if the SLO query returned data), any restart, CPU throttling >= 5% or not measured (CPU only),
  OOMKilled in the window (memory only).
* Confidence: High = at least 3x min samples and CV < 0.5; Medium = at least min samples and CV < 1.0; else Low.
* Potential saving is an **estimate**: requests delta x the unit price you pass x 730 h. It is not a billed or observed saving, and lowering requests
  does not lower the cloud bill unless nodes are actually released (not analysed).
* If an HPA scales on CPU, the record carries a risk note and a condition: do not change replicas and CPU requests in the same step.

Every record contains the formula with the numbers substituted, the stats (p50/p90/p95/p99/max/CV), the config used, the window, the sample count,
risks, conditions and a deterministic ID (cluster, kind, workload, container, window end).

**Several containers of one pod** (`rightsize plan --container app,proxy`): each container is recommended on its own, then combined into ONE record (the first container is the
primary; the others are in `Additional`). The combined record is only as confident as its weakest container, abstains only if all abstain, and has its own ID. The policy judges every
container it changes (unchanged ones are not judged), the executor checks each one against the live template and writes all of them in a single update, so the pods restart once and a
rollback restores the whole pod. Records without `Additional` are exactly the old single-container format.

## Tuning the defaults on your own data: `rightsize backtest`

The defaults are starting values. `rightsize backtest --prometheus-url ... --namespace ns --workload w --container c --window 336h --holdout 24h` replays a grid of (percentile, headroom) settings:
it computes each recommendation from the training part of the history only and measures it on the unseen most-recent part: the share of test samples above the recommendation (`ExceedFraction`),
the largest test sample over the recommendation (`PeakRatio`) and the waste. `Best` is the qualifying setting with the least waste under `--target-exceed` (default 1%). It also says when no setting can cover a peak the training period never saw.
One split is one sample of the future: repeat it with several holdouts, including one with a weekly peak, before changing any default. It was unit-tested and run against a mock Prometheus; it has **not** been run on real multi-week history.

## Known limits

* The defaults (percentiles, headroom, 200 samples, 24 h) are starting values, **not validated on real workloads**.
* No seasonality model: a 7-day window is the only protection against weekly peaks; a shorter window can miss them.
* `cmd/recommend` and `rightsize backtest` analyse one container per run; `rightsize plan --container a,b` combines several (above). OOM detection relies on `last_terminated_reason`, which only shows the most recent termination.
* The pod-name convention can match unrelated pods with similar names in the same namespace.

## Insights: growth, spikes, OOM risk (added 2026-11-15, experimental)

Besides the percentile, a record now carries `Insights`: what else the data shows, with the numbers behind it. Only the growth
forecast changes a target, and only upwards. The field is omitted when there is nothing to report, so older records read unchanged.

| Signal | When | Effect |
|---|---|---|
| `cpu-growing` | The p95 of each full day rises by at least 10% of its median per week (Theil-Sen slope over at least 4 full days) | The CPU target is sized for the forecast 14 days ahead instead of the current percentile. The forecast is capped at twice the highest observed day. The formula in the record says a forecast was used |
| `cpu-spikes`, `memory-spikes` | A few samples (at most 5%) stand more than 6 scaled MADs above the median | Reported with count, share, threshold and maximum. The target is not changed: the percentile does not cover them, and the record says so |
| `oom-risk` | The working set peaked at 90% or more of the memory limit | Reported as a risk: raise the limit first |
| `oomkilled`, `restarts`, `cpu-throttled` | As measured in the window | They already veto decreases; now they are also countable signals |
| `no-memory-limit` | The container has no memory limit | Reported |

Why days and not a line through every sample: a daily cycle fits whole into each 24-hour slice, so it does not look like a
trend. A day with less than half the samples of the best-covered day is left out, so a scrape outage is not read as a fall
followed by growth. A falling trend is kept as evidence and never lowers a target.

Limits: it is a straight line. With less than two weeks of data it cannot tell growth from a weekly cycle, which is why it is
reported as a risk and can only raise a target. It has been tested on synthetic series only (`insights_test.go`), never on real
history. It needs timestamps for the CPU samples, which the Prometheus reader supplies.
