# Configuration

## The three operating modes

| Mode | What it does | How it is set | Default |
|---|---|---|---|
| **Observe-only** | Measures, recommends, reports. Writes nothing to workloads. Spot draining is off | Chart `operator.observeOnly: true` (operator flag `--observe-only`) | **On** |
| **Assisted** | A recommendation is applied only after a human approves that exact recommendation. The approver must be a different user from the publisher. The change is observed and rolled back automatically if it degrades | `operator.observeOnly: false`, `operator.recommendationApplier.enabled: true`, a policy that allows the namespace. `requireApproval` stays at its default, `true` | Off |
| **Automated** | Changes inside the policy's limits are applied without a per-change approval | Everything of Assisted, plus `requireApproval: false` in the policy | **Off**. Experimental: not validated on real traffic |

The modes nest. Automated cannot be reached by one setting: it needs observe-only turned off, the applier turned on, a
namespace allowed and the approval requirement explicitly removed. Whatever the mode, the deterministic policy below decides.
No recommendation, model output or engine answer can bypass it: the policy is evaluated in the operator, on the recommendation
record, after the recommendation was produced.

For one workload, the CLI gives the same three behaviours without the operator: `rightsize plan` (observe), `rightsize apply
--execute` with an approval (assisted), and the same with a policy that has `requireApproval: false` (automated).

### Moving from observe-only to assisted

1. Run in observe-only for at least a week. Read the recommendations (`kubectl get wrec -A`, `rightsize plan`).
2. Write the policy. Start with one non-critical namespace:

   ```yaml
   operator:
     observeOnly: false
     recommendationApplier:
       enabled: true
       namespaces: ["shop-staging"]     # RBAC to update workloads is granted only here
       policy: |
         allowNamespaces: ["shop-staging"]
         denyLabels: {"criticality": "high"}
         minConfidence: High
         maxChangeFraction: 0.3
         maxChanges: 2
         per: 1h
         windows:
           - {days: ["Tue", "Wed", "Thu"], start: "10:00", end: "16:00"}
   ```

3. `helm upgrade` with those values. Approve one recommendation (`rightsize approve --cr`), watch it reach `Verified`.

Turning the kill switch on (`killSwitch: true` in the policy ConfigMap) stops every apply without a restart.

## The policy (deterministic guardrails)

Full reference: [SAFETY.md](SAFETY.md). The zero value authorises nothing.

| Key | Default | Meaning |
|---|---|---|
| `killSwitch` | `false` | Denies everything while true |
| `allowNamespaces` | none | Only these namespaces may be changed |
| `allowWorkloads`, `denyWorkloads` | all of an allowed namespace / none | `namespace/Kind/name` globs. Deny wins |
| `denyLabels` | none | Workloads with these labels are never changed. Use it for critical workloads |
| `maxChangeFraction` | `0.5` | Largest change of one resource in one step |
| `minCPU`, `maxCPU`, `minMem`, `maxMem` | none | Absolute bounds |
| `minConfidence` | `Medium` | Lowest confidence that may be applied |
| `windows` | any time | Maintenance windows |
| `maxChanges` / `per` | 1 per `1h` | Rate limit per namespace |
| `maxRecommendationAge` | `168h` | Older recommendations are refused |
| `requireApproval` | `true` | Human approval of the exact recommendation ID |
| `approvers` | anyone with the permission | Usernames allowed to approve |
| `requireSignedApproval`, `approverKeys` | off | Ed25519-signed approvals |
| `allowGitOps` | `false` | Change a workload managed by Argo CD / Flux directly |
| `allowCPUWithHPA` | `false` | Change CPU requests under an HPA that scales on CPU |

A per-namespace policy overrides the global one: key `policy.<namespace>.yaml` in the same ConfigMap.

## Chart values

### Engine HTTP limits

`engine.http.maxWorkers` (`MAX_WORKERS`, default 256, range 1..1024) caps
accepted work, including TLS handshakes. Excess connections are refused; plain
HTTP receives 503 when possible. There is no unbounded application queue.
Choose this limit together with pod memory and expected request sizes.

`engine.http.socketTimeoutSeconds` (`HTTP_SOCKET_TIMEOUT_SECONDS`, default 15,
range 0.1..300) limits idle socket reads and writes, including handshakes.
It is not a total request-duration or CPU-work deadline. A stalled body receives
408 when the connection still permits a response. Incomplete headers time out
and close. Use an ingress with total header/request deadlines for public access.

POST requests require one decimal `Content-Length`; transfer encoding and
repeated identity/length headers are rejected. JSON objects cannot contain
duplicate keys. TLS certificate and key must be configured together, and a
client CA requires server TLS; partial configuration fails before binding.
Unauthenticated POST requests receive their rejection before the body is read.
After replying, the server discards at most 64 KiB of an unambiguous small body
for at most 50 ms to avoid a late body resetting the response connection. Missing,
ambiguous and oversized lengths are not drained. This never parses or executes
the rejected payload and does not wait for the normal idle socket timeout.
The static console only serves recognized asset extensions within its resolved
web directory and never serves hidden path components.

`deploy/helm/kubecost-auto-hpa/values.yaml` documents every value; `values.schema.json` rejects unknown keys.

| Value | Default | Notes |
|---|---|---|
| `operator.observeOnly` | `true` | See the modes above |
| `operator.replicas`, `operator.leaderElect` | `2`, `true` | Two replicas with leader election |
| `operator.recommendationApplier.*` | disabled | The assisted and automated modes |
| `operator.recommendationApplier.enforceSeparationOfDuties` | `true` | Admission policies: the approver is the authenticated user and is not the publisher |
| `operator.recommendationApplier.auditURL` | empty | Ship audit events to an append-only collector over https |
| `operator.enableSpotDrain` | `false` | Opt-in; has no effect while `observeOnly` is true. Only when true does the ClusterRole grant `nodes` patch and `pods/eviction` |
| `operator.enableCostAutoscaler` | `true` | The `KubeCostAutoscaler` controller |
| `operator.cpuPricePerCoreHour`, `operator.memPricePerGiBHour` | `0.031`, `0.004` | Fallback unit prices for estimates. Set your own: they are inputs, never looked up |
| `prometheus.url` | `http://prometheus-server.monitoring:80` | Required |
| `kubecost.url` | a Kubecost service address | Point it at OpenCost, or empty to disable budgets |
| `redis.enabled` | `true` | Bundled cache, or `redis.external.addr` |
| `redis.image` | `redis:7.4-alpine` for development | Production sets empty to select `ghcr.io/santidelacarrera/kubecost-auto-hpa-redis:<Chart.AppVersion>`, built from `deploy/redis` with OS security updates; override with a verified image before the release is published |
| `redis.maxmemoryPolicy` | `allkeys-lru` | Production bundled Redis requires `noeviction` to retain quota counters under memory pressure |
| `redis.persistence.*` | disabled, `1Gi`, default storage class, `appendFsync=always` | Production requires retained PVC and AOF with fsync on every write; enabling it does not migrate existing ephemeral counters |
| `redis.resources` | requests 10m/32Mi, memory limit 128Mi | Production requests 25m/192Mi and limits memory to 512Mi; keep headroom above Redis maxmemory |
| `engine.environment` | `development` | `production` enables strict auth and mandatory Redis; requires durable engine storage |
| `auth.*.secretName` | empty | Bearer tokens for the engine, Prometheus and the cost source, from Secrets |
| `auth.engine.tenantId` | empty | Required in production; binds the operator's service token to one organization |
| `tls.engine.*` | empty | TLS and mTLS between operator and engine |
| `networkPolicy.enabled` | `false` | Restrict ingress to the engine and Redis; optional operator egress rules |
| `serviceMonitor.enabled`, `prometheusRule.enabled`, `grafanaDashboard.enabled` | `false` | Need the Prometheus Operator CRDs / Grafana sidecar |
| `telemetry.*` | disabled | Publishes decisions to a Redis stream you name. Nothing leaves the cluster unless you point it elsewhere |
| `telemetry.redisUrlSecret` | empty name, key `url` | External Redis URL from a Secret, including `rediss://` credentials; takes precedence over a plain URL |

## Operator flags

`kubecost-auto-hpa-operator --help` prints all of them. The ones that change behaviour:

| Flag | Default | Notes |
|---|---|---|
| `--observe-only` | `false` in the binary, **`true` in the chart and the Kustomize base** | Global dry-run: `KubeCostAutoscaler`, `KubeCostHPA`, the applier and the admission webhook write nothing, and the Spot drain is not started |
| `--enable-recommendation-applier` | `false` | Needs `--applier-policy-configmap` (`namespace/name`) |
| `--applier-policy-configmap` | empty | The applier's policy ConfigMap; without it the operator refuses to start the applier |
| `--applier-max-observe` | `15m` | Upper bound of the observation window after a change |
| `--enable-spot-drain` | `false` | Cordon and drain interrupted Spot nodes through the Eviction API. Forced off by `--observe-only` and, under `--enforce-license`, below the enterprise tier. Nodes are never deleted. Chart `operator.enableSpotDrain`; Kustomize component `operator/config/components/spot-drain`, which also grants the two permissions it needs ([RBAC.md](RBAC.md)) |
| `--drain-timeout` | `2m` | How long one Spot drain may wait for evictions blocked by PodDisruptionBudgets |
| `--enable-cost-autoscaler` | `true` | The `KubeCostAutoscaler` controller. Not registered without `--kubecost-url` |
| `--kubecost-max-attempts` | `3` | Attempts per cost request (exponential backoff with jitter) |
| `--cpu-price-per-core-hour`, `--mem-price-per-gib-hour` | `0.031`, `0.004` | Fallback unit prices for `KubeCostHPA` estimates |
| `--license-file`, `--license-public-key-file` | empty | Signed licence, verified offline ([LICENSE_KEYS.md](LICENSE_KEYS.md)) |
| `--enforce-license` | `false` | Apply the licence tier to the operating mode. Off: the licence is only reported |
| `--prometheus-url`, `--kubecost-url`, `--engine-url`, `--redis-addr` | `http://prometheus:9090`, empty, `http://engine:8000`, empty | Backends (also `PROMETHEUS_URL`, `KUBECOST_URL`, `ENGINE_URL`, `REDIS_ADDR`). Empty `--kubecost-url` disables budgets and the `KubeCostAutoscaler` controller; empty `--redis-addr` uses an in-memory store |
| `--redis-password`, `--redis-db`, `--redis-tls`, `--redis-ca-file`, `--redis-client-cert`, `--redis-client-key` | `$REDIS_PASSWORD`, `0`, `false`, empty | Redis authentication and TLS |
| `--<backend>-ca-file`, `--<backend>-client-cert`, `--<backend>-client-key`, `--<backend>-bearer-token-file` | empty | TLS, mTLS and tokens per backend (`prometheus`, `kubecost`, `engine`) |
| `--audit-url`, `--audit-token-file`, `--audit-ca-file` | empty | Audit shipping (https only) |
| `--leader-elect` | `false` in the binary, `true` in the chart and the Kustomize base | Leader election |
| `--metrics-bind-address`, `--health-probe-bind-address` | `:8080`, `:8081` | Metrics and probes |
| `--webhook-bind-address` | empty (`WEBHOOK_BIND_ADDRESS`) | Serves a Pod admission handler (`/mutate-v1-pod`, AdmissionReview v1) over **plain HTTP**. No right-sizing target is configured, so it allows every Pod unchanged. The API server only calls HTTPS webhooks and neither the chart nor Kustomize registers it: not usable as an admission webhook today |

## Recommender settings

Defaults: 24 h minimum window, 200 samples, CPU p95 + 15%, memory p99 + 20%, at most half of the current request per step,
10% tolerance. They are untuned starting values ([RECOMMENDER.md](RECOMMENDER.md)). Every setting is a flag of `rightsize plan`;
`rightsize backtest` replays candidate settings on your own history before you change any.

## Per-resource settings

`KubeCostAutoscaler` and `KubeCostHPA` carry their own `dryRun`, bounds, stabilisation windows, failure policy and budget:
[CRD.md](CRD.md). A resource's `dryRun: true` holds even when the operator is not in observe-only. The annotation
`autoscaling.kubecost.io/pause=true` stops one autoscaler immediately.
