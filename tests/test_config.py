"""Tests for the configuration module."""
from __future__ import annotations

import os
import pytest
from kubecost_auto_hpa.config import Config, load_config


class TestConfig:
    """Tests for Config class."""

    def test_default_values(self, monkeypatch):
        """Test default configuration values."""
        # Clear any env vars that might affect defaults
        for key in ["DRY_RUN", "MIN_REPLICAS", "MAX_REPLICAS", "COOLDOWN_SECONDS", "WINDOW_MINUTES"]:
            monkeypatch.delenv(key, raising=False)

        config = Config()
        assert config.dry_run is True  # Default is safe
        assert config.min_replicas == 1
        assert config.max_replicas == 100
        assert config.cooldown_seconds == 300
        assert config.max_scale_step == 4
        assert config.window_minutes == 60
        assert config.observe_only is True  # Default is observe-only

    def test_dry_run_can_be_disabled(self, monkeypatch):
        """Test that dry-run can be explicitly disabled."""
        monkeypatch.setenv("DRY_RUN", "false")
        config = Config()
        assert config.dry_run is False

    def test_guardrails_validation(self, monkeypatch):
        """Test validation of guardrail values."""
        monkeypatch.setenv("MIN_REPLICAS", "-1")
        with pytest.raises(ValueError, match="min_replicas must be >= 0"):
            load_config()

    def test_max_replicas_must_be_greater(self, monkeypatch):
        """Test that max_replicas >= min_replicas."""
        monkeypatch.setenv("MIN_REPLICAS", "10")
        monkeypatch.setenv("MAX_REPLICAS", "5")
        with pytest.raises(ValueError, match="max_replicas must be >= min_replicas"):
            load_config()

    def test_namespace_list_parsing(self, monkeypatch):
        """Test parsing of namespace list."""
        monkeypatch.setenv("NAMESPACES", " default,kube-system,monitoring ")
        config = Config()
        assert config.namespace_list == ["default", "kube-system", "monitoring"]

    def test_deployment_list_parsing(self, monkeypatch):
        """Test parsing of deployment list."""
        monkeypatch.setenv("DEPLOYMENTS", "web-api,worker-queue,")
        config = Config()
        assert config.deployment_list == ["web-api", "worker-queue"]

    def test_load_config_valid(self, monkeypatch):
        """Test successful config loading."""
        for key in ["DRY_RUN", "MIN_REPLICAS", "MAX_REPLICAS", "COOLDOWN_SECONDS", "WINDOW_MINUTES"]:
            monkeypatch.delenv(key, raising=False)

        config = load_config()
        assert config.dry_run is True
        assert config.min_replicas == 1
        assert config.max_replicas == 100