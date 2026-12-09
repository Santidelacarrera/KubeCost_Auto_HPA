"""Privacy and sanitization tests for the pilot ROI report and --anonymize.

Module under test: src/kubecost_auto_hpa/roi_reporter.py (PilotMetrics,
generate_pilot_report). No prior test file covered this module. Covers:
markdown/JSON rendering, anonymization of URLs/IPs/tokens/namespaces,
DRY_RUN=true flag persistence, and the hourly-savings summation.
"""
from __future__ import annotations

from kubecost_auto_hpa.roi_reporter import PilotMetrics, generate_pilot_report


def _metrics(
    namespaces: list[str] | None = None,
    hourly_up: float = 45.50,
    hourly_down: float = 23.30,
    monthly: float = 525.00,
) -> PilotMetrics:
    return PilotMetrics(
        start_date="2026-01-01T00:00:00",
        end_date="2026-01-15T00:00:00",
        total_evaluations=100,
        scale_up_count=12,
        scale_down_count=8,
        scale_up_savings_hourly=hourly_up,
        scale_down_savings_hourly=hourly_down,
        estimated_monthly_savings_usd=monthly,
        dry_run_only=True,
        namespaces_observed=namespaces or ["default"],
        workloads_evaluated=24,
    )


def test_pilot_report_generates_markdown():
    """Report renders valid markdown with expected sections."""
    md = generate_pilot_report(_metrics(), output_format="markdown", anonymize=False)

    assert "# KubeCost Auto-HPA" in md
    assert "DRY_RUN=true" in md
    assert "525.00" in md


def test_pilot_report_generates_json():
    """Report renders valid JSON with the expected fields."""
    json_out = generate_pilot_report(_metrics(), output_format="json", anonymize=False)

    assert '"pilot"' in json_out
    assert '"estimated_monthly_savings_usd"' in json_out
    assert '"dry_run_only": true' in json_out


def test_anonymize_replaces_internal_urls():
    """Internal URLs are replaced with [URL]."""
    md = generate_pilot_report(
        _metrics(namespaces=[
            "http://kubecost.kubecost-system.svc:9003",
            "https://prometheus.monitoring.svc:9090",
        ]),
        output_format="markdown",
        anonymize=True,
    )

    assert "[URL]" in md
    assert "kubecost-system.svc" not in md


def test_anonymize_replaces_internal_ips():
    """RFC1918 and loopback IPs are replaced with [INTERNAL_IP]."""
    md = generate_pilot_report(
        _metrics(namespaces=["10.0.0.1", "192.168.1.100", "172.16.5.5", "127.0.0.1"]),
        output_format="markdown",
        anonymize=True,
    )

    assert "[INTERNAL_IP]" in md
    assert "10.0.0.1" not in md
    assert "192.168.1.100" not in md
    assert "127.0.0.1" not in md


def test_anonymize_replaces_tokens():
    """Long opaque strings and JWTs are replaced with [TOKEN]."""
    md = generate_pilot_report(
        _metrics(namespaces=[
            "abcdefghijklmnopqrstuvwxyz123456",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0",
        ]),
        output_format="markdown",
        anonymize=True,
    )

    assert "[TOKEN]" in md
    assert "abcdefghijklmnopqrstuvwxyz123456" not in md
    assert "eyJhbGciOiJ" not in md


def test_anonymize_replaces_system_namespaces():
    """System namespaces are replaced with [NAMESPACE]."""
    md = generate_pilot_report(
        _metrics(namespaces=["kube-system", "kube-public", "istio-system"]),
        output_format="markdown",
        anonymize=True,
    )

    assert "[NAMESPACE]" in md
    assert "kube-system" not in md
    assert "istio-system" not in md


def test_dry_run_only_flag_in_report():
    """Report always carries the DRY_RUN=true marker."""
    md = generate_pilot_report(_metrics(), output_format="markdown", anonymize=False)

    assert "DRY_RUN=true" in md


def test_hourly_savings_sum():
    """Report shows the sum of scale-up and scale-down hourly savings."""
    md = generate_pilot_report(_metrics(hourly_up=10.0, hourly_down=5.0, monthly=11000.0),
                               output_format="markdown", anonymize=False)

    assert "15.00" in md
