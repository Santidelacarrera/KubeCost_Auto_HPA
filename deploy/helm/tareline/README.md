# tareline

Helm chart for **Tareline**: a Kubernetes operator and engine for SLO- and cost-aware autoscaling.
`CostAutoscaler` scales a Deployment's replicas from demand with cost as a bounded signal, `CostHPA` resizes CPU
in place (Kubernetes 1.33+), and `WorkloadRecommendation` records auditable rightsizing recommendations that an opt-in,
policy-guarded applier can apply after a human approval.

> **Observe-only by default.** With the default values the operator measures, recommends and reports, and writes
> nothing to your workloads: `operator.observeOnly: true`, the recommendation applier and Spot draining are off, and the
> applier policy allows no namespace. Turning any of that on is a separate, explicit step
> ([CONFIGURATION.md](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/blob/main/docs/CONFIGURATION.md)).

Tareline is not affiliated with, endorsed by or sponsored by IBM or Kubecost. Kubecost is a trademark of IBM. Tareline can
read cost data from the Kubecost or OpenCost APIs; the chart works with any server that exposes the OpenCost/Kubecost
allocation API, and OpenCost is the verified cost source.

Formerly published as the `kubecost-auto-hpa` chart (API group `autoscaling.kubecost.io`). The rename changes the chart name,
the API group and the kinds, so it is not an in-place upgrade: follow the migration in
[UPGRADE.md](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/blob/main/docs/UPGRADE.md#renamed-to-tareline-v050).

## Requirements

| Need | Detail |
|---|---|
| Kubernetes | 1.33 or later (`kubeVersion: >=1.33.0-0`) |
| Helm | 3.8 or later (OCI registries) |
| Prometheus | Scraping cAdvisor and kube-state-metrics; set `prometheus.url` |
| metrics-server | Demand signal of `CostAutoscaler` |
| OpenCost or Kubecost (optional) | Cost signal and budgets; set `kubecost.url`, or leave it empty to disable budgets |

## Install

The chart is published as an OCI artifact on GitHub Container Registry, signed keylessly by the release workflow.

```sh
helm install kch oci://ghcr.io/santidelacarrera/charts/tareline \
  --namespace tareline-system --create-namespace \
  --set prometheus.url=http://prometheus-server.monitoring:80 \
  --set kubecost.url=http://opencost.opencost:9003
```

Objects are named `<release>-tareline-*`: with the release `kch` above, the operator Deployment is
`kch-tareline-operator`. Without `--version` Helm installs the newest release; add `--version <version>` to pin one (see the
[releases](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/releases)). Then create a `CostAutoscaler` or
`CostHPA` with `spec.dryRun: true` and read `status.lastDecision` before letting it act.

Verify the chart signature (Sigstore, GitHub OIDC) before installing:

```sh
cosign verify ghcr.io/santidelacarrera/charts/tareline:<version> \
  --certificate-identity "https://github.com/Santidelacarrera/KubeCost_Auto_HPA/.github/workflows/release.yml@refs/tags/v<version>" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

### Production profile

A release package pins the operator, engine and Redis images by digest and ships `values-production.yaml`
(engine authentication and mTLS, PostgreSQL or a persistent engine volume, persistent Redis with `noeviction`,
NetworkPolicies, ServiceMonitor, alerts and dashboard). It expects the referenced Secrets to exist first
([INSTALL.md](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/blob/main/docs/INSTALL.md)):

```sh
helm pull oci://ghcr.io/santidelacarrera/charts/tareline --version <version> --untar
helm install kch ./tareline -f ./tareline/values-production.yaml \
  --namespace tareline-system --create-namespace
```

## Upgrade, rollback and uninstall

Helm installs the CRDs from `crds/` on the first install only and never changes or deletes them. Apply CRD changes
yourself before upgrading, and remove them yourself after uninstalling:

```sh
helm pull oci://ghcr.io/santidelacarrera/charts/tareline --version <new> --untar
kubectl apply -f tareline/crds/
helm upgrade kch oci://ghcr.io/santidelacarrera/charts/tareline --version <new> \
  -n tareline-system --reuse-values
helm rollback kch <revision> -n tareline-system --wait
helm uninstall kch -n tareline-system
```

`kubectl annotate costautoscalers --all -A autoscaling.tareline.dev/pause=true --overwrite` stops every
`CostAutoscaler` from writing without uninstalling.

## Values

`values.schema.json` rejects unknown keys. The full reference with the operating modes is in
[CONFIGURATION.md](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/blob/main/docs/CONFIGURATION.md).

| Key | Default | Description |
|---|---|---|
| `imagePullSecrets` | `[]` | Registry Secrets for the operator, engine and Redis pods, e.g. `[{name: registry-credentials}]` |
| `operator.extraArgs` | `[]` | Extra operator flags, e.g. `["--prometheus-ca-file=/ca/ca.crt"]` |
| `operator.extraEnv` | `[]` | Extra environment variables for the operator container |
| `operator.extraVolumes` | `[]` | Extra volumes for the operator pod |
| `operator.extraVolumeMounts` | `[]` | Extra volume mounts for the operator container |
| `operator.podDisruptionBudget` | `{"enabled": true, "minAvailable": 1}` | PodDisruptionBudget for the operator |
| `operator.image.repository` | `"ghcr.io/santidelacarrera/tareline-operator"` | Operator image |
| `operator.image.tag` | `""` | Empty selects `Chart.AppVersion` (pinned by digest in a release package) |
| `operator.image.pullPolicy` | `"IfNotPresent"` | Image pull policy |
| `operator.replicas` | `2` | Operator replicas |
| `operator.leaderElect` | `true` | Leader election between replicas |
| `operator.observeOnly` | `true` | Starts in observe-only: every decision is computed and reported, nothing is written to the cluster (also disables Spot draining). Set to false only after reviewing decisions (see docs/OPERATIONS.md). |
| `operator.recommendationApplier` | | OPT-IN controller that applies APPROVED WorkloadRecommendation objects under the policy below. Off by default. It needs permission to UPDATE workloads: set `namespaces` to limit that permission to the namespaces you authorise (an empty list grants it cluster-wide). While operator.observeOnly is true it only reports what it would do. |
| `operator.recommendationApplier.enabled` | `false` | Turns the applier on (still report-only while `observeOnly` is true) |
| `operator.recommendationApplier.namespaces` | `[]` | Namespaces where the applier may update workloads. Empty grants it cluster-wide |
| `operator.recommendationApplier.maxObserve` | `"15m"` | Upper bound of the observation window after a change |
| `operator.recommendationApplier.auditURL` | `""` | Also POST every audit event to an append-only collector (https). The token, if any, is read from a Secret key mounted into the operator (auditTokenSecret: {name, key}). Empty: audit events are Kubernetes Events only. |
| `operator.recommendationApplier.auditTokenSecret` | `{}` | Secret key `{name, key}` with the audit collector token |
| `operator.recommendationApplier.auditCASecret` | `{}` | A collector with a private CA (e.g. inside the cluster): a Secret key holding the PEM CA bundle, trusted in addition to the system roots ({name, key}, key defaults to ca.crt). TLS verification is never turned off. |
| `operator.recommendationApplier.enforceSeparationOfDuties` | `true` | ValidatingAdmissionPolicies (Kubernetes 1.30+): the approver must be the authenticated user and cannot be the publisher. |
| `operator.recommendationApplier.policy` | `allowNamespaces: []`, `killSwitch: false` | The safety policy (docs/SAFETY.md). The default authorises nothing: no namespace is allowed. |
| `operator.enableSpotDrain` | `false` | Opt-in Spot node draining; no effect while `observeOnly` is true. Only when true does the ClusterRole grant `nodes` patch and `pods/eviction` |
| `operator.enableCostAutoscaler` | `true` | CostAutoscaler controller (needs kubecost.url) |
| `operator.kubecostMaxAttempts` | `3` | Attempts per cost-source request |
| `operator.drainTimeout` | `"2m"` | Timeout of one node drain |
| `operator.cpuPricePerCoreHour` | `"0.031"` | Fallback CPU price for estimates. An input, never looked up: set your own |
| `operator.memPricePerGiBHour` | `"0.004"` | Fallback memory price for estimates. An input, never looked up: set your own |
| `operator.resources.requests` | `{"cpu": "50m", "memory": "64Mi"}` | Operator resource requests |
| `operator.resources.limits` | `{"memory": "256Mi"}` | Operator resource limits |
| `engine.environment` | `"development"` | `production` enables strict auth and mandatory Redis, and requires durable storage |
| `engine.http.maxWorkers` | `256` | Maximum concurrent connections (1..1024); excess connections are refused |
| `engine.http.socketTimeoutSeconds` | `15` | Idle socket read/write timeout (0.1..300) |
| `engine.stripeCheckout.mode` | `"test"` | Stripe Checkout mode of the engine's billing endpoints |
| `engine.stripeCheckout.secretName` | `""` | Secret with the Stripe keys. Empty disables checkout |
| `engine.retention.enabled` | `false` | Periodic deletion of old telemetry |
| `engine.retention.days` | `90` | Telemetry retention in days |
| `engine.retention.intervalSeconds` | `3600` | Interval between retention runs |
| `engine.postgres.secretName` | `""` | Secret with a PostgreSQL DSN. Empty uses SQLite (needs `engine.persistence.enabled`) |
| `engine.postgres.key` | `"dsn"` | Key of the DSN in that Secret |
| `engine.podDisruptionBudget` | `{"enabled": true, "minAvailable": 1}` | PodDisruptionBudget for the engine |
| `engine.image.repository` | `"ghcr.io/santidelacarrera/tareline-engine"` | Engine image |
| `engine.image.tag` | `""` | Empty selects `Chart.AppVersion` (pinned by digest in a release package) |
| `engine.image.pullPolicy` | `"IfNotPresent"` | Image pull policy |
| `engine.replicas` | `1` | Engine replicas |
| `engine.resources.requests` | `{"cpu": "25m", "memory": "48Mi"}` | Engine resource requests |
| `engine.resources.limits` | `{"memory": "128Mi"}` | Engine resource limits |
| `engine.persistence.enabled` | `false` | PersistentVolumeClaim for the engine's SQLite database |
| `engine.persistence.size` | `"1Gi"` | Volume size |
| `engine.persistence.storageClass` | `""` | Storage class. Empty uses the cluster default |
| `prometheus` | | Data sources |
| `prometheus.url` | `"http://prometheus-server.monitoring:80"` | Prometheus with cAdvisor and kube-state-metrics series. Required |
| `kubecost.url` | `"http://kubecost-cost-analyzer.kubecost:9090"` | Any server with the OpenCost/Kubecost allocation API. OpenCost is the verified source (docs/FINOPS.md), e.g. http://opencost.opencost:9003. Empty disables budget guardrails. |
| `redis` | | Redis: bundled cache, or point at your own. |
| `redis.enabled` | `true` | Deploy the bundled Redis |
| `redis.external.addr` | `""` | used when enabled=false, e.g. my-redis:6379 |
| `redis.external.passwordSecret` | `{"name": "", "key": "password"}` | Secret key `{name, key}` with the external Redis password |
| `redis.image` | `"redis:7.4-alpine"` | Development default. `values-production.yaml` sets it empty to select the patched release image |
| `redis.maxmemory` | `"64mb"` | Redis `maxmemory` |
| `redis.maxmemoryPolicy` | `"allkeys-lru"` | Redis eviction policy. Production requires `noeviction` |
| `redis.persistence.enabled` | `false` | PersistentVolumeClaim and AOF for the bundled Redis |
| `redis.persistence.size` | `"1Gi"` | Volume size |
| `redis.persistence.storageClass` | `""` | Storage class. Empty uses the cluster default |
| `redis.persistence.appendFsync` | `"always"` | AOF fsync policy |
| `redis.resources.requests` | `{"cpu": "10m", "memory": "32Mi"}` | Redis resource requests |
| `redis.resources.limits` | `{"memory": "128Mi"}` | Redis resource limits; keep headroom above `maxmemory` |
| `serviceMonitor.enabled` | `false` | ServiceMonitor for the operator metrics (needs the Prometheus Operator CRDs) |
| `auth` | | Authentication: bearer tokens kept in Secrets (never in values). |
| `auth.engine` | | production requires a tenant-bound token |
| `auth.engine.secretName` | `""` | Secret with the engine bearer token. Production requires a tenant-bound token |
| `auth.engine.key` | `"token"` | Key of the token in that Secret |
| `auth.engine.tenantId` | `""` | Organization the operator's engine token is bound to. Required in production |
| `auth.prometheus.secretName` | `""` | Secret with a Prometheus bearer token |
| `auth.prometheus.key` | `"token"` | Key of the token in that Secret |
| `auth.kubecost.secretName` | `""` | Secret with a cost-source bearer token |
| `auth.kubecost.key` | `"token"` | Key of the token in that Secret |
| `tls` | | TLS for the operator -> engine hop. Secrets are standard kubernetes.io/tls (+ ca.crt). |
| `tls.engine.secretName` | `""` | server cert/key for the engine; enables https |
| `tls.engine.clientSecretName` | `""` | operator client cert/key + ca.crt; enables mTLS when the server secret has ca.crt |
| `telemetry.enabled` | `false` | Publish decisions to a Redis stream. Nothing leaves the cluster unless you point it elsewhere |
| `telemetry.redisUrl` | `""` | Redis URL for the stream. Empty uses the bundled Redis |
| `telemetry.redisUrlSecret` | `{"name": "", "key": "url"}` | URL including credentials, e.g. rediss://, read from a Secret |
| `telemetry.stream` | `"nexus:telemetry"` | Stream name |
| `telemetry.tenantId` | `""` | Tenant recorded with each decision |
| `networkPolicy.enabled` | `false` | restrict engine/redis ingress to the operator |
| `networkPolicy.operatorEgress` | | Egress policy for the operator itself. The operator needs: DNS, the Kubernetes API server, Prometheus, KubeCost, the engine and Redis. The API server cannot be selected by labels, so list your cluster's rules explicitly (see docs/COST_AUTOSCALER.md). |
| `networkPolicy.operatorEgress.enabled` | `false` | Create the operator egress NetworkPolicy from `rules` |
| `networkPolicy.operatorEgress.rules` | `[]` | raw NetworkPolicyEgressRule list |
| `prometheusRule.enabled` | `false` | alerts (needs the Prometheus Operator CRDs) |
| `alertNotifications.enabled` | `false` | Alertmanager webhook notifications (requires `prometheusRule.enabled`) |
| `alertNotifications.webhookSecretName` | `""` | Secret with the webhook URL. Required when enabled |
| `alertNotifications.webhookSecretKey` | `"url"` | Key of the URL in that Secret |
| `alertNotifications.testAlert` | `false` | Also fire a test alert to check the route |
| `grafanaDashboard.enabled` | `false` | ConfigMap with the CostAutoscaler dashboard for the Grafana sidecar |
| `grafanaDashboard.label` | `"grafana_dashboard"` | label the sidecar selects on (kube-prometheus-stack default) |
| `grafanaDashboard.labelValue` | `"1"` | Value of that label |
| `grafanaDashboard.annotations` | `{}` | e.g. {grafana_folder: "Autoscaling"} |

## Source and license

[github.com/Santidelacarrera/KubeCost_Auto_HPA](https://github.com/Santidelacarrera/KubeCost_Auto_HPA), Apache-2.0.
Security reports: [SECURITY.md](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/blob/main/SECURITY.md).
