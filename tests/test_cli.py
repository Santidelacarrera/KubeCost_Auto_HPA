"""Tests for the kubecost-auto-hpa CLI and the pilot report inputs."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kubecost_auto_hpa import cli
from kubecost_auto_hpa.config import load_config
from kubecost_auto_hpa.roi_reporter import PilotMetrics, generate_pilot_report

ENV_KEYS = (
    "DRY_RUN",
    "MIN_REPLICAS",
    "MAX_REPLICAS",
    "COOLDOWN_SECONDS",
    "LICENSE_MODE",
    "OBSERVE_ONLY",
    "ENABLE_SPOT_DRAIN",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_run_json_output_is_parseable(capsys):
    # The human banner used to precede the JSON document, so `run | jq` failed.
    assert cli.main(["run"]) == 0
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert doc["mode"] == "dry-run"
    assert doc["config"]["min_replicas"] == 1


def test_run_yaml_output_is_emitted(capsys):
    assert cli.main(["run", "--output-format", "yaml"]) == 0
    out = capsys.readouterr().out
    assert 'mode: "dry-run"' in out
    assert "  min_replicas: 1" in out


def test_run_table_output_is_human_readable(capsys):
    assert cli.main(["run", "--output-format", "table"]) == 0
    out = capsys.readouterr().out
    assert "Mode: dry-run" in out
    assert "Guardrails: min=1" in out


def test_run_reports_bad_config_without_traceback(monkeypatch, capsys):
    monkeypatch.setenv("MIN_REPLICAS", "abc")
    assert cli.main(["run"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Configuration error: Invalid configuration:")


def test_load_config_names_non_numeric_values(monkeypatch):
    monkeypatch.setenv("MAX_REPLICAS", "ten")
    with pytest.raises(ValueError, match=r"^Invalid configuration:"):
        load_config()


def test_pilot_report_without_metrics_is_labelled_sample(capsys):
    assert cli.main(["pilot-report"]) == 0
    captured = capsys.readouterr()
    assert "SAMPLE DATA" in captured.out
    assert "SAMPLE report" in captured.err


def test_pilot_report_json_sample_is_flagged(capsys):
    assert cli.main(["pilot-report", "--format", "json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["summary"]["sample_data"] is True
    assert doc["summary"]["status"] == "sample_not_measured"


def test_pilot_report_from_metrics_file(tmp_path, capsys):
    metrics = {
        "start_date": "2026-11-01",
        "end_date": "2026-11-15",
        "total_evaluations": 7,
        "scale_up_count": 1,
        "scale_down_count": 2,
        "scale_up_savings_hourly": 0.0,
        "scale_down_savings_hourly": 1.25,
        "estimated_monthly_savings_usd": 912.5,
        "namespaces_observed": ["shop"],
        "workloads_evaluated": 3,
    }
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps(metrics), encoding="utf-8")
    assert cli.main(["pilot-report", "--metrics-file", str(path)]) == 0
    captured = capsys.readouterr()
    assert "SAMPLE DATA" not in captured.out
    assert "912.50" in captured.out
    assert captured.err == ""


def test_pilot_report_rejects_unknown_metrics_fields(tmp_path, capsys):
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps({"start_date": "x", "bogus": 1}), encoding="utf-8")
    assert cli.main(["pilot-report", "--metrics-file", str(path)]) == 1
    assert "bogus" in capsys.readouterr().err


def test_pilot_report_rejects_missing_metrics_fields(tmp_path, capsys):
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps({"start_date": "x"}), encoding="utf-8")
    assert cli.main(["pilot-report", "--metrics-file", str(path)]) == 1
    assert "Cannot read pilot metrics" in capsys.readouterr().err


def test_pilot_report_rejects_non_positive_days(capsys):
    assert cli.main(["pilot-report", "--days", "0"]) == 1
    assert "--days" in capsys.readouterr().err


def test_applied_pilot_does_not_claim_no_mutations():
    metrics = PilotMetrics(
        start_date="a",
        end_date="b",
        total_evaluations=1,
        scale_up_count=0,
        scale_down_count=1,
        scale_up_savings_hourly=0.0,
        scale_down_savings_hourly=1.0,
        estimated_monthly_savings_usd=730.0,
        dry_run_only=False,
    )
    md = generate_pilot_report(metrics)
    assert "DRY_RUN=true" not in md
    assert "Cluster mutations: **none**" not in md
    doc = json.loads(generate_pilot_report(metrics, output_format="json"))
    assert doc["summary"]["mode"] == "apply"
    assert doc["summary"]["status"] == "pilot_complete_applied"


def test_import_does_not_configure_root_logging():
    # Importing the library must leave the host application's logging alone.
    code = (
        "import logging, kubecost_auto_hpa; "
        "print(len(logging.getLogger().handlers))"
    )
    src = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([src, os.environ.get("PYTHONPATH", "")])}
    out = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env
    ).stdout.strip()
    assert out == "0"
    assert logging.getLogger("kubecost_auto_hpa").handlers


@pytest.mark.parametrize("command", [[], ["run"], ["validate-config"], ["pilot-report"]])
def test_every_subcommand_has_help(command, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([*command, "--help"])
    assert exc.value.code == 0
    assert "usage: kubecost-auto-hpa" in capsys.readouterr().out


def test_run_describes_itself_as_a_skeleton(capsys):
    assert cli.main(["run"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert "nothing was evaluated or changed" in doc["warning"]


def test_run_has_no_dry_run_false_flag(capsys):
    # --dry-run only forces dry-run on; turning it off is DRY_RUN=false.
    with pytest.raises(SystemExit) as exc:
        cli.main(["run", "--dry-run=false"])
    assert exc.value.code == 2
    assert "--dry-run" in capsys.readouterr().err


@pytest.mark.parametrize("key", ["DRY_RUN", "OBSERVE_ONLY", "ENABLE_SPOT_DRAIN"])
def test_misspelt_boolean_is_rejected_not_read_as_false(monkeypatch, capsys, key):
    # DRY_RUN=ture used to read as false and put `run` in apply mode.
    monkeypatch.setenv(key, "ture")
    assert cli.main(["validate-config"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Configuration error: Invalid configuration:")
    assert key in err


def test_validate_config_reports_valid_settings(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN", "off")
    monkeypatch.setenv("MAX_REPLICAS", "7")
    assert cli.main(["validate-config"]) == 0
    out = capsys.readouterr().out
    assert "DRY_RUN=False" in out
    assert "MAX_REPLICAS=7" in out
