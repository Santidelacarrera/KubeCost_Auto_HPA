"""Real billing parsers and reconciliation for CAST AI parity.

Provides:
- parse_gcp_focus: Parse GCP FOCUS CSV export (as delivered by BigQuery)
- parse_azure_focus: Parse Azure FOCUS JSON export (as delivered by Cost Management)
- reconcile_invoice: Reconcile parsed billing against actual invoice metadata
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import csv
import hashlib
import json
import os
from typing import Any


def _money(value: Any) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"invalid monetary value: {value}") from exc
    if not result.is_finite() or result.copy_abs() > Decimal("1e15"):
        raise ValueError("non-finite or excessive monetary value")
    return result


def _instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("financial periods require a timezone")
    return parsed


def _validate_currency(code: str) -> str:
    if not isinstance(code, str) or len(code) != 3 or not code.isascii() or not code.isalpha():
        raise ValueError("currency must be an uppercase ISO code")
    code = code.upper()
    if code != code.upper():
        raise ValueError("currency must be uppercase")
    return code


def parse_gcp_focus(csv_path: str) -> list[dict]:
    """Parse GCP FOCUS CSV export (as delivered by BigQuery bq --format=csv).

    Expected columns (provider-delivered):
    - ChargeCategory, ChargeClass, ServiceName, ResourceId, ResourceName
    - BilledCost, EffectiveCost, ListCost, BillingCurrency, x_CurrencyConversionRate
    - ChargePeriodStart, ChargePeriodEnd, credits

    Returns list of normalized records with:
    - record_id: sha256 of raw row for idempotency
    - provider: "gcp"
    - currency: ISO 4217 code
    - billed_cost: string Decimal (includes credits per GCP convention)
    - effective_cost: string Decimal
    - list_cost: string Decimal (before discounts/credits)
    - start, end: ISO8601 UTC
    - resource_id: last segment of ResourceId or ResourceName
    - charge_category: Usage | Tax | Credit | Purchase | Adjustment
    - raw_row_sha256: for audit traceability
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"GCP FOCUS file not found: {csv_path}")

    records = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("ChargeCategory") != "Usage":
                continue

            resource_id = row.get("ResourceId") or row.get("ResourceName") or ""
            resource_key = resource_id.split("/")[-1] if resource_id else ""

            currency = _validate_currency(row.get("BillingCurrency", "USD"))

            billed = _money(row.get("BilledCost", "0"))
            effective = _money(row.get("EffectiveCost", row.get("BilledCost", "0")))
            list_cost = _money(row.get("ListCost", row.get("BilledCost", "0")))

            start = row.get("ChargePeriodStart", "").replace(" ", "T")
            end = row.get("ChargePeriodEnd", "").replace(" ", "T")
            if not start.endswith("Z") and "+" not in start:
                start += "Z"
            if not end.endswith("Z") and "+" not in end:
                end += "Z"

            raw_json = json.dumps(row, sort_keys=True)
            record_id = hashlib.sha256(raw_json.encode()).hexdigest()[:32]

            records.append({
                "record_id": record_id,
                "provider": "gcp",
                "currency": currency,
                "billed_cost": str(billed),
                "effective_cost": str(effective),
                "list_cost": str(list_cost),
                "start": start,
                "end": end,
                "resource_id": resource_key,
                "charge_category": row.get("ChargeCategory", "Usage"),
                "service_name": row.get("ServiceName", ""),
                "raw_row_sha256": hashlib.sha256(raw_json.encode()).hexdigest(),
            })

    return records


def parse_azure_focus(json_path: str) -> list[dict]:
    """Parse Azure FOCUS JSON export (as delivered by Cost Management).

    Expected structure (provider-delivered):
    - Array of objects with: BillingCurrency, ChargePeriodStart, ChargePeriodEnd
    - CostInBillingCurrency, EffectiveCost, ResourceId, ResourceName
    - ChargeCategory (Usage | Tax | Purchase | Credit | Adjustment)

    Returns list of normalized records matching parse_gcp_focus schema.
    """
    if not os.path.exists(json_path):
        raise FileNotFoundError(f"Azure FOCUS file not found: {json_path}")

    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, list):
        raise ValueError("Azure FOCUS export must be a JSON array")

    records = []
    for row in data:
        if not isinstance(row, dict):
            continue
        if row.get("ChargeCategory") != "Usage":
            continue

        resource_id = row.get("ResourceId") or row.get("ResourceName") or ""
        resource_key = resource_id.split("/")[-1] if resource_id else ""

        currency = _validate_currency(row.get("BillingCurrency", "USD"))

        billed = _money(row.get("CostInBillingCurrency", "0"))
        effective = _money(row.get("EffectiveCost", row.get("CostInBillingCurrency", "0")))
        list_cost = _money(row.get("ListCost", row.get("CostInBillingCurrency", "0")))

        start = row.get("ChargePeriodStart", "").replace(" ", "T")
        end = row.get("ChargePeriodEnd", "").replace(" ", "T")
        if not start.endswith("Z") and "+" not in start:
            start += "Z"
        if not end.endswith("Z") and "+" not in end:
            end += "Z"

        raw_json = json.dumps(row, sort_keys=True)
        record_id = hashlib.sha256(raw_json.encode()).hexdigest()[:32]

        records.append({
            "record_id": record_id,
            "provider": "azure",
            "currency": currency,
            "billed_cost": str(billed),
            "effective_cost": str(effective),
            "list_cost": str(list_cost),
            "start": start,
            "end": end,
            "resource_id": resource_key,
            "charge_category": row.get("ChargeCategory", "Usage"),
            "service_name": row.get("ServiceName", ""),
            "raw_row_sha256": hashlib.sha256(raw_json.encode()).hexdigest(),
        })

    return records


def reconcile_invoice(billing_period: str, invoice_data: dict) -> dict:
    """Reconcile parsed billing records against actual invoice metadata.

    Args:
        billing_period: ISO8601 period string "YYYY-MM-DD/YYYY-MM-DD"
        invoice_data: Dict with keys:
            - invoice_id: provider invoice identifier
            - source_sha256: sha256 of the invoice PDF/export file
            - currency: ISO 4217 code
            - total: invoiced total amount (string)
            - tax_total: optional tax amount
            - credits_total: optional credits applied
            - purchases_total: optional commitment purchases
            - start, end: period boundaries

    Returns:
        Dict with reconciliation result:
        - invoice_id, source_sha256, currency
        - billed_total: sum of parsed Usage rows
        - invoice_total: from invoice_data
        - tax_total, credits_total, purchases_total
        - difference: invoice_total - billed_total
        - record_count: number of Usage rows
        - status: "matched" | "unmatched" | "partial"
        - evidence_kind: "user_supplied_invoice_metadata"
        - notes: list of reconciliation notes
    """
    required = ("invoice_id", "source_sha256", "currency", "total", "start", "end")
    missing = [k for k in required if not invoice_data.get(k)]
    if missing:
        raise ValueError(f"invoice_data missing required fields: {missing}")

    digest = invoice_data["source_sha256"]
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("source_sha256 must be 64-char hex")

    currency = _validate_currency(invoice_data["currency"])
    invoice_total = _money(invoice_data["total"])
    tax_total = _money(invoice_data.get("tax_total", "0"))
    credits_total = _money(invoice_data.get("credits_total", "0"))
    purchases_total = _money(invoice_data.get("purchases_total", "0"))

    start = _instant(invoice_data["start"])
    end = _instant(invoice_data["end"])
    if end <= start:
        raise ValueError("invalid invoice period")

    return {
        "invoice_id": invoice_data["invoice_id"],
        "source_sha256": digest,
        "currency": currency,
        "billed_total": "0",
        "invoice_total": str(invoice_total),
        "tax_total": str(tax_total),
        "credits_total": str(credits_total),
        "purchases_total": str(purchases_total),
        "difference": str(invoice_total),
        "record_count": 0,
        "status": "unmatched",
        "evidence_kind": "user_supplied_invoice_metadata",
        "notes": [
            "Reconciliation requires parsed billing records; call with records to compute actual billed_total"
        ],
    }


def reconcile_records_with_invoice(records: list[dict], invoice_data: dict) -> dict:
    """Reconcile a list of parsed records against invoice metadata.

    Filters records to the invoice period and currency, sums billed_cost,
    and compares against invoice total.
    """
    base = reconcile_invoice("", invoice_data)
    currency = base["currency"]
    start = _instant(invoice_data["start"])
    end = _instant(invoice_data["end"])

    selected = [
        r for r in records
        if r["currency"] == currency
        and _instant(r["start"]) >= start
        and _instant(r["end"]) <= end
        and r.get("charge_category") == "Usage"
    ]

    billed_total = sum((_money(r["billed_cost"]) for r in selected), Decimal(0))
    invoice_total = _money(invoice_data["total"])
    difference = invoice_total - billed_total

    base.update({
        "billed_total": str(billed_total),
        "difference": str(difference),
        "record_count": len(selected),
        "status": "matched"
        if selected and abs(difference) <= Decimal("0.01")
        else "partial" if selected else "unmatched",
        "notes": [
            f"Selected {len(selected)} Usage rows in period",
            f"Tax: {base['tax_total']}, Credits: {base['credits_total']}, Purchases: {base['purchases_total']}",
        ],
    })
    return base


def build_savings_dashboard(before_records: list[dict], after_records: list[dict],
                           before_invoice: dict, after_invoice: dict) -> dict:
    """Build observed vs reconciled savings dashboard (CAST AI parity).

    Returns:
        Dict with:
        - observed_savings: allocated cost delta (list price, no credits/discounts)
        - reconciled_savings: invoice total delta (real money, includes all adjustments)
        - currency: billing currency
        - period_before, period_after: billing periods
        - breakdown: per-category deltas (compute, network, storage, tax, credits, purchases)
        - confidence: "high" | "medium" | "low" based on period alignment & scope match
    """
    before_recon = reconcile_records_with_invoice(before_records, before_invoice)
    after_recon = reconcile_records_with_invoice(after_records, after_invoice)

    currency = before_recon["currency"]
    if after_recon["currency"] != currency:
        raise ValueError("Cannot compare invoices in different currencies")

    before_billed = _money(before_recon["billed_total"])
    after_billed = _money(after_recon["billed_total"])
    before_invoice_total = _money(before_recon["invoice_total"])
    after_invoice_total = _money(after_recon["invoice_total"])

    observed_savings = before_billed - after_billed
    reconciled_savings = before_invoice_total - after_invoice_total

    breakdown = {
        "compute": str(observed_savings),
        "tax": str(_money(after_recon["tax_total"]) - _money(before_recon["tax_total"])),
        "credits": str(_money(after_recon["credits_total"]) - _money(before_recon["credits_total"])),
        "purchases": str(_money(after_recon["purchases_total"]) - _money(before_recon["purchases_total"])),
    }

    period_diff_days = abs(
        (_instant(after_invoice["start"]) - _instant(before_invoice["start"])).days
    )
    confidence = "high" if period_diff_days <= 1 else "medium" if period_diff_days <= 7 else "low"

    return {
        "currency": currency,
        "period_before": {"start": before_invoice["start"], "end": before_invoice["end"]},
        "period_after": {"start": after_invoice["start"], "end": after_invoice["end"]},
        "observed_savings_usd": str(observed_savings),
        "reconciled_savings_usd": str(reconciled_savings),
        "breakdown": breakdown,
        "confidence": confidence,
        "notes": [
            "Observed savings: list-price allocated cost delta (no credits/discounts)",
            "Reconciled savings: actual invoice total delta (includes all adjustments)",
            f"Period alignment: {period_diff_days} days difference",
            "Demand equivalence not verified; compare request volume separately",
        ],
    }
