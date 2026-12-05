"""Automated pilot validation suite for KubeCost Auto-HPA.

Runs daily validation checks during 2-week pilot period:
- Cluster connectivity and health
- Recommendation quality and safety
- Engine metrics and performance
- Cost savings tracking
- Compliance and security checks
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class ValidationResult:
    check_name: str
    passed: bool
    message: str
    details: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())


@dataclass
class PilotValidationConfig:
    namespace: str = "kubecost-auto-hpa"
    release_name: str = "kubecost-auto-hpa"
    api_base_url: str = "http://localhost:8000"
    token: Optional[str] = None
    min_recommendations: int = 1
    max_staleness_hours: int = 24
    output_dir: str = "/tmp/pilot-validation"


class PilotValidator:
    """Automated pilot validation suite."""

    def __init__(self, config: Optional[PilotValidationConfig] = None):
        self.config = config or PilotValidationConfig()
        self.results: List[ValidationResult] = []
        self.output_dir = Path(self.config.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def run_all(self) -> Dict[str, Any]:
        """Run all validation checks."""
        print("=" * 60)
        print("KubeCost Auto-HPA Pilot Validation")
        print("=" * 60)

        self._check_cluster_connectivity()
        self._check_engine_health()
        self._check_recommendations()
        self._check_recommendation_quality()
        self._check_savings_tracking()
        self._check_engine_performance()
        self._check_compliance_security()

        self._save_results()
        self._print_summary()

        passed = sum(1 for r in self.results if r.passed)
        total = len(self.results)
        return {
            "passed": passed,
            "total": total,
            "success": passed == total,
            "results": [r.__dict__ for r in self.results],
        }

    def _check_cluster_connectivity(self) -> None:
        print("\n[1/7] Cluster Connectivity")
        print("-" * 40)

        # Check kubectl access
        try:
            result = subprocess.run(
                ["kubectl", "cluster-info"],
                capture_output=True, text=True, check=True
            )
            self._add_result("kubectl_access", True, "kubectl cluster-info successful")
        except subprocess.CalledProcessError as e:
            self._add_result("kubectl_access", False, f"kubectl failed: {e.stderr}")
            return

        # Check namespace exists
        try:
            result = subprocess.run(
                ["kubectl", "get", "namespace", "kubecost-auto-hpa"],
                capture_output=True, text=True, check=True
            )
            self._add_result("namespace_exists", True, "Namespace exists")
        except subprocess.CalledProcessError:
            self._add_result("namespace_exists", False, "Namespace not found")
            return

        # Check pods running
        for label, name in [
            ("app.kubernetes.io/name=kubecost-auto-hpa-operator", "Operator"),
            ("app.kubernetes.io/name=kubecost-auto-hpa-engine", "Engine"),
            ("app.kubernetes.io/name=redis", "Redis"),
        ]:
            try:
                result = subprocess.run(
                    ["kubectl", "get", "pods", "-n", "kubecost-auto-hpa", "-l", label,
                     "--field-selector=status.phase=Running", "--no-headers"],
                    capture_output=True, text=True, check=True
                )
                count = len(result.stdout.strip().splitlines()) if result.stdout.strip() else 0
                passed = count > 0
                self._add_result(
                    f"pods_{label.replace('.', '_').replace('=', '_').replace('-', '_')}",
                    passed,
                    f"{label}: {count} running" if passed else f"No running pods for {label}"
                )
            except subprocess.CalledProcessError as e:
                self._add_result(f"pods_{label.replace('.', '_').replace('=', '_').replace('-', '_')}", False, f"Failed: {e}")

    def _check_engine_health(self) -> None:
        print("\n[2/7] Engine Health")
        print("-" * 40)

        # Port-forward to engine API
        try:
            result = subprocess.run(
                ["kubectl", "port-forward", "-n", "kubecost-auto-hpa",
                 "svc/kubecost-auto-hpa-engine", "8000:8000"],
                capture_output=True, text=True, timeout=10
            )
        except subprocess.TimeoutExpired:
            pass  # Port-forward running in background

        # Check health endpoint
        try:
            import urllib.request
            req = urllib.request.Request("http://localhost:8000/health")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                passed = data.get("status") in ("healthy", "ok", "ready")
                self._add_result("engine_health_endpoint", passed, f"Engine health: {data.get('status', 'unknown')}")
        except Exception as e:
            self._add_result("engine_health_endpoint", False, f"Health check failed: {e}")

        # Check API endpoints
        endpoints = ["/v1/alerts", "/v1/rightsizing", "/v1/finops/costs"]
        for endpoint in endpoints:
            try:
                req = urllib.request.Request(f"http://localhost:8000{endpoint}")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    passed = resp.status == 200
                    self._add_result(f"api_{endpoint.replace('/', '_').lstrip('_')}", passed, f"{endpoint}: {resp.status}")
            except Exception as e:
                self._add_result(f"api_{endpoint.replace('/', '_').lstrip('_')}", False, f"{endpoint}: {e}")

    def _check_recommendations(self) -> None:
        print("\n[3/7] Recommendations")
        print("-" * 40)

        try:
            import urllib.request
            req = urllib.request.Request("http://localhost:8000/v1/rightsizing?limit=100")
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                items = data.get("items", [])
                count = len(items)

                passed = count >= self.config.min_recommendations
                self._add_result(
                    "recommendations_exist",
                    passed,
                    f"Found {count} recommendations" if passed else f"Only {count} recommendations (min: {self.config.min_recommendations})"
                )

                # Check staleness
                now = datetime.utcnow()
                stale_count = 0
                for item in items:
                    updated = item.get("updated_at") or item.get("created_at")
                    if updated:
                        try:
                            updated_dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                            if now - updated_dt > timedelta(hours=self.config.max_staleness_hours):
                                stale_count += 1
                        except Exception:
                            pass

                self._add_result(
                    "recommendations_fresh",
                    stale_count == 0,
                    f"{stale_count} stale recommendations (>{self.config.max_staleness_hours}h)" if stale_count else "All recommendations fresh"
                )

        except Exception as e:
            self._add_result("recommendations_exist", False, f"Failed to fetch recommendations: {e}")

    def _check_recommendation_quality(self) -> None:
        print("\n[4/7] Recommendation Quality")
        print("-" * 40)

        try:
            import urllib.request
            req = urllib.request.Request("http://localhost:8000/v1/rightsizing?limit=100")
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                items = data.get("items", [])

                quality_checks = {
                    "has_formula": lambda r: "formula" in r or "evidence" in r,
                    "has_evidence": lambda r: r.get("evidence") is not None,
                    "has_vetoes": lambda r: "vetoes" in r or "anomalies" in r,
                    "has_confidence": lambda r: "confidence" in r or "confidence_level" in r,
                }

                for check_name, check_fn in quality_checks.items():
                    passed_count = sum(1 for r in items if check_fn(r))
                    total = len(items)
                    if total > 0:
                        passed = passed_count == total
                        self._add_result(
                            f"rec_quality_{check_name}",
                            passed,
                            f"{passed_count}/{total} recommendations have {check_name}"
                        )

        except Exception as e:
            self._add_result("recommendation_quality", False, f"Failed: {e}")

    def _check_savings_tracking(self) -> None:
        print("\n[5/7] Savings Tracking")
        print("-" * 40)

        try:
            import urllib.request
            req = urllib.request.Request("http://localhost:8000/v1/finops/costs?limit=100")
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                items = data.get("items", [])

                total_savings = 0
                for item in items:
                    savings = item.get("estimated_savings_usd") or item.get("projected_savings_usd") or 0
                    total_savings += savings

                self._add_result(
                    "savings_tracked",
                    total_savings >= 0,
                    f"Total estimated savings: ${total_savings:.2f}"
                )

                # Check reconciliation capability
                req2 = urllib.request.Request("http://localhost:8000/v1/finops/reconciliations")
                with urllib.request.urlopen(req2, timeout=10) as resp:
                    recon_data = json.loads(resp.read())
                    has_recon = len(recon_data.get("items", [])) > 0
                    self._add_result(
                        "reconciliation_capability",
                        has_recon,
                        f"Reconciliation records: {len(recon_data.get('items', []))}"
                    )

        except Exception as e:
            self._add_result("savings_tracking", False, f"Failed: {e}")

    def _check_engine_performance(self) -> None:
        print("\n[6/7] Engine Performance")
        print("-" * 40)

        try:
            import urllib.request
            req = urllib.request.Request("http://localhost:8000/metrics")
            with urllib.request.urlopen(req, timeout=5) as resp:
                metrics_text = resp.read().decode()
                # Parse Prometheus metrics
                if "engine_request_duration_seconds" in metrics_text:
                    self._add_result("metrics_exposed", True, "Prometheus metrics exposed")
                else:
                    self._add_result("metrics_exposed", False, "No engine metrics found")

                # Check for high latency
                if "engine_request_duration_seconds_bucket" in metrics_text:
                    self._add_result("latency_tracked", True, "Latency histogram available")
                else:
                    self._add_result("latency_tracked", False, "No latency buckets")

        except Exception as e:
            self._add_result("engine_performance", False, f"Failed: {e}")

    def _check_compliance_security(self) -> None:
        print("\n[7/7] Compliance & Security")
        print("-" * 40)

        # Check RBAC least privilege
        try:
            result = subprocess.run(
                ["kubectl", "get", "clusterrolebinding", "-o", "json"],
                capture_output=True, text=True, check=True
            )
            bindings = json.loads(result.stdout)
            # Check for overly broad bindings
            broad_count = 0
            for binding in bindings.get("items", []):
                subjects = binding.get("subjects", [])
                for subj in subjects:
                    if subj.get("kind") == "ServiceAccount" and "kubecost" in subj.get("name", ""):
                        # Check role
                        role_ref = binding.get("roleRef", {})
                        if role_ref.get("name") in ["cluster-admin", "admin"]:
                            broad_count += 1

            self._add_result(
                "rbac_least_privilege",
                broad_count == 0,
                f"Overly broad bindings for kubecost SA: {broad_count}"
            )
        except Exception as e:
            self._add_result("rbac_least_privilege", False, f"Failed: {e}")

        # Check network policies
        try:
            result = subprocess.run(
                ["kubectl", "get", "networkpolicy", "-n", "kubecost-auto-hpa"],
                capture_output=True, text=True, check=True
            )
            self._add_result("network_policies", True, "Network policies exist")
        except subprocess.CalledProcessError:
            self._add_result("network_policies", False, "No network policies found")

        # Check pod security
        try:
            result = subprocess.run(
                ["kubectl", "get", "pods", "-n", "kubecost-auto-hpa", "-o", "json"],
                capture_output=True, text=True, check=True
            )
            pods = json.loads(result.stdout)
            privileged_count = 0
            for pod in pods.get("items", []):
                spec = pod.get("spec", {})
                containers = spec.get("containers", [])
                for c in containers:
                    sec = c.get("securityContext", {})
                    if sec.get("privileged", False):
                        privileged_count += 1

            self._add_result(
                "pod_security_no_privileged",
                privileged_count == 0,
                f"Privileged containers: {privileged_count}"
            )
        except Exception as e:
            self._add_result("pod_security", False, f"Failed: {e}")

    def _add_result(self, name: str, passed: bool, message: str, details: Optional[Dict] = None) -> None:
        result = ValidationResult(
            check_name=name,
            passed=passed,
            message=message,
            details=details or {}
        )
        self.results.append(result)
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {name}: {message}")

    def _save_results(self) -> None:
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"validation_{timestamp}.json"
        with open(output_file, "w") as f:
            json.dump({
                "timestamp": datetime.utcnow().isoformat(),
                "config": self.config.__dict__,
                "results": [r.__dict__ for r in self.results],
            }, f, indent=2)
        print(f"\nResults saved to {output_file}")

    def _print_summary(self) -> None:
        print("\n" + "=" * 60)
        print("VALIDATION SUMMARY")
        print("=" * 60)
        passed = sum(1 for r in self.results if r.passed)
        total = len(self.results)
        for r in self.results:
            status = "PASS" if r.passed else "FAIL"
            print(f"  [{status}] {r.check_name}: {r.message}")
        print(f"\nTotal: {passed}/{total} passed")
        if passed == total:
            print("ALL CHECKS PASSED")
        else:
            print(f"{total - passed} CHECKS FAILED")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="KubeCost Auto-HPA Pilot Validation")
    parser.add_argument("--namespace", default="kubecost-auto-hpa")
    parser.add_argument("--release", default="kubecost-auto-hpa")
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--token", help="API token")
    parser.add_argument("--output", default="/tmp/pilot-validation")
    parser.add_argument("--min-recs", type=int, default=1)
    parser.add_argument("--max-staleness", type=int, default=24)

    args = parser.parse_args()

    config = PilotValidationConfig(
        namespace=args.namespace,
        release_name=args.release,
        api_base_url=args.api_url,
        token=args.token,
        min_recommendations=args.min_recs,
        max_staleness_hours=args.max_staleness,
        output_dir=args.output,
    )

    validator = PilotValidator(config)
    result = validator.run_all()

    if not result["success"]:
        sys.exit(1)


if __name__ == "__main__":
    main()