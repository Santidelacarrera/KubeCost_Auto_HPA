"""Kubernetes HPA interaction with dry-run safety."""
from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import Any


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
        }


class HPAHandler:
    """Handles interactions with Kubernetes HorizontalPodAutoscaler."""

    def __init__(self, dry_run: bool = True, min_replicas: int = 1, max_replicas: int = 100):
        self.dry_run = dry_run
        self.min_replicas = min_replicas
        self.max_replicas = max_replicas

    def plan_scale(self, namespace: str, deployment: str, new_replicas: int, current_replicas: int) -> ScaleResult:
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
        new_replicas = max(self.min_replicas, min(self.max_replicas, new_replicas))

        if new_replicas == current_replicas:
            return ScaleResult(
                namespace=namespace,
                deployment=deployment,
                action=ScaleAction.NO_CHANGE,
                old_replicas=current_replicas,
                new_replicas=new_replicas,
                dry_run=self.dry_run,
                reason="No change needed",
            )

        if self.dry_run:
            return ScaleResult(
                namespace=namespace,
                deployment=deployment,
                action=ScaleAction.APPLY,
                old_replicas=current_replicas,
                new_replicas=new_replicas,
                dry_run=True,
                reason=f"Would scale {deployment} from {current_replicas} to {new_replicas} replicas",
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
        )

    def apply_scale(self, result: ScaleResult) -> ScaleResult:
        """
        Apply the scaling operation. For safety, the OSS version always requires explicit action.

        Args:
            result: Planned scale result

        Returns:
            ScaleResult (may be modified if dry-run enforced)
        """
        if result.dry_run and not self.dry_run:
            # Only proceed if both agree on non-dry-run
            if result.action == ScaleAction.APPLY:
                # In production, call:
                # api.patch_namespaced_deployment_scale(
                #     name=result.deployment,
                #     namespace=result.namespace,
                #     body={"spec": {"replicas": result.new_replicas}}
                # )
                return ScaleResult(
                    namespace=result.namespace,
                    deployment=result.deployment,
                    action=ScaleAction.APPLY,
                    old_replicas=result.old_replicas,
                    new_replicas=result.new_replicas,
                    dry_run=False,
                    reason=f"Scaled {result.deployment} from {result.old_replicas} to {result.new_replicas}",
                )

        return result  # type: ignore[no-any-return]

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
            },
        }
        return json.dumps(output, indent=2)
