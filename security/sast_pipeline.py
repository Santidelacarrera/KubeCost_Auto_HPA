"""SAST pipeline integration for continuous security scanning.

Integrates Bandit (Python), Semgrep (multi-language), gosec (Go) with SARIF output.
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
class SASTFinding:
    tool: str
    rule_id: str
    severity: str
    message: str
    file_path: str
    line: int
    column: int = 0
    code_snippet: str = ""
    cwe: str = ""


class SASTPipeline:
    """Orchestrates multiple SAST tools and produces unified SARIF output."""

    TOOLS = {
        "bandit": {
            "languages": ["python"],
            "command": ["bandit", "-r", ".", "-f", "json", "-ll"],
            "severity_map": {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"},
        },
        "semgrep": {
            "languages": ["python", "go", "javascript", "typescript", "yaml", "dockerfile"],
            "command": ["semgrep", "--config=auto", "--json", "."],
            "severity_map": {"ERROR": "high", "WARNING": "medium", "INFO": "low"},
        },
        "gosec": {
            "languages": ["go"],
            "command": ["gosec", "-fmt=json", "./..."],
            "severity_map": {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"},
        },
    }

    def __init__(self, repo_root: str = ".", output_dir: str = "/tmp/sast"):
        self.repo_root = Path(repo_root)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def run_all(self) -> Dict[str, Any]:
        print("=" * 60)
        print("SAST Pipeline")
        print("=" * 60)

        all_findings = []
        tool_results = {}

        for tool_name, config in self.TOOLS.items():
            if not self._is_tool_available(config["command"][0]):
                print(f"Skipping {tool_name}: not installed")
                continue

            print(f"\nRunning {tool_name}...")
            findings = self._run_tool(tool_name, config)
            tool_results[tool_name] = {
                "findings_count": len(findings),
                "findings": [f.__dict__ for f in findings],
            }
            all_findings.extend(findings)

        sarif = self._generate_sarif(all_findings)
        sarif_file = self.output_dir / f"sast_results_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.sarif"
        with open(sarif_file, "w") as f:
            json.dump(sarif, f, indent=2)

        severity_counts = {"high": 0, "medium": 0, "low": 0}
        for f in all_findings:
            severity_counts[f.severity] += 1

        summary = {
            "timestamp": datetime.utcnow().isoformat(),
            "total_findings": len(all_findings),
            "by_severity": severity_counts,
            "by_tool": {k: v["findings_count"] for k, v in tool_results.items()},
            "sarif_file": str(sarif_file),
        }

        print(f"\nSAST Complete: {len(all_findings)} findings (H:{severity_counts['high']} M:{severity_counts['medium']} L:{severity_counts['low']})")
        print(f"SARIF output: {sarif_file}")

        return summary

    def _is_tool_available(self, command: str) -> bool:
        try:
            subprocess.run([command, "--version"], capture_output=True, check=True)
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            return False

    def _run_tool(self, tool_name: str, config: Dict) -> List[SASTFinding]:
        findings = []

        try:
            if tool_name == "bandit":
                cmd = config["command"] + [str(self.repo_root)]
            elif tool_name == "semgrep":
                cmd = config["command"]
            elif tool_name == "gosec":
                cmd = config["command"]
            else:
                return []

            result = subprocess.run(
                cmd,
                cwd=self.repo_root,
                capture_output=True,
                text=True,
                timeout=300,
            )

            if result.returncode not in (0, 1):
                print(f"  Warning: {tool_name} exited with code {result.returncode}")

            findings = self._parse_output(tool_name, result.stdout)

        except subprocess.TimeoutExpired:
            print(f"  {tool_name}: Timeout")
        except Exception as e:
            print(f"  {tool_name} error: {e}")

        return findings

    def _parse_output(self, tool_name: str, output: str) -> List[SASTFinding]:
        findings = []

        try:
            data = json.loads(output)

            if tool_name == "bandit":
                for result in data.get("results", []):
                    findings.append(SASTFinding(
                        tool="bandit",
                        rule_id=result.get("test_id", ""),
                        severity=self.TOOLS["bandit"]["severity_map"].get(result.get("issue_severity", "").upper(), "low"),
                        message=result.get("issue_text", ""),
                        file_path=result.get("filename", ""),
                        line=result.get("line_number", 0),
                        column=result.get("col_offset", 0),
                        code_snippet=result.get("code", ""),
                        cwe=result.get("cwe", {}).get("id", "") if isinstance(result.get("cwe"), dict) else "",
                    ))

            elif tool_name == "semgrep":
                for result in data.get("results", []):
                    extra = result.get("extra", {})
                    findings.append(SASTFinding(
                        tool="semgrep",
                        rule_id=result.get("check_id", ""),
                        severity=self.TOOLS["semgrep"]["severity_map"].get(extra.get("severity", "").upper(), "low"),
                        message=extra.get("message", ""),
                        file_path=result.get("path", ""),
                        line=result.get("start", {}).get("line", 0),
                        column=result.get("start", {}).get("col", 0),
                        code_snippet=extra.get("lines", "")[:200],
                        cwe=extra.get("metadata", {}).get("cwe", "") if isinstance(extra.get("metadata"), dict) else "",
                    ))

            elif tool_name == "gosec":
                for result in data.get("Issues", []):
                    findings.append(SASTFinding(
                        tool="gosec",
                        rule_id=result.get("rule_id", ""),
                        severity=self.TOOLS["gosec"]["severity_map"].get(result.get("severity", "").upper(), "low"),
                        message=result.get("details", ""),
                        file_path=result.get("file", ""),
                        line=result.get("line", 0),
                        code_snippet=result.get("code", "")[:200],
                        cwe=result.get("cwe", ""),
                    ))

        except json.JSONDecodeError:
            pass

        return findings

    def _generate_sarif(self, findings: List[SASTFinding]) -> Dict:
        rules = {}
        results = []

        for f in findings:
            rule_key = f"{f.tool}/{f.rule_id}"
            if rule_key not in rules:
                rules[rule_key] = {
                    "id": rule_key,
                    "name": f.rule_id,
                    "shortDescription": {"text": f.message[:100]},
                    "fullDescription": {"text": f.message},
                    "defaultConfiguration": {"level": f.severity},
                    "properties": {
                        "tool": f.tool,
                        "cwe": f.cwe,
                    },
                }

            results.append({
                "ruleId": rule_key,
                "level": f.severity,
                "message": {"text": f.message},
                "locations": [{
                    "physicalLocation": {
                        "artifactLocation": {"uri": f.file_path},
                        "region": {
                            "startLine": f.line,
                            "startColumn": f.column,
                        },
                    },
                }],
                "partialFingerprints": {
                    "primaryLocationLineHash": f"{f.file_path}:{f.line}",
                },
            })

        return {
            "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "version": "2.1.0",
            "runs": [{
                "tool": {
                    "driver": {
                        "name": "KubeCost Auto-HPA SAST Pipeline",
                        "version": "1.0.0",
                        "informationUri": "https://github.com/Santidelacarrera/KubeCost_Auto_HPA",
                        "rules": list(rules.values()),
                    },
                },
                "results": results,
                "columnKind": "utf16CodeUnits",
            }],
        }


def main():
    import argparse
    parser = argparse.ArgumentParser(description="SAST Pipeline")
    parser.add_argument("--repo", default=".", help="Repository root")
    parser.add_argument("--output", default="/tmp/sast")
    parser.add_argument("--tools", nargs="+", choices=["bandit", "semgrep", "gosec"], help="Tools to run")
    args = parser.parse_args()

    pipeline = SASTPipeline(args.repo, args.output)
    result = pipeline.run_all()

    if summary := result.get("by_severity", {}):
        if summary.get("high", 0) > 0:
            sys.exit(1)


if __name__ == "__main__":
    main()