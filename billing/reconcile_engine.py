"""Billing reconciliation engine for KubeCost Auto-HPA.

Reconciles estimated savings with actual billing data (GCP FOCUS, Azure FOCUS).
Handles currency conversion, tax separation, credits, purchases, and commitments.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class ReconciliationResult:
    """Result of a reconciliation run."""
    period_start: datetime
    period_end: datetime
    currency: str
    estimated_savings: Decimal
    billed_savings: Decimal
    reconciled_savings: Decimal
    match_status: str
    discrepancy_usd: Decimal
    discrepancy_percentage: Decimal
    tax_amount: Decimal
    credits_amount: Decimal
    commitments_savings: Decimal
    purchase_adjustments: Decimal
    details: Dict = field(default_factory=dict)
    match_tolerance_usd: Decimal = Decimal("0.01")


class ReconciliationEngine:
    """Core reconciliation engine for billing data."""

    def __init__(
        self,
        match_tolerance_usd: Decimal = Decimal("0.01"),
        default_currency: str = "USD",
    ):
        self.match_tolerance = match_tolerance_usd
        self.default_currency = default_currency
        self.fx_rates: Dict[str, Decimal] = {}

    def set_fx_rate(self, from_currency: str, to_currency: str, rate: Decimal) -> None:
        self.fx_rates[f"{from_currency}->{to_currency}"] = rate

    def convert_currency(self, amount: Decimal, from_currency: str, to_currency: str) -> Decimal:
        if from_currency == to_currency:
            return amount
        key = f"{from_currency}->{to_currency}"
        reverse_key = f"{to_currency}->{from_currency}"
        if key in self.fx_rates:
            return (amount * self.fx_rates[key]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if reverse_key in self.fx_rates:
            return (amount / self.fx_rates[reverse_key]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return amount

    def reconcile(
        self,
        estimated_rows: List[Dict],
        billed_rows: List[Dict],
        period_start: datetime,
        period_end: datetime,
        target_currency: str = "USD",
    ) -> ReconciliationResult:
        estimated_savings = self._aggregate_estimated(estimated_rows, "USD")
        billed_data = self._aggregate_billed(billed_rows, "USD")
        reconciled = self._calculate_reconciled_savings(billed_data)
        discrepancy = abs(estimated_savings - reconciled)
        match_status = self._determine_match_status(estimated_savings, reconciled, self.match_tolerance)

        return ReconciliationResult(
            period_start=period_start,
            period_end=period_end,
            currency="USD",
            estimated_savings=estimated_savings,
            billed_savings=billed_data["total_billed_savings"],
            reconciled_savings=reconciled,
            match_status=match_status,
            discrepancy_usd=abs(estimated_savings - reconciled),
            discrepancy_percentage=self._safe_percentage(abs(estimated_savings - reconciled), estimated_savings),
            tax_amount=billed_data["tax_amount"],
            credits_amount=billed_data["credits_amount"],
            commitments_savings=billed_data["commitments_savings"],
            purchase_adjustments=billed_data["purchase_adjustments"],
            details={
                "billed_breakdown": billed_data,
                "estimated_breakdown": {
                    "total_estimated_savings": str(estimated_savings),
                    "by_service": self._group_by_service(estimated_rows, "USD"),
                },
            },
            match_tolerance_usd=self.match_tolerance,
        )

    def _aggregate_estimated(self, rows: List[Dict], target_currency: str) -> Decimal:
        total = Decimal("0")
        for row in rows:
            savings = row.get("estimated_savings_usd") or row.get("projected_savings_usd") or 0
            amount = Decimal(str(savings))
            total += amount
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def _aggregate_billed(self, rows: List[Dict], target_currency: str) -> Dict:
        total_billed = Decimal("0")
        tax_amount = Decimal("0")
        credits_amount = Decimal("0")
        commitments_savings = Decimal("0")
        purchase_adjustments = Decimal("0")

        for row in rows:
            charge_category = str(row.get("charge_category", "")).lower()
            cost = Decimal(str(row.get("billed_cost", 0) or 0))
            cost_usd = cost

            if "tax" in str(row.get("charge_category", "")).lower():
                tax_amount += cost_usd
            elif "credit" in str(row.get("charge_category", "")).lower():
                credits_amount += abs(cost_usd)
            elif "commitment" in str(row.get("charge_category", "")).lower() or "purchase" in str(row.get("charge_category", "")).lower():
                if cost_usd < 0:
                    commitments_savings += abs(cost_usd)
                else:
                    purchase_adjustments += cost_usd
            else:
                total_billed += cost_usd

        return {
            "total_billed": total_billed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "tax_amount": tax_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "credits_amount": credits_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "commitments_savings": commitments_savings.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "purchase_adjustments": purchase_adjustments.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "total_billed_savings": (
                total_billed + commitments_savings - credits_amount
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        }

    def _calculate_reconciled_savings(self, billed_data: Dict) -> Decimal:
        return billed_data["total_billed_savings"]

    def _determine_match_status(
        self,
        estimated: Decimal,
        reconciled: Decimal,
        tolerance: Decimal,
    ) -> str:
        diff = abs(estimated - reconciled)
        if diff <= tolerance:
            return "matched"
        elif diff <= estimated * Decimal("0.1"):
            return "partial"
        return "mismatched"

    def _safe_percentage(self, diff: Decimal, base: Decimal) -> Decimal:
        if base == 0:
            return Decimal("0")
        return (diff / base * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def _group_by_service(self, rows: List[Dict], target_currency: str) -> Dict:
        by_service = {}
        for row in rows:
            service = row.get("service_name", "Unknown")
            savings = Decimal(str(row.get("estimated_savings_usd", 0) or 0))
            by_service[service] = by_service.get(service, Decimal("0")) + savings
        return {k: str(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) for k, v in by_service.items()}

    def export_result(self, result: Any, output_path: str) -> str:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        data = {
            "period_start": result.period_start.isoformat(),
            "period_end": result.period_end.isoformat(),
            "currency": result.currency,
            "estimated_savings": str(result.estimated_savings),
            "billed_savings": str(result.billed_savings),
            "reconciled_savings": str(result.reconciled_savings),
            "match_status": result.match_status,
            "discrepancy_usd": str(result.discrepancy_usd),
            "discrepancy_percentage": str(result.discrepancy_percentage),
            "tax_amount": str(result.tax_amount),
            "credits_amount": str(result.credits_amount),
            "commitments_savings": str(result.commitments_savings),
            "purchase_adjustments": str(result.purchase_adjustments),
            "details": result.details,
            "match_tolerance_usd": str(result.match_tolerance_usd),
        }

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w") as f:
            json.dump(data, f, indent=2, default=str)

        return str(Path(output_path).absolute())


def reconcile_from_clients(
    gcp_client: Any = None,
    azure_client: Any = None,
    estimated_rows: List[Dict] = None,
    period_start: datetime = None,
    period_end: datetime = None,
    target_currency: str = "USD",
) -> ReconciliationResult:
    engine = ReconciliationEngine()
    billed_rows = []
    if gcp_client:
        billed_rows.extend(gcp_client.fetch_billing_data(period_start, period_end))
    if azure_client:
        billed_rows.extend(azure_client.fetch_latest_export())
    return engine.reconcile(
        estimated_rows=estimated_rows or [],
        billed_rows=billed_rows,
        period_start=period_start or datetime.utcnow() - timedelta(days=30),
        period_end=period_end or datetime.utcnow(),
    )


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Billing Reconciliation Engine")
    parser.add_argument("--estimated", help="Estimated savings JSON file")
    parser.add_argument("--billed", help="Billed costs JSON file")
    parser.add_argument("--start-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--output", help="Output JSON file")
    parser.add_argument("--tolerance", type=float, default=0.01)

    args = parser.parse_args()

    estimated_rows = []
    billed_rows = []

    if args.estimated:
        with open(args.estimated) as f:
            estimated_rows = json.load(f)

    if args.billed:
        with open(args.billed) as f:
            billed_rows = json.load(f)

    engine = ReconciliationEngine(match_tolerance_usd=Decimal(str(args.tolerance)))
    start = datetime.fromisoformat(args.start_date)
    end = datetime.fromisoformat(args.end_date)

    result = engine.reconcile(
        estimated_rows=estimated_rows,
        billed_rows=billed_rows,
        period_start=start,
        period_end=end,
    )

    if args.output:
        engine.export_result(result, args.output)
        print(f"Reconciliation result saved: {args.output}")
    else:
        print(f"Match Status: {result.match_status}")
        print(f"Estimated: ${result.estimated_savings}")
        print(f"Reconciled: ${result.reconciled_savings}")
        print(f"Discrepancy: ${result.discrepancy_usd} ({result.discrepancy_percentage}%)")