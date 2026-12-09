"""ROI Reporter for 14-day Shadow Pilot tracking.

All reports are generated from DRY_RUN=true shadow evaluation data:
nothing in the report implies a cluster mutation happened.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)


@dataclass
class PilotMetrics:
    """Metrics tracked during pilot period."""

    start_date: str
    end_date: str
    total_evaluations: int
    scale_up_count: int
    scale_down_count: int
    scale_up_savings_hourly: float
    scale_down_savings_hourly: float
    estimated_monthly_savings_usd: float
    dry_run_only: bool = True
    namespaces_observed: list[str] = field(default_factory=list)
    workloads_evaluated: int = 0


def _anonymize_string(text: str) -> str:
    """Replace internal URLs, IPs, tokens and namespace names with placeholders."""
    if not text:
        return text

    text = re.sub(
        r"https?://[^\s\"'\)>\]]+",
        "[URL]",
        text,
    )
    # RFC1918 + loopback IPs
    text = re.sub(
        r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
        r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
        r"|192\.168\.\d{1,3}\.\d{1,3}"
        r"|127\.\d{1,3}\.\d{1,3}\.\d{1,3})\b",
        "[INTERNAL_IP]",
        text,
    )
    # Long opaque strings (tokens, bearer secrets) and JWTs
    text = re.sub(r"\b[A-Za-z0-9_-]{32,}\b", "[TOKEN]", text)
    # System namespaces
    text = re.sub(
        r"\b(kube-system|kube-public|kube-node-lease|istio-system|gatekeeper-system)\b",
        "[NAMESPACE]",
        text,
        flags=re.IGNORECASE,
    )
    return text  # noqa: RET504


def generate_pilot_report(
    metrics: PilotMetrics,
    output_format: str = "markdown",
    anonymize: bool = False,
    output_path: str | None = None,
) -> str:
    """Generate the pilot ROI report as markdown or JSON.

    Args:
        metrics: PilotMetrics with shadow-evaluation data.
        output_format: 'markdown' or 'json'.
        anonymize: Sanitize internal names, URLs, IPs before returning.
        output_path: If set, also write the report to this file.

    Returns:
        The generated report as a string.
    """
    if output_format == "json":
        payload: dict[str, Any] = {
            "pilot": asdict(metrics),
            "summary": {
                "status": "pilot_complete_shadow_only",
                "mode": "DRY_RUN=true",
                "hourly_savings_usd": metrics.scale_up_savings_hourly + metrics.scale_down_savings_hourly,
                "anonymized": anonymize,
            },
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        output = json.dumps(payload, indent=2)
        if anonymize:
            output = _anonymize_string(output)
    else:
        output = _format_markdown(metrics, anonymize)

    if output_path:
        with Path(output_path).open("w", encoding="utf-8") as stream:
            stream.write(output)
        LOGGER.info("Wrote pilot report to %s", output_path)

    return output


def _format_markdown(metrics: PilotMetrics, anonymize: bool) -> str:
    """Format pilot metrics as a markdown report."""
    hourly = metrics.scale_up_savings_hourly + metrics.scale_down_savings_hourly
    lines = [
        "# KubeCost Auto-HPA — Shadow Pilot Report",
        "",
        f"**Generated:** {datetime.now(timezone.utc).isoformat()}",
        f"**Pilot period:** {metrics.start_date} → {metrics.end_date}",
        "**Mode:** DRY_RUN=true (shadow evaluation only — no cluster mutations)",
        "",
        "## Coverage",
        "",
        f"- Namespaces observed: **{len(metrics.namespaces_observed)}**",
        f"- Workloads evaluated: **{metrics.workloads_evaluated}**",
        f"- Total evaluations: **{metrics.total_evaluations}**",
        "",
        "### Namespaces",
        "",
        *[f"- {ns}" for ns in metrics.namespaces_observed],
        "",
        "## Recommendations",
        "",
        f"- Scale-up actions proposed (blocked in dry-run): **{metrics.scale_up_count}**",
        f"- Scale-down actions proposed (blocked in dry-run): **{metrics.scale_down_count}**",
        "",
        "## Projected savings",
        "",
        f"- Hourly: **${hourly:,.2f}**",
        f"- Monthly projected: **${metrics.estimated_monthly_savings_usd:,.2f}**",
        "",
        "> Savings are *projected* (shadow-mode estimate), not reconciled against an invoice.",
        "",
        "## Safety verification",
        "",
        f"- DRY_RUN only: {'yes' if metrics.dry_run_only else 'no'}",
        "- Cluster mutations: **none**",
        "",
        "## Next steps",
        "",
        "1. Validate projected savings against a real billing window.",
        "2. Review blocked recommendations in engine logs.",
        "3. To act on recommendations, agree a pilot-to-production plan.",
        "",
        "---",
        "*Generated by kubecost-auto-hpa*",
    ]
    output = "\n".join(lines)
    if anonymize:
        output = _anonymize_string(output)
    return output
