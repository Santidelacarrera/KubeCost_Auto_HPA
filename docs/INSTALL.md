# Installation

The chart installs in **observe-only** mode: the operator measures, recommends and reports, and writes nothing to your
workloads. Changing that is a separate, explicit step ([CONFIGURATION.md](CONFIGURATION.md)).

## Requirements

| Need | Version / detail | Why |
|---|---|---|
| Kubernetes | 1.33 or later. Run on 1.33.4 (lab, CI), 1.36.4 (GKE), 1.36.5 (AKS) | `CostHPA` uses in-place pod resize (`pods/resize`, 1.33+). The applier's admission policies need 1.30+ |
| Helm | 3.16 (the version used) | Chart install |
| Prometheus | Scraping cAdvisor and kube-state-metrics | History for the recommender (see [COMPATIBILITY.md](COMPATIBILITY.md) for the series) |
| metrics-server | `metrics.k8s.io` | Demand signal of `CostAutoscaler` |
| OpenCost (optional) | 1.121.3 was verified | Cost signal and budgets. Without it, leave `kubecost.url` empty |
| Cluster-admin for the install | CRDs, ClusterRoles | The operator itself runs with the reduced role in [RBAC.md](RBAC.md) |

Versions other than those listed are not validated. Kubernetes below 1.33 is not supported.

## Helm (recommended)

The examples name the release `kch`, so every object is called `kch-tareline-*` (the chart names objects
`<release>-tareline-*`): the operator Deployment is `kch-tareline-operator`. With another release name,
change the commands below accordingly.

```bash
helm upgrade --install kch \
  oci://ghcr.io/santidelacarrera/charts/tareline --version 0.5.0 \
  --namespace tareline-system --create-namespace \
  --set prometheus.url=http://prometheus-server.monitoring:80 \
  --set kubecost.url=http://opencost.opencost:9003
```

`0.5.0` is the first release under the name Tareline and is **not published yet**; until it is, install from a checkout
(below). Releases up to `0.2.0` were published as KubeCost Auto-HPA (`oci://ghcr.io/santidelacarrera/charts/kubecost-auto-hpa`);
to move an existing install to Tareline, follow [UPGRADE.md](UPGRADE.md#renamed-to-tareline-v050), which also lists the releases. Leave `kubecost.url` empty
(`--set kubecost.url=`) if you have no OpenCost or Kubecost: budgets and the `CostAutoscaler` controller are then off.

From a checkout, replace the OCI reference and `--version` with `deploy/helm/tareline`. The chart in a checkout
of `main` can be ahead of the published images it points at (`Chart.yaml` `appVersion`); for a checkout, build the images
yourself as `make demo` ([`hack/demo-kind.sh`](../hack/demo-kind.sh)) does, or install the published chart.

For private workload images, create a registry Secret in the release namespace and pass its name to Helm with
`--set-string 'imagePullSecrets[0].name=registry-credentials'`. The operator, engine and bundled Redis pods all use this
setting. Authenticate your Helm client separately when pulling a private OCI chart.

Check it:

```bash
kubectl -n tareline-system get pods
```

```bash
kubectl -n tareline-system logs deploy/kch-tareline-operator | grep -i observe-only
```

The second command must show the operator started in observe-only mode.

A mistyped value fails the install (`values.schema.json`) instead of being ignored. Tokens and certificates are never
values: they are referenced as Secrets (`auth.*.secretName`, `tls.engine.*`).

### Production values

`deploy/helm/tareline/values-production.yaml` enables strict production
authentication, mandatory Redis, durable SQLite, network policy and TLS/mTLS hooks.
Create the referenced token and certificate Secrets first, then set
`auth.engine.tenantId` to your organization. The operator's token is bound to that
tenant; payloads naming a different organization are denied.

Helm rejects production configuration without a token Secret reference, tenant
binding, durable engine storage or Redis. Bundled Redis must use `noeviction`;
memory exhaustion then makes requests fail closed instead of discarding counters.
For external Redis use `telemetry.redisUrlSecret.name` (default key `url`) to keep
credentials out of Helm values. Configure `redis.external.addr` separately for
the Go operator. The operator mounts its own client identity for mTLS; with
one-way TLS it receives only the server CA bundle.

```bash
helm upgrade --install kch deploy/helm/tareline \
  -n tareline-system --create-namespace \
  -f deploy/helm/tareline/values-production.yaml \
  --set auth.engine.tenantId=my-organization \
  --set prometheus.url=http://prometheus-server.monitoring:80 \
  --set kubecost.url=http://opencost.opencost:9003
```

## kubectl (Kustomize)

```bash
kubectl apply -k operator/config/default
```

This installs the CRDs, RBAC, operator, engine and Redis into `tareline-system`. Set the Prometheus and cost URLs in
`operator/config/manager` (or a Kustomize overlay) before applying.

The base passes `--observe-only`, like the chart. Confirm it on what you are about to apply:

```bash
kubectl kustomize operator/config/default | grep -n "observe-only"
```

The binary's own default for that flag is **off**, so an overlay that replaces the operator's `args` also removes the safe
default. The overlays under `operator/config/overlays/` do exactly that: they are for tests on disposable clusters, and on them
the operator writes.

The base does not grant the two permissions only Spot draining uses (`nodes` patch, `pods/eviction` create). To enable Spot
draining, add the component `operator/config/components/spot-drain` to your overlay: it grants them in a separate ClusterRole
and adds `--enable-spot-drain`. Spot draining still does nothing until the overlay also removes `--observe-only`
([RBAC.md](RBAC.md), [NODES.md](NODES.md)).

```yaml
# kustomization.yaml of your overlay
resources:
- <path to the checkout>/operator/config/default
components:
- <path to the checkout>/operator/config/components/spot-drain
```

## The CLI

`rightsize` and `recommend` run on a workstation or in a job, with the kubeconfig of the person running them and the roles in
`deploy/rbac/rightsize.yaml`.

From the root of the checkout (`make rightsize` does the same):

```bash
(cd operator && go build -o ../bin/rightsize ./cmd/rightsize)
```

```bash
kubectl apply -f deploy/rbac/rightsize.yaml
```

A first report for one namespace, changing nothing (expose Prometheus first, e.g.
`kubectl -n monitoring port-forward svc/prometheus-server 9090:80`):

```bash
./bin/rightsize survey --context <ctx> --namespace <ns> --prometheus-url http://localhost:9090 > report.md
```

Bind `tareline-rightsize-read` to whoever reads; bind the apply role per namespace, only to whoever may change workloads.

## GKE

Nothing provider-specific is required. Details, permissions and what was validated: [GKE.md](GKE.md).

* Standard clusters. Autopilot is not validated (it manages requests itself).
* Prometheus: self-managed (`prometheus-community/prometheus`) was used. Google Managed Prometheus exposes the same series but a
  different query endpoint and authentication: pass `--prometheus-bearer-token-file`.
* Spot nodes are recognised by `cloud.google.com/gke-spot`, `gke-preemptible` and `gke-provisioning`.

## AKS

Details: [AKS.md](AKS.md).

* The Helm lifecycle and the applier were run on AKS 1.36.5.
* For the cluster autoscaler to release a node that holds system pods, AKS needs the autoscaler profile
  `skip-nodes-with-system-pods=false`. That is your decision about your cluster, not something this product changes.
* Spot nodes are recognised by `kubernetes.azure.com/scalesetpriority=spot`.

## Upgrade

Apply the CRDs of the version you upgrade to:

```bash
helm pull oci://ghcr.io/santidelacarrera/charts/tareline --version <new> --untar --untardir /tmp/kch-<new>
kubectl apply -f /tmp/kch-<new>/tareline/crds/
```

```bash
helm upgrade kch oci://ghcr.io/santidelacarrera/charts/tareline --version <new> \
  -n tareline-system --reuse-values
```

Apply the CRDs **first**: Helm never upgrades CRDs from `crds/`, and an operator that starts against an old CRD restarts until
they are applied. More in [UPGRADE.md](UPGRADE.md).

## Uninstall safely

1. Return to observe-only, so nothing is mid-change (with the chart reference you installed from):

   ```bash
   helm upgrade kch oci://ghcr.io/santidelacarrera/charts/tareline --version <installed> \
     -n tareline-system --reuse-values --set operator.observeOnly=true
   ```

2. Check no recommendation is being applied: `kubectl get workloadrecommendations -A` shows no `Applying` phase.
3. Delete the autoscaler resources while the operator still runs. Deleting a `CostHPA` returns its pods to the template's
   resources through a finalizer; without the operator the finalizer cannot run.

   ```bash
   kubectl delete costhpa,costautoscaler --all -A
   ```

4. Uninstall the release:

   ```bash
   helm uninstall kch -n tareline-system
   ```

5. Helm keeps the CRDs on purpose. Deleting them deletes every `WorkloadRecommendation` (your audit trail of approvals). Export
   them first if you need them, then:

   ```bash
   kubectl delete -f deploy/helm/tareline/crds/
   ```

Workloads changed by an applied recommendation keep their new requests after an uninstall. The previous values stay recorded
in the workload's annotations; `rightsize rollback` restores them without the operator.

## Persistence and recovery

The operator keeps its state in Kubernetes: the status of its custom resources, annotations on workloads, and Events. Its Redis
metric caches and cooldown timers can be rebuilt. The enterprise engine also uses Redis for rate and daily quota counters;
losing those counters changes enforcement until their windows close.
For the original Go operator, there is no application database to back up. To recover from a lost cluster, reinstall the chart and re-apply your custom resources and the
policy ConfigMap from Git. The audit trail survives only if you shipped it (`--audit-url`, [SAFETY.md](SAFETY.md)).

The enterprise Python API additionally persists organizations, credentials, telemetry,
plans and audit state in SQLite or PostgreSQL. Back up that database separately and
reapply revocations recorded after the backup before serving restored state. See
[OPERATIONS.md](OPERATIONS.md#reapply-revocations-after-recovery) for recovery commands.

The production profile now retains a Redis PVC and requires AOF with
`redis.persistence.appendFsync=always` and `redis.maxmemoryPolicy=noeviction`.
Enabling persistence over an ephemeral installation does not copy its old counters.
Plan the transition and provision storage with sufficient capacity; the retained
engine and Redis PVCs need explicit backup and disposal after uninstall. See
[OPERATIONS.md](OPERATIONS.md#engine-readiness-and-postgresql-failover) for crash
tests, recovery limits and memory sizing.

Production selects the patched Redis image for `Chart.AppVersion`. Until that
release is published, build `docker build -t YOUR_REGISTRY/redis:YOUR_TAG deploy/redis`,
scan and upload it to your registry, then pass `--set redis.image=YOUR_REGISTRY/redis:YOUR_TAG`.
The release workflow builds, scans and signs Redis alongside the engine and
operator; a local test does not establish that those images are published.

## Local development without a cluster

`docker compose up -d --build --wait` from the checkout starts the engine, Redis, Prometheus and Grafana; open
<http://127.0.0.1:8000/app.html>. The engine uses bundled Redis and a durable SQLite database in the `engine-data` volume.
Console assets are mounted read-only from `web/`. Services bind to loopback only. Optional `ENGINE_PORT`, `REDIS_PORT`,
`PROMETHEUS_PORT`, `GRAFANA_PORT` and `OPERATOR_METRICS_PORT` environment variables change the host ports.

Set `ENGINE_TOKEN` and `ENGINE_TOKEN_TENANT_ID` in `.env` to require authentication and bind the credential to your
organization. Without credentials, local development allows unauthenticated access. `docker compose down` preserves the
database; `docker compose down --volumes` deletes it. This local stack does not install an operator unless you select the
`operator` profile (`docker compose --profile operator up -d`) and supply a working kubeconfig.

Run `python hack/verify_enterprise.py --browser --integration` for local acceptance. Install `engine[dev,runtime]` and
Playwright first:

```sh
python -m pip install -e "engine[dev,runtime]" playwright
python -m playwright install chromium
```

The verifier also requires Go, Helm and Node on `PATH`; TLS integration tests require OpenSSL. Docker Compose, Kind and
kubectl are needed for `--operational`. `--services` also requires `KCA_TEST_POSTGRES_DSN` pointing to an isolated test
database and `TEST_REDIS_URL` pointing to an isolated Redis database. `--operational` creates disposable Docker/Kind
resources for assisted consolidation, notifications, process failover, PostgreSQL archive restore and Compose persistence.
Each invocation needs a fresh `--output` directory. Requested service/operational checks fail on skipped tests; requested
browser checks also fail on skips. JUnit evidence must exist, parse correctly and contain executed tests.

The Python package at the repository root (`pip install -e .`, command `tareline`) is a separate, small CLI:
[OSS_README.md](OSS_README.md).
