"""External alert delivery with HMAC-signed webhooks.

Complements the internal alert_ack store. Delivers active alerts to configured
external endpoints (Slack, PagerDuty, generic webhook) with retries and
idempotency keys.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

try:
    import urllib.request
    import urllib.error
except ImportError:
    urllib = None  # type: ignore

logger = logging.getLogger("kubecost_engine.alerts")


@dataclass
class WebhookConfig:
    url: str
    secret: str
    timeout_seconds: float = 5.0
    max_retries: int = 3
    retry_backoff_seconds: float = 2.0


@dataclass
class AlertPayload:
    id: str
    tenant: str
    cluster_id: str
    workload: Optional[str]
    severity: str
    status: str
    reason: str
    last_observed_at: float
    ack_version: int
    acknowledged_by: Optional[str] = None
    source: str = "engine"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant": self.tenant,
            "cluster_id": self.cluster_id,
            "workload": self.workload,
            "severity": self.severity,
            "status": self.status,
            "reason": self.reason,
            "last_observed_at": self.last_observed_at,
            "ack_version": self.ack_version,
            "acknowledged_by": self.acknowledged_by,
            "source": self.source,
        }


class AlertWebhookDelivery:
    """Manages webhook delivery for a single tenant."""

    def __init__(self, tenant: str, config: WebhookConfig, store):
        self.tenant = tenant
        self.config = config
        self.store = store
        self._lock = threading.Lock()
        self._pending: dict[str, AlertPayload] = {}
        self._worker: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def _sign(self, body: bytes) -> str:
        return hmac.new(self.config.secret.encode(), body, hashlib.sha256).hexdigest()

    def _idempotency_key(self, alert: AlertPayload) -> str:
        return f"alert:{self.tenant}:{alert.id}:{alert.ack_version}"

    def queue(self, alert: AlertPayload) -> None:
        key = self._idempotency_key(alert)
        with self._lock:
            existing = self.store.get_object(self.tenant, "alert_delivery", key)
            if existing and existing.get("status") == "delivered":
                return
            self._pending[key] = alert

    def _deliver_one(self, key: str, alert: AlertPayload) -> bool:
        body = json.dumps(alert.to_dict(), separators=(",", ":")).encode()
        signature = self._sign(body)
        headers = {
            "Content-Type": "application/json",
            "X-Kubecost-Alert-Signature": signature,
            "X-Kubecost-Alert-Idempotency-Key": key,
            "User-Agent": "KubeCost-Auto-HPA/AlertWebhook",
        }
        req = urllib.request.Request(self.config.url, data=body, headers=headers, method="POST")
        for attempt in range(self.config.max_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    if 200 <= resp.status < 300:
                        self.store.put_object(
                            self.tenant,
                            "alert_delivery",
                            key,
                            {
                                "status": "delivered",
                                "delivered_at": time.time(),
                                "attempts": attempt + 1,
                                "response_code": resp.status,
                            },
                            0,
                        )
                        return True
                    else:
                        logger.warning(
                            "Webhook returned %s for alert %s (attempt %d)",
                            resp.status,
                            alert.id,
                            attempt + 1,
                        )
            except urllib.error.URLError as exc:
                logger.warning(
                    "Webhook error for alert %s (attempt %d): %s",
                    alert.id,
                    attempt + 1,
                    exc,
                )
            except Exception as exc:
                logger.exception("Unexpected webhook error for alert %s: %s", alert.id, exc)

            if attempt < self.config.max_retries:
                time.sleep(self.config.retry_backoff_seconds * (attempt + 1))

        self.store.put_object(
            self.tenant,
            "alert_delivery",
            key,
            {
                "status": "failed",
                "failed_at": time.time(),
                "attempts": self.config.max_retries + 1,
            },
            0,
        )
        return False

    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._stop.clear()
        self._worker = threading.Thread(target=self._run, daemon=True, name=f"alert-webhook-{self.tenant}")
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        if self._worker:
            self._worker.join(timeout=10.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            to_deliver: list[tuple[str, AlertPayload]] = []
            with self._lock:
                for key, alert in list(self._pending.items()):
                    to_deliver.append((key, alert))
            for key, alert in to_deliver:
                if self._stop.is_set():
                    break
                if self._deliver_one(key, alert):
                    with self._lock:
                        self._pending.pop(key, None)
            self._stop.wait(5.0)


class AlertManager:
    """Global alert webhook manager. One worker per tenant with configured webhook."""

    def __init__(self, store):
        self.store = store
        self._deliveries: dict[str, AlertWebhookDelivery] = {}
        self._lock = threading.Lock()

    def _load_configs(self) -> dict[str, WebhookConfig]:
        configs = {}
        env_prefix = "ALERT_WEBHOOK_"
        for key, value in os.environ.items():
            if not key.startswith(env_prefix) or not value:
                continue
            tenant = key[len(env_prefix):].lower()
            if not tenant:
                continue
            parts = value.split("|", 2)
            if len(parts) != 3:
                logger.warning("Invalid ALERT_WEBHOOK_%s format: expected url|secret|timeout", key)
                continue
            url, secret, timeout = parts
            try:
                configs[tenant] = WebhookConfig(
                    url=url,
                    secret=secret,
                    timeout_seconds=float(timeout),
                )
            except ValueError:
                logger.warning("Invalid timeout in ALERT_WEBHOOK_%s", key)
        return configs

    def ensure_started(self) -> None:
        configs = self._load_configs()
        with self._lock:
            for tenant, config in configs.items():
                if tenant not in self._deliveries:
                    self._deliveries[tenant] = AlertWebhookDelivery(tenant, config, self.store)
                    self._deliveries[tenant].start()
            for tenant in list(self._deliveries):
                if tenant not in configs:
                    self._deliveries[tenant].stop()
                    del self._deliveries[tenant]

    def queue_alert(self, tenant: str, alert: AlertPayload) -> None:
        delivery = self._deliveries.get(tenant)
        if delivery:
            delivery.queue(alert)

    def shutdown(self) -> None:
        with self._lock:
            for d in self._deliveries.values():
                d.stop()
            self._deliveries.clear()


def create_alert_manager(store) -> AlertManager:
    return AlertManager(store)


_alert_manager: Optional[AlertManager] = None


def set_alert_manager(mgr: AlertManager) -> None:
    global _alert_manager
    _alert_manager = mgr


def get_alert_manager() -> Optional[AlertManager]:
    return _alert_manager


# Environment variable format:
# ALERT_WEBHOOK_<tenant>=<url>|<secret>|<timeout_seconds>
# Example:
# ALERT_WEBHOOK_acme=https://hooks.slack.com/services/xxx|supersecret|5.0
# ALERT_WEBHOOK_acme=https://events.pagerduty.com/v2/enqueue|pd_secret|10.0