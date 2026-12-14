# Examples

Example custom resources for common patterns. They are starting points, not tested production configurations: the project is
in Beta and applying changes is for supervised pilots ([`../docs/STATUS.md`](../docs/STATUS.md)).

Every file targets a Deployment that you must replace with your own (`spec.targetRef.name` and `metadata.namespace`). Field
reference: [`../docs/CRD.md`](../docs/CRD.md) and [`../docs/KUBECOST_AUTOSCALER.md`](../docs/KUBECOST_AUTOSCALER.md).

## Files

| File | Kind | Writes to the cluster? | What it shows |
|---|---|---|---|
| [`01-dry-run-evaluation.yaml`](01-dry-run-evaluation.yaml) | `KubeCostAutoscaler` | No (`dryRun: true`) | Shadow evaluation of Deployment `payment-service` in `default`: decisions and cost are computed and reported in `status`, but replicas are not written and no fallback HPA is created. Hourly cost target 0.85 USD, cap 1.50 USD, `Freeze` on invalid signals |
| [`02-production-cost-autoscaler.yaml`](02-production-cost-autoscaler.yaml) | `KubeCostAutoscaler` | Yes (`dryRun: false`) | Active replica scaling of `checkout-api` in `production` (3 to 25 replicas, `minHealthyReplicas: 3`), explicit stabilisation windows, and `ResourceMetricsFallback`: after `fallbackActivationDelay` without trustworthy signals it hands scaling to a native CPU HPA it owns, and takes it back after `recoveryDelay` |
| [`03-spot-instance-workload.yaml`](03-spot-instance-workload.yaml) | `KubeCostAutoscaler` | Yes (`dryRun: false`) | A workload on mixed Spot and on-demand nodes (`image-processor` in `batch-jobs`): cost weights `spotMultiplier: "0.35"` / `onDemandMultiplier: "1.0"` (inputs you set, not looked-up prices) and `spotInterruptionBufferPercent: 25`, so a Spot replica counts as less than one replica of capacity |
| [`04-budget-capped-service.yaml`](04-budget-capped-service.yaml) | `KubeCostAutoscaler` | Yes (`dryRun: false`) | A cost-constrained service (`internal-analytics` in `analytics`) scaling on CPU and memory, with a 1.00 USD/h cap. The cap limits cost-driven scale-out, but never holds replicas below what the utilisation ceiling (`ceilingUtilizationPercent: 92`) requires |
| [`05-predictive-and-oom-protection.yaml`](05-predictive-and-oom-protection.yaml) | `KubeCostHPA` | No (`dryRun: true`) | The two **experimental** `KubeCostHPA` features, predictive pre-warming and OOM protection, on `checkout-api` in `production`. Both are unit-tested only and were never validated on production traffic |

## Prerequisites

* The operator installed with the chart ([`../docs/INSTALL.md`](../docs/INSTALL.md)).
* `KubeCostAutoscaler` (examples 01-04): metrics-server (`metrics.k8s.io`) and a cost source in `kubecost.url` (any server with
  the OpenCost/Kubecost allocation API; OpenCost is the verified one). With `kubecost.url` empty the operator does not start the
  `KubeCostAutoscaler` controller and these resources get no status.
* `KubeCostHPA` (example 05): Kubernetes 1.33 or later (in-place resize), the engine (installed by the chart), and Prometheus
  with the request-rate and latency series it queries (`http_requests_total`, `http_request_duration_seconds` by default;
  overridable per resource with `spec.metrics`).
* Examples 02-04 set `dryRun: false`, but while the operator runs in observe-only mode (the chart default,
  `operator.observeOnly=true`) nothing is written whatever `dryRun` says: the status reports `ScalingActive=False` with reason
  `ObserveOnly`. Leaving observe-only is described in [`../docs/CONFIGURATION.md`](../docs/CONFIGURATION.md).
* Only one writer per Deployment: a native HPA (or another autoscaler) on the same target makes `KubeCostAutoscaler` stop
  writing replicas (`ScalingActive=False`, reason `Conflict`).

## Try example 01

Edit the target first, then:

```bash
kubectl apply -f examples/01-dry-run-evaluation.yaml
```

Read the decision:

```bash
kubectl get kca -n default
kubectl describe kca payment-service-dryrun -n default
kubectl get kca payment-service-dryrun -n default -o jsonpath='{.status.lastDecision}'
```

`kubectl get kca` shows the current and desired replicas, the hourly cost, the last decision type (`ScaleUp`, `ScaleDown`,
`Hold`, `Fallback` or `InvalidMetrics`), the owner and readiness. `status.lastDecision.reason` explains holds, and the
`Ready`, `MetricsAvailable`, `Degraded` and `ScalingActive` conditions say whether the signals are trusted and who owns the
replicas. Watch it for a full business cycle before setting `dryRun: false`.

The other files are applied the same way: `kubectl apply -f examples/<file>.yaml`. For example 05 use
`kubectl get kchpa -n production` and `kubectl describe kchpa checkout -n production`.

## Pause and resume

To stop every write of one autoscaler at once (it keeps computing and explaining decisions):

```bash
kubectl annotate kca payment-service-dryrun -n default autoscaling.kubecost.io/pause=true
```

To resume:

```bash
kubectl annotate kca payment-service-dryrun -n default autoscaling.kubecost.io/pause-
```
