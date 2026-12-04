"""A heartbeat may advance resourceVersion; ownership and safety must not change."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest


spec = importlib.util.spec_from_file_location("consolidation_node", Path(__file__).resolve().parents[1] / "hack/consolidate_node.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def node():
    return {"metadata": {"uid": "node-uid", "resourceVersion": "1", "labels": {runner.OPT_IN: "true"}},
            "spec": {}, "status": {"conditions": [{"type": "Ready", "status": "True", "lastHeartbeatTime": "before"}]}}


def patched(original):
    result = deepcopy(original)
    result["metadata"]["annotations"] = {runner.MARKER: "plan"}
    result["spec"]["unschedulable"] = True
    return result


def test_heartbeat_race_retries_with_fresh_atomic_preconditions():
    original = node()
    patches = []
    reads = []

    def kube(*command):
        if command[0] == "get":
            current = deepcopy(original)
            current["metadata"]["resourceVersion"] = str(len(reads) + 2)
            current["status"]["conditions"][0]["lastHeartbeatTime"] = "after"
            reads.append(current)
            return current
        patch = json.loads(command[command.index("-p") + 1])
        patches.append(patch)
        if len(patches) == 1:
            raise subprocess.CalledProcessError(1, command)
        return patched(reads[-1])

    assert runner.patch_node(kube, "worker", original, "plan", True)["spec"]["unschedulable"]
    assert [p[1]["value"] for p in patches] == ["2", "3"]
    assert all(p[0]["value"] == original["metadata"]["uid"] for p in patches)


@pytest.mark.parametrize("change", ["uid", "owner", "opt-out", "cordon", "pressure", "deleting", "capacity"])
def test_revalidation_refuses_changed_node_without_patching(change):
    original = node()
    current = deepcopy(original)
    if change == "uid":
        current["metadata"]["uid"] = "replacement-node"
    elif change == "owner":
        current["metadata"]["annotations"] = {runner.MARKER: "someone-else"}
    elif change == "opt-out":
        current["metadata"]["labels"][runner.OPT_IN] = "false"
    elif change == "cordon":
        current["spec"]["unschedulable"] = True
    elif change == "pressure":
        current["status"]["conditions"].append({"type": "MemoryPressure", "status": "True"})
    elif change == "deleting":
        current["metadata"]["deletionTimestamp"] = "now"
    else:
        current["status"]["allocatable"] = {"cpu": "1"}

    def kube(*command):
        assert command[0] == "get", "changed node must not be patched"
        return current

    with pytest.raises(RuntimeError, match="safety state changed"):
        runner.patch_node(kube, "worker", original, "plan", True)


def test_committed_patch_with_failed_response_is_confirmed_without_replay():
    original = node()
    calls = []

    def kube(*command):
        if command[0] == "get":
            return patched(original) if calls else original
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)

    assert runner.patch_node(kube, "worker", original, "plan", True) == patched(original)
    assert len(calls) == 1


def test_recovery_never_removes_another_plans_reservation():
    original = patched(node())
    current = patched(node())
    current["metadata"]["annotations"][runner.MARKER] = "other-plan"

    def kube(*command):
        assert command[0] == "get"
        return current

    with pytest.raises(RuntimeError, match="safety state changed"):
        runner.patch_node(kube, "worker", original, "plan", False)


def test_patch_retries_are_bounded():
    calls = []
    original = node()

    def kube(*command):
        if command[0] == "get":
            return original
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)

    with pytest.raises(subprocess.CalledProcessError):
        runner.patch_node(kube, "worker", original, "plan", True)
    assert len(calls) == 3
