"""Cost-aware evaluation engine for HPA decisions."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any

LOGGER = logging.getLogger(__name__)


class EvaluationResult(Enum):
    """Result of a cost evaluation."""
    SCALE_UP = "scale_up"
    SCALE_DOWN = "scale_down"
    NO_CHANGE = "no_change"
    ABSTAIN = "abstain"


@dataclass
class CostEvaluation:
    """Result of a cost vs utilization evaluation."""
    namespace: str
    deployment: str
    current_replicas: int
    recommended_replicas: int
    utilization_ratio: float  # current_usage / request
    cost_per_hour: float
    projected_savings_per_hour: float
    reason: str
    confidence: float  # 0.0 to 1.0
    result: EvaluationResult

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "namespace": self.namespace,
            "deployment": self.deployment,
            "current_replicas": self.current_replicas,
            "recommended_replicas": self.recommended_replicas,
            "utilization_ratio": self.utilization_ratio,
            "cost_per_hour": self.cost_per_hour,
            "projected_savings_per_hour": self.projected_savings_per_hour,
            "reason": self.reason,
            "confidence": self.confidence,
            "result": self.result.value,
        }


class CostEvaluator:
    """Evaluates cost vs utilization to recommend HPA adjustments."""

    # Default thresholds
    HIGH_UTILIZATION_THRESHOLD = 0.85
    LOW_UTILIZATION_THRESHOLD = 0.30
    HIGH_COST_THRESHOLD = 100.0  # USD/hour per pod

    def __init__(
        self,
        high_util_threshold: float | None = None,
        low_util_threshold: float | None = None,
        cost_threshold: float | None = None,
        min_replicas: int = 1,
        max_replicas: int = 100,
    ):
        # ``is None`` rather than ``or``: an explicit 0.0 is a valid threshold
        # (for example cost_threshold=0.0 means "any cost") and must not be
        # silently replaced by the default.
        self.high_util_threshold = (
            self.HIGH_UTILIZATION_THRESHOLD if high_util_threshold is None else high_util_threshold
        )
        self.low_util_threshold = (
            self.LOW_UTILIZATION_THRESHOLD if low_util_threshold is None else low_util_threshold
        )
        self.cost_threshold = self.HIGH_COST_THRESHOLD if cost_threshold is None else cost_threshold
        self.min_replicas = min_replicas
        self.max_replicas = max_replicas

    def evaluate(
        self,
        namespace: str,
        deployment: str,
        current_replicas: int,
        current_cpu_usage: float,
        cpu_request: float,
        hourly_cost: float,
    ) -> CostEvaluation:
        """
        Evaluate a deployment and recommend replica count.

        Args:
            namespace: Kubernetes namespace
            deployment: Deployment name
            current_replicas: Current replica count
            current_cpu_usage: Current CPU usage in cores
            cpu_request: CPU request per pod in cores
            hourly_cost: Hourly cost per pod in USD

        Returns:
            CostEvaluation with recommendation
        """
        total_cost = hourly_cost * current_replicas

        # Without running replicas or a CPU request there is no utilization to
        # judge: abstain instead of dividing by zero or reading "0% used" as
        # a reason to scale down.
        if current_replicas <= 0 or cpu_request <= 0:
            return CostEvaluation(
                namespace=namespace,
                deployment=deployment,
                current_replicas=current_replicas,
                recommended_replicas=current_replicas,
                utilization_ratio=0.0,
                cost_per_hour=total_cost,
                projected_savings_per_hour=0.0,
                reason=(
                    "Abstain: no running replicas"
                    if current_replicas <= 0
                    else "Abstain: no CPU request to measure utilization against"
                ),
                confidence=0.0,
                result=EvaluationResult.ABSTAIN,
            )

        utilization = current_cpu_usage / (current_replicas * cpu_request)

        # High cost but low utilization - candidate for scale down, unless the
        # deployment is already at min_replicas (then there is nothing to save).
        if (
            total_cost > self.cost_threshold
            and utilization < self.low_util_threshold
            and current_replicas > self.min_replicas
        ):
            return CostEvaluation(
                namespace=namespace,
                deployment=deployment,
                current_replicas=current_replicas,
                recommended_replicas=max(self.min_replicas, current_replicas - 1),
                utilization_ratio=utilization,
                cost_per_hour=total_cost,
                projected_savings_per_hour=hourly_cost,
                reason=f"High cost (${total_cost:.2f}/hr) with low utilization ({utilization:.1%})",
                confidence=0.9 if utilization < 0.2 else 0.7,
                result=EvaluationResult.SCALE_DOWN,
            )

        # High utilization - need to scale up, unless already at max_replicas.
        if utilization > self.high_util_threshold and current_replicas < self.max_replicas:
            new_replicas = min(self.max_replicas, current_replicas + 1)
            return CostEvaluation(
                namespace=namespace,
                deployment=deployment,
                current_replicas=current_replicas,
                recommended_replicas=new_replicas,
                utilization_ratio=utilization,
                cost_per_hour=total_cost,
                projected_savings_per_hour=0.0,
                reason=f"High utilization ({utilization:.1%}), need more replicas",
                confidence=0.85,
                result=EvaluationResult.SCALE_UP,
            )

        if utilization > self.high_util_threshold:
            return CostEvaluation(
                namespace=namespace,
                deployment=deployment,
                current_replicas=current_replicas,
                recommended_replicas=current_replicas,
                utilization_ratio=utilization,
                cost_per_hour=total_cost,
                projected_savings_per_hour=0.0,
                reason=f"High utilization ({utilization:.1%}) but already at max_replicas={self.max_replicas}",
                confidence=0.85,
                result=EvaluationResult.NO_CHANGE,
            )

        # Low utilization with moderate cost (or already at min_replicas)
        if utilization < self.low_util_threshold:
            return CostEvaluation(
                namespace=namespace,
                deployment=deployment,
                current_replicas=current_replicas,
                recommended_replicas=current_replicas,
                utilization_ratio=utilization,
                cost_per_hour=total_cost,
                projected_savings_per_hour=0.0,
                reason=f"Conservative mode: low utilization ({utilization:.1%}), no change",
                confidence=0.95,
                result=EvaluationResult.NO_CHANGE,
            )

        # Optimal utilization - no change needed
        return CostEvaluation(
            namespace=namespace,
            deployment=deployment,
            current_replicas=current_replicas,
            recommended_replicas=current_replicas,
            utilization_ratio=utilization,
            cost_per_hour=total_cost,
            projected_savings_per_hour=0.0,
            reason=f"Optimal utilization range ({utilization:.1%})",
            confidence=0.9,
            result=EvaluationResult.NO_CHANGE,
        )
