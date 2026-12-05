"""Interactive pilot setup wizard for KubeCost Auto-HPA.

Guides user through: cluster connection, permissions validation, namespace creation,
Helm chart installation, and initial configuration.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class PilotConfig:
    cluster_name: str
    cluster_provider: str  # gke, aks, eks, kind
    namespace: str = "kubecost-auto-hpa"
    release_name: str = "kubecost-auto-hpa"
    chart_version: str = "latest"
    values_file: Optional[str] = None
    dry_run: bool = False


class PilotOnboarding:
    """Interactive pilot setup wizard."""

    def __init__(self, config: Optional[PilotConfig] = None):
        self.config = config or PilotConfig()
        self.errors: List[str] = []
        self.warnings: List[str] = []

    def run(self) -> Dict[str, Any]:
        """Execute full onboarding flow."""
        print("=" * 60)
        print("KubeCost Auto-HPA Pilot Setup Wizard")
        print("=" * 60)

        if not self._collect_cluster_info():
            return {"success": False, "errors": self.errors}

        if not self._validate_permissions():
            return {"success": False, "errors": self.errors}

        if not self._create_namespace():
            return {"success": False, "errors": self.errors}

        if not self._install_chart():
            return {"success": False, "errors": self.errors}

        if not self._verify_installation():
            return {"success": False, "errors": self.errors}

        self._print_summary()
        return {"success": True, "config": self.config.__dict__}

    def _collect_cluster_info(self) -> bool:
        print("\n[1/5] Cluster Configuration")
        print("-" * 40)

        try:
            result = subprocess.run(
                ["kubectl", "config", "current-context"],
                capture_output=True, text=True, check=True
            )
            detected_context = result.stdout.strip()
            print(f"Detected kubectl context: {detected_context}")

            if "gke_" in detected_context:
                self.config.cluster_provider = "gke"
            elif "aks-" in detected_context:
                self.config.cluster_provider = "aks"
            elif "arn:aws:eks" in detected_context:
                self.config.cluster_provider = "eks"
            elif "kind-" in detected_context or "docker-desktop" in detected_context:
                self.config.cluster_provider = "kind"
        except subprocess.CalledProcessError:
            self.warnings.append("Could not detect kubectl context")

        if not self.config.cluster_name:
            self.config.cluster_name = input("Cluster name: ").strip() or "pilot-cluster"

        if not self.config.cluster_provider:
            providers = ["gke", "aks", "eks", "kind"]
            print(f"Providers: {', '.join(providers)}")
            provider = input("Cluster provider [gke]: ").strip() or "gke"
            if provider in providers:
                self.config.cluster_provider = provider

        self.config.namespace = input(f"Namespace [{self.config.namespace}]: ").strip() or self.config.namespace
        self.config.release_name = input(f"Release name [{self.config.release_name}]: ").strip() or self.config.release_name

        return True

    def _validate_permissions(self) -> bool:
        print("\n[2/5] Validating Permissions")
        print("-" * 40)

        required_resources = [
            ("nodes", "get", "list"),
            ("pods", "get", "list"),
            ("deployments", "get", "list", "patch"),
            ("horizontalpodautoscalers", "get", "list", "patch"),
            ("namespaces", "get", "list"),
            ("persistentvolumes", "get", "list"),
            ("persistentvolumeclaims", "get", "list"),
        ]

        print("Checking cluster-admin or required RBAC...")
        try:
            result = subprocess.run(
                ["kubectl", "auth", "can-i", "*", "*", "--all-namespaces"],
                capture_output=True, text=True
            )
            if result.stdout.strip() == "yes":
                print("Cluster-admin permissions confirmed")
                return True
        except subprocess.CalledProcessError:
            pass

        missing = []
        for resource in required_resources:
            res_name = resource[0]
            verbs = resource[1:]
            for verb in verbs:
                result = subprocess.run(
                    ["kubectl", "auth", "can-i", verb, res_name, "--all-namespaces"],
                    capture_output=True, text=True
                )
                if result.stdout.strip() != "yes":
                    missing.append(f"{verb} {res_name}")

        if missing:
            self.errors.append(f"Missing permissions: {', '.join(missing)}")
            print("Missing permissions:")
            for m in missing:
                print(f"  - {m}")
            return False

        print("Required permissions validated")
        return True

    def _create_namespace(self) -> bool:
        print(f"\n[3/5] Creating Namespace: {self.config.namespace}")
        print("-" * 40)

        ns_manifest = {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": self.config.namespace,
                "labels": {
                    "kubecost-auto-hpa/pilot": "true",
                    "kubecost-auto-hpa/cluster": self.config.cluster_name,
                },
            },
        }

        if self.config.dry_run:
            print("DRY RUN: Would create namespace")
            return True

        try:
            result = subprocess.run(
                ["kubectl", "apply", "-f", "-"],
                input=yaml.dump(ns_manifest),
                capture_output=True, text=True, check=True
            )
            print(f"Namespace created: {result.stdout.strip()}")
            return True
        except subprocess.CalledProcessError as e:
            self.errors.append(f"Failed to create namespace: {e.stderr}")
            return False

    def _install_chart(self) -> bool:
        print(f"\n[4/5] Installing Helm Chart: {self.config.release_name}")
        print("-" * 40)

        values = {
            "operator": {
                "replicas": 1,
                "resources": {
                    "limits": {"cpu": "500m", "memory": "512Mi"},
                    "requests": {"cpu": "100m", "memory": "128Mi"},
                },
            },
            "engine": {
                "replicas": 1,
                "resources": {
                    "limits": {"cpu": "1000m", "memory": "1Gi"},
                    "requests": {"cpu": "250m", "memory": "256Mi"},
                },
                "persistence": {"enabled": True, "size": "10Gi"},
            },
            "redis": {"enabled": True, "persistence": {"enabled": True, "size": "5Gi"}},
            "prometheus": {"enabled": True},
            "global": {
                "pilotMode": True,
                "clusterName": self.config.cluster_name,
            },
        }

        if self.config.values_file and Path(self.config.values_file).exists():
            with open(self.config.values_file) as f:
                user_values = yaml.safe_load(f) or {}
            values = self._deep_merge(values, user_values)

        values_file = f"/tmp/{self.config.release_name}-values.yaml"
        with open(values_file, "w") as f:
            yaml.dump(values, f)

        cmd = [
            "helm", "upgrade", "--install", self.config.release_name,
            "deploy/helm/kubecost-auto-hpa",
            "--namespace", self.config.namespace,
            "--create-namespace",
            "--values", values_file,
            "--wait", "--timeout", "10m",
        ]

        if self.config.chart_version != "latest":
            cmd.extend(["--version", self.config.chart_version])

        if self.config.dry_run:
            cmd.append("--dry-run")
            print("DRY RUN: Would run:", " ".join(cmd))
            return True

        print("Installing chart... (this may take a few minutes)")
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=600)
            print("Chart installed successfully")
            print(result.stdout[-500:] if len(result.stdout) > 500 else result.stdout)
            return True
        except subprocess.CalledProcessError as e:
            self.errors.append(f"Helm install failed: {e.stderr}")
            return False
        except subprocess.TimeoutExpired:
            self.errors.append("Helm install timed out after 10 minutes")
            return False

    def _verify_installation(self) -> bool:
        print("\n[5/5] Verifying Installation")
        print("-" * 40)

        checks = [
            ("Operator pods ready", f"kubectl get pods -n {self.config.namespace} -l app.kubernetes.io/name=kubecost-auto-hpa-operator --field-selector=status.phase=Running --no-headers | wc -l"),
            ("Engine pods ready", f"kubectl get pods -n {self.config.namespace} -l app.kubernetes.io/name=kubecost-auto-hpa-engine --field-selector=status.phase=Running --no-headers | wc -l"),
            ("Redis ready", f"kubectl get pods -n {self.config.namespace} -l app.kubernetes.io/name=redis --field-selector=status.phase=Running --no-headers | wc -l"),
            ("CRDs installed", "kubectl get crd | grep -c kubecost"),
        ]

        all_passed = True
        for name, cmd in checks:
            try:
                result = subprocess.run(cmd.split(), capture_output=True, text=True, check=True)
                count = int(result.stdout.strip())
                if count > 0:
                    print(f"  {name}: {count}")
                else:
                    print(f"  {name}: 0")
                    all_passed = False
            except Exception as e:
                print(f"  {name}: {e}")
                all_passed = False

        try:
            result = subprocess.run(
                f"kubectl exec -n {self.config.namespace} deploy/{self.config.release_name}-engine -- curl -s http://localhost:8000/health",
                shell=True, capture_output=True, text=True, check=True, timeout=30
            )
            if "healthy" in result.stdout.lower() or "ok" in result.stdout.lower():
                print("  Engine health endpoint: OK")
            else:
                print(f"  Engine health endpoint: {result.stdout[:100]}")
        except Exception:
            print("  Engine health endpoint: not reachable (may need port-forward)")

        return all_passed

    def _print_summary(self) -> None:
        print("\n" + "=" * 60)
        print("Pilot Setup Complete!")
        print("=" * 60)
        print(f"Cluster: {self.config.cluster_name} ({self.config.cluster_provider})")
        print(f"Namespace: {self.config.namespace}")
        print(f"Release: {self.config.release_name}")
        print("\nNext steps:")
        print(f"  1. Access console: kubectl port-forward -n {self.config.namespace} svc/{self.config.release_name}-engine 8000:8000")
        print("  2. Open http://localhost:8000")
        print("  3. Configure cluster in console or via API")
        print("  4. Run pilot validation: python -m pilot.validate")
        print("  5. Monitor for 2 weeks, then run pilot report")

    def _deep_merge(self, base: Dict, override: Dict) -> Dict:
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value
        return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description="KubeCost Auto-HPA Pilot Onboarding")
    parser.add_argument("--cluster-name", help="Cluster name")
    parser.add_argument("--provider", choices=["gke", "aks", "eks", "kind"], help="Cloud provider")
    parser.add_argument("--namespace", default="kubecost-auto-hpa", help="Namespace")
    parser.add_argument("--release", default="kubecost-auto-hpa", help="Release name")
    parser.add_argument("--values", help="Path to values file")
    parser.add_argument("--dry-run", action="store_true", help="Dry run mode")
    parser.add_argument("--chart-version", default="latest", help="Chart version")

    args = parser.parse_args()

    config = PilotConfig(
        cluster_name=args.cluster_name or "",
        cluster_provider=args.provider or "",
        namespace=args.namespace,
        release_name=args.release,
        values_file=args.values,
        dry_run=args.dry_run,
        chart_version=args.chart_version,
    )

    onboarding = PilotOnboarding(config)
    result = onboarding.run()

    if not result["success"]:
        sys.exit(1)


if __name__ == "__main__":
    main()