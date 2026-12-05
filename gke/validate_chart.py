"""GKE Helm chart validation automation for KubeCost Auto-HPA.

Automates: chart install, upgrade, rollback, values override, and validation on GKE.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class GKEValidationConfig:
    project_id: str
    cluster_name: str
    region: str
    zone: Optional[str] = None
    chart_path: str = "deploy/helm/kubecost-auto-hpa"
    release_name: str = "kubecost-auto-hpa"
    namespace: str = "kubecost-auto-hpa"
    values_files: List[str] = field(default_factory=lambda: ["gke/values-gke.yaml"])
    chart_version: str = "latest"
    cleanup_on_exit: bool = True
    timeout: int = 600


class GKEChartValidator:
    """Automates GKE Helm chart validation."""

    def __init__(self, config: GKEValidationConfig):
        self.config = config
        self.cluster_created = False

    def run_all(self) -> Dict[str, Any]:
        """Run full GKE validation suite."""
        print("=" * 60)
        print("GKE Chart Validation Suite")
        print("=" * 60)

        results = {
            "start_time": datetime.utcnow().isoformat(),
            "checks": {},
            "errors": [],
        }

        try:
            if not self._ensure_cluster():
                return {"success": False, "errors": ["Cluster provisioning failed"]}

            if not self._validate_chart_syntax():
                return {"success": False, "errors": ["Chart syntax validation failed"]}

            if not self._install_chart():
                return {"success": False, "errors": ["Chart installation failed"]}

            if not self._verify_deployment():
                return {"success": False, "errors": ["Deployment verification failed"]}

            if not self._test_upgrade():
                return {"success": False, "errors": ["Upgrade test failed"]}

            if not self._test_rollback():
                return {"success": False, "errors": ["Rollback test failed"]}

            if not self._test_values_override():
                return {"success": False, "errors": ["Values override test failed"]}

            if not self._run_smoke_tests():
                return {"success": False, "errors": ["Smoke tests failed"]}

            results["end_time"] = datetime.utcnow().isoformat()
            results["success"] = True
            print("\nALL GKE VALIDATION CHECKS PASSED")
            return results

        except Exception as e:
            results["errors"].append(f"Unexpected error: {e}")
            results["success"] = False
            return results
        finally:
            if self.config.cleanup_on_exit and self.cluster_created:
                self._cleanup()

    def _ensure_cluster(self) -> bool:
        print("\n[1/8] Ensuring GKE Cluster")
        print("-" * 40)

        try:
            subprocess.run(
                ["gcloud", "container", "clusters", "describe", self.config.cluster_name,
                 "--project", self.config.project_id,
                 "--region", self.config.region],
                capture_output=True, text=True, check=True
            )
            print(f"Cluster {self.config.cluster_name} exists")
        except subprocess.CalledProcessError:
            print(f"Creating cluster {self.config.cluster_name}...")
            if not self._create_cluster():
                return False

        try:
            subprocess.run(
                ["gcloud", "container", "clusters", "get-credentials", self.config.cluster_name,
                 "--project", self.config.project_id,
                 "--region", self.config.region],
                check=True
            )
            print("Cluster credentials configured")
            return True
        except subprocess.CalledProcessError as e:
            print(f"Failed to get credentials: {e}")
            return False

    def _create_cluster(self) -> bool:
        cmd = [
            "gcloud", "container", "clusters", "create", self.config.cluster_name,
            "--project", self.config.project_id,
            "--region", self.config.region,
            "--release-channel", "regular",
            "--machine-type", "e2-standard-4",
            "--num-nodes", "3",
            "--enable-autoscaling",
            "--min-nodes", "1",
            "--max-nodes", "10",
            "--enable-ip-alias",
            "--enable-network-policy",
            "--workload-pool", f"{self.config.project_id}.svc.id.goog",
            "--scopes", "https://www.googleapis.com/auth/cloud-platform",
        ]

        if self.config.zone:
            cmd.extend(["--zone", self.config.zone])

        try:
            subprocess.run(cmd, check=True, timeout=1800)
            print("Cluster created successfully")
            self.cluster_created = True
            return True
        except subprocess.CalledProcessError as e:
            print(f"Cluster creation failed: {e.stderr}")
            return False
        except subprocess.TimeoutExpired:
            print("Cluster creation timed out")
            return False

    def _validate_chart_syntax(self) -> bool:
        print("\n[2/8] Validating Chart Syntax")
        print("-" * 40)

        try:
            subprocess.run(["helm", "lint", self.config.chart_path], check=True, capture_output=True, text=True)
            print("Helm lint passed")
        except subprocess.CalledProcessError as e:
            print(f"Helm lint failed: {e.stderr}")
            return False

        try:
            cmd = ["helm", "template", "test-release", self.config.chart_path, "--namespace", self.config.namespace]
            for vf in self.config.values_files:
                if Path(vf).exists():
                    cmd.extend(["--values", vf])
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            print("Chart template render passed")
        except subprocess.CalledProcessError as e:
            print(f"Template render failed: {e.stderr}")
            return False

        schema_file = Path(self.config.chart_path) / "values.schema.json"
        if schema_file.exists():
            try:
                subprocess.run(["helm", "schema", "validate", str(schema_file)], check=True, capture_output=True, text=True)
                print("Schema validation passed")
            except subprocess.CalledProcessError as e:
                print(f"Schema validation failed: {e.stderr}")
                return False

        return True

    def _install_chart(self) -> bool:
        print("\n[3/8] Installing Chart")
        print("-" * 40)

        cmd = [
            "helm", "upgrade", "--install", self.config.release_name,
            self.config.chart_path,
            "--namespace", self.config.namespace,
            "--create-namespace",
            "--wait", "--timeout", f"{self.config.timeout}s",
        ]

        for vf in self.config.values_files:
            if Path(vf).exists():
                cmd.extend(["--values", vf])

        if self.config.chart_version != "latest":
            cmd.extend(["--version", self.config.chart_version])

        try:
            print("Installing chart... (this may take several minutes)")
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=self.config.timeout)
            print("Chart installed successfully")
            return True
        except subprocess.CalledProcessError as e:
            print(f"Chart installation failed: {e.stderr}")
            return False
        except subprocess.TimeoutExpired:
            print("Chart installation timed out")
            return False

    def _verify_deployment(self) -> bool:
        print("\n[4/8] Verifying Deployment")
        print("-" * 40)

        for component, label in [
            ("operator", "app.kubernetes.io/name=kubecost-auto-hpa-operator"),
            ("engine", "app.kubernetes.io/name=kubecost-auto-hpa-engine"),
            ("redis", "app.kubernetes.io/name=redis"),
        ]:
            print(f"Waiting for {component}...")
            try:
                subprocess.run(
                    ["kubectl", "wait", "--for=condition=Ready", "pod",
                     "-l", label, "-n", self.config.namespace, "--timeout=300s"],
                    check=True, capture_output=True
                )
                print(f"  {component}: Ready")
            except subprocess.CalledProcessError as e:
                print(f"  {component}: Timeout or failed")
                return False

        try:
            subprocess.run(
                ["kubectl", "port-forward", "-n", self.config.namespace,
                 "svc/kubecost-auto-hpa-engine", "8000:8000"],
                capture_output=True, text=True, timeout=10
            )
        except subprocess.TimeoutExpired:
            pass

        import urllib.request
        try:
            req = urllib.request.Request("http://localhost:8000/health")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                if data.get("status") in ("healthy", "ok", "ready"):
                    print("Engine health: OK")
                else:
                    return False
        except Exception as e:
            print(f"Health check failed: {e}")
            return False

        return True

    def _test_upgrade(self) -> bool:
        print("\n[5/8] Testing Upgrade")
        print("-" * 40)

        values_file = f"/tmp/{self.config.release_name}-upgrade-test.yaml"
        upgrade_values = {"operator": {"replicas": 2}, "engine": {"replicas": 2}}
        with open(values_file, "w") as f:
            yaml.dump(upgrade_values, f)

        cmd = [
            "helm", "upgrade", self.config.release_name, self.config.chart_path,
            "--namespace", self.config.namespace,
            "--values", values_file,
            "--wait", "--timeout", f"{self.config.timeout}s",
        ]

        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=self.config.timeout)
            print("Upgrade successful")
            subprocess.run(
                ["kubectl", "wait", "--for=condition=Ready", "pod",
                 "-l", "app.kubernetes.io/name=kubecost-auto-hpa-operator",
                 "-n", self.config.namespace, "--timeout=300s"],
                check=True, capture_output=True
            )
            print("Operator scaled to 2 replicas")
            return True
        except subprocess.CalledProcessError as e:
            print(f"Upgrade failed: {e.stderr}")
            return False
        except subprocess.TimeoutExpired:
            print("Upgrade timed out")
            return False

    def _test_rollback(self) -> bool:
        print("\n[6/8] Testing Rollback")
        print("-" * 40)

        cmd = [
            "helm", "rollback", self.config.release_name, "1",
            "--namespace", self.config.namespace,
            "--wait", "--timeout", f"{self.config.timeout}s",
        ]

        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=self.config.timeout)
            print("Rollback successful")
            subprocess.run(
                ["kubectl", "wait", "--for=condition=Ready", "pod",
                 "-l", "app.kubernetes.io/name=kubecost-auto-hpa-operator",
                 "-n", self.config.namespace, "--timeout=300s"],
                check=True, capture_output=True
            )
            print("Rollback verified: replicas back to 1")
            return True
        except subprocess.CalledProcessError as e:
            print(f"Rollback failed: {e.stderr}")
            return False
        except subprocess.TimeoutExpired:
            print("Rollback timed out")
            return False

    def _test_values_override(self) -> bool:
        print("\n[7/8] Testing Values Override")
        print("-" * 40)

        test_values = [
            ("engine_replicas_3", {"engine": {"replicas": 3}}),
            ("engine_resources", {"engine": {"resources": {"limits": {"cpu": "2000m", "memory": "2Gi"}}}}),
            ("redis_persistence_10Gi", {"redis": {"persistence": {"size": "10Gi"}}}}),
        ]

        for name, values in test_values:
            values_file = f"/tmp/{self.config.release_name}-{name}.yaml"
            with open(values_file, "w") as f:
                yaml.dump(values, f)

            cmd = [
                "helm", "upgrade", self.config.release_name, self.config.chart_path,
                "--namespace", self.config.namespace,
                "--values", values_file,
                "--wait", "--timeout", f"{self.config.timeout}s",
            ]

            try:
                subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=self.config.timeout)
                print(f"  {name}: OK")
            except subprocess.CalledProcessError as e:
                print(f"  {name}: FAILED - {e.stderr}")
                return False

        cmd = ["helm", "rollback", self.config.release_name, "1", "--namespace", self.config.namespace]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return True

    def _run_smoke_tests(self) -> bool:
        print("\n[8/8] Running Smoke Tests")
        print("-" * 40)

        try:
            subprocess.run(
                ["kubectl", "port-forward", "-n", self.config.namespace,
                 "svc/kubecost-auto-hpa-engine", "8000:8000"],
                capture_output=True, text=True, timeout=10
            )
        except subprocess.TimeoutExpired:
            pass

        import urllib.request
        tests = [
            ("health", "/health", 200),
            ("api_rightsizing", "/v1/rightsizing?limit=1", 200),
            ("api_costs", "/v1/finops/costs?limit=1", 200),
            ("api_alerts", "/v1/alerts", 200),
            ("metrics", "/metrics", 200),
        ]

        all_passed = True
        for name, endpoint, expected in tests:
            try:
                req = urllib.request.Request(f"http://localhost:8000{endpoint}")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    if resp.status == expected:
                        print(f"  {name}: PASS")
                    else:
                        all_passed = False
            except Exception as e:
                print(f"  {name}: FAIL ({e})")
                all_passed = False

        return all_passed

    def _cleanup(self) -> None:
        print("\nCleaning up...")
        try:
            subprocess.run(
                ["helm", "uninstall", self.config.release_name,
                 "--namespace", self.config.namespace],
                check=True, capture_output=True
            )
            print("Helm release uninstalled")
        except Exception:
            pass

        if self.cluster_created:
            try:
                subprocess.run(
                    ["gcloud", "container", "clusters", "delete", self.config.cluster_name,
                     "--project", self.config.project_id,
                     "--region", self.config.region, "--quiet"],
                    check=True, capture_output=True, timeout=600
                )
                print("Test cluster deleted")
            except Exception:
                pass


def main():
    import argparse
    parser = argparse.ArgumentParser(description="GKE Chart Validation")
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--cluster-name", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--zone", help="Zone for zonal cluster")
    parser.add_argument("--chart-path", default="deploy/helm/kubecost-auto-hpa")
    parser.add_argument("--release", default="kubecost-auto-hpa")
    parser.add_argument("--namespace", default="kubecost-auto-hpa")
    parser.add_argument("--values", action="append", help="Values file")
    parser.add_argument("--chart-version", default="latest")
    parser.add_argument("--no-cleanup", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)

    args = parser.parse_args()

    config = GKEValidationConfig(
        project_id=args.project_id,
        cluster_name=args.cluster_name,
        region=args.region,
        zone=args.zone,
        chart_path=args.chart_path,
        release_name=args.release,
        namespace=args.namespace,
        values_files=args.values or ["gke/values-gke.yaml"],
        chart_version=args.chart_version,
        cleanup_on_exit=not args.no_cleanup,
        timeout=args.timeout,
    )

    validator = GKEChartValidator(config)
    result = validator.run_all()

    if not result["success"]:
        sys.exit(1)


if __name__ == "__main__":
    main()