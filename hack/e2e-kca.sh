#!/usr/bin/env bash
# End-to-end test of the CostAutoscaler on a real cluster: kind + real metrics-server +
# the real operator. KubeCost is replaced by a deterministic stub. The CPU-bound workload
# runs far above its utilisation target, so the controller must scale it out through the
# /scale subresource and publish a decision. Requires: docker, kind, kubectl. Run from the repo root.
set -euo pipefail

CLUSTER=${CLUSTER:-kca-e2e}
NODE_IMAGE=${NODE_IMAGE:-kindest/node:v1.33.4}
METRICS_SERVER=${METRICS_SERVER:-https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.7.2/components.yaml}
KEEP=${KEEP:-0}

cleanup() { [ "$KEEP" = 1 ] || kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; }
dump() {
  echo "--- diagnostics ---"
  kubectl -n kca get deploy,pods,costautoscaler -o wide || true
  kubectl -n kca get costautoscaler load -o yaml || true
  kubectl -n tareline-system logs deploy/tareline-operator --tail=80 || true
  kubectl top pods -n kca || true
}
trap 'rc=$?; [ $rc -eq 0 ] || dump; cleanup' EXIT

kind create cluster --name "$CLUSTER" --image "$NODE_IMAGE" --wait 120s
docker build -t tareline-operator:dev operator
docker build -t tareline-engine:dev engine
kind load docker-image --name "$CLUSTER" tareline-operator:dev tareline-engine:dev

# metrics-server needs --kubelet-insecure-tls: kind kubelets use self-signed certificates.
kubectl apply -f "$METRICS_SERVER"
kubectl -n kube-system patch deploy metrics-server --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
kubectl -n kube-system rollout status deploy/metrics-server --timeout=180s

kubectl apply -k operator/config/crd
kubectl wait --for=condition=Established --timeout=60s \
  crd/costhpas.autoscaling.tareline.dev \
  crd/costautoscalers.autoscaling.tareline.dev
kubectl apply -k operator/config/overlays/e2e-kca || { sleep 5; kubectl apply -k operator/config/overlays/e2e-kca; }
for d in tareline-operator tareline-engine tareline-redis fake-kubecost; do
  kubectl -n tareline-system rollout status "deploy/$d" --timeout=180s
done
kubectl -n kca rollout status deploy/load --timeout=180s

echo "waiting for scale-out (1 -> >1 replicas) ..."
replicas=1
for i in $(seq 1 60); do
  replicas=$(kubectl -n kca get deploy load -o jsonpath='{.spec.replicas}')
  [ "$replicas" -gt 1 ] && break
  sleep 5
done
echo "deployment replicas: $replicas"
[ "$replicas" -gt 1 ] || { echo "FAIL: not scaled out"; exit 1; }
[ "$replicas" -le 4 ] || { echo "FAIL: exceeded maxReplicas"; exit 1; }

owner=$(kubectl -n kca get costautoscaler load -o jsonpath='{.status.lastDecision}')
[ -n "$owner" ] || { echo "FAIL: no decision published in status"; exit 1; }
kubectl -n kca get costautoscaler load -o wide
echo "PASS: CostAutoscaler scaled out through /scale on $NODE_IMAGE"
