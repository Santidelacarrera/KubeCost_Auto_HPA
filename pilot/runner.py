"""Pilot runner orchestrator for KubeCost Auto-HPA.

Runs the 14-day pilot validation loop, collects daily evidence,
and generates final pilot report.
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
class PilotRunConfig:
    pilot_days: int = 14
    namespace: str = "kubecost-auto-hpa"
    release_name: str = "kubecost-auto-hpa"
    api_url: str = "http://localhost:8000"
    token: Optional[str] = None
    output_dir: str = "/tmp/pilot-runner"
    run_validation: bool = True
    generate_report: bool = True
    cleanup_on_exit: bool = False


class PilotRunner:
    """Orchestrates the 14-day pilot validation loop."""

    def __init__(self, config: Optional[PilotRunConfig] = None):
        self.config = config or PilotRunConfig()
        self.output_dir = Path(self.config.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.daily_results: List[Dict] = []
        self.start_time = datetime.utcnow()
        self.end_time: Optional[datetime] = None

    def run(self) -> Dict[str, Any]:
        """Run the full pilot validation loop."""
        print("=" * 60)
        print("KubeCost Auto-HPA Pilot Runner")
        print("=" * 60)
        print(f"Pilot duration: {self.config.pilot_days} days")
        print(f"Output directory: {self.config.output_dir}")

        self.start_time = datetime.utcnow()
        pilot_start = self.start_time

        for day in range(1, self.config.pilot_days + 1):
            print(f"\n{'='*60}")
            print(f"DAY {day}/{self.config.pilot_days}")
            print(f"{'='*60}")

            day_start = datetime.utcnow()
            day_result = self._run_day(day)
            day_end = datetime.utcnow()

            day_result["day"] = day
            day_result["date"] = day_start.date().isoformat()
            day_result["duration_seconds"] = (day_end - day_start).total_seconds()
            self.daily_results.append(day_result)

            # Save daily progress
            self._save_progress()

            # Sleep until next day (or continue immediately in test mode)
            if day < self.config.pilot_days:
                if os.environ.get("PILOT_TEST_MODE"):
                    print("TEST MODE: Continuing immediately...")
                else:
                    # Sleep until next day (86400 seconds = 24 hours)
                    print(f"Sleeping until day {day + 1}...")
                    time.sleep(86400)

        self.end_time = datetime.utcnow()
        return self._generate_final_report()

    def _run_day(self, day: int) -> Dict[str, Any]:
        """Run validation for a single day."""
        day_result = {
            "day": day,
            "timestamp": datetime.utcnow().isoformat(),
            "checks": {},
            "errors": [],
        }

        # 1. Run validation suite
        if self.config.run_validation:
            print(f"\nRunning daily validation (Day {day})...")
            try:
                from pilot.validate import PilotValidator, PilotValidationConfig
                validator_config = PilotValidationConfig(
                    namespace=self.config.namespace,
                    release_name=self.config.release_name,
                    api_base_url=self.config.api_url,
                    token=self.config.token,
                    output_dir=str(self.output_dir / f"day_{day}_validation"),
                )
                validator = PilotValidator(validator_config)
                validation_result = validator.run_all()
                day_result["checks"]["validation"] = validation_result

                if not validation_result["success"]:
                    day_result["errors"].append(f"Validation failed: {validation_result['passed']}/{validation_result['total']} passed")
            except Exception as e:
                day_result["errors"].append(f"Validation error: {e}")

        # 2. Collect metrics
        print("Collecting daily metrics...")
        try:
            from pilot.monitor import PilotMonitor
            monitor = PilotMonitor(str(self.output_dir / f"day_{day}_monitor"))
            monitor.save_all()
            day_result["checks"]["monitoring"] = "saved"
        except Exception as e:
            day_result["errors"].append(f"Monitoring error: {e}")

        # 3. Check cluster health
        print("Checking cluster health...")
        try:
            result = subprocess.run(
                ["kubectl", "get", "pods", "-n", "kubecost-auto-hpa", "--no-headers"],
                capture_output=True, text=True, check=True
            )
            pods = result.stdout.strip().splitlines()
            running = sum(1 for p in pods if "Running" in p)
            total = len(pods)
            day_result["checks"]["pods"] = f"{running}/{total} running"
        except Exception as e:
            day_result["errors"].append(f"Cluster health check: {e}")

        # 4. Collect API metrics
        try:
            import urllib.request
            import json
            req = urllib.request.Request(f"http://localhost:8000/v1/rightsizing?limit=1000")
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                day_result["checks"]["api_recommendations"] = len(data.get("items", []))
        except Exception as e:
            day_result["errors"].append(f"API metrics: {e}")

        return day_result

    def _save_progress(self) -> None:
        """Save daily progress to JSON."""
        progress_file = self.output_dir / "pilot_progress.json"
        with open(progress_file, "w") as f:
            json.dump({
                "start_time": self.start_time.isoformat(),
                "current_day": len(self.daily_results),
                "total_days": self.config.pilot_days,
                "daily_results": self.daily_results,
            }, f, indent=2)

    def _generate_final_report(self) -> Dict[str, Any]:
        """Generate final pilot report."""
        print("\n" + "=" * 60)
        print("PILOT COMPLETE - Generating Final Report")
        print("=" * 60)

        self.end_time = datetime.utcnow()

        # Aggregate statistics
        total_validation_passed = 0
        total_validation_total = 0
        total_recommendations = 0
        errors = []

        for day_result in self.daily_results:
            if "validation" in day_result.get("checks", {}):
                val = day_result["checks"]["validation"]
                total_validation_passed += val.get("passed", 0)
                total_validation_total += val.get("total", 0)
            if "api_recommendations" in day_result.get("checks", {}):
                total_recommendations = max(total_recommendations, day_result["checks"]["api_recommendations"])
            errors.extend(day_result.get("errors", []))

        # Generate final report
        from pilot.report import PilotReportGenerator, PilotMetrics
        metrics = PilotMetrics(
            pilot_start=self.start_time,
            pilot_end=self.end_time,
            cluster_name=os.environ.get("PILOT_CLUSTER_NAME", "unknown"),
            cluster_provider=os.environ.get("PILOT_CLUSTER_PROVIDER", "unknown"),
            total_recommendations=total_recommendations,
            applied_recommendations=0,  # Would need to track separately
        )

        report_generator = PilotReportGenerator(str(self.output_dir / "final_report"))
        if self.config.generate_report:
            html_path = report_generator.save_html(metrics)
            json_path = report_generator.save_json(metrics)
            print(f"Final report saved:")
            print(f"  HTML: {html_path}")
            print(f"  JSON: {json_path}")

        # Save final summary
        summary = {
            "pilot_start": self.start_time.isoformat(),
            "pilot_end": self.end_time.isoformat(),
            "total_days": self.config.pilot_days,
            "validation_passed": total_validation_passed,
            "validation_total": total_validation_total,
            "total_recommendations": total_recommendations,
            "errors": errors,
            "daily_results": self.daily_results,
        }

        summary_file = self.output_dir / "pilot_summary.json"
        with open(summary_file, "w") as f:
            json.dump(summary, f, indent=2)

        print(f"\nPilot Summary saved: {summary_file}")
        print(f"Validation: {total_validation_passed}/{total_validation_total} checks passed")
        print(f"Errors: {len(errors)}")

        return summary


def main():
    import argparse
    parser = argparse.ArgumentParser(description="KubeCost Auto-HPA Pilot Runner")
    parser.add_argument("--days", type=int, default=14, help="Pilot duration in days")
    parser.add_argument("--namespace", default="kubecost-auto-hpa")
    parser.add_argument("--release", default="kubecost-auto-hpa")
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--token", help="API token")
    parser.add_argument("--output", default="/tmp/pilot-runner")
    parser.add_argument("--no-validation", action="store_true", help="Skip daily validation")
    parser.add_argument("--no-report", action="store_true", help="Skip final report")
    parser.add_argument("--test-mode", action="store_true", help="Run in test mode (no sleep)")

    args = parser.parse_args()

    if args.test_mode:
        os.environ["PILOT_TEST_MODE"] = "1"

    config = PilotRunConfig(
        pilot_days=args.days,
        namespace=args.namespace,
        release_name=args.release,
        api_url=args.api_url,
        token=args.token,
        output_dir=args.output,
        run_validation=not args.no_validation,
        generate_report=not args.no_report,
    )

    runner = PilotRunner(config)
    result = runner.run()

    if errors := result.get("errors"):
        print(f"\nErrors encountered: {len(errors)}")
        for e in errors:
            print(f"  - {e}")

    if result.get("validation_passed", 0) < result.get("validation_total", 0):
        sys.exit(1)


if __name__ == "__main__":
    main()