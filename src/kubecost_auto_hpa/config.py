"""Configuration for KubeCost Auto-HPA via environment variables with dry-run safety."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


def _env_bool(name: str, default: str) -> bool:
    """Read a boolean environment variable strictly.

    An unrecognised value raises ValueError instead of reading as false: a typo
    such as DRY_RUN=ture must not silently turn dry-run off.
    """
    raw = os.getenv(name, default).strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    choices = "/".join(_TRUE + _FALSE)
    raise ValueError(f"{name} must be one of {choices}, got {raw!r}")


@dataclass
class Config:
    """Configuration validated from environment variables with safe defaults."""

    # Dry-run safety: always on by default to prevent accidental production changes
    dry_run: bool = field(default_factory=lambda: _env_bool("DRY_RUN", "true"))

    # Guardrails for replica counts
    min_replicas: int = field(default_factory=lambda: int(os.getenv("MIN_REPLICAS", "1")))
    max_replicas: int = field(default_factory=lambda: int(os.getenv("MAX_REPLICAS", "100")))
    max_scale_step: int = field(default_factory=lambda: int(os.getenv("MAX_SCALE_STEP", "4")))
    cooldown_seconds: int = field(default_factory=lambda: int(os.getenv("COOLDOWN_SECONDS", "300")))

    # PID Controller parameters (anti-windup, smoothing, deadband)
    # These control how aggressively we respond to metric changes
    kp: float = field(default_factory=lambda: float(os.getenv("KP", "0.5")))
    ki: float = field(default_factory=lambda: float(os.getenv("KI", "0.01")))
    kd: float = field(default_factory=lambda: float(os.getenv("KD", "0.1")))
    deadband_percent: float = field(default_factory=lambda: float(os.getenv("DEADBAND_PERCENT", "5.0")))

    # EWMA smoothing factor for metric stability (0.0-1.0, higher = more stable)
    ewma_alpha: float = field(default_factory=lambda: float(os.getenv("EWMA_ALPHA", "0.3")))

    # Rate limiting (token bucket) for API calls
    rate_limit_requests_per_minute: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_RPM", "60")))
    rate_limit_burst: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_BURST", "10")))

    # Circuit breaker settings for Kubecost API calls
    circuit_breaker_timeout_seconds: int = field(default_factory=lambda: int(os.getenv("CB_TIMEOUT", "30")))
    circuit_breaker_failure_threshold: int = field(default_factory=lambda: int(os.getenv("CB_FAILURES", "5")))

    # API endpoints
    kubecost_url: str = field(default_factory=lambda: os.getenv("KUBECOST_URL", "http://kubecost.kubecost-system.svc:9003"))
    prometheus_url: str = field(default_factory=lambda: os.getenv("PROMETHEUS_URL", "http://prometheus-server.monitoring:80"))
    kube_api_host: str = field(default_factory=lambda: os.getenv("KUBERNETES_SERVICE_HOST", "https://kubernetes.default.svc"))
    kube_api_port: str = field(default_factory=lambda: os.getenv("KUBERNETES_SERVICE_PORT", "443"))

    # Credentials (optional for production)
    kubecost_token: str | None = field(default_factory=lambda: os.getenv("KUBECOST_TOKEN"))

    # API timeouts
    http_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("HTTP_TIMEOUT", "10.0")))
    http_connect_timeout: float = field(default_factory=lambda: float(os.getenv("CONNECT_TIMEOUT", "5.0")))

    # Evaluation window
    window_minutes: int = field(default_factory=lambda: int(os.getenv("WINDOW_MINUTES", "60")))

    # Feature flags
    enable_spot_drain: bool = field(default_factory=lambda: _env_bool("ENABLE_SPOT_DRAIN", "false"))
    observe_only: bool = field(default_factory=lambda: _env_bool("OBSERVE_ONLY", "true"))

    # Licensing mode: community, pilot, enterprise
    license_mode: str = field(default_factory=lambda: os.getenv("LICENSE_MODE", "community"))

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
        if not (0.0 <= self.kp <= 10.0):
            issues.append("kp must be in range [0, 10]")
        if not (0.0 <= self.ki <= 1.0):
            issues.append("ki must be in range [0, 1]")
        if not (0.0 <= self.kd <= 5.0):
            issues.append("kd must be in range [0, 5]")
        if not (0.0 <= self.deadband_percent <= 50.0):
            issues.append("deadband_percent must be in range [0, 50]")
        if not (0.0 <= self.ewma_alpha <= 1.0):
            issues.append("ewma_alpha must be in range [0, 1]")
        if self.http_timeout_seconds < 0.1 or self.http_timeout_seconds > 300:
            issues.append("http_timeout_seconds must be in range [0.1, 300]")
        if self.circuit_breaker_failure_threshold < 1:
            issues.append("circuit_breaker_failure_threshold must be >= 1")
        if self.license_mode not in ("community", "pilot", "enterprise"):
            issues.append("license_mode must be one of: community, pilot, enterprise")

        return issues


def load_config() -> Config:
    """Load and validate configuration from environment.

    Raises:
        ValueError: an environment variable is not a valid number, or the
            values fail ``Config.validate``. The message always starts with
            "Invalid configuration:".
    """
    try:
        config = Config()
    except ValueError as exc:  # e.g. MIN_REPLICAS=abc
        raise ValueError(f"Invalid configuration: {exc}") from exc
    issues = config.validate()
    if issues:
        detail = ", ".join(issues)
        raise ValueError(f"Invalid configuration: {detail}")
    return config
