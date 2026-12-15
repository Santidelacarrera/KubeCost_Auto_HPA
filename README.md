# Tareline

[![ci](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/actions/workflows/ci.yml/badge.svg)](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/actions/workflows/ci.yml)
[![release](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/actions/workflows/release.yml/badge.svg)](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/actions/workflows/release.yml)
[![Latest Release](https://img.shields.io/github/v/release/Santidelacarrera/KubeCost_Auto_HPA)](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/releases/latest)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Kubernetes](https://img.shields.io/badge/kubernetes-1.33--1.36-326ce5.svg)](https://kubernetes.io)

**English** | [Español](README.es.md)

**Tareline: cost-aware rightsizing for Kubernetes.** (Formerly *KubeCost Auto-HPA*: see [docs/UPGRADE.md](docs/UPGRADE.md#renamed-to-tareline-v050)
to migrate an existing install.)

> **Trademark notice.** Tareline is not affiliated with, endorsed by or sponsored by IBM or Kubecost. Kubecost is a trademark
> of IBM. Tareline can read cost data from the Kubecost or OpenCost APIs.

**A Kubernetes operator and CLI that recommends CPU/memory requests and replica counts from your own Prometheus history and
cost data, explains every recommendation, and changes a workload only under a fail-closed policy, a human approval and
automatic rollback.**

Why it exists:

1. **Observe first.** The default install writes nothing. You get recommendations with their formula, percentiles and
   abstention reasons before anything is allowed to change.
2. **Policy, not trust.** A deterministic, fail-closed policy decides every change. By default a human approves the exact
   recommendation ID, and the approver cannot be the person who published it.
3. **Undo is built in.** The previous state is recorded before a change, which is rolled back automatically if the workload
   restarts, runs out of memory, loses availability or breaks its SLO query.

> **Maturity: Beta (2026-11-15).** Observe-only is the supported use. Applying changes is for **supervised pilots**; it is
> **not validated for unattended production**, and no saving has been reconciled against a cloud invoice yet. Details:
> [Maturity and evidence](#maturity-and-evidence) and [`docs/STATUS.md`](docs/STATUS.md).

## 60-second quickstart (observe-only)

You need `kubectl`, `helm`, a Go toolchain (version in [`operator/go.mod`](operator/go.mod)) and a cluster running
Kubernetes 1.33 or later with Prometheus scraping cAdvisor and kube-state-metrics. If you already have one, skip step 0.

```bash
# 0. (Optional) a throwaway cluster with Prometheus, as the repo's own lab scripts create
kind create cluster --image kindest/node:v1.33.4
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install prom prometheus-community/prometheus -n monitoring --create-namespace

# 1. Install the chart from a checkout. observe-only is the chart default (operator.observeOnly=true)
git clone https://github.com/Santidelacarrera/KubeCost_Auto_HPA.git && cd KubeCost_Auto_HPA
helm install kch deploy/helm/tareline -n tareline-system --create-namespace \
  --set prometheus.url=http://prom-prometheus-server.monitoring:80 \
  --set kubecost.url=     # empty: no cost source. Or an OpenCost URL, e.g. http://opencost.opencost:9003

# 2. Confirm the operator started in observe-only mode
kubectl -n tareline-system get pods
kubectl -n tareline-system logs deploy/kch-tareline-operator | grep -i observe-only

# 3. Rightsizing recommendations for one namespace, as a read-only Markdown report
(cd operator && go build -o ../bin/rightsize ./cmd/rightsize)
kubectl -n monitoring port-forward svc/prom-prometheus-server 9090:80 &
./bin/rightsize survey --context kind-kind --namespace <your-namespace> \
  --prometheus-url http://localhost:9090 > report.md
```

Replace `prom-prometheus-server.monitoring:80` with your Prometheus service and `kind-kind` with your kubeconfig context.
The chart pulls the images of the last published release (`appVersion` in `Chart.yaml`); `make demo` below builds them from
your checkout instead.
On a fresh cluster the recommender **abstains** and says why: by default it needs at least 24 hours of history and 200
samples ([`docs/RECOMMENDER.md`](docs/RECOMMENDER.md)). Survey a namespace that already has history, or come back tomorrow.

Optional, replica decisions in dry-run: with a cost source set in `kubecost.url` and metrics-server installed,
`kubectl apply -f examples/01-dry-run-evaluation.yaml` creates a `CostAutoscaler` with `dryRun: true` (edit its target
first); `kubectl get cas -A` shows its decisions. See [`examples/README.md`](examples/README.md).

### One-command demo on kind

`make demo` runs [`hack/demo-kind.sh`](hack/demo-kind.sh): it creates a kind cluster `kca-demo` (Kubernetes 1.33),
installs Prometheus, builds the operator and engine images from your checkout and loads them into kind, installs the chart in
observe-only mode with no cost source, deploys a sample Deployment in namespace `demo`, builds `bin/rightsize` and prints
the `rightsize survey` command to run against it. It needs docker, kind, kubectl, helm and Go, and touches nothing outside the
new cluster except local images and the `prometheus-community` Helm repository entry. Remove it with
`kind delete cluster --name kca-demo`. The script is new and has not yet been run end to end; please report what fails.

Full installation (OCI chart, Kustomize, GKE, AKS, production values, safe uninstall): [`docs/INSTALL.md`](docs/INSTALL.md).

## How it works

```
 Prometheus (cAdvisor, kube-state-metrics) / metrics-server / OpenCost or Kubecost API (cost data source)
              |
   recommender (percentiles, trend, spikes, vetoes)  ->  explained record
              |
   deterministic policy (fail-closed)  ->  approval  ->  apply  ->  observe  ->  rollback
              |
   reports: node capacity (read-only), cost, billing reconciliation
```

Two independent parts share the repository:

* **Rightsizing**: the `rightsize` CLI, the read-only `recommend` command and the opt-in `WorkloadRecommendation` applier.
  Recommend requests, approve, apply under policy, observe, roll back. Design:
  [ADR-0001](docs/adr/0001-read-only-rightsizing-recommender.md), [ADR-0002](docs/adr/0002-policy-gated-execution-with-rollback.md),
  [ADR-0003](docs/adr/0003-recommendation-crd-and-opt-in-applier.md).
* **Autoscaling custom resources**: `CostAutoscaler`, cost-aware replica scaling with a single-writer rule, stabilisation
  windows and a failure policy ([`docs/COST_AUTOSCALER.md`](docs/COST_AUTOSCALER.md)); and `CostHPA`, SLO- and
  cost-driven in-place resize, experimental ([`docs/CRD.md`](docs/CRD.md)).

Nothing in this project drains, cordons or deletes nodes for consolidation: node analysis is a read-only report and a manual
plan ([ADR-0004](docs/adr/0004-node-consolidation-is-a-plan-not-an-action.md), [`docs/NODES.md`](docs/NODES.md)).
The one exception is opt-in: with `--enable-spot-drain` and observe-only off, Spot nodes that show an interruption signal are
cordoned and drained through the Eviction API (PDBs respected); nodes are never deleted.
Architecture: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Operating modes

| Mode | What it does | Default |
|---|---|---|
| **Observe-only** | Measures, recommends and reports. Writes nothing to workloads; Spot draining is off | **On** |
| **Assisted** | Applies only a recommendation approved by a person other than its publisher; automatic rollback | Off |
| **Automated** | Applies changes within the policy's limits without a per-change approval | **Off** (experimental, not validated on real traffic) |

The modes nest: automated needs observe-only off, the applier on, a namespace allowed and the approval requirement explicitly
removed. In every mode the deterministic policy decides, and no recommendation or model output can bypass it. Moving between
modes: [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md). Policy reference: [`docs/SAFETY.md`](docs/SAFETY.md).

## What it does today

| Capability | Evidence | Availability |
|---|---|---|
| Observe-only default (chart and Kustomize base) | Verified in the lab, on GKE and on AKS | Available |
| CPU and memory request recommendations, explained, with abstention and vetoes (OOM, restarts, throttling, SLO) | Verified on real metrics | Available; defaults **untuned** |
| Growth trend and forecast, spike detection, OOM-risk signal | Unit tests | Experimental |
| Fail-closed policy, approvals with API-server identity, optional signatures, separation of duties | Verified | Available |
| Apply with recorded previous state and automatic rollback (Deployment, StatefulSet) | Verified on GKE and AKS | Supervised pilot |
| Automated mode (no per-change approval) | Implemented, off by default | Experimental |
| `CostAutoscaler`: cost-aware replicas, single writer, freeze on invalid data | Verified in kind/envtest and against a real OpenCost | Available in `dryRun` |
| `CostHPA`: in-place resize by SLO and cost; predictive pre-warming; OOM protection | Verified in kind; predictive and OOM unit-tested only | Experimental |
| Node analysis (taints, zones, PDB, affinity) | Compared with a real drain (requests only); constraints run on real GKE and AKS, not compared with a drain | Available / experimental. **Never deletes nodes**; the only drain is the opt-in Spot-interruption drain (`--enable-spot-drain`, off in every default install and forced off by observe-only) |
| Cost by namespace and workload, budgets, deviations | Verified against OpenCost | Available |
| Billing reconciliation (Google and Azure FOCUS exports) | Google: one real day. Azure: fixtures only | Pending validation |
| Read-only multi-cluster report (`rightsize fleet`), readable report (`rightsize render`), manual consolidation plan (`rightsize nodes --plan`) | Run on real clusters | Available / experimental |
| Signed licence files verified offline (`--enforce-license`, off by default) | One lab-cluster run under four licences ([`docs/LAB.md`](docs/LAB.md) result 31) | Experimental |
| Automatic node consolidation, multi-cluster control plane, billing, AWS | Not implemented / out of scope | Not available |

[`docs/STATUS.md`](docs/STATUS.md) is the per-feature source of truth: where another document disagrees with it, STATUS.md is
right.

## Maturity and evidence

* **Beta (2026-11-15).** Observe-only is the supported use.
* **Applying changes is for supervised pilots.** The apply, observe and rollback mechanics passed on real GKE 1.36.4 and AKS
  1.36.5 clusters ([`docs/LAB.md`](docs/LAB.md)). Still missing before a Release Candidate: the recommender's defaults checked
  on weeks of real traffic, multi-day runs on GKE and AKS, one saving reconciled with a provider invoice, the automated mode
  under real load, and an operator with several replicas riding out an API-server outage.
* **Savings.** Every figure is printed with its level: estimated, projected, observed or reconciled
  ([`docs/FINOPS.md`](docs/FINOPS.md)). The observed savings so far are three small measurements at list price on test
  workloads: 0.067 USD/h (GKE), 0.096 USD/h (AKS) and the GKE soak, 2 nodes to 1 after five days of history (0.067 USD/h).
  **No saving has been reconciled against an invoice yet.**
* **Cost source.** OpenCost is the verified source. The Kubecost 2.8.7 free tier stalled in four lab runs, so reading cost data
  from Kubecost is not recommended today.
* **AWS / EKS is out of scope** for this phase and not offered as an integration.
* **No comparison with another product has been run**, and no parity or superiority is claimed
  ([`docs/BENCHMARKING.md`](docs/BENCHMARKING.md)).

Limits and operational risks: [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md).

## How it relates to other tools

Described by each tool's documented purpose. Nothing here was benchmarked against them.

| Tool | What it is for | Relationship to this project |
|---|---|---|
| Kubernetes HPA | Scales a workload's replica count on metrics such as CPU utilisation | `CostAutoscaler` does not write replicas while a native HPA targets the same Deployment (single-writer rule). The policy refuses CPU request changes under an HPA that scales on CPU unless `allowCPUWithHPA` is set |
| Vertical Pod Autoscaler (VPA) | Recommends CPU/memory requests from observed usage and can apply them | The recommender abstains when a VPA in Auto mode owns the requests, so the two do not change the same fields |
| Goldilocks | Runs VPA in recommendation mode per namespace and displays the suggested requests | Overlaps with observe-only rightsizing. This project also has an optional, policy-gated apply path with approval and rollback |
| KEDA | Event-driven autoscaling from external event sources, implemented by managing an HPA | Different signals: this project scales on resource utilisation with cost as a bounded signal; request-rate and custom signals are not implemented ([`docs/DEMAND_SIGNALS.md`](docs/DEMAND_SIGNALS.md)). Any HPA that targets the same Deployment, including one KEDA manages, makes `CostAutoscaler` stop writing replicas |
| OpenCost | Open-source Kubernetes cost allocation | Used as a cost data source (OpenCost 1.121.3 verified). This project does not replace it |

## Repository layout

| Path | What it is |
|---|---|
| `operator/` | Go operator (controller-runtime): `CostAutoscaler`, `CostHPA` and `WorkloadRecommendation` CRDs, reconcilers, in-place actuators, Prometheus and cost-API clients |
| `operator/cmd/rightsize`, `operator/cmd/recommend` | The `rightsize` CLI (plan, approve, apply, rollback, survey, nodes, cost, reconcile, fleet, render, backtest, propose, ...) and the read-only recommender ([`docs/API.md`](docs/API.md)) |
| `engine/` | Python 3.12 decision engine for `CostHPA` and the enterprise API preview. Some endpoints compute from built-in sample inputs and say so with `data_source: sample` |
| `src/` | Python package `tareline` (CLI with `validate-config` and a 14-day `pilot-report`; its `run` command is a skeleton) |
| `deploy/helm/tareline/` | Helm chart; values validated by `values.schema.json` |
| `operator/config/` | Kustomize base (`default`) and test overlays |
| `web/` | Landing page and API-connected console (`app.html`, preview); the historical simulation is `upstream-demo.html` |
| `benchmarks/` | Reproducible benchmarking harness (no competitor results) |
| `docker-compose.yml` | Local stack: Redis, engine, Prometheus, Grafana (operator with `--profile operator`) |

## Development

```bash
make test                          # Python engine + Go operator unit tests
cd engine && pip install -e '.[dev]' && pytest
cd operator && make test           # unit tests (fake clients, miniredis, httptest)
cd operator && make integration    # real Python engine + Redis + simulated Prometheus and cost API
cd operator && make envtest        # real kube-apiserver + etcd (needs KUBEBUILDER_ASSETS)
make -C operator e2e-kind          # real kind cluster and images (needs docker + kind)
hack/e2e-kca.sh                    # kind + metrics-server: CostAutoscaler
docker compose up -d --build --wait   # local stack; console at http://127.0.0.1:8000/app.html
```

Integrated local acceptance: `python hack/verify_enterprise.py --browser --integration` (requirements in
[`docs/INSTALL.md`](docs/INSTALL.md)).

## Documentation

Start at the index, [`docs/README.md`](docs/README.md). Most used: [Install](docs/INSTALL.md) ·
[Configuration](docs/CONFIGURATION.md) · [Status](docs/STATUS.md) · [Known limitations](docs/KNOWN_LIMITATIONS.md) ·
[Safety and policy](docs/SAFETY.md) · [Operations](docs/OPERATIONS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) ·
[Pilot guide](docs/PILOT.md) · [Roadmap](docs/ROADMAP.md).

## Contributing

Contributions are welcome. [`CONTRIBUTING.md`](CONTRIBUTING.md) lists the checks to run before a pull request. Claims in docs
and pull requests must match what was actually run.

## Security

Report vulnerabilities privately through GitHub (**Security → Report a vulnerability**); see [`SECURITY.md`](SECURITY.md).
Every permission the operator needs and why: [`docs/RBAC.md`](docs/RBAC.md). Threats and controls:
[`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md). Authentication, TLS/mTLS, tenant isolation and rate limits of the engine API:
[`docs/ENGINE_SECURITY.md`](docs/ENGINE_SECURITY.md). SBOM, scanning and signing: [`docs/SUPPLY_CHAIN.md`](docs/SUPPLY_CHAIN.md).

## License

[Apache License 2.0](LICENSE); see also [`NOTICE`](NOTICE). The project is open source and nothing is sold today. The
maintainer's notes on possible commercial editions are listed separately at the end of [`docs/README.md`](docs/README.md).
