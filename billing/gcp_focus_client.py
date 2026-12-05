"""GCP FOCUS BigQuery client for real billing integration.

Fetches, parses, and normalizes GCP FOCUS billing exports for reconciliation.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from google.cloud import bigquery
    from google.oauth2 import service_account
except ImportError:
    bigquery = None
    service_account = None


@dataclass
class FOCUSRow:
    """Normalized FOCUS billing row."""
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


class GCPFOCUSClient:
    """Client for fetching and parsing GCP FOCUS billing exports from BigQuery."""

    FOCUS_QUERY = """
    SELECT
        billing_account_id,
        billing_account_name,
        billing_period_start,
        billing_period_end,
        charge_category,
        charge_description,
        provider_name,
        service_name,
        sku_id,
        sku_description,
        usage_start_time,
        usage_end_time,
        usage_quantity,
        usage_unit,
        list_cost,
        billed_cost,
        effective_cost,
        list_currency,
        billed_currency,
        effective_currency,
        location_region,
        location_zone,
        resource_id,
        resource_name,
        resource_type,
        labels,
        tags,
        commitment_info,
        invoice_month,
        invoice_id,
        x_CostCenter,
        x_Environment
    FROM `{project_id}.{dataset_id}.{table_id}`
    WHERE billing_period_start >= TIMESTAMP("{start_date}")
      AND billing_period_end <= TIMESTAMP("{end_date}")
    ORDER BY billing_period_start, service_name, sku_id
    """

    def __init__(
        self,
        project_id: str,
        dataset_id: str,
        table_id: str,
        credentials_path: Optional[str] = None,
        location: str = "US",
    ):
        if bigquery is None:
            raise ImportError("google-cloud-bigquery not installed. Run: pip install google-cloud-bigquery")

        self.project_id = project_id
        self.dataset_id = dataset_id
        self.table_id = table_id
        self.location = location

        if credentials_path and Path(credentials_path).exists():
            credentials = service_account.Credentials.from_service_account_file(credentials_path)
            self.client = bigquery.Client(project=project_id, credentials=credentials, location=location)
        else:
            self.client = bigquery.Client(project=project_id, location=location)

    def fetch_billing_data(
        self,
        start_date: datetime,
        end_date: datetime,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict]:
        """Fetch billing data from BigQuery for date range."""
        query = self.FOCUS_QUERY.format(
            project_id=self.project_id,
            dataset_id=self.dataset_id,
            table_id=self.table_id,
            start_date=start_date.strftime("%Y-%m-%d"),
            end_date=end_date.strftime("%Y-%m-%d"),
        )

        if filters:
            conditions = []
            if "service_names" in filters:
                services = "', '".join(filters["service_names"])
                conditions.append(f"service_name IN ('{services}')")
            if "regions" in filters:
                regions = "', '".join(filters["regions"])
                conditions.append(f"location_region IN ('{regions}')")
            if "charge_categories" in filters:
                categories = "', '".join(filters["charge_categories"])
                conditions.append(f"charge_category IN ('{categories}')")

            if conditions:
                query += " AND " + " AND ".join(conditions)

        query += " LIMIT 100000"

        print(f"Executing BigQuery query for {self.project_id}.{self.dataset_id}.{self.table_id}")

        job_config = bigquery.QueryJobConfig(
            use_query_cache=True,
            maximum_bytes_billed=10_000_000_000,
        )

        query_job = self.client.query(query, job_config=job_config)
        results = query_job.result()

        rows = []
        for row in results:
            focus_row = self._parse_row(row)
            rows.append(focus_row)

        print(f"Fetched {len(rows)} billing rows")
        return rows

    def fetch_incremental(
        self,
        last_processed: datetime,
        lookback_hours: int = 24,
    ) -> List[Dict]:
        end_date = datetime.utcnow()
        start_date = last_processed - timedelta(hours=24)
        return self.fetch_billing_data(start_date, datetime.utcnow())

    def _parse_row(self, row: Any) -> Dict:
        def safe_get(obj, key, default=None):
            try:
                return getattr(obj, key, default)
            except AttributeError:
                return default

        def parse_datetime(val):
            if val is None:
                return None
            if isinstance(val, datetime):
                return val
            if isinstance(val, str):
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            return val

        labels = {}
        tags = {}
        if hasattr(row, "labels") and row.labels:
            if isinstance(row.labels, str):
                try:
                    labels = json.loads(row.labels)
                except json.JSONDecodeError:
                    pass
            elif isinstance(row.labels, dict):
                labels = row.labels

        if hasattr(row, "tags") and row.tags:
            if isinstance(row.tags, str):
                try:
                    tags = json.loads(row.tags)
                except json.JSONDecodeError:
                    pass
            elif isinstance(row.tags, dict):
                tags = row.tags

        commitment_info = None
        if hasattr(row, "commitment_info") and row.commitment_info:
            if isinstance(row.commitment_info, str):
                try:
                    commitment_info = json.loads(row.commitment_info)
                except json.JSONDecodeError:
                    pass
            elif isinstance(row.commitment_info, dict):
                commitment_info = row.commitment_info

        return {
            "billing_account_id": safe_get(row, "billing_account_id", ""),
            "billing_account_name": safe_get(row, "billing_account_name", ""),
            "billing_period_start": parse_datetime(safe_get(row, "billing_period_start")),
            "billing_period_end": parse_datetime(safe_get(row, "billing_period_end")),
            "charge_category": safe_get(row, "charge_category", ""),
            "charge_description": safe_get(row, "charge_description", ""),
            "provider_name": safe_get(row, "provider_name", "GCP"),
            "service_name": safe_get(row, "service_name", ""),
            "sku_id": safe_get(row, "sku_id", ""),
            "sku_description": safe_get(row, "sku_description", ""),
            "usage_start_time": parse_datetime(safe_get(row, "usage_start_time")),
            "usage_end_time": parse_datetime(safe_get(row, "usage_end_time")),
            "usage_quantity": float(safe_get(row, "usage_quantity", 0) or 0),
            "usage_unit": safe_get(row, "usage_unit", ""),
            "list_cost": float(safe_get(row, "list_cost", 0) or 0),
            "billed_cost": float(safe_get(row, "billed_cost", 0) or 0),
            "effective_cost": float(safe_get(row, "effective_cost", 0) or 0),
            "list_currency": safe_get(row, "list_currency", "USD"),
            "billed_currency": safe_get(row, "billed_currency", "USD"),
            "effective_currency": safe_get(row, "effective_currency", "USD"),
            "location_region": safe_get(row, "location_region", ""),
            "location_zone": safe_get(row, "location_zone", ""),
            "resource_id": safe_get(row, "resource_id", ""),
            "resource_name": safe_get(row, "resource_name", ""),
            "resource_type": safe_get(row, "resource_type", ""),
            "labels": labels,
            "tags": tags,
            "commitment_info": commitment_info,
            "invoice_month": safe_get(row, "invoice_month", ""),
            "invoice_id": safe_get(row, "invoice_id", ""),
            "x_CostCenter": safe_get(row, "x_CostCenter", ""),
            "x_Environment": safe_get(row, "x_Environment", ""),
        }

    def export_to_json(self, rows: List[Dict], output_path: str) -> str:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, "w") as f:
            json.dump(rows, f, indent=2, default=str)

        return str(Path(output_path).absolute())

    def get_schema_info(self) -> Dict:
        table_ref = self.client.dataset(self.dataset_id, project=self.project_id).table(self.table_id)
        table = self.client.get_table(table_ref)

        return {
            "project_id": self.project_id,
            "dataset_id": self.dataset_id,
            "table_id": self.table_id,
            "num_rows": table.num_rows,
            "num_bytes": table.num_bytes,
            "created": table.created.isoformat() if table.created else None,
            "modified": table.modified.isoformat() if table.modified else None,
            "schema": [
                {"name": field.name, "type": field.field_type, "mode": field.mode}
                for field in table.schema
            ],
        }


def create_focus_client_from_env() -> Optional["GCPFOCUSClient"]:
    project_id = os.environ.get("GCP_FOCUS_PROJECT_ID")
    dataset_id = os.environ.get("GCP_FOCUS_DATASET_ID")
    table_id = os.environ.get("GCP_FOCUS_TABLE_ID")
    credentials_path = os.environ.get("GCP_FOCUS_CREDENTIALS_PATH")

    if not all([project_id, dataset_id, table_id]):
        return None

    return GCPFOCUSClient(
        project_id=project_id,
        dataset_id=dataset_id,
        table_id=table_id,
        credentials_path=credentials_path,
    )


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="GCP FOCUS Billing Client")
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--table-id", required=True)
    parser.add_argument("--credentials", help="Service account JSON path")
    parser.add_argument("--start-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--output", help="Output JSON file")

    args = parser.parse_args()

    if bigquery is None:
        print("ERROR: google-cloud-bigquery not installed")
        sys.exit(1)

    client = GCPFOCUSClient(
        project_id=args.project_id,
        dataset_id=args.dataset_id,
        table_id=args.table_id,
        credentials_path=args.credentials,
    )

    start = datetime.fromisoformat(args.start_date)
    end = datetime.fromisoformat(args.end_date)

    rows = client.fetch_billing_data(start, end)

    if args.output:
        output_path = client.export_to_json(rows, args.output)
        print(f"Exported {len(rows)} rows to {args.output}")
    else:
        print(f"Fetched {len(rows)} rows")
        for row in rows[:5]:
            print(f"  {row['service_name']}: ${row['billed_cost']:.4f}")