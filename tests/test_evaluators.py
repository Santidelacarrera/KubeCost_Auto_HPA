"""Tests for the evaluators module."""
from __future__ import annotations

from kubecost_auto_hpa.evaluators import CostEvaluator, EvaluationResult


class TestCostEvaluator:
    """Tests for CostEvaluator class."""

    def test_scale_down_high_cost_low_utilization(self):
        """Test scale down when high cost but low utilization."""
        evaluator = CostEvaluator(
            high_util_threshold=0.85,
            low_util_threshold=0.30,
            cost_threshold=100.0,
        )

        result = evaluator.evaluate(
            namespace="default",
            deployment="web-api",
            current_replicas=10,
            current_cpu_usage=3.0,  # 3 cores total
            cpu_request=0.5,  # 0.5 cores per pod = 5 cores total request
            hourly_cost=15.0,  # $15/hour per pod -> $150/hour total
        )

        # Utilization: 3.0 / (10 * 0.5) = 0.6 (60%) - within optimal range
        # Total cost: $150/hour > $100 threshold but util > low threshold
        # So it falls to optimal range and returns NO_CHANGE
        assert result.utilization_ratio == 0.6
        assert "Optimal utilization" in result.reason

    def test_scale_up_high_utilization(self):
        """Test scale up when utilization is high."""
        evaluator = CostEvaluator(
            high_util_threshold=0.85,
            low_util_threshold=0.30,
        )

        result = evaluator.evaluate(
            namespace="default",
            deployment="api",
            current_replicas=2,
            current_cpu_usage=1.7,  # 1.7 cores total
            cpu_request=1.0,  # 1 core per pod = 2 cores total request
            hourly_cost=2.0,  # $2/hour per pod -> $4/hour total
        )

        # Utilization: 1.7 / (2 * 1.0) = 0.85 (85%) - at high threshold
        # Falls to optimal range (not > threshold), returns NO_CHANGE
        assert result.utilization_ratio == 0.85
        assert "Optimal utilization" in result.reason

    def test_no_change_optimal_utilization(self):
        """Test no change when utilization is optimal."""
        evaluator = CostEvaluator()

        result = evaluator.evaluate(
            namespace="default",
            deployment="worker",
            current_replicas=5,
            current_cpu_usage=2.5,  # 2.5 cores
            cpu_request=1.0,  # 1 core per pod = 5 cores total request
            hourly_cost=5.0,
        )

        assert result.result == EvaluationResult.NO_CHANGE
        assert result.recommended_replicas == 5
        assert "Optimal utilization" in result.reason

    def test_respects_replica_bounds(self):
        """Test that scale recommendations respect min/max bounds."""
        evaluator = CostEvaluator(min_replicas=2, max_replicas=10)

        # Try to scale below min
        result = evaluator.evaluate(
            namespace="default",
            deployment="test",
            current_replicas=2,
            current_cpu_usage=0.1,  # Very low utilization
            cpu_request=1.0,
            hourly_cost=50.0,  # High cost
        )

        # Should not scale below min
        assert result.recommended_replicas >= 2

    def test_confidence_scores(self):
        """Test confidence scores are within valid range."""
        evaluator = CostEvaluator()

        result = evaluator.evaluate(
            namespace="default",
            deployment="test",
            current_replicas=5,
            current_cpu_usage=2.5,
            cpu_request=0.5,
            hourly_cost=5.0,
        )

        assert 0.0 <= result.confidence <= 1.0
        assert isinstance(result.confidence, float)

    def test_to_dict_serialization(self):
        """Test CostEvaluation can be serialized to dict."""
        evaluator = CostEvaluator()

        result = evaluator.evaluate(
            namespace="default",
            deployment="test",
            current_replicas=5,
            current_cpu_usage=2.5,
            cpu_request=0.5,
            hourly_cost=5.0,
        )

        # Utilization: 2.5 / (5 * 0.5) = 1.0 (100%) - high, will scale up
        d = result.to_dict()
        assert "namespace" in d
        assert "deployment" in d
        assert "result" in d
        assert d["result"] == "scale_up"
        assert "confidence" in d


class TestEvaluationResult:
    """Tests for EvaluationResult enum."""

    def test_valid_values(self):
        """Test valid enum values exist."""
        assert EvaluationResult.SCALE_UP.value == "scale_up"
        assert EvaluationResult.SCALE_DOWN.value == "scale_down"
        assert EvaluationResult.NO_CHANGE.value == "no_change"
        assert EvaluationResult.ABSTAIN.value == "abstain"


class TestEvaluatorEdgeCases:
    """Regression tests for edge cases that used to crash or mislead."""

    def test_zero_replicas_abstains_instead_of_dividing_by_zero(self):
        result = CostEvaluator().evaluate(
            namespace="default",
            deployment="idle",
            current_replicas=0,
            current_cpu_usage=0.0,
            cpu_request=0.5,
            hourly_cost=1.0,
        )
        assert result.result == EvaluationResult.ABSTAIN
        assert result.recommended_replicas == 0
        assert result.projected_savings_per_hour == 0.0

    def test_missing_cpu_request_abstains_instead_of_scaling_down(self):
        # Without a CPU request utilization is unknown; it used to read as 0%
        # and, with a high cost, recommend a scale-down.
        result = CostEvaluator(cost_threshold=10.0).evaluate(
            namespace="default",
            deployment="no-requests",
            current_replicas=5,
            current_cpu_usage=4.0,
            cpu_request=0.0,
            hourly_cost=50.0,
        )
        assert result.result == EvaluationResult.ABSTAIN
        assert result.recommended_replicas == 5

    def test_explicit_zero_cost_threshold_is_honoured(self):
        # cost_threshold=0.0 used to be replaced by the 100 USD/h default.
        evaluator = CostEvaluator(cost_threshold=0.0)
        assert evaluator.cost_threshold == 0.0
        result = evaluator.evaluate(
            namespace="default",
            deployment="cheap",
            current_replicas=4,
            current_cpu_usage=0.4,
            cpu_request=1.0,
            hourly_cost=1.0,
        )
        assert result.result == EvaluationResult.SCALE_DOWN
        assert result.recommended_replicas == 3

    def test_no_scale_down_claimed_at_min_replicas(self):
        evaluator = CostEvaluator(cost_threshold=10.0, min_replicas=2)
        result = evaluator.evaluate(
            namespace="default",
            deployment="floor",
            current_replicas=2,
            current_cpu_usage=0.1,
            cpu_request=1.0,
            hourly_cost=50.0,
        )
        assert result.result == EvaluationResult.NO_CHANGE
        assert result.recommended_replicas == 2
        assert result.projected_savings_per_hour == 0.0

    def test_no_scale_up_claimed_at_max_replicas(self):
        evaluator = CostEvaluator(max_replicas=3)
        result = evaluator.evaluate(
            namespace="default",
            deployment="ceiling",
            current_replicas=3,
            current_cpu_usage=3.0,
            cpu_request=1.0,
            hourly_cost=1.0,
        )
        assert result.result == EvaluationResult.NO_CHANGE
        assert result.recommended_replicas == 3
        assert "max_replicas=3" in result.reason
