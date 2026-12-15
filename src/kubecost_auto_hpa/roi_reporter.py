"""ROI Reporter for 14-day Shadow Pilot tracking.

Reports describe shadow (DRY_RUN=true) evaluation data unless
``PilotMetrics.dry_run_only`` is False, and say so. Reports built from the
CLI's built-in example figures carry ``sample_data=True`` and are labelled as
samples, so they can never be mistaken for measured results.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field, fields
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
    # True when the figures are illustrative placeholders, not measurements.
    sample_data: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PilotMetrics:
        """Build metrics from a JSON object, rejecting unknown or missing fields."""
        if not isinstance(data, dict):
            msg = "pilot metrics must be a JSON object"
            raise TypeError(msg)
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            msg = f"unknown pilot metrics field(s): {', '.join(unknown)}"
            raise ValueError(msg)
        return cls(**data)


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
                "status": _status(metrics),
                "mode": "DRY_RUN=true" if metrics.dry_run_only else "apply",
                "sample_data": metrics.sample_data,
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


SAMPLE_BANNER = (
    "> **SAMPLE DATA.** These figures are illustrative placeholders, not measured "
    "from any cluster. Pass `--metrics-file` with your shadow-evaluation results "
    "to produce a real report."
)


def _status(metrics: PilotMetrics) -> str:
    if metrics.sample_data:
        return "sample_not_measured"
    return "pilot_complete_shadow_only" if metrics.dry_run_only else "pilot_complete_applied"


def _format_markdown(metrics: PilotMetrics, anonymize: bool) -> str:
    """Format pilot metrics as a markdown report."""
    hourly = metrics.scale_up_savings_hourly + metrics.scale_down_savings_hourly
    shadow = metrics.dry_run_only
    proposed = "proposed (blocked in dry-run)" if shadow else "proposed"
    lines = [
        "# KubeCost Auto-HPA — Shadow Pilot Report",
        "",
        *([SAMPLE_BANNER, ""] if metrics.sample_data else []),
        f"**Generated:** {datetime.now(timezone.utc).isoformat()}",
        f"**Pilot period:** {metrics.start_date} → {metrics.end_date}",
        (
            "**Mode:** DRY_RUN=true (shadow evaluation only — no cluster mutations)"
            if shadow
            else "**Mode:** apply (changes may have been written to the cluster)"
        ),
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
        f"- Scale-up actions {proposed}: **{metrics.scale_up_count}**",
        f"- Scale-down actions {proposed}: **{metrics.scale_down_count}**",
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
        f"- DRY_RUN only: {'yes' if shadow else 'no'}",
        (
            "- Cluster mutations: **none**"
            if shadow
            else "- Cluster mutations: **possible**; check the operator's audit trail"
        ),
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
