"""CAST AI API client for competitive benchmarking.

Fetches recommendations, savings, and cluster data from CAST AI API.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import urllib.request
import urllib.error


@dataclass
class CASTAICluster:
    id: str
    name: str
    provider: str
    region: str
    status: str
    node_count: int
    cpu_total: int
    memory_total_gib: int


@dataclass
class CASTAIRecommendation:
    id: str
    cluster_id: str
    workload_name: str
    namespace: str
    current_cpu: int
    current_memory_mib: int
    recommended_cpu: int
    recommended_memory_mib: int
    estimated_savings_usd: float
    confidence: str
    status: str


class CASTAIClient:
    """Client for CAST AI REST API."""

    BASE_URL = "https://api.cast.ai/v1"

    def __init__(self, api_key: str, organization_id: str):
        self.api_key = api_key
        self.organization_id = organization_id

    def _request(self, method: str, endpoint: str, data: Dict = None) -> Dict:
        url = f"{self.BASE_URL}{endpoint}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "X-Organization-Id": self.organization_id,
        }

        req_data = json.dumps(data).encode() if data else None
        req = urllib.request.Request(
            url,
            data=req_data,
            headers=headers,
            method=method,
        )

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            raise Exception(f"CAST AI API error {e.code}: {error_body}")

    def list_clusters(self) -> List[CASTAICluster]:
        data = self._request("GET", "/clusters")
        clusters = []
        for c in data.get("items", []):
            clusters.append(CASTAICluster(
                id=c["id"],
                name=c["name"],
                provider=c.get("provider", "unknown"),
                region=c.get("region", "unknown"),
                status=c.get("status", "unknown"),
                node_count=c.get("nodeCount", 0),
                cpu_total=c.get("cpuTotal", 0),
                memory_total_gib=c.get("memoryTotalGib", 0),
            ))
        return clusters

    def get_cluster(self, cluster_id: str) -> Optional[CASTAICluster]:
        data = self._request("GET", f"/clusters/{self.organization_id}/{cluster_id}")
        c = data
        return CASTAICluster(
            id=c["id"],
            name=c["name"],
            provider=c.get("provider", "unknown"),
            region=c.get("region", "unknown"),
            status=c.get("status", "unknown"),
            node_count=c.get("nodeCount", 0),
            cpu_total=c.get("cpuTotal", 0),
            memory_total_gib=c.get("memoryTotalGib", 0),
        )

    def get_recommendations(
        self,
        cluster_id: str,
        limit: int = 100,
        status: str = "pending",
    ) -> List[CASTAIRecommendation]:
        endpoint = f"/clusters/{self.organization_id}/{cluster_id}/recommendations"
        params = f"?limit={limit}&status={status}"
        data = self._request("GET", endpoint + params)

        recommendations = []
        for r in data.get("items", []):
            recommendations.append(CASTAIRecommendation(
                id=r["id"],
                cluster_id=cluster_id,
                workload_name=r.get("workloadName", ""),
                namespace=r.get("namespace", ""),
                current_cpu=r.get("currentCpu", 0),
                current_memory_mib=r.get("currentMemoryMiB", 0),
                recommended_cpu=r.get("recommendedCpu", 0),
                recommended_memory_mib=r.get("recommendedMemoryMiB", 0),
                estimated_savings_usd=r.get("estimatedSavingsUsd", 0.0),
                confidence=r.get("confidence", "unknown"),
                status=r.get("status", "unknown"),
            ))
        return recommendations

    def get_savings_report(
        self,
        cluster_id: str,
        period_days: int = 30,
    ) -> Dict:
        end_date = datetime.utcnow()
        start_date = end_date - timedelta(days=period_days)

        endpoint = f"/clusters/{self.organization_id}/{cluster_id}/savings"
        params = f"?from={start_date.isoformat()}Z&to={end_date.isoformat()}Z"
        return self._request("GET", endpoint + params)

    def get_cluster_metrics(
        self,
        cluster_id: str,
        hours: int = 24,
    ) -> Dict:
        end_time = datetime.utcnow()
        start_time = end_time - timedelta(hours=hours)

        endpoint = f"/clusters/{self.organization_id}/{cluster_id}/metrics"
        params = f"?from={start_time.isoformat()}Z&to={datetime.utcnow().isoformat()}Z"
        return self._request("GET", endpoint + params)

    def get_workload_details(
        self,
        cluster_id: str,
        workload_name: str,
        namespace: str,
    ) -> Dict:
        endpoint = f"/clusters/{self.organization_id}/{cluster_id}/workloads/{namespace}/{workload_name}"
        return self._request("GET", endpoint)

    def export_all_data(self, output_dir: str) -> Dict[str, str]:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        exported = {}

        clusters = self.list_clusters()
        clusters_file = f"cast_ai_clusters_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
        with open(Path(output_dir) / clusters_file, "w") as f:
            json.dump([c.__dict__ for c in clusters], f, indent=2, default=str)
        exported["clusters"] = clusters_file

        for cluster in clusters:
            cluster_id = cluster.id
            safe_name = cluster.name.replace(" ", "_").replace("/", "_")

            recommendations = self.get_recommendations(cluster_id)
            rec_file = f"cast_ai_recommendations_{safe_name}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
            with open(Path(output_dir) / rec_file, "w") as f:
                json.dump([r.__dict__ for r in recommendations], f, indent=2, default=str)
            exported[f"recommendations_{safe_name}"] = rec_file

            savings = self.get_savings_report(cluster_id, period_days=30)
            savings_file = f"cast_ai_savings_{safe_name}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
            with open(Path(output_dir) / savings_file, "w") as f:
                json.dump(savings, f, indent=2, default=str)
            exported[f"savings_{safe_name}"] = savings_file

            metrics = self.get_cluster_metrics(cluster_id, hours=168)
            metrics_file = f"cast_ai_metrics_{safe_name}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
            with open(Path(output_dir) / metrics_file, "w") as f:
                json.dump(metrics, f, indent=2, default=str)
            exported[f"metrics_{safe_name}"] = metrics_file

        return exported


def create_cast_ai_client_from_env() -> Optional["CASTAIClient"]:
    api_key = os.environ.get("CAST_AI_API_KEY")
    organization_id = os.environ.get("CAST_AI_ORG_ID")

    if not all([api_key, organization_id]):
        return None

    return CASTAIClient(api_key=api_key, organization_id=organization_id)


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="CAST AI Client for Benchmarking")
    parser.add_argument("--api-key", required=True, help="CAST AI API key")
    parser.add_argument("--org-id", required=True, help="CAST AI Organization ID")
    parser.add_argument("--cluster-id", help="Specific cluster ID")
    parser.add_argument("--output-dir", default="/tmp/cast_ai_export")
    parser.add_argument("--export-all", action="store_true", help="Export all data")

    args = parser.parse_args()

    client = CASTAIClient(api_key=args.api_key, organization_id=args.org_id)

    if args.export_all:
        output_dir = args.output_dir
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        exported = client.export_all_data(output_dir)
        print("Exported files:")
        for name, path in exported.items():
            print(f"  {name}: {path}")
    elif args.cluster_id:
        recommendations = client.get_recommendations(args.cluster_id)
        print(f"Recommendations for cluster {args.cluster_id}:")
        for r in recommendations[:10]:
            print(f"  {r.workload_name} ({r.namespace}): {r.recommended_cpu}m CPU, {r.recommended_memory_mib}MiB mem, ${r.estimated_savings_usd:.2f}/mo")
    else:
        clusters = client.list_clusters()
        print("Clusters:")
        for c in clusters:
            print(f"  {c.id}: {c.name} ({c.provider}, {c.region}) - {c.node_count} nodes")