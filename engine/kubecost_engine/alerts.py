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
from dataclasses import dataclass
from typing import Any, Optional

import math
import urllib.error
import urllib.parse
import urllib.request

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

    def _record(self, key: str, outcome: dict[str, Any]) -> None:
        """Store the latest delivery outcome. A key can fail, then be delivered on a later attempt."""
        existing = self.store.get_object(self.tenant, "alert_delivery", key)
        self.store.put_object(
            self.tenant, "alert_delivery", key, outcome, existing["version"] if existing else 0
        )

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
            delivered_code = None
            try:
                with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    if 200 <= resp.status < 300:
                        delivered_code = resp.status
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
                    type(exc).__name__,
                )
            except Exception as exc:
                logger.warning("Unexpected webhook error for alert %s: %s", alert.id, type(exc).__name__)

            if delivered_code is not None:
                # Recorded outside the network try: a storage error is not a delivery failure and must
                # not trigger a second POST of an alert the receiver already accepted.
                self._record(
                    key,
                    {
                        "status": "delivered",
                        "delivered_at": time.time(),
                        "attempts": attempt + 1,
                        "response_code": delivered_code,
                    },
                )
                return True

            if attempt < self.config.max_retries:
                time.sleep(self.config.retry_backoff_seconds * (attempt + 1))

        self._record(
            key,
            {
                "status": "failed",
                "failed_at": time.time(),
                "attempts": self.config.max_retries + 1,
            },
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
                try:
                    self._deliver_one(key, alert)
                except Exception as exc:
                    # A storage error must not end the worker: later alerts still need delivery.
                    logger.error("Alert delivery bookkeeping failed for %s: %s", alert.id, type(exc).__name__)
                # Delivered or exhausted its retries: either way it leaves the queue. An alert that is
                # still active is queued again the next time /v1/alerts is evaluated.
                with self._lock:
                    if self._pending.get(key) is alert:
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
                logger.warning("Invalid %s format: expected url|secret|timeout", key)
                continue
            url, secret, timeout = parts
            parsed = urllib.parse.urlsplit(url.strip())
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                logger.warning("Invalid URL in %s: only http(s) webhooks are delivered", key)
                continue
            if not secret:
                logger.warning("Missing signing secret in %s", key)
                continue
            try:
                timeout_seconds = float(timeout)
            except ValueError:
                timeout_seconds = float("nan")
            if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 60:
                logger.warning("Invalid timeout in %s: expected seconds in (0, 60]", key)
                continue
            configs[tenant] = WebhookConfig(url=url.strip(), secret=secret, timeout_seconds=timeout_seconds)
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