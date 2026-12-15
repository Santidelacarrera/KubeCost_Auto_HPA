#!/usr/bin/env bash
# Observe-only demo on a throwaway kind cluster (`make demo`):
#   1. creates a kind cluster (Kubernetes 1.33),
#   2. installs Prometheus (prometheus-community chart, with kube-state-metrics),
#   3. builds the operator and engine images from this checkout and loads them into kind,
#   4. installs this chart in observe-only mode (the chart default) with no cost source,
#   5. deploys a small sample workload in namespace "demo",
#   6. builds bin/rightsize and prints the `rightsize survey` command to run.
# Nothing is changed outside the new kind cluster (besides the local docker images and the "prometheus-community"
# Helm repository entry). Tear down: kind delete cluster --name "$CLUSTER".
# Needs: docker (running), kind, kubectl, helm, go. Overrides: CLUSTER, NODE_IMAGE, REL, NS.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=${CLUSTER:-kca-demo}
NODE_IMAGE=${NODE_IMAGE:-kindest/node:v1.33.4}
REL=${REL:-kch}
NS=${NS:-kubecost-auto-hpa-system}
CTX="kind-$CLUSTER"
TAG=demo

for tool in docker kind kubectl helm go; do
  command -v "$tool" >/dev/null || { echo "missing required tool: $tool" >&2; exit 2; }
done
docker info >/dev/null 2>&1 || { echo "the Docker daemon is not running" >&2; exit 2; }

echo "== 1. kind cluster $CLUSTER ($NODE_IMAGE)"
clusters=$(kind get clusters 2>/dev/null || true)   # captured: grep -q in a pipe can SIGPIPE the writer under pipefail
if grep -qx "$CLUSTER" <<<"$clusters"; then
  echo "cluster $CLUSTER already exists: reusing it"
else
  kind create cluster --name "$CLUSTER" --image "$NODE_IMAGE" --wait 120s
fi
K=(kubectl --context "$CTX")
H=(helm --kube-context "$CTX")

echo "== 2. Prometheus (namespace monitoring)"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update prometheus-community >/dev/null
"${H[@]}" upgrade --install prom prometheus-community/prometheus -n monitoring --create-namespace \
  --set alertmanager.enabled=false --set prometheus-pushgateway.enabled=false \
  --set server.persistentVolume.enabled=false --set server.global.scrape_interval=15s \
  --wait --timeout 8m

echo "== 3. operator and engine images from this checkout"
docker build -t "kubecost-auto-hpa-operator:$TAG" --build-arg VERSION="$TAG" \
  --build-arg COMMIT="$(git rev-parse HEAD 2>/dev/null || echo unknown)" operator
docker build -t "kubecost-auto-hpa-engine:$TAG" engine
kind load docker-image --name "$CLUSTER" "kubecost-auto-hpa-operator:$TAG" "kubecost-auto-hpa-engine:$TAG"

echo "== 4. chart (observe-only, no cost source)"
"${H[@]}" upgrade --install "$REL" deploy/helm/kubecost-auto-hpa -n "$NS" --create-namespace \
  --set operator.image.repository=kubecost-auto-hpa-operator --set operator.image.tag="$TAG" \
  --set operator.image.pullPolicy=Never \
  --set engine.image.repository=kubecost-auto-hpa-engine --set engine.image.tag="$TAG" \
  --set engine.image.pullPolicy=Never \
  --set operator.replicas=1 --set operator.leaderElect=false \
  --set operator.podDisruptionBudget.enabled=false --set engine.podDisruptionBudget.enabled=false \
  --set operator.observeOnly=true \
  --set prometheus.url=http://prom-prometheus-server.monitoring:80 \
  --set kubecost.url= \
  --wait --timeout 5m
logs=$("${K[@]}" -n "$NS" logs "deploy/$REL-kubecost-auto-hpa-operator" --tail=200)
grep -q "observe-only mode" <<<"$logs" || { echo "the operator did not report observe-only mode" >&2; exit 1; }
echo "operator is running in observe-only mode"

echo "== 5. sample workload (namespace demo)"
"${K[@]}" apply -f - <<'YAML'
apiVersion: v1
kind: Namespace
metadata: {name: demo}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: demo}
spec:
  replicas: 2
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
      - name: web
        image: nginx:1.27-alpine
        resources:
          requests: {cpu: 250m, memory: 128Mi}
          limits: {memory: 256Mi}
YAML
"${K[@]}" -n demo rollout status deploy/web --timeout=180s

echo "== 6. rightsize CLI"
mkdir -p bin
(cd operator && go build -o ../bin/rightsize ./cmd/rightsize)

cat <<EOF

Demo ready (context $CTX). Nothing in it writes to workloads: the operator runs in observe-only mode.

In another terminal, expose Prometheus:
  kubectl --context $CTX -n monitoring port-forward svc/prom-prometheus-server 9090:80

Then survey the sample namespace (read-only Markdown report):
  ./bin/rightsize survey --context $CTX --namespace demo --prometheus-url http://localhost:9090 > report.md

With the default minimums (24 h of history, 200 samples) the recommender abstains on a new cluster and says why.
To see recommendations after ~15 minutes, add demo-only minimums (far below production, docs/RECOMMENDER.md):
  --min-window 10m --min-samples 40

Tear down:  kind delete cluster --name $CLUSTER
EOF
