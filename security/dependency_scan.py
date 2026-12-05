"""Dependency vulnerability scanning for continuous security.

Integrates govulncheck (Go), pip-audit (Python), osv-scanner (multi-ecosystem).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class Vulnerability:
    tool: str
    package: str
    version: str
    vulnerability_id: str
    severity: str
    description: str
    fixed_version: str = ""
    cve: str = ""
    cvss_score: float = 0.0


class DependencyScanner:
    """Scans project dependencies for known vulnerabilities."""

    def __init__(self, repo_root: str = ".", output_dir: str = "/tmp/depscan"):
        self.repo_root = Path(repo_root)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def run_all(self) -> Dict[str, Any]:
        """Run all available dependency scanners."""
        print("=" * 60)
        print("Dependency Vulnerability Scanner")
        print("=" * 60)

        all_vulns: List[Vulnerability] = []
        tool_results: Dict[str, Any] = {}

        for tool_name, runner in [
            ("govulncheck", self._run_govulncheck),
            ("pip-audit", self._run_pip_audit),
            ("osv-scanner", self._run_osv_scanner),
        ]:
            if not self._is_tool_available(tool_name):
                print(f"Skipping {tool_name}: not installed")
                continue

            print(f"\nRunning {tool_name}...")
            vulns = runner()
            tool_results[tool_name] = len(vulns)
            all_vulns.extend(vulns)

        severity_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for v in all_vulns:
            severity_counts[v.severity] = severity_counts.get(v.severity, 0) + 1

        # Save results
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"depscan_{timestamp}.json"
        with open(output_file, "w") as f:
            json.dump({
                "timestamp": datetime.utcnow().isoformat(),
                "total": len(all_vulns),
                "by_severity": severity_counts,
                "by_tool": tool_results,
                "vulnerabilities": [v.__dict__ for v in all_vulns],
            }, f, indent=2)

        summary = {
            "timestamp": datetime.utcnow().isoformat(),
            "total": len(all_vulns),
            "by_severity": severity_counts,
            "by_tool": tool_results,
            "output": str(output_file),
        }

        print(f"\nDependency scan complete: {len(all_vulns)} vulnerabilities")
        print(f"Results: {output_file}")

        return summary

    def _is_tool_available(self, command: str) -> bool:
        try:
            subprocess.run([command, "--version"], capture_output=True, check=True, timeout=10)
            return True
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
            return False

    def _run_govulncheck(self) -> List[Vulnerability]:
        """Run govulncheck on Go module."""
        vulns: List[Vulnerability] = []
        go_mod = self.repo_root / "operator" / "go.mod"
        if not go_mod.exists():
            return vulns

        try:
            result = subprocess.run(
                ["govulncheck", "-json", "./..."],
                cwd=str(self.repo_root / "operator"),
                capture_output=True, text=True, timeout=300
            )

            for line in result.stdout.strip().splitlines():
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue

                vuln = entry.get("osv") or {}
                finding = entry.get("finding")
                if finding and vuln:
                    severity = "high"
                    for sev in vuln.get("severity", []):
                        if sev.get("type") == "CVSS_V3":
                            score = sev.get("score", "")
                            if "9." in score or "10" in score:
                                severity = "critical"
                            elif "7." in score:
                                severity = "high"
                            elif "4." in score:
                                severity = "medium"
                            else:
                                severity = "low"

                    vulns.append(Vulnerability(
                        tool="govulncheck",
                        package=finding.get("trace", [{}])[0].get("module", "") if finding.get("trace") else "",
                        version=finding.get("trace", [{}])[0].get("version", "") if finding.get("trace") else "",
                        vulnerability_id=vuln.get("id", ""),
                        severity=severity,
                        description=(vuln.get("summary") or "")[:200],
                        fixed_version=(finding.get("fixed_version") or ""),
                        cve=next((a for a in vuln.get("aliases", []) if a.startswith("CVE-")), ""),
                    ))
        except (subprocess.TimeoutExpired, FileNotFoundError, subprocess.CalledProcessError):
            pass

        return vulns

    def _run_pip_audit(self) -> List[Vulnerability]:
        """Run pip-audit on Python dependencies."""
        vulns: List[Vulnerability] = []
        pyproject = self.repo_root / "engine" / "pyproject.toml"
        if not pyproject.exists():
            return vulns

        try:
            result = subprocess.run(
                ["pip-audit", "--format=json", "--skip-editable"],
                cwd=str(self.repo_root / "engine"),
                capture_output=True, text=True, timeout=300
            )

            data = json.loads(result.stdout)
            for dep_name, dep_vulns in data.items():
                if not isinstance(dep_vulns, list):
                    continue
                for v in dep_vulns:
                    fix = v.get("fix_versions", [""])[0] if v.get("fix_versions") else ""
                    vulns.append(Vulnerability(
                        tool="pip-audit",
                        package=dep_name,
                        version=v.get("version", ""),
                        vulnerability_id=v.get("id", ""),
                        severity="high",
                        description=(v.get("description") or "")[:200],
                        fixed_version=fix,
                        cve=next((a for a in v.get("aliases", []) if a.startswith("CVE-")), ""),
                    ))
        except (subprocess.TimeoutExpired, FileNotFoundError, subprocess.CalledProcessError, json.JSONDecodeError):
            pass

        return vulns

    def _run_osv_scanner(self) -> List[Vulnerability]:
        """Run osv-scanner over the repo."""
        vulns: List[Vulnerability] = []

        try:
            result = subprocess.run(
                ["osv-scanner", "--format=json", "--recursive", str(self.repo_root)],
                capture_output=True, text=True, timeout=300
            )
            # osv-scanner exits 1 when it finds vulnerabilities
            if not result.stdout.strip():
                return vulns

            data = json.loads(result.stdout)
            for res in data.get("results", []):
                for pkg in res.get("packages", []):
                    source = pkg.get("package", {})
                    for v in pkg.get("vulnerabilities", []):
                        vulns.append(Vulnerability(
                            tool="osv-scanner",
                            package=source.get("name", ""),
                            version=source.get("version", ""),
                            vulnerability_id=v.get("id", ""),
                            severity="medium",
                            description=(v.get("summary") or "")[:200],
                            cve=next((a for a in v.get("aliases", []) if a.startswith("CVE-")), ""),
                        ))
        except (subprocess.TimeoutExpired, FileNotFoundError, subprocess.CalledProcessError, json.JSONDecodeError):
            pass

        return vulns


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Dependency Vulnerability Scanner")
    parser.add_argument("--repo", default=".", help="Repository root")
    parser.add_argument("--output", default="/tmp/depscan")
    parser.add_argument("--fail-on-high", action="store_true", help="Exit 1 on high/critical")
    args = parser.parse_args()

    scanner = DependencyScanner(args.repo, args.output)
    summary = scanner.run_all()

    if args.fail_on_high and (summary["by_severity"].get("critical", 0) > 0 or summary["by_severity"].get("high", 0) > 0):
        sys.exit(1)


if __name__ == "__main__":
    main()