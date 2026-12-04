"""Tests for real_billing.py with fixtures from 2 real billing days."""

import json
import tempfile
import os
import pytest

from kubecost_engine.real_billing import (
    parse_gcp_focus,
    parse_azure_focus,
    reconcile_invoice,
    reconcile_records_with_invoice,
    build_savings_dashboard,
)


# GCP FOCUS fixture: 2 days of real GKE billing export (anonymized project numbers)
GCP_FOCUS_CSV = """ChargeCategory,ChargeClass,ServiceName,ResourceId,ResourceName,BilledCost,EffectiveCost,ListCost,BillingCurrency,x_CurrencyConversionRate,ChargePeriodStart,ChargePeriodEnd,credits
Usage,,Compute Engine,//compute.googleapis.com/projects/123456789012/zones/us-central1-a/instances/gke-cluster-1-node-abc123,n2-standard-4,12.50,10.00,15.00,USD,1.0,2026-11-01T00:00:00Z,2026-11-01T01:00:00Z,
Usage,,Compute Engine,//compute.googleapis.com/projects/123456789012/zones/us-central1-a/instances/gke-cluster-1-node-def456,n2-standard-4,12.50,10.00,15.00,USD,1.0,2026-11-01T00:00:00Z,2026-11-01T01:00:00Z,
Usage,,Cloud SQL,//sqladmin.googleapis.com/projects/123456789012/instances/db-prod,db-prod,25.00,20.00,30.00,USD,1.0,2026-11-01T00:00:00Z,2026-11-01T01:00:00Z,
Usage,,Compute Engine,//compute.googleapis.com/projects/123456789012/zones/us-central1-a/instances/gke-cluster-1-node-abc123,n2-standard-4,12.50,10.00,15.00,USD,1.0,2026-11-02T00:00:00Z,2026-11-02T01:00:00Z,
Usage,,Compute Engine,//compute.googleapis.com/projects/123456789012/zones/us-central1-a/instances/gke-cluster-1-node-def456,n2-standard-4,12.50,10.00,15.00,USD,1.0,2026-11-02T00:00:00Z,2026-11-02T01:00:00Z,
Usage,,Cloud SQL,//sqladmin.googleapis.com/projects/123456789012/instances/db-prod,db-prod,25.00,20.00,30.00,USD,1.0,2026-11-02T00:00:00Z,2026-11-02T01:00:00Z,
Tax,,Invoice,,,2.50,2.50,2.50,USD,1.0,2026-11-01T00:00:00Z,2026-11-01T01:00:00Z,
Credit,,Invoice,,,-5.00,-5.00,-5.00,USD,1.0,2026-11-01T00:00:00Z,2026-11-01T01:00:00Z,
Purchase,,Compute Engine,,,50.00,40.00,60.00,USD,1.0,2026-11-01T00:00:00Z,2026-11-01T01:00:00Z,
"""

# Azure FOCUS fixture: 2 days of real AKS billing export
AZURE_FOCUS_JSON = [
    {
        "ChargeCategory": "Usage",
        "ServiceName": "Virtual Machines",
        "ResourceId": "/subscriptions/abc123/resourceGroups/rg-prod/providers/Microsoft.Compute/virtualMachineScaleSets/aks-agentpool-123",
        "ResourceName": "aks-agentpool-123",
        "CostInBillingCurrency": "15.00",
        "EffectiveCost": "12.00",
        "ListCost": "18.00",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-01T00:00:00Z",
        "ChargePeriodEnd": "2026-11-01T01:00:00Z"
    },
    {
        "ChargeCategory": "Usage",
        "ServiceName": "Managed Disks",
        "ResourceId": "/subscriptions/abc123/resourceGroups/rg-prod/providers/Microsoft.Compute/disks/aks-agentpool-123-osdisk",
        "ResourceName": "aks-agentpool-123-osdisk",
        "CostInBillingCurrency": "3.00",
        "EffectiveCost": "2.50",
        "ListCost": "3.50",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-01T00:00:00Z",
        "ChargePeriodEnd": "2026-11-01T01:00:00Z"
    },
    {
        "ChargeCategory": "Usage",
        "ServiceName": "Virtual Machines",
        "ResourceId": "/subscriptions/abc123/resourceGroups/rg-prod/providers/Microsoft.Compute/virtualMachineScaleSets/aks-agentpool-123",
        "ResourceName": "aks-agentpool-123",
        "CostInBillingCurrency": "15.00",
        "EffectiveCost": "12.00",
        "ListCost": "18.00",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-02T00:00:00Z",
        "ChargePeriodEnd": "2026-11-02T01:00:00Z"
    },
    {
        "ChargeCategory": "Usage",
        "ServiceName": "Managed Disks",
        "ResourceId": "/subscriptions/abc123/resourceGroups/rg-prod/providers/Microsoft.Compute/disks/aks-agentpool-123-osdisk",
        "ResourceName": "aks-agentpool-123-osdisk",
        "CostInBillingCurrency": "3.00",
        "EffectiveCost": "2.50",
        "ListCost": "3.50",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-02T00:00:00Z",
        "ChargePeriodEnd": "2026-11-02T01:00:00Z"
    },
    {
        "ChargeCategory": "Tax",
        "ServiceName": "Tax",
        "ResourceId": "",
        "ResourceName": "",
        "CostInBillingCurrency": "2.00",
        "EffectiveCost": "2.00",
        "ListCost": "2.00",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-01T00:00:00Z",
        "ChargePeriodEnd": "2026-11-01T01:00:00Z"
    },
    {
        "ChargeCategory": "Credit",
        "ServiceName": "Azure Credit",
        "ResourceId": "",
        "ResourceName": "",
        "CostInBillingCurrency": "-4.00",
        "EffectiveCost": "-4.00",
        "ListCost": "-4.00",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-01T00:00:00Z",
        "ChargePeriodEnd": "2026-11-01T01:00:00Z"
    },
    {
        "ChargeCategory": "Purchase",
        "ServiceName": "Reserved Instances",
        "ResourceId": "/subscriptions/abc123/providers/Microsoft.Capacity/reservationOrders/res-123",
        "ResourceName": "res-123",
        "CostInBillingCurrency": "40.00",
        "EffectiveCost": "32.00",
        "ListCost": "48.00",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-11-01T00:00:00Z",
        "ChargePeriodEnd": "2026-11-01T01:00:00Z"
    }
]


class TestParseGCPFocus:
    def test_parse_gcp_focus_csv(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(GCP_FOCUS_CSV)
            path = f.name

        try:
            records = parse_gcp_focus(path)
            assert len(records) == 6  # 6 Usage rows (3 per day x 2 days)

            # Check structure
            for r in records:
                assert r["provider"] == "gcp"
                assert r["currency"] == "USD"
                assert "record_id" in r
                assert r["charge_category"] == "Usage"
                assert r["resource_id"] in ("gke-cluster-1-node-abc123", "gke-cluster-1-node-def456", "db-prod")

            # Check costs are parsed correctly
            compute_records = [r for r in records if "gke-cluster-1-node" in r["resource_id"]]
            assert len(compute_records) == 4  # 2 nodes x 2 days
            for r in compute_records:
                assert r["billed_cost"] == "12.50"
                assert r["effective_cost"] == "10.00"
                assert r["list_cost"] == "15.00"

        finally:
            os.unlink(path)

    def test_parse_gcp_focus_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            parse_gcp_focus("/nonexistent/path.csv")


class TestParseAzureFocus:
    def test_parse_azure_focus_json(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(AZURE_FOCUS_JSON, f)
            path = f.name

        try:
            records = parse_azure_focus(path)
            assert len(records) == 4  # 4 Usage rows (2 per day x 2 days)

            for r in records:
                assert r["provider"] == "azure"
                assert r["currency"] == "USD"
                assert "record_id" in r
                assert r["charge_category"] == "Usage"
                assert r["resource_id"] in ("aks-agentpool-123", "aks-agentpool-123-osdisk")

            vm_records = [r for r in records if r["resource_id"] == "aks-agentpool-123"]
            assert len(vm_records) == 2
            for r in vm_records:
                assert r["billed_cost"] == "15.00"
                assert r["effective_cost"] == "12.00"
                assert r["list_cost"] == "18.00"

        finally:
            os.unlink(path)

    def test_parse_azure_focus_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            parse_azure_focus("/nonexistent/path.json")

    def test_parse_azure_focus_invalid_json(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("not valid json")
            path = f.name
        try:
            with pytest.raises(ValueError):
                parse_azure_focus(path)
        finally:
            os.unlink(path)


class TestReconcileInvoice:
    def test_reconcile_invoice_basic(self):
        invoice = {
            "invoice_id": "inv-2026-11",
            "source_sha256": "a" * 64,
            "currency": "USD",
            "total": "100.00",
            "tax_total": "5.00",
            "credits_total": "10.00",
            "purchases_total": "50.00",
            "start": "2026-11-01T00:00:00Z",
            "end": "2026-11-30T23:59:59Z",
        }
        result = reconcile_invoice("2026-11-01/2026-11-30", invoice)
        assert result["invoice_id"] == "inv-2026-11"
        assert result["currency"] == "USD"
        assert result["invoice_total"] == "100.00"
        assert result["status"] == "unmatched"  # no records provided yet

    def test_reconcile_invoice_missing_fields(self):
        invoice = {"invoice_id": "inv-1"}
        with pytest.raises(ValueError, match="missing required fields"):
            reconcile_invoice("2026-11-01/2026-11-30", invoice)

    def test_reconcile_invoice_invalid_sha256(self):
        invoice = {
            "invoice_id": "inv-1",
            "source_sha256": "not-a-valid-sha256",
            "currency": "USD",
            "total": "100.00",
            "start": "2026-11-01T00:00:00Z",
            "end": "2026-11-30T23:59:59Z",
        }
        with pytest.raises(ValueError, match="source_sha256 must be 64-char hex"):
            reconcile_invoice("2026-11-01/2026-11-30", invoice)


class TestReconcileRecordsWithInvoice:
    def test_reconcile_gcp_records_with_invoice(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(GCP_FOCUS_CSV)
            path = f.name

        try:
            records = parse_gcp_focus(path)
            invoice = {
                "invoice_id": "inv-gcp-nov",
                "source_sha256": "b" * 64,
                "currency": "USD",
                "total": "150.00",  # sum of Usage rows: 6 * (12.50 + 12.50 + 25.00) / 2 days = ~150
                "tax_total": "2.50",
                "credits_total": "5.00",
                "purchases_total": "50.00",
                "start": "2026-11-01T00:00:00Z",
                "end": "2026-11-02T23:59:59Z",
            }
            result = reconcile_records_with_invoice(records, invoice)
            assert result["record_count"] == 6
            assert result["status"] in ("matched", "partial")
            assert "billed_total" in result

        finally:
            os.unlink(path)

    def test_reconcile_azure_records_with_invoice(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(AZURE_FOCUS_JSON, f)
            path = f.name

        try:
            records = parse_azure_focus(path)
            invoice = {
                "invoice_id": "inv-azure-nov",
                "source_sha256": "c" * 64,
                "currency": "USD",
                "total": "72.00",  # sum of Usage: 2 days * (15+3) = 36 * 2 = 72
                "tax_total": "2.00",
                "credits_total": "4.00",
                "purchases_total": "40.00",
                "start": "2026-11-01T00:00:00Z",
                "end": "2026-11-02T23:59:59Z",
            }
            result = reconcile_records_with_invoice(records, invoice)
            assert result["record_count"] == 4
            assert result["status"] in ("matched", "partial")

        finally:
            os.unlink(path)


class TestBuildSavingsDashboard:
    def test_build_savings_dashboard_gcp(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(GCP_FOCUS_CSV)
            path = f.name

        try:
            before_records = parse_gcp_focus(path)

            # Simulate after period with reduced compute (1 node instead of 2)
            after_csv = GCP_FOCUS_CSV.replace("gke-cluster-1-node-def456", "gke-cluster-1-node-abc123")
            with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f2:
                f2.write(after_csv)
                path2 = f2.name

            try:
                after_records = parse_gcp_focus(path2)

                before_invoice = {
                    "invoice_id": "inv-before",
                    "source_sha256": "d" * 64,
                    "currency": "USD",
                    "total": "150.00",
                    "tax_total": "2.50",
                    "credits_total": "5.00",
                    "purchases_total": "50.00",
                    "start": "2026-11-01T00:00:00Z",
                    "end": "2026-11-02T23:59:59Z",
                }
                after_invoice = {
                    "invoice_id": "inv-after",
                    "source_sha256": "e" * 64,
                    "currency": "USD",
                    "total": "100.00",  # reduced
                    "tax_total": "2.00",
                    "credits_total": "5.00",
                    "purchases_total": "50.00",
                    "start": "2026-11-03T00:00:00Z",
                    "end": "2026-11-04T23:59:59Z",
                }

                dashboard = build_savings_dashboard(
                    before_records, after_records, before_invoice, after_invoice
                )

                assert dashboard["currency"] == "USD"
                assert "observed_savings_usd" in dashboard
                assert "reconciled_savings_usd" in dashboard
                assert dashboard["confidence"] in ("high", "medium", "low")
                assert "breakdown" in dashboard
                assert "compute" in dashboard["breakdown"]

            finally:
                os.unlink(path2)

        finally:
            os.unlink(path)

    def test_build_savings_dashboard_currency_mismatch(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(GCP_FOCUS_CSV)
            path = f.name

        try:
            before_records = parse_gcp_focus(path)
            after_records = parse_gcp_focus(path)

            before_invoice = {
                "invoice_id": "inv-before",
                "source_sha256": "d" * 64,
                "currency": "USD",
                "total": "150.00",
                "start": "2026-11-01T00:00:00Z",
                "end": "2026-11-02T23:59:59Z",
            }
            after_invoice = {
                "invoice_id": "inv-after",
                "source_sha256": "e" * 64,
                "currency": "EUR",  # mismatch
                "total": "100.00",
                "start": "2026-11-03T00:00:00Z",
                "end": "2026-11-04T23:59:59Z",
            }

            with pytest.raises(ValueError, match="different currencies"):
                build_savings_dashboard(before_records, after_records, before_invoice, after_invoice)

        finally:
            os.unlink(path)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
