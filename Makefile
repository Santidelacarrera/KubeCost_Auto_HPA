# Root Makefile for KubeCost Auto-HPA

.PHONY: all test test-engine test-cli test-operator lint helm-lint build rightsize demo roi load-test stripe-catalog help

all: test lint

help:
	@echo "Available targets:"
	@echo "  make test          - Run all unit tests (Go operator, Python engine, Python CLI)"
	@echo "  make test-engine   - Run the engine's Python tests (engine/tests)"
	@echo "  make test-cli      - Run the Python CLI tests (tests/, package src/kubecost_auto_hpa)"
	@echo "  make test-operator - Run Go operator unit tests"
	@echo "  make lint          - Check code formatting, vet Go code, and lint Helm chart"
	@echo "  make helm-lint     - Run helm lint on deploy/helm/kubecost-auto-hpa"
	@echo "  make build         - Build the operator binary"
	@echo "  make rightsize     - Build the rightsize CLI into bin/rightsize"
	@echo "  make demo          - Observe-only demo on a new kind cluster (needs docker, kind, kubectl, helm, go)"
	@echo "  make roi           - Run the FinOps ROI calculator CLI"
	@echo "  make load-test     - Run the 500-concurrent-user load and stability simulation"
	@echo "  make stripe-catalog - Generate Stripe billing products and prices in dry-run mode"

test: test-engine test-cli test-operator

test-engine:
	python -m pytest engine/tests -q

test-cli:
	python -m pytest tests -q

test-operator:
	$(MAKE) -C operator test

lint: helm-lint
	$(MAKE) -C operator vet

helm-lint:
	helm lint deploy/helm/kubecost-auto-hpa

build:
	$(MAKE) -C operator build

rightsize:
	cd operator && go build -o ../bin/rightsize ./cmd/rightsize

demo:
	bash hack/demo-kind.sh

roi:
	python scripts/calculate_roi.py --nodes 100 --avg-cpu-util 0.20

load-test:
	python scripts/simulate_500_concurrent_users.py --users 500 --output-json docs/load_test_500_users_metrics.json

stripe-catalog:
	python scripts/setup_stripe_billing.py --dry-run --output web/stripe-config.json
