"""Real-time pilot monitoring dashboard for KubeCost Auto-HPA.

Generates Grafana-compatible dashboards, Prometheus alerts, and Slack/email notifications.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class AlertRule:
    name: str
    expr: str
    for_duration: str
    labels: Dict[str, str]
    annotations: Dict[str, str]


@dataclass
class DashboardPanel:
    title: str
    type: str  # graph, stat, table, heatmap
    targets: List[Dict[str, Any]]
    grid_pos: Dict[str, int]
    options: Dict[str, Any] = field(default_factory=dict)


class PilotMonitor:
    """Generates monitoring artifacts for pilot."""

    # Prometheus alert rules for pilot
    ALERT_RULES = [
        AlertRule(
            name="PilotEngineDown",
            expr='up{job="kubecost-auto-hpa-engine"} == 0',
            for_duration="2m",
            labels={"severity": "critical", "pilot": "true"},
            annotations={
                "summary": "Pilot engine is down",
                "description": "Engine has been down for more than 2 minutes",
            },
        ),
        AlertRule(
            name="PilotRecommendationsStale",
            expr='time() - kubecost_recommendation_last_updated_timestamp > 3600',
            for_duration="15m",
            labels={"severity": "warning", "pilot": "true"},
            annotations={
                "summary": "Recommendations are stale",
                "description": "No new recommendations for over 1 hour",
            },
        ),
        AlertRule(
            name="PilotSavingsDropped",
            expr='kubecost_savings_estimated_usd < 0',
            for_duration="5m",
            labels={"severity": "warning", "pilot": "true"},
            annotations={
                "summary": "Estimated savings dropped negative",
                "description": "Estimated savings calculation error",
            },
        ),
        AlertRule(
            name="PilotEngineHighLatency",
            expr='histogram_quantile(0.99, rate(engine_request_duration_seconds_bucket[5m])) > 2',
            for_duration="5m",
            labels={"severity": "warning", "pilot": "true"},
            annotations={
                "summary": "Engine API p99 latency > 2s",
                "description": "High latency detected on engine API",
            },
        ),
        AlertRule(
            name="PilotNoRecommendations",
            expr='count(kubecost_recommendations_total) == 0',
            for_duration="30m",
            labels={"severity": "warning", "pilot": "true"},
            annotations={
                "summary": "No recommendations generated",
                "description": "No recommendations for 30 minutes",
            },
        ),
        AlertRule(
            name="PilotEngineHighErrorRate",
            expr='rate(engine_requests_total{status=~"5.."}[5m]) / rate(engine_requests_total[5m]) > 0.05',
            for_duration="2m",
            labels={"severity": "critical", "pilot": "true"},
            annotations={
                "summary": "Engine error rate > 5%",
                "description": "High error rate on engine API",
            },
        ),
    ]

    # Grafana dashboard panels
    DASHBOARD_PANELS = [
        DashboardPanel(
            title="Engine Health",
            type="stat",
            targets=[{
                "expr": "up{job=\"kubecost-auto-hpa-engine\"}",
                "legendFormat": "Engine Up",
            }],
            grid_pos={"x": 0, "y": 0, "w": 6, "h": 4},
            options={"colorMode": "value", "graphMode": "none", "justifyContent": "center"},
        ),
        DashboardPanel(
            title="Engine Uptime",
            type="graph",
            targets=[{
                "expr": "time() - process_start_time_seconds{job=\"kubecost-auto-hpa-engine\"}",
                "legendFormat": "Uptime (seconds)",
            }],
            grid_pos={"x": 6, "y": 0, "w": 12, "h": 8},
        ),
        DashboardPanel(
            title="Recommendations Generated (Total)",
            type="stat",
            targets=[{
                "expr": "increase(kubecost_recommendations_generated_total[24h])",
                "legendFormat": "Last 24h",
            }],
            grid_pos={"x": 18, "y": 0, "w": 6, "h": 4},
        ),
        DashboardPanel(
            title="Recommendation Quality",
            type="table",
            targets=[{
                "expr": "kubecost_recommendation_confidence",
                "format": "table",
            }],
            grid_pos={"x": 0, "y": 8, "w": 12, "h": 10},
        ),
        DashboardPanel(
            title="Estimated Savings (USD/month)",
            type="graph",
            targets=[{
                "expr": "kubecost_savings_estimated_usd",
                "legendFormat": "Estimated",
            }, {
                "expr": "kubecost_savings_reconciled_usd",
                "legendFormat": "Reconciled",
            }],
            grid_pos={"x": 12, "y": 8, "w": 12, "h": 10},
        ),
        DashboardPanel(
            title="API Latency (p50, p95, p99)",
            type="graph",
            targets=[{
                "expr": "histogram_quantile(0.50, rate(engine_request_duration_seconds_bucket[5m]))",
                "legendFormat": "p50",
            }, {
                "expr": "histogram_quantile(0.95, rate(engine_request_duration_seconds_bucket[5m]))",
                "legendFormat": "p95",
            }, {
                "expr": "histogram_quantile(0.99, rate(engine_request_duration_seconds_bucket[5m]))",
                "legendFormat": "p99",
            }],
            grid_pos={"x": 0, "y": 18, "w": 12, "h": 8},
        ),
        DashboardPanel(
            title="API Request Rate",
            type="graph",
            targets=[{
                "expr": "rate(engine_requests_total[5m])",
                "legendFormat": "{{handler}}",
            }],
            grid_pos={"x": 12, "y": 18, "w": 12, "h": 8},
        ),
        DashboardPanel(
            title="API Error Rate",
            type="graph",
            targets=[{
                "expr": "rate(engine_requests_total{status=~\"5..\"}[5m])",
                "legendFormat": "5xx",
            }, {
                "expr": "rate(engine_requests_total{status=~\"4..\"}[5m])",
                "legendFormat": "4xx",
            }],
            grid_pos={"x": 0, "y": 26, "w": 12, "h": 8},
        ),
        DashboardPanel(
            title="Active Recommendations",
            type="stat",
            targets=[{
                "expr": "kubecost_recommendations_active",
                "legendFormat": "Active",
            }],
            grid_pos={"x": 18, "y": 18, "w": 6, "h": 4},
        ),
        DashboardPanel(
            title="Savings Reconciled vs Estimated",
            type="graph",
            targets=[{
                "expr": "kubecost_savings_reconciled_usd / kubecost_savings_estimated_usd",
                "legendFormat": "Ratio",
            }],
            grid_pos={"x": 12, "y": 26, "w": 12, "h": 8},
        ),
    ]

    def __init__(self, output_dir: str = "/tmp/pilot-monitor"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def generate_prometheus_rules(self) -> str:
        """Generate PrometheusRule YAML for pilot alerts."""
        groups = [{
            "name": "kubecost-auto-hpa-pilot-alerts",
            "interval": "30s",
            "rules": [
                {
                    "alert": rule.name,
                    "expr": rule.expr,
                    "for": rule.for_duration,
                    "labels": rule.labels,
                    "annotations": rule.annotations,
                }
                for rule in self.ALERT_RULES
            ],
        }]
        return yaml.dump(groups, default_flow_style=False, sort_keys=False)

    def generate_grafana_dashboard(self) -> Dict[str, Any]:
        """Generate Grafana dashboard JSON."""
        return {
            "dashboard": {
                "title": "KubeCost Auto-HPA Pilot Monitor",
                "uid": "kubecost-auto-hpa-pilot",
                "tags": ["pilot", "kubecost", "autoscaling"],
                "timezone": "utc",
                "refresh": "30s",
                "time": {
                    "from": "now-6h",
                    "to": "now",
                },
                "panels": [
                    {
                        "id": i + 1,
                        "title": panel.title,
                        "type": panel.type,
                        "targets": panel.targets,
                        "gridPos": panel.grid_pos,
                        "options": panel.options,
                    }
                    for i, panel in enumerate(self.DASHBOARD_PANELS)
                ],
            },
            "overwrite": True,
        }

    def generate_slack_webhook_payload(self, alert_name: str, alert_data: Dict) -> Dict:
        """Generate Slack webhook payload for alert."""
        severity_colors = {
            "critical": "#EF4444",
            "warning": "#F59E0B",
            "info": "#3B82F6",
        }
        return {
            "attachments": [{
                "color": severity_colors.get(alert_data.get("labels", {}).get("severity", "info"), "#3B82F6"),
                "title": f"🚨 Pilot Alert: {alert_name}",
                "text": alert_data.get("annotations", {}).get("description", ""),
                "fields": [
                    {"title": "Severity", "value": alert_data.get("labels", {}).get("severity", "unknown"), "short": True},
                    {"title": "Cluster", "value": alert_data.get("labels", {}).get("cluster", "unknown"), "short": True},
                    {"title": "Started At", "value": alert_data.get("startsAt", datetime.utcnow().isoformat()), "short": True},
                ],
                "footer": "KubeCost Auto-HPA Pilot Monitor",
                "ts": int(datetime.utcnow().timestamp()),
            }]
        }

    def save_all(self, output_dir: Optional[str] = None) -> Dict[str, str]:
        """Save all monitoring artifacts."""
        out_dir = Path(output_dir) if output_dir else self.output_dir
        out_dir.mkdir(parents=True, exist_ok=True)

        # Save Prometheus rules
        rules_file = out_dir / "pilot-alerts.yaml"
        with open(rules_file, "w") as f:
            f.write(self.generate_prometheus_rules())

        # Save Grafana dashboard
        dashboard_file = out_dir / "pilot-dashboard.json"
        with open(dashboard_file, "w") as f:
            json.dump(self.generate_grafana_dashboard(), f, indent=2)

        # Save Slack webhook example
        slack_file = out_dir / "slack-webhook-example.json"
        with open(slack_file, "w") as f:
            json.dump(self.generate_slack_webhook_payload(
                "PilotEngineDown",
                {"labels": {"severity": "critical"}, "annotations": {"description": "Engine down"}}
            ), f, indent=2)

        return {
            "prometheus_rules": str(rules_file),
            "grafana_dashboard": str(dashboard_file),
            "slack_webhook_example": str(slack_file),
        }


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Generate pilot monitoring artifacts")
    parser.add_argument("--output", default="/tmp/pilot-monitor")
    args = parser.parse_args()

    monitor = PilotMonitor(args.output)
    saved = monitor.save_all()
    print("Generated monitoring artifacts:")
    for name, path in saved.items():
        print(f"  {name}: {path}")


if __name__ == "__main__":
    main()