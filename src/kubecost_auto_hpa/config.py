"""Configuration for KubeCost Auto-HPA via environment variables with dry-run safety."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Config:
    """Configuration validated from environment variables with safe defaults."""

    # Dry-run safety: always on by default to prevent accidental production changes
    dry_run: bool = field(default_factory=lambda: os.getenv("DRY_RUN", "true").lower() in ("1", "true", "yes"))

    # Guardrails for replica counts
    min_replicas: int = field(default_factory=lambda: int(os.getenv("MIN_REPLICAS", "1")))
    max_replicas: int = field(default_factory=lambda: int(os.getenv("MAX_REPLICAS", "100")))
    max_scale_step: int = field(default_factory=lambda: int(os.getenv("MAX_SCALE_STEP", "4")))
    cooldown_seconds: int = field(default_factory=lambda: int(os.getenv("COOLDOWN_SECONDS", "300")))

    # API endpoints
    kubecost_url: str = field(default_factory=lambda: os.getenv("KUBECOST_URL", "http://kubecost.kubecost-system.svc:9003"))
    prometheus_url: str = field(default_factory=lambda: os.getenv("PROMETHEUS_URL", "http://prometheus-monster:9090"))
    kube_api_host: str = field(default_factory=lambda: os.getenv("KUBERNETES_SERVICE_HOST", "https://kubernetes.default.svc"))
    kube_api_port: str = field(default_factory=lambda: os.getenv("KUBERNETES_SERVICE_PORT", "443"))

    # Credentials (optional for production)
    kubecost_token: str | None = field(default_factory=lambda: os.getenv("KUBECOST_TOKEN"))

    # Evaluation window
    window_minutes: int = field(default_factory=lambda: int(os.getenv("WINDOW_MINUTES", "60")))

    # Feature flags
    enable_spot_drain: bool = field(default_factory=lambda: os.getenv("ENABLE_SPOT_DRAIN", "false").lower() in ("1", "true", "yes"))
    observe_only: bool = field(default_factory=lambda: os.getenv("OBSERVE_ONLY", "true").lower() in ("1", "true", "yes"))

    # Namespace/deployment selectors
    namespaces: str | None = field(default_factory=lambda: os.getenv("NAMESPACES"))
    deployments: str | None = field(default_factory=lambda: os.getenv("DEPLOYMENTS"))

    @property
    def namespace_list(self) -> list[str]:
        """Get list of namespaces to process."""
        if not self.namespaces:
            return []
        return [n.strip() for n in self.namespaces.split(",") if n.strip()]

    @property
    def deployment_list(self) -> list[str]:
        """Get list of deployments to process."""
        if not self.deployments:
            return []
        return [d.strip() for d in self.deployments.split(",") if d.strip()]

    def validate(self) -> list[str]:
        """Validate configuration and return list of issues."""
        issues = []

        if self.min_replicas < 0:
            issues.append("min_replicas must be >= 0")
        if self.max_replicas < self.min_replicas:
            issues.append("max_replicas must be >= min_replicas")
        if self.max_scale_step < 1:
            issues.append("max_scale_step must be >= 1")
        if self.cooldown_seconds < 0:
            issues.append("cooldown_seconds must be >= 0")
        if self.window_minutes < 1:
            issues.append("window_minutes must be >= 1")

        return issues


def load_config() -> Config:
    """Load and validate configuration from environment."""
    config = Config()
    issues = config.validate()
    if issues:
        raise ValueError(f"Invalid configuration: {', '.join(issues)}")
    return config
