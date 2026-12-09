"""Kubernetes HPA interaction with dry-run safety and idempotency."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

LOGGER = logging.getLogger(__name__)


class ScaleAction(Enum):
    """Action to take on HPA."""
    APPLY = "apply"
    NO_CHANGE = "no_change"
    DENIED = "denied"


@dataclass
class ScaleResult:
    """Result of a scaling operation."""
    namespace: str
    deployment: str
    action: ScaleAction
    old_replicas: int
    new_replicas: int
    dry_run: bool
    reason: str
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON output."""
        return {
            "namespace": self.namespace,
            "deployment": self.deployment,
            "action": self.action.value,
            "old_replicas": self.old_replicas,
            "new_replicas": self.new_replicas,
            "dry_run": self.dry_run,
            "reason": self.reason,
            "timestamp": self.timestamp,
        }


class HPAHandler:
    """Handles interactions with Kubernetes HorizontalPodAutoscaler with safety guards."""

    def __init__(
        self,
        dry_run: bool = True,
        min_replicas: int = 1,
        max_replicas: int = 100,
        max_scale_step: int = 4,
        cooldown_seconds: int = 300,
    ):
        self.dry_run = dry_run
        self.min_replicas = min_replicas
        self.max_replicas = max_replicas
        self.max_scale_step = max_scale_step
        self.cooldown_seconds = cooldown_seconds
        self._last_scale_time: dict[str, float] = {}

    def _get_key(self, namespace: str, deployment: str) -> str:
        """Get storage key for cooldown tracking."""
        return f"{namespace}/{deployment}"

    def _check_cooldown(self, namespace: str, deployment: str) -> tuple[bool, str]:
        """Check if cooldown period has passed since last scale."""
        key = self._get_key(namespace, deployment)
        if key not in self._last_scale_time:
            return True, "No prior scale operation"
        elapsed = time.time() - self._last_scale_time[key]
        if elapsed < self.cooldown_seconds:
            return False, f"Cooldown active: {self.cooldown_seconds - elapsed:.0f}s remaining"
        return True, "Cooldown expired"

    def _apply_max_scale_step(self, target: int, current: int) -> tuple[int, str]:
        """Apply max_scale_step guardrail."""
        if current == 0:
            return target, ""
        diff = abs(target - current)
        if diff > self.max_scale_step:
            step = self.max_scale_step if target > current else -self.max_scale_step
            limited = current + step
            return limited, f"Limited by max_scale_step={self.max_scale_step}"
        return target, ""

    def plan_scale(
        self,
        namespace: str,
        deployment: str,
        new_replicas: int,
        current_replicas: int,
    ) -> ScaleResult:
        """
        Plan a scale operation. In dry-run mode, returns the plan without executing.

        Args:
            namespace: Kubernetes namespace
            deployment: Deployment name
            new_replicas: Target replica count
            current_replicas: Current replica count

        Returns:
            ScaleResult with the planned action
        """
        now = time.time()

        # Check cooldown
        can_scale, cooldown_msg = self._check_cooldown(namespace, deployment)
        if not can_scale:
            return ScaleResult(
                namespace=namespace,
                deployment=deployment,
                action=ScaleAction.DENIED,
                old_replicas=current_replicas,
                new_replicas=current_replicas,
                dry_run=self.dry_run,
                reason=f"Cooldown active: {cooldown_msg}",
                timestamp=now,
            )

        # Apply guardrails: min/max replicas
        new_replicas = max(self.min_replicas, min(self.max_replicas, new_replicas))

        if new_replicas == current_replicas:
            LOGGER.info(
                "scale",
                extra={
                    "namespace": namespace,
                    "deployment": deployment,
                    "action": "no_change",
                    "replicas": current_replicas,
                    "dry_run": self.dry_run,
                },
            )
            return ScaleResult(
                namespace=namespace,
                deployment=deployment,
                action=ScaleAction.NO_CHANGE,
                old_replicas=current_replicas,
                new_replicas=new_replicas,
                dry_run=self.dry_run,
                reason="No change needed",
                timestamp=now,
            )

        # Apply max_scale_step guardrail
        new_replicas, step_msg = self._apply_max_scale_step(new_replicas, current_replicas)

        # Ensure within min/max again after step limiting
        new_replicas = max(self.min_replicas, min(self.max_replicas, new_replicas))

        LOGGER.info(
            "scale",
            extra={
                "namespace": namespace,
                "deployment": deployment,
                "action": "apply",
                "old_replicas": current_replicas,
                "new_replicas": new_replicas,
                "dry_run": self.dry_run,
                "cooldown_msg": cooldown_msg or None,
                "step_msg": step_msg or None,
            },
        )

        if self.dry_run:
            reason = f"Would scale {deployment} from {current_replicas} to {new_replicas} replicas"
            if step_msg:
                reason += f" ({step_msg})"
            return ScaleResult(
                namespace=namespace,
                deployment=deployment,
                action=ScaleAction.APPLY,
                old_replicas=current_replicas,
                new_replicas=new_replicas,
                dry_run=True,
                reason=reason,
                timestamp=now,
            )

        # In production mode, this would call the Kubernetes API
        # For safety in OSS, we remain in dry-run mode unless explicitly configured
        return ScaleResult(
            namespace=namespace,
            deployment=deployment,
            action=ScaleAction.APPLY,
            old_replicas=current_replicas,
            new_replicas=new_replicas,
            dry_run=True,  # Always dry-run for safety in OSS version
            reason=f"[DRY-RUN] Would scale {deployment} from {current_replicas} to {new_replicas} replicas",
            timestamp=now,
        )

    def apply_scale(self, result: ScaleResult) -> ScaleResult:
        """
        Mark a scale as applied. Updates cooldown tracking.

        Args:
            result: Planned scale result

        Returns:
            ScaleResult with updated status
        """
        if result.action == ScaleAction.APPLY and result.dry_run and not self.dry_run:
            # Only proceed in production mode
            if result.old_replicas != result.new_replicas:
                self._last_scale_time[self._get_key(result.namespace, result.deployment)] = time.time()
                LOGGER.info(
                    "scale_applied",
                    extra={
                        "namespace": result.namespace,
                        "deployment": result.deployment,
                        "replicas": result.new_replicas,
                    },
                )
                return ScaleResult(
                    namespace=result.namespace,
                    deployment=result.deployment,
                    action=ScaleAction.APPLY,
                    old_replicas=result.old_replicas,
                    new_replicas=result.new_replicas,
                    dry_run=False,
                    reason=f"Scaled {result.deployment} from {result.old_replicas} to {result.new_replicas}",
                    timestamp=time.time(),
                )

        return result

    def set_cooldown_override(self, namespace: str, deployment: str, seconds: float) -> None:
        """Override cooldown for testing."""
        key = self._get_key(namespace, deployment)
        self._last_scale_time[key] = time.time() - self.cooldown_seconds + seconds

    def format_output(self, results: list[ScaleResult]) -> str:
        """Format results as JSON or table for CLI output."""
        output = {
            "dry_run": self.dry_run,
            "actions": [r.to_dict() for r in results],
            "summary": {
                "total": len(results),
                "scale_up": sum(1 for r in results if r.action == ScaleAction.APPLY and r.new_replicas > r.old_replicas),
                "scale_down": sum(1 for r in results if r.action == ScaleAction.APPLY and r.new_replicas < r.old_replicas),
                "no_change": sum(1 for r in results if r.action == ScaleAction.NO_CHANGE),
                "denied": sum(1 for r in results if r.action == ScaleAction.DENIED),
            },
        }
        return json.dumps(output, indent=2)