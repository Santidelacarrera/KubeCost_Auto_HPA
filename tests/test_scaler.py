"""Tests for the scaler module."""
from __future__ import annotations

import json
import pytest
from kubecost_auto_hpa.scaler import HPAHandler, ScaleResult, ScaleAction


class TestHPAHandler:
    """Tests for HPAHandler class."""

    def test_default_is_dry_run(self):
        """Test that dry-run is the default for safety."""
        handler = HPAHandler()
        assert handler.dry_run is True

    def test_plan_scale_no_change(self):
        """Test planning scale with no change needed."""
        handler = HPAHandler(dry_run=True)

        result = handler.plan_scale(
            namespace="default",
            deployment="test",
            new_replicas=5,
            current_replicas=5,
        )

        assert result.action == ScaleAction.NO_CHANGE
        assert result.old_replicas == 5
        assert result.new_replicas == 5
        assert "No change needed" in result.reason

    def test_plan_scale_increase(self):
        """Test planning scale up."""
        handler = HPAHandler(dry_run=True, max_scale_step=10)  # No step limiting

        result = handler.plan_scale(
            namespace="default",
            deployment="api",
            new_replicas=10,
            current_replicas=5,
        )

        assert result.action == ScaleAction.APPLY
        assert result.old_replicas == 5
        assert result.new_replicas == 10
        assert "Would scale" in result.reason

    def test_plan_scale_respects_min_replicas(self):
        """Test that scale-down respects minimum replica bound."""
        handler = HPAHandler(dry_run=True, min_replicas=3)

        result = handler.plan_scale(
            namespace="default",
            deployment="test",
            new_replicas=1,  # Would go below min
            current_replicas=5,
        )

        assert result.new_replicas == 3

    def test_plan_scale_respects_max_replicas(self):
        """Test that scale-up respects maximum replica bound."""
        handler = HPAHandler(dry_run=True, max_replicas=10, max_scale_step=20)  # No step limiting

        result = handler.plan_scale(
            namespace="default",
            deployment="test",
            new_replicas=50,  # Would exceed max
            current_replicas=5,
        )

        assert result.new_replicas == 10

    def test_format_output_json(self):
        """Test output formatting includes all required fields."""
        handler = HPAHandler(dry_run=True)

        results = [
            handler.plan_scale("default", "api", 10, 5),
            handler.plan_scale("default", "worker", 3, 3),
        ]

        output = handler.format_output(results)
        parsed = json.loads(output)

        assert "dry_run" in parsed
        assert parsed["dry_run"] is True
        assert "actions" in parsed
        assert len(parsed["actions"]) == 2
        assert "summary" in parsed
        assert parsed["summary"]["scale_up"] == 1
        assert parsed["summary"]["scale_down"] == 0
        assert parsed["summary"]["no_change"] == 1

    def test_apply_scale_returns_result(self):
        """Test that apply_scale returns the result in dry-run mode."""
        handler = HPAHandler(dry_run=True)

        planned = handler.plan_scale("default", "test", 10, 5)
        result = handler.apply_scale(planned)

        assert result.dry_run is True
        assert result.action == ScaleAction.APPLY


class TestScaleResult:
    """Tests for ScaleResult dataclass."""

    def test_to_dict(self):
        """Test serialization to dictionary."""
        result = ScaleResult(
            namespace="default",
            deployment="test",
            action=ScaleAction.APPLY,
            old_replicas=5,
            new_replicas=10,
            dry_run=True,
            reason="Test reason",
            timestamp=1234567890.0,
        )

        d = result.to_dict()

        assert d["namespace"] == "default"
        assert d["deployment"] == "test"
        assert d["action"] == "apply"
        assert d["old_replicas"] == 5
        assert d["new_replicas"] == 10
        assert d["dry_run"] is True
        assert d["reason"] == "Test reason"
        assert "timestamp" in d