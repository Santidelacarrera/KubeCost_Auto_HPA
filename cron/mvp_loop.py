"""MVP improvement loop - runs every 4 hours, all improvement phases.

Phases:
1. Engine tests
2. Go build + vet
3. Security SAST
4. Dependency scan
5. Gitleaks secret detection
6. Coverage
7. Documentation freshness

Usage:
    python cron/mvp_loop.py            # single run
    python cron/mvp_loop.py --install  # install as scheduled GitHub Action
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
GITLEAKS_IMAGE = "zricethezav/gitleaks:v8.24.3"
RESULTS_DIR = REPO_ROOT / ".local-validation" / "mvp-loop"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class PhaseResult:
    name: str
    success: bool
    duration_seconds: float
    details: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


class MVPLoop:
    """One iteration of the MVP improvement loop."""

    def __init__(self, repo_root: Path = REPO_ROOT):
        self.repo_root = repo_root
        self.results: List[PhaseResult] = []

    def run(self) -> Dict[str, Any]:
        print("=" * 60)
        print("MVP Improvement Loop")
        print(f"Started: {datetime.now(timezone.utc).isoformat()}")
        print("=" * 60)

        loop_start = time.monotonic()

        phases = [
            ("engine_tests", self._phase_engine_tests),
            ("go_build_vet", self._phase_go_build_vet),
            ("security_sast", self._phase_security_sast),
            ("dependency_scan", self._phase_dependency_scan),
            ("gitleaks", self._phase_gitleaks),
            ("coverage", self._phase_coverage),
            ("docs_freshness", self._phase_docs_freshness),
        ]

        for name, fn in phases:
            phase_start = time.monotonic()
            try:
                details = fn()
                result = PhaseResult(name=name, success=True, duration_seconds=time.monotonic() - phase_start, details=details or {})
            except Exception as exc:
                result = PhaseResult(name=name, success=False, duration_seconds=time.monotonic() - phase_start, error=str(exc))
            self.results.append(result)
            status = "PASS" if result.success else "FAIL"
            print(f"\n[{status}] {name} ({result.duration_seconds:.1f}s)" + (f" - {result.error}" if result.error else ""))

        total_duration = time.monotonic() - loop_start
        passed = sum(1 for r in self.results if r.success)

        summary = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "total_duration_seconds": round(total_duration, 1),
            "phases_passed": passed,
            "phases_total": len(self.results),
            "success": passed == len(self.results),
            "results": [r.__dict__ for r in self.results],
        }

        output_file = RESULTS_DIR / f"loop_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
        with open(output_file, "w") as f:
            json.dump(summary, f, indent=2, default=str)

        self._prune_old_results()

        print("\n" + "=" * 60)
        print(f"Loop complete: {passed}/{len(self.results)} phases passed ({total_duration:.0f}s)")
        print(f"Results: {output_file}")

        return summary

    def _run_cmd(self, cmd: List[str], cwd: Optional[Path] = None, timeout: int = 600) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, cwd=str(cwd or self.repo_root), capture_output=True, text=True, timeout=timeout)

    def _phase_engine_tests(self) -> Dict:
        result = self._run_cmd([sys.executable, "-m", "pytest", "tests", "-q", "--tb=no"], cwd=self.repo_root / "engine", timeout=900)
        output = result.stdout.strip().splitlines()
        last_line = output[-1] if output else ""
        if result.returncode != 0:
            raise RuntimeError(f"Engine tests failed: {last_line}")
        return {"summary": last_line}

    def _phase_go_build_vet(self) -> Dict:
        build = self._run_cmd(["go", "build", "./..."], cwd=self.repo_root / "operator", timeout=300)
        if build.returncode != 0:
            raise RuntimeError(f"Go build failed: {build.stderr[:200]}")
        vet = self._run_cmd(["go", "vet", "./..."], cwd=self.repo_root / "operator", timeout=300)
        if vet.returncode != 0:
            raise RuntimeError(f"Go vet failed: {vet.stderr[:200]}")
        return {"build": "ok", "vet": "ok"}

    def _phase_security_sast(self) -> Dict:
        sast_script = self.repo_root / "security" / "sast_pipeline.py"
        if not sast_script.exists():
            return {"skipped": "sast_pipeline.py not present"}
        result = self._run_cmd([sys.executable, str(sast_script), "--repo", str(self.repo_root), "--output", str(RESULTS_DIR / "sast")], timeout=600)
        return {"exit_code": result.returncode, "output": result.stdout[-500:]}

    def _phase_dependency_scan(self) -> Dict:
        scan_script = self.repo_root / "security" / "dependency_scan.py"
        if not scan_script.exists():
            return {"skipped": "dependency_scan.py not present"}
        result = self._run_cmd([sys.executable, str(scan_script), "--repo", str(self.repo_root), "--output", str(RESULTS_DIR / "depscan")], timeout=600)
        return {"exit_code": result.returncode, "output": result.stdout[-500:]}

    def _phase_gitleaks(self) -> Dict:
        """Scan the checkout for secrets with the same pinned gitleaks and reviewed exclusions as the release gate."""
        args = ["detect", "--redact", "--gitleaks-ignore-path"]
        if shutil.which("gitleaks"):
            cmd = ["gitleaks", *args, ".gitleaksignore", "--source", "."]
        elif shutil.which("docker"):
            cmd = [
                "docker", "run", "--rm", "-v", f"{self.repo_root}:/repo:ro", GITLEAKS_IMAGE,
                *args, "/repo/.gitleaksignore", "--source", "/repo",
            ]
        else:
            raise RuntimeError("gitleaks is not installed and docker is unavailable")
        result = self._run_cmd(cmd, timeout=300)
        output = (result.stdout + result.stderr)[-300:]
        if result.returncode != 0:
            raise RuntimeError(f"gitleaks reported findings or failed: {output}")
        return {"status": "clean"}

    def _phase_coverage(self) -> Dict:
        result = self._run_cmd(
            [sys.executable, "-m", "pytest", "tests", "-q", "--tb=no", "--cov=kubecost_engine", "--cov-report=term", "--cov-fail-under=0"],
            cwd=self.repo_root / "engine",
            timeout=900,
        )
        coverage_line = ""
        for line in result.stdout.splitlines():
            if "TOTAL" in line:
                coverage_line = line
                break
        return {"coverage_line": coverage_line or "not available"}

    def _phase_docs_freshness(self) -> Dict:
        docs_dir = self.repo_root / "docs"
        stale = []
        threshold_days = 60
        now = time.time()
        for doc in docs_dir.glob("*.md"):
            if now - doc.stat().st_mtime > threshold_days * 86400:
                stale.append(doc.name)
        return {"stale_docs": stale[:10], "count": len(stale)}

    def _prune_old_results(self, keep: int = 42) -> None:
        files = sorted(RESULTS_DIR.glob("loop_*.json"))
        for old in files[:-keep]:
            try:
                old.unlink()
            except OSError:
                pass


def install_scheduled_task() -> None:
    """Install GitHub Actions scheduled workflow for 4-hour loop."""
    workflow = """name: MVP Improvement Loop

on:
  schedule:
    - cron: '0 */4 * * *'  # Every 4 hours
  workflow_dispatch: {}

permissions:
  contents: read

jobs:
  loop:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with: {python-version: "3.12"}
      - uses: actions/setup-go@v6
        with: {go-version-file: operator/go.mod}
      - run: pip install -e 'engine[dev,runtime]'
      - name: Run MVP loop
        run: python cron/mvp_loop.py
      - uses: actions/upload-artifact@v7
        if: always()
        with:
          name: mvp-loop-results
          path: .local-validation/mvp-loop/*.json
"""
    workflow_dir = REPO_ROOT / ".github" / "workflows"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    workflow_file = workflow_dir / "mvp-loop.yml"
    workflow_file.write_text(workflow)
    print(f"Installed scheduled workflow: {workflow_file}")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="MVP Improvement Loop")
    parser.add_argument("--install", action="store_true", help="Install GitHub Actions scheduled workflow")
    args = parser.parse_args()

    if args.install:
        install_scheduled_task()
        return

    loop = MVPLoop()
    summary = loop.run()

    if not summary["success"]:
        sys.exit(1)


if __name__ == "__main__":
    main()