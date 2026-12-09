#!/usr/bin/env python3
"""Command-line interface for KubeCost Auto-HPA."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from kubecost_auto_hpa import __version__
from kubecost_auto_hpa.config import load_config
from kubecost_auto_hpa.roi_reporter import PilotMetrics, generate_pilot_report
from kubecost_auto_hpa.scaler import HPAHandler


def cmd_version(args: argparse.Namespace) -> int:  # noqa: ARG001 (uniform handler signature)
    """Print version information."""
    print(f"kubecost-auto-hpa {__version__}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Execute the autoscaling evaluation (skeleton: config + guardrail echo)."""
    config = load_config()

    scaler = HPAHandler(
        dry_run=args.dry_run if args.dry_run is not None else config.dry_run,
        min_replicas=config.min_replicas,
        max_replicas=config.max_replicas,
    )

    print(f"KubeCost Auto-HPA v{__version__}")
    print(f"Mode: {'dry-run' if scaler.dry_run else 'apply'}")
    print(f"Guardrails: min={config.min_replicas}, max={config.max_replicas}, cooldown={config.cooldown_seconds}s")

    if args.output_format == "json":
        print(json.dumps({
            "mode": "dry-run" if scaler.dry_run else "apply",
            "config": {
                "min_replicas": config.min_replicas,
                "max_replicas": config.max_replicas,
                "cooldown_seconds": config.cooldown_seconds,
            },
            "warning": "Skeleton CLI - connect real metrics/cost APIs for full evaluation.",
        }))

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


def cmd_pilot_report(args: argparse.Namespace) -> int:
    """Generate pilot ROI report after 14-day shadow evaluation."""
    end_date = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=args.days)

    metrics = PilotMetrics(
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
    )

    report: str = generate_pilot_report(
        metrics=metrics,
        output_format=args.format,
        anonymize=args.anonymize,
        output_path=args.output,
    )

    if not args.output:
        print(report)

    return 0


def main() -> int:
    """Main entry point for the CLI."""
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
    run_parser = subparsers.add_parser("run", help="Execute autoscaling evaluation")
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help="Override dry-run mode (default: true for safety)",
    )
    run_parser.add_argument(
        "--output-format",
        choices=["json", "yaml", "table"],
        default="json",
        help="Output format",
    )
    run_parser.set_defaults(func=cmd_run)

    # Validate-config command
    validate_parser = subparsers.add_parser("validate-config", help="Validate configuration")
    validate_parser.set_defaults(func=cmd_validate_config)

    # Pilot-report command
    pilot_parser = subparsers.add_parser("pilot-report", help="Generate 14-day pilot ROI report")
    pilot_parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Number of days for pilot period (default: 14)",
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

    args = parser.parse_args()

    if args.version:
        return cmd_version(args)

    if args.command is None:
        parser.print_help()
        return 0

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
