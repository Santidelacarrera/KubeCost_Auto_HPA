#!/usr/bin/env python3
"""Command-line interface for KubeCost Auto-HPA."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from kubecost_auto_hpa import __version__
from kubecost_auto_hpa.config import load_config
from kubecost_auto_hpa.roi_reporter import PilotMetrics, generate_pilot_report
from kubecost_auto_hpa.scaler import HPAHandler


def cmd_version(args: argparse.Namespace) -> int:  # noqa: ARG001 (uniform handler signature)
    """Print version information."""
    print(f"kubecost-auto-hpa {__version__}")
    return 0


def _to_yaml(data: dict[str, Any], indent: int = 0) -> str:
    """Render a small dict of scalars and nested dicts as YAML (no dependency)."""
    lines = []
    pad = "  " * indent
    for key, value in data.items():
        if isinstance(value, dict):
            lines.append(f"{pad}{key}:")
            lines.append(_to_yaml(value, indent + 1))
        else:
            lines.append(f"{pad}{key}: {json.dumps(value)}")
    return "\n".join(lines)


def cmd_run(args: argparse.Namespace) -> int:
    """Print the effective mode and guardrails.

    Skeleton: it loads and validates the configuration and makes no
    Kubernetes, Prometheus or cost API calls, so it never changes a cluster.
    """
    try:
        config = load_config()
    except ValueError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 1

    scaler = HPAHandler(
        dry_run=args.dry_run if args.dry_run is not None else config.dry_run,
        min_replicas=config.min_replicas,
        max_replicas=config.max_replicas,
    )
    mode = "dry-run" if scaler.dry_run else "apply"
    summary = {
        "mode": mode,
        "config": {
            "min_replicas": config.min_replicas,
            "max_replicas": config.max_replicas,
            "cooldown_seconds": config.cooldown_seconds,
        },
        "warning": (
            "Skeleton: no Kubernetes, Prometheus or cost API was called; "
            "nothing was evaluated or changed."
        ),
    }

    # json and yaml print only the document, so the output can be piped into
    # a parser; table is the human-readable form.
    if args.output_format == "json":
        print(json.dumps(summary))
    elif args.output_format == "yaml":
        print(_to_yaml(summary))
    else:
        print(f"KubeCost Auto-HPA v{__version__}")
        print(f"Mode: {mode}")
        print(f"Guardrails: min={config.min_replicas}, max={config.max_replicas}, cooldown={config.cooldown_seconds}s")
        print(f"Warning: {summary['warning']}")

    return 0


def cmd_validate_config(args: argparse.Namespace) -> int:  # noqa: ARG001 (uniform handler signature)
    """Validate the configuration."""
    try:
        config = load_config()
        print("Configuration valid:")
        print(f"  DRY_RUN={config.dry_run}")
        print(f"  MIN_REPLICAS={config.min_replicas}")
        print(f"  MAX_REPLICAS={config.max_replicas}")
        print(f"  COOLDOWN_SECONDS={config.cooldown_seconds}")
        print(f"  WINDOW_MINUTES={config.window_minutes}")
        return 0
    except ValueError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 1


def _sample_metrics(days: int) -> PilotMetrics:
    """Illustrative figures for a report preview; labelled as sample data."""
    end_date = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=days)
    return PilotMetrics(
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
        total_evaluations=100,
        scale_up_count=12,
        scale_down_count=8,
        scale_up_savings_hourly=45.50,
        scale_down_savings_hourly=23.30,
        estimated_monthly_savings_usd=525.00,
        dry_run_only=True,
        namespaces_observed=["default", "production", "staging"],
        workloads_evaluated=24,
        sample_data=True,
    )


def cmd_pilot_report(args: argparse.Namespace) -> int:
    """Generate the pilot ROI report from measured metrics, or a labelled sample."""
    if args.days < 1:
        print("--days must be >= 1", file=sys.stderr)
        return 1

    if args.metrics_file:
        try:
            with Path(args.metrics_file).open(encoding="utf-8") as stream:
                metrics = PilotMetrics.from_dict(json.load(stream))
        except (OSError, ValueError, TypeError) as e:
            print(f"Cannot read pilot metrics from {args.metrics_file}: {e}", file=sys.stderr)
            return 1
    else:
        print(
            "No --metrics-file given: rendering a SAMPLE report with illustrative "
            "figures, not measurements from your cluster.",
            file=sys.stderr,
        )
        metrics = _sample_metrics(args.days)

    report: str = generate_pilot_report(
        metrics=metrics,
        output_format=args.format,
        anonymize=args.anonymize,
        output_path=args.output,
    )

    if not args.output:
        print(report)

    return 0


def main(argv: list[str] | None = None) -> int:
    """Main entry point for the CLI."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    parser = argparse.ArgumentParser(
        prog="kubecost-auto-hpa",
        description="Cost-aware horizontal pod autoscaling for Kubernetes",
    )

    parser.add_argument(
        "--version",
        action="store_true",
        help="Print version and exit",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # Run command
    run_parser = subparsers.add_parser(
        "run",
        help="Print the effective mode and guardrails (skeleton: no cluster or API calls)",
        description=(
            "Skeleton command: loads and validates the configuration from the "
            "environment and prints the mode and guardrails it would use. It makes "
            "no Kubernetes, Prometheus or cost API calls and changes nothing. "
            "Rightsizing on a real cluster is the Go `rightsize` CLI (docs/INSTALL.md)."
        ),
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help=(
            "Force dry-run on, whatever DRY_RUN says (DRY_RUN defaults to true). "
            "There is no --dry-run=false: set DRY_RUN=false instead"
        ),
    )
    run_parser.add_argument(
        "--output-format",
        choices=["json", "yaml", "table"],
        default="json",
        help="Output format",
    )
    run_parser.set_defaults(func=cmd_run)

    # Validate-config command
    validate_parser = subparsers.add_parser(
        "validate-config",
        help="Validate the configuration read from environment variables",
        description=(
            "Reads DRY_RUN, MIN_REPLICAS, MAX_REPLICAS, COOLDOWN_SECONDS, "
            "WINDOW_MINUTES and the other variables in docs/OSS_README.md, prints "
            "the main values and exits 1 with the reason if any is invalid."
        ),
    )
    validate_parser.set_defaults(func=cmd_validate_config)

    # Pilot-report command
    pilot_parser = subparsers.add_parser(
        "pilot-report",
        help="Render a pilot ROI report from measured metrics (--metrics-file), or a labelled sample",
    )
    pilot_parser.add_argument(
        "--metrics-file",
        type=str,
        default=None,
        help=(
            "JSON file with the measured pilot metrics (PilotMetrics fields). "
            "Without it a clearly labelled SAMPLE report is rendered."
        ),
    )
    pilot_parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Pilot period length for the SAMPLE report (default: 14)",
    )
    pilot_parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output file path (.md or .json)",
    )
    pilot_parser.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format",
    )
    pilot_parser.add_argument(
        "--anonymize",
        action="store_true",
        help="Sanitize internal names, URLs, IPs in output",
    )
    pilot_parser.set_defaults(func=cmd_pilot_report)

    args = parser.parse_args(argv)

    if args.version:
        return cmd_version(args)

    if args.command is None:
        parser.print_help()
        return 0

    rc: int = args.func(args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
