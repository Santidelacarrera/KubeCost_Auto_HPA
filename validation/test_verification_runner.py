"""Verification must distinguish executed checks, omissions and process failures."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


def load_runner(monkeypatch, tmp_path, *flags):
    path = Path(__file__).resolve().parents[1] / "hack/verify_enterprise.py"
    spec = importlib.util.spec_from_file_location("verification_runner", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(sys, "argv", [str(path), "--output", str(tmp_path), *flags])
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **k: "commit\n" if k.get("text") else b"")
    return runner


@pytest.mark.parametrize(
    "strict,skipped,process_code,status,exit_code",
    [(False, 0, 0, "passed", 0), (False, 2, 0, "passed_with_skips", 0),
     (True, 2, 0, "failed", 1), (True, 0, 1, "failed", 1)],
)
def test_report_preserves_skips_and_failures(tmp_path, monkeypatch, strict, skipped,
                                           process_code, status, exit_code):
    path = Path(__file__).resolve().parents[1] / "hack/verify_enterprise.py"
    spec = importlib.util.spec_from_file_location("verification_runner", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    args = [str(path), "--output", str(tmp_path)] + (["--services"] if strict else [])
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setenv("KCA_TEST_POSTGRES_DSN", "configured-for-test")
    monkeypatch.setenv("TEST_REDIS_URL", "configured-for-test")
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **k: "commit\n" if k.get("text") else b"")

    def run(command, **kwargs):
        for arg in command:
            if arg.startswith("--junitxml="):
                Path(arg.split("=", 1)[1]).write_text(
                    f'<testsuites><testsuite tests="3" failures="0" errors="0" skipped="{skipped}"/></testsuites>',
                    encoding="utf-8",
                )
        return subprocess.CompletedProcess(command, process_code)

    monkeypatch.setattr(runner.subprocess, "run", run)
    assert runner.main() == exit_code
    report = json.loads((tmp_path / "results.json").read_text())
    assert report["status"] == status
    assert report["checks"][0]["test_counts"]["skipped"] == skipped
    assert report["finished_at_utc"] >= report["started_at_utc"]


@pytest.mark.parametrize("evidence", [None, "broken XML", '<testsuite tests="0"/>',
                                    '<testsuite tests="1" failures="1"/>', '<testsuite tests="1" errors="1"/>'])
def test_missing_invalid_empty_or_failed_evidence_never_passes(tmp_path, monkeypatch, evidence):
    runner = load_runner(monkeypatch, tmp_path)

    def run(command, **kwargs):
        if evidence is not None:
            for arg in command:
                if arg.startswith("--junitxml="):
                    Path(arg.split("=", 1)[1]).write_text(evidence, encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(runner.subprocess, "run", run)
    assert runner.main() == 1
    report = json.loads((tmp_path / "results.json").read_text())
    assert report["status"] == "failed"
    assert report["checks"][0]["exit_code"] == 1
    assert report["checks"][-1]["name"] == "javascript"


def test_requested_checks_include_restore_compose_and_real_engine(tmp_path, monkeypatch):
    # A local acceptance command must not turn into a cloud deployment or touch
    # the operator's real data merely because it was started from a prod shell.
    for key in ("POSTGRES_DSN", "SAAS_DB_PATH", "REDIS_URL", "ENGINE_ADMIN_TOKEN",
                "TELEMETRY_RETENTION_DAYS", "NEXUS_TELEMETRY_ENABLED", "TARELINE_ENV", "KUBECOST_ENV",
                "KCA_PRODUCTION_REMOTE_CONTEXT", "KCA_PRODUCTION_ENGINE_IMAGE", "KCA_PRODUCTION_PULL_CONFIG",
                "KCA_FAILOVER_ENGINE_IMAGE"):
        monkeypatch.setenv(key, "must-not-be-inherited")
    runner = load_runner(monkeypatch, tmp_path, "--operational", "--integration", "--browser")
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        for key in ("POSTGRES_DSN", "SAAS_DB_PATH", "REDIS_URL", "ENGINE_ADMIN_TOKEN",
                    "TELEMETRY_RETENTION_DAYS", "NEXUS_TELEMETRY_ENABLED", "TARELINE_ENV", "KUBECOST_ENV",
                    "KCA_PRODUCTION_REMOTE_CONTEXT", "KCA_PRODUCTION_ENGINE_IMAGE", "KCA_PRODUCTION_PULL_CONFIG",
                    "KCA_FAILOVER_ENGINE_IMAGE"):
            assert key not in kwargs["env"], key
        assert kwargs["env"]["KUBECONFIG"] == str(tmp_path / "isolated.kubeconfig")
        assert "clusters: []" in Path(kwargs["env"]["KUBECONFIG"]).read_text()
        if "validation/test_postgres_restore.py" in command:
            assert kwargs["env"]["KCA_POSTGRES_RESTORE"] == "1"
        if "validation/test_redis_durability.py" in command:
            assert kwargs["env"]["KCA_REDIS_DURABILITY"] == "1"
        if "validation/test_compose_runtime.py" in command:
            assert kwargs["env"]["KCA_COMPOSE_SMOKE"] == "1"
        if "validation/test_production_profile.py" in command:
            assert kwargs["env"]["KCA_PRODUCTION_PROFILE"] == "1"
            assert kwargs["timeout"] == 1800
        for arg in command:
            if arg.startswith("--junitxml="):
                Path(arg.split("=", 1)[1]).write_text('<testsuite tests="1"/>', encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(runner.subprocess, "run", run)
    assert runner.main() == 0
    report = json.loads((tmp_path / "results.json").read_text())
    assert report["isolation"] == {"application_config_inherited": False, "cloud_context_inherited": False}
    assert ["go", "test", "-tags", "integration", "-count=1", "./..."] in commands
    for test in ("validation/test_postgres_restore.py", "validation/test_compose_runtime.py", "validation/test_production_profile.py", "validation/test_redis_durability.py"):
        assert any(test in command for command in commands)


def test_browser_skip_is_a_failure_when_requested(tmp_path, monkeypatch):
    runner = load_runner(monkeypatch, tmp_path, "--browser")

    def run(command, **kwargs):
        skipped = int("validation/test_console.py" in command)
        for arg in command:
            if arg.startswith("--junitxml="):
                Path(arg.split("=", 1)[1]).write_text(
                    f'<testsuite tests="1" skipped="{skipped}"/>', encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(runner.subprocess, "run", run)
    assert runner.main() == 1
    report = json.loads((tmp_path / "results.json").read_text())
    assert report["checks"][-1]["name"] == "browser"
    assert report["checks"][-1]["exit_code"] == 1


@pytest.mark.parametrize("fault", [None, "missing", "malformed", "wrong-image", "empty", "finding"])
def test_release_scanner_requires_matching_artifact_evidence(tmp_path, monkeypatch, fault):
    path = Path(__file__).resolve().parents[1] / "hack/verify_release_artifacts.py"
    spec = importlib.util.spec_from_file_location("release_verification", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    image_id = "sha256:" + "a" * 64
    monkeypatch.setattr(sys, "argv", [str(path), "--output", str(tmp_path)])
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **kw: json.dumps([{"Id": image_id}]))

    def scan(command, **kwargs):
        dest = tmp_path / Path(command[command.index("--output") + 1]).name
        identity = "other" if fault == "wrong-image" else image_id
        if dest.name.endswith(".cdx.json"):
            properties = [{"name": "aquasecurity:trivy:ImageID", "value": identity}]
            data = {"bomFormat": "CycloneDX", "metadata": {"component": {"properties": properties}},
                    "components": [] if fault == "empty" else [{"name": "lib"}]}
        else:
            result = {"Packages": [{"Name": "lib"}]}
            if fault == "finding":
                result["Vulnerabilities"] = [{"Severity": "HIGH", "FixedVersion": "2"}]
            data = {"ArtifactType": "container_image", "Metadata": {"ImageID": identity},
                    "Results": [] if fault == "empty" else [result]}
        if fault != "missing":
            dest.write_text("invalid" if fault == "malformed" else json.dumps(data), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(runner.subprocess, "run", scan)
    assert runner.main() == int(fault is not None)
    report = json.loads((tmp_path / "results.json").read_text())
    assert report["status"] == ("failed" if fault else "passed")
    for check in report["checks"]:
        invalid = fault is not None and (fault != "finding" or check["name"].endswith("vulnerabilities"))
        assert ("evidence_error" in check) == invalid
        assert ("inventory" in check) != invalid


@pytest.mark.parametrize("fault", [None, "single-platform", "wrong-subject", "missing-provenance",
                                    "empty-inventory", "wrong-config", "mismatched-bytes"])
def test_release_index_requires_evidence_for_each_image(fault):
    path = Path(__file__).resolve().parents[1] / "hack/verify_release_attestations.py"
    spec = importlib.util.spec_from_file_location("attestations", path)
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    contents = {}

    def add(kind, obj):
        raw = json.dumps(obj).encode()
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        contents[kind, digest] = raw
        return digest

    manifests = []
    for arch in ("amd64", "arm64"):
        if arch == "arm64" and fault == "single-platform":
            break
        issue = fault if arch == "arm64" else None
        config = add("blob", {"os": "linux", "architecture": "386" if issue == "wrong-config" else arch})
        image = add("manifest", {"config": {"digest": config}})
        manifests.append({"platform": {"os": "linux", "architecture": arch}, "digest": image})
        layers = []
        for kind, predicate in [
            ("https://spdx.dev/Document", {"spdxVersion": "SPDX-2.3", "packages": [] if issue == "empty-inventory" else [{"name": "lib"}]}),
            ("https://slsa.dev/provenance/v1", {"buildDefinition": {"buildType": "https://mobyproject.org/buildkit@v1",
                                                                     "resolvedDependencies": [{"uri": "pkg:docker/base"}]}}),
        ]:
            if issue == "missing-provenance" and kind.endswith("/v1"):
                continue
            subject = manifests[0]["digest"] if issue == "wrong-subject" else image
            statement = add("blob", {"_type": "https://in-toto.io/Statement/v1", "predicateType": kind,
                                     "predicate": predicate, "subject": [{"digest": {"sha256": subject[7:]}}]})
            layers.append({"mediaType": "application/vnd.in-toto+json", "digest": statement,
                           "annotations": {"in-toto.io/predicate-type": kind}})
        manifests.append({"digest": add("manifest", {"layers": layers}), "annotations": {
            "vnd.docker.reference.type": "attestation-manifest", "vnd.docker.reference.digest": image}})
    index = add("manifest", {"manifests": manifests})
    if fault == "mismatched-bytes":
        contents["manifest", index] += b" "

    def fetch(kind, digest):
        return contents[kind, digest]

    if fault:
        with pytest.raises(ValueError):
            verifier.verify_release_index(index, fetch)
    else:
        assert set(verifier.verify_release_index(index, fetch)["platforms"]) == {"linux/amd64", "linux/arm64"}
