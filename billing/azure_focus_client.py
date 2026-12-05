"""Azure FOCUS Cost Management client for real billing integration.

Fetches, parses, and normalizes Azure FOCUS billing exports for reconciliation.
"""

from __future__ import annotations

import json
import os
import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobServiceClient
except ImportError:
    DefaultAzureCredential = None
    BlobServiceClient = None


@dataclass
class AzureFOCUSRow:
    """Normalized Azure FOCUS billing row."""
    billing_account_id: str
    billing_account_name: str
    billing_period_start: datetime
    billing_period_end: datetime
    charge_category: str
    charge_description: str
    provider_name: str
    service_name: str
    sku_id: str
    sku_description: str
    usage_start_time: datetime
    usage_end_time: datetime
    usage_quantity: float
    usage_unit: str
    list_cost: float
    billed_cost: float
    effective_cost: float
    list_currency: str
    billed_currency: str
    effective_currency: str
    location_region: str
    location_zone: str
    resource_id: str
    resource_name: str
    resource_type: str
    labels: Dict[str, str] = field(default_factory=dict)
    tags: Dict[str, str] = field(default_factory=dict)
    commitment_info: Optional[Dict] = None
    invoice_month: str = ""
    invoice_id: str = ""
    x_CostCenter: str = ""
    x_Environment: str = ""


class AzureFOCUSClient:
    """Client for fetching and parsing Azure FOCUS billing exports."""

    def __init__(
        self,
        subscription_id: str,
        resource_group: str,
        storage_account: str,
        container: str,
        credentials: Optional[Any] = None,
    ):
        if BlobServiceClient is None:
            raise ImportError("azure-storage-blob not installed. Run: pip install azure-storage-blob azure-identity")

        self.subscription_id = subscription_id
        self.resource_group = resource_group
        self.storage_account = storage_account
        self.container = container

        if credentials:
            self.blob_client = BlobServiceClient(
                account_url=f"https://{storage_account}.blob.core.windows.net",
                credential=credentials,
            )
        else:
            from azure.identity import DefaultAzureCredential
            credential = DefaultAzureCredential()
            self.blob_client = BlobServiceClient(
                account_url=f"https://{storage_account}.blob.core.windows.net",
                credential=credential,
            )

        self.container_client = self.blob_client.get_container_client(container)

    def list_exports(self, prefix: str = "") -> List[str]:
        blobs = self.container_client.list_blobs(name_starts_with=prefix)
        return [blob.name for blob in blobs if blob.name.endswith(".json") or blob.name.endswith(".csv")]

    def download_export(self, blob_name: str, local_path: str) -> str:
        blob_client = self.container_client.get_blob_client(blob_name)
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)

        with open(local_path, "wb") as f:
            download_stream = self.container_client.download_blob(blob_name)
            f.write(download_stream.readall())

        print(f"Downloaded {blob_name} to {local_path}")
        return local_path

    def parse_focus_json(self, file_path: str) -> List[Dict]:
        with open(file_path, "r") as f:
            data = json.load(f)

        rows = []
        for row in data.get("data", []):
            focus_row = self._parse_row(row)
            rows.append(focus_row)

        print(f"Parsed {len(rows)} rows from Azure FOCUS export")
        return rows

    def parse_focus_csv(self, file_path: str) -> List[Dict]:
        rows = []
        with open(file_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                focus_row = self._parse_csv_row(row)
                rows.append(focus_row)

        print(f"Parsed {len(rows)} rows from Azure FOCUS CSV export")
        return rows

    def _parse_row(self, row: Dict) -> Dict:
        def safe_get(obj, key, default=None):
            return obj.get(key, default)

        def parse_datetime(val):
            if not val:
                return None
            if isinstance(val, datetime):
                return val
            if isinstance(val, str):
                try:
                    return datetime.fromisoformat(val.replace("Z", "+00:00"))
                except ValueError:
                    return datetime.strptime(val, "%Y-%m-%dT%H:%M:%S.%fZ")
            return val

        return {
            "billing_account_id": safe_get(row, "BillingAccountId", ""),
            "billing_account_name": safe_get(row, "BillingAccountName", ""),
            "billing_period_start": parse_datetime(safe_get(row, "BillingPeriodStartDate")),
            "billing_period_end": parse_datetime(safe_get(row, "BillingPeriodEndDate")),
            "charge_category": safe_get(row, "ChargeCategory", ""),
            "charge_description": safe_get(row, "ChargeDescription", ""),
            "provider_name": "Azure",
            "service_name": safe_get(row, "ServiceName", ""),
            "sku_id": safe_get(row, "MeterId", ""),
            "sku_description": safe_get(row, "MeterName", ""),
            "usage_start_time": parse_datetime(safe_get(row, "UsageDate")),
            "usage_end_time": parse_datetime(safe_get(row, "UsageDate")),
            "usage_quantity": float(safe_get(row, "ConsumedQuantity", 0) or 0),
            "usage_unit": safe_get(row, "UnitOfMeasure", ""),
            "list_cost": float(safe_get(row, "CostInBillingCurrency", 0) or 0),
            "billed_cost": float(safe_get(row, "CostInBillingCurrency", 0) or 0),
            "effective_cost": float(safe_get(row, "CostInBillingCurrency", 0) or 0),
            "list_currency": safe_get(row, "BillingCurrency", "USD"),
            "billed_currency": safe_get(row, "BillingCurrency", "USD"),
            "effective_currency": safe_get(row, "BillingCurrency", "USD"),
            "location_region": safe_get(row, "ResourceLocation", ""),
            "location_zone": safe_get(row, "AvailabilityZone", ""),
            "resource_id": safe_get(row, "ResourceId", ""),
            "resource_name": safe_get(row, "ResourceName", ""),
            "resource_type": safe_get(row, "ResourceType", ""),
            "labels": {
                "subscription_id": safe_get(row, "SubscriptionId", ""),
                "resource_group": safe_get(row, "ResourceGroup", ""),
                "subscription_name": safe_get(row, "SubscriptionName", ""),
            },
            "tags": {},
            "commitment_info": None,
            "invoice_month": safe_get(row, "InvoiceSection", ""),
            "invoice_id": safe_get(row, "InvoiceId", ""),
            "x_CostCenter": safe_get(row, "CostCenter", ""),
            "x_Environment": safe_get(row, "Environment", ""),
        }

    def _parse_csv_row(self, row: Dict) -> Dict:
        csv_mapping = {
            "BillingAccountId": "BillingAccountId",
            "BillingAccountName": "BillingAccountName",
            "BillingPeriodStartDate": "BillingPeriodStartDate",
            "BillingPeriodEndDate": "BillingPeriodEndDate",
            "ChargeCategory": "ChargeCategory",
            "ChargeDescription": "ChargeDescription",
            "MeterId": "MeterId",
            "MeterName": "MeterName",
            "UsageDate": "UsageDate",
            "ConsumedQuantity": "ConsumedQuantity",
            "UnitOfMeasure": "UnitOfMeasure",
            "CostInBillingCurrency": "CostInBillingCurrency",
            "BillingCurrency": "BillingCurrency",
            "ResourceLocation": "ResourceLocation",
            "AvailabilityZone": "AvailabilityZone",
            "ResourceId": "ResourceId",
            "ResourceName": "ResourceName",
            "ResourceType": "ResourceType",
            "SubscriptionId": "SubscriptionId",
            "ResourceGroup": "ResourceGroup",
            "SubscriptionName": "SubscriptionName",
            "InvoiceSection": "InvoiceSection",
            "InvoiceId": "InvoiceId",
            "CostCenter": "CostCenter",
            "Environment": "Environment",
        }

        mapped = {}
        for json_key, csv_key in csv_mapping.items():
            if csv_key in row:
                mapped[json_key] = row[csv_key]

        return self._parse_row(mapped)

    def fetch_latest_export(self, prefix: str = "focus-export/") -> List[Dict]:
        exports = self.list_exports(prefix)
        if not exports:
            raise ValueError(f"No exports found with prefix {prefix}")

        latest = max(exports)
        print(f"Downloading latest export: {latest}")

        local_path = f"/tmp/{Path(latest).name}"
        self.download_export(latest, local_path)

        if latest.endswith(".json"):
            return self.parse_focus_json(local_path)
        elif latest.endswith(".csv"):
            return self.parse_focus_csv(local_path)
        else:
            raise ValueError(f"Unsupported export format: {latest}")

    def fetch_incremental(
        self,
        last_processed: datetime,
        prefix: str = "focus-export/",
    ) -> List[Dict]:
        exports = self.list_exports(prefix)
        new_exports = []

        for export in exports:
            blob_client = self.container_client.get_blob_client(export)
            props = blob_client.get_blob_properties()
            if props.last_modified and props.last_modified.replace(tzinfo=None) > last_processed:
                new_exports.append(export)

        all_rows = []
        for export in new_exports:
            local_path = f"/tmp/{Path(export).name}"
            self.download_export(export, local_path)

            if export.endswith(".json"):
                rows = self.parse_focus_json(local_path)
            elif export.endswith(".csv"):
                rows = self.parse_focus_csv(local_path)
            else:
                continue
            all_rows.extend(rows)

        return all_rows


def create_azure_focus_client_from_env() -> Optional["AzureFOCUSClient"]:
    subscription_id = os.environ.get("AZURE_SUBSCRIPTION_ID")
    resource_group = os.environ.get("AZURE_RESOURCE_GROUP")
    storage_account = os.environ.get("AZURE_STORAGE_ACCOUNT")
    container = os.environ.get("AZURE_FOCUS_CONTAINER", "focus-exports")

    if not all([subscription_id, resource_group, storage_account]):
        return None

    return AzureFOCUSClient(
        subscription_id=subscription_id,
        resource_group=resource_group,
        storage_account=storage_account,
        container=container,
    )


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Azure FOCUS Billing Client")
    parser.add_argument("--subscription-id", required=True)
    parser.add_argument("--resource-group", required=True)
    parser.add_argument("--storage-account", required=True)
    parser.add_argument("--container", default="focus-exports")
    parser.add_argument("--blob-name", help="Specific blob to download")
    parser.add_argument("--output", help="Output JSON file")

    args = parser.parse_args()

    if BlobServiceClient is None:
        print("ERROR: azure-storage-blob not installed")
        sys.exit(1)

    client = AzureFOCUSClient(
        subscription_id=args.subscription_id,
        resource_group=args.resource_group,
        storage_account=args.storage_account,
        container=args.container,
    )

    if args.blob_name:
        local_path = f"/tmp/{args.blob_name}"
        client.download_export(args.blob_name, local_path)
        if args.blob_name.endswith(".json"):
            rows = client.parse_focus_json(local_path)
        elif args.blob_name.endswith(".csv"):
            rows = client.parse_focus_csv(local_path)
        else:
            print("Unsupported format")
            sys.exit(1)

        if args.output:
            with open(args.output, "w") as f:
                json.dump(rows, f, indent=2, default=str)
            print(f"Exported {len(rows)} rows to {args.output}")
        else:
            print(f"Parsed {len(rows)} rows")
            for row in rows[:5]:
                print(f"  {row['service_name']}: ${row['billed_cost']:.4f}")