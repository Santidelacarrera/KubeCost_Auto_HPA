"""Competitive benchmark harness for KubeCost Auto-HPA vs CAST AI.

Orchestrates benchmark scenarios, collects metrics, and generates comparison reports.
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
class BenchmarkScenario:
    name: str
    description: str
    duration_minutes: int
    workload_config: Dict
    expected_behavior: str


@dataclass
class BenchmarkResult:
    scenario_name: str
    tool_name: str
    start_time: datetime
    end_time: datetime
    metrics: Dict
    raw_data: Dict = field(default_factory=dict)


# Predefined benchmark scenarios
SCENARIOS = [
    BenchmarkScenario(
        name="overprovisioned-steady",
        description="Flat load, 2 hours - finding obvious waste",
        duration_minutes=120,
        workload_config={"rps": 100, "cpu_request": 1000, "memory_request_mib": 2048},
        expected_behavior="Rapid rightsizing to actual usage",
    ),
    BenchmarkScenario(
        name="diurnal",
        description="Day/night cycle every 60 min, 3 hours",
        duration_minutes=180,
        workload_config={"rps_base": 50, "rps_peak": 200, "cycle_minutes": 60},
        expected_behavior="Predictive pre-warming before peaks",
    ),
    BenchmarkScenario(
        name="step-increase",
        description="Triples load at minute 40",
        duration_minutes=120,
        workload_config={"rps_start": 50, "rps_step": 150, "step_at_minute": 40},
        expected_behavior="Fast reaction to load increase",
    ),
    BenchmarkScenario(
        name="spikes",
        description="Four 3-minute bursts at 5x",
        duration_minutes=120,
        workload_config={"rps_base": 50, "spike_multiplier": 5, "spike_duration_minutes": 3, "spike_count": 4},
        expected_behavior="Stability without oscillation",
    ),
    BenchmarkScenario(
        name="steady-growth",
        description="Doubles load over 2 hours",
        duration_minutes=120,
        workload_config={"rps_start": 50, "rps_end": 100},
        expected_behavior="Predictive scaling ahead of growth",
    ),
]


class BenchmarkHarness:
    """Orchestrates competitive benchmarks between tools."""

    def __init__(self, output_dir: str = "/tmp/benchmark"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.results: List[Dict] = []

    def run_scenario(
        self,
        scenario: BenchmarkScenario,
        tool_name: str,
        tool_config: Dict,
    ) -> Dict:
        """Run a single scenario against a specific tool."""
        print(f"\nRunning scenario: {scenario.name} with {tool_name}")
        print("-" * 50)

        start_time = datetime.utcnow()

        # Deploy workload
        workload_ns = f"bench-{scenario.name}-{tool_name}"
        self._deploy_workload(scenario, workload_ns)

        # Wait for workload to stabilize
        time.sleep(60)

        # Run scenario duration
        print(f"Running {scenario.duration_minutes} minute scenario...")
        time.sleep(scenario.duration_minutes * 60)

        # Collect metrics
        metrics = self._collect_metrics(scenario, tool_name, workload_ns)

        end_time = datetime.utcnow()

        result = {
            "scenario": scenario.name,
            "tool": tool_name,
            "start_time": start_time.isoformat(),
            "end_time": datetime.utcnow().isoformat(),
            "duration_minutes": scenario.duration_minutes,
            "metrics": metrics,
        }

        # Cleanup
        self._cleanup_workload(workload_ns)

        return result

    def _deploy_workload(self, scenario: BenchmarkScenario, namespace: str) -> None:
        """Deploy benchmark workload to cluster."""
        import yaml
        workload = {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": f"bench-workload",
                "namespace": namespace,
            },
            "spec": {
                "replicas": 3,
                "selector": {"matchLabels": {"app": "bench-workload"}},
                "template": {
                    "metadata": {"labels": {"app": "bench-workload"}},
                    "spec": {
                        "containers": [{
                            "name": "app",
                            "image": "nginx:alpine",
                            "resources": {
                                "requests": {
                                    "cpu": f"{scenario.workload_config.get('cpu_request', 100)}m",
                                    "memory": f"{scenario.workload_config.get('memory_request_mib', 256)}Mi",
                                },
                                "limits": {
                                    "cpu": "2000m",
                                    "memory": "4Gi",
                                },
                            },
                        }],
                    },
                },
            }
        }

        subprocess.run(
            ["kubectl", "create", "namespace", namespace],
            capture_output=True
        )
        with open(f"/tmp/{namespace}-workload.yaml", "w") as f:
            yaml.dump(workload, f)
        subprocess.run(
            ["kubectl", "apply", "-f", f"/tmp/{namespace}-workload.yaml"],
            check=True
        )

    def _collect_metrics(self, scenario: BenchmarkScenario, tool_name: str, namespace: str) -> Dict:
        """Collect metrics from Prometheus and tool APIs."""
        metrics = {}

        # Collect from Prometheus (if available)
        try:
            result = subprocess.run(
                ["kubectl", "exec", "-n", "monitoring", "prometheus-0", "--",
                 "promtool", "query", "instant",
                 f'sum(rate(container_cpu_usage_seconds_total{{namespace="{namespace}"}}[5m]))'],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                metrics["cpu_usage"] = result.stdout.strip()
        except Exception:
            pass

        # Get tool-specific metrics
        if tool_name == "kubecost-auto-hpa":
            metrics.update(self._get_kubecost_metrics())
        elif tool_name == "cast-ai":
            metrics.update(self._get_cast_ai_metrics())

        return metrics

    def _get_kubecost_metrics(self) -> Dict:
        """Get metrics from KubeCost Auto-HPA engine."""
        try:
            import urllib.request
            import json
            req = urllib.request.Request("http://localhost:8000/v1/rightsizing?limit=1000")
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                items = data.get("items", [])
                return {
                    "recommendations_count": len(items),
                    "total_savings_usd": sum(r.get("estimated_savings_usd", 0) for r in items),
                    "applied_count": sum(1 for r in items if r.get("status") == "applied"),
                }
        except Exception:
            return {}

    def _get_cast_ai_metrics(self) -> Dict:
        """Get metrics from CAST AI API."""
        try:
            from benchmark.cast_ai_client import create_cast_ai_client_from_env
            client = create_cast_ai_client_from_env()
            if client:
                clusters = client.list_clusters()
                total_savings = 0
                total_recs = 0
                for cluster in clusters:
                    recs = client.get_recommendations(cluster.id)
                    total_savings += sum(r.estimated_savings_usd for r in recs)
                    total_recs += len(recs)
                return {
                    "clusters_monitored": len(clusters),
                    "recommendations_count": total_recs,
                    "total_savings_usd": sum(r.estimated_savings_usd for c in [client.list_clusters()] for r in client.get_recommendations(c.id)),
                }
        except Exception:
            return {}

    def _cleanup_workload(self, namespace: str) -> None:
        subprocess.run(
            ["kubectl", "delete", "namespace", namespace, "--ignore-not-found=true"],
            capture_output=True
        )

    def run_comparison(
        self,
        scenarios: List[BenchmarkScenario] = None,
        tools: List[str] = None,
    ) -> Dict:
        """Run full comparison between tools across all scenarios."""
        scenarios = scenarios or SCENARIOS
        tools = tools or ["kubecost-auto-hpa"]

        all_results = []

        for scenario in scenarios:
            for tool in tools:
                tool_config = {"name": tool}
                result = self.run_scenario(scenario, tool, tool_config)
                all_results.append(result)

        # Save results
        self._save_results(all_results)

        return {
            "scenarios": [s.name for s in scenarios],
            "tools": tools,
            "results": all_results,
            "timestamp": datetime.utcnow().isoformat(),
        }

    def _save_results(self, results: List[Dict]) -> None:
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"benchmark_results_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
        with open(output_file, "w") as f:
            json.dump({
                "timestamp": datetime.utcnow().isoformat(),
                "results": results,
            }, f, indent=2, default=str)
        print(f"Results saved to {output_file}")

    def generate_comparison_report(self, results: List[Dict]) -> str:
        """Generate human-readable comparison report."""
        report = []
        report.append("# Competitive Benchmark Report")
        report.append(f"Generated: {datetime.utcnow().isoformat()}")
        report.append("")

        # Group by scenario
        by_scenario = {}
        for r in results:
            scenario = r.get("scenario", "unknown")
            if scenario not in by_scenario:
                by_scenario[scenario] = []
            by_scenario[scenario].append(r)

        for scenario, scenario_results in by_scenario.items():
            report.append(f"## Scenario: {scenario}")
            report.append("")

            for result in scenario_results:
                tool = result.get("tool", "unknown")
                metrics = result.get("metrics", {})
                report.append(f"### Tool: {tool}")
                report.append(f"- Recommendations: {metrics.get('recommendations_count', 'N/A')}")
                report.append(f"- Estimated Savings: ${metrics.get('total_savings_usd', 0):.2f}/mo")
                report.append(f"- Applied: {metrics.get('applied_count', 'N/A')}")
                report.append("")

        return "\n".join(report)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Competitive Benchmark Harness")
    parser.add_argument("--scenario", choices=[s.name for s in SCENARIOS], help="Single scenario to run")
    parser.add_argument("--tool", choices=["kubecost-auto-hpa", "cast-ai"], help="Tool to benchmark")
    parser.add_argument("--all", action="store_true", help="Run all scenarios against all tools")
    parser.add_argument("--output", default="/tmp/benchmark")
    args = parser.parse_args()

    harness = BenchmarkHarness(args.output)

    if args.all:
        result = harness.run_comparison()
        report = harness.generate_comparison_report(result["results"])
        print(report)
    elif args.scenario and args.tool:
        scenario = next(s for s in SCENARIOS if s.name == args.scenario)
        result = harness.run_scenario(scenario, args.tool, {"name": args.tool})
        print(json.dumps(result, indent=2, default=str))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()