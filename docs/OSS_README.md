# KubeCost Auto-HPA - OSS Edition

[![CI Status](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/actions/workflows/ci.yml/badge.svg)](https://github.com/Santidelacarrera/KubeCost_Auto_HPA/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Kubernetes](https://img.shields.io/badge/kubernetes-1.33--1.36-326ce5.svg)](https://kubernetes.io)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://python.org)

## The Problem

Kubernetes' native Horizontal Pod Autoscaler (HPA) scales based on CPU or memory metrics alone. It ignores the **real cost** of compute resources. Teams over-provision to avoid throttling, leading to unnecessary cloud spend.

## The Solution

KubeCost Auto-HPA evaluates workloads using **two signals**:
1. **Utilization** - Actual CPU/memory usage from Prometheus/metrics-server
2. **Cost** - Hourly cost per pod from KubeCost/OpenCost

This enables cost-aware scaling decisions that minimize spend while respecting performance SLAs.

## Safety First

- **`DRY_RUN=true` by default** - No cluster changes without explicit opt-in
- **Guardrails** - Min/max replicas, cooldown periods, max scale step
- **Fail-closed** - No action on missing metrics or API errors

## Quick Start

### Prerequisites

- Kubernetes 1.33+ (for in-place pod scaling)
- Prometheus or metrics-server installed
- KubeCost/OpenCost (optional for cost-aware decisions)

### Installation

```bash
# Clone and install the CLI
git clone https://github.com/Santidelacarrera/KubeCost_Auto_HPA.git
cd KubeCost_Auto_HPA

# Install Python package
pip install -e "src[kubecost_auto_hpa[dev]]"

# Or install via pip from PyPI (when published)
pip install kubecost-auto-hpa
```

### Try in Dry-Run Mode

```bash
export DRY_RUN=true
export MIN_REPLICAS=1
export MAX_REPLICAS=10

kubecost-auto-hpa run
```

### Deploy Engine to Kubernetes

```bash
# Apply K8s manifests (read-only access)
kubectl apply -f deploy/k8s/serviceaccount.yaml
kubectl apply -f deploy/k8s/clusterrole.yaml
kubectl apply -f deploy/k8s/clusterrolebinding.yaml
kubectl apply -f deploy/k8s/configmap.yaml
kubectl apply -f deploy/k8s/deployment.yaml
```

Or use Helm:

```bash
helm install kubecost-auto-hpa deploy/helm/kubecost-auto-hpa \
  --set dryRun=true \
  --set minReplicas=1 \
  --set maxReplicas=100
```

## Configuration Reference

Environment variables:

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `DRY_RUN` | bool | `true` | Enable dry-run mode (no cluster changes) |
| `MIN_REPLICAS` | int | `1` | Minimum replica count |
| `MAX_REPLICAS` | int | `100` | Maximum replica count |
| `COOLDOWN_SECONDS` | int | `300` | Cooldown between scale operations |
| `MAX_SCALE_STEP` | int | `4` | Maximum replicas change per operation |
| `WINDOW_MINUTES` | int | `60` | Evaluation window for metrics |
| `OBSERVE_ONLY` | bool | `true` | Report-only mode |
| `NAMESPACES` | string | - | Comma-separated namespace list |
| `DEPLOYMENTS` | string | - | Comma-separated deployment list |

## CLI Usage

```bash
# Execute evaluation (dry-run by default)
kubecost-auto-hpa run [--dry-run=false]

# Validate configuration
kubecost-auto-hpa validate-config

# Get version
kubecost-auto-hpa --version
```

## Architecture

See [docs/architecture.md](docs/architecture.md) for detailed architecture.

## Development

```bash
# Setup
pip install -e "src[kubecost_auto_hpa[dev]]"

# Run tests
pytest tests/ -v

# Lint and format
ruff check src/
ruff format --check src/
mypy src/
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development guidelines.

## Security

See [SECURITY.md](SECURITY.md) for vulnerability reporting.

## License

Apache-2.0 - see [LICENSE](LICENSE) for details.