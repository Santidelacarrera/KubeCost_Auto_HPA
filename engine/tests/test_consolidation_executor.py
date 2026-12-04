"""Unit tests for the consolidation executor."""

import json
import time
from unittest.mock import Mock, patch

import pytest

from kubecost_engine.binpacking import NodeBinPacker, NodeState, PodPlacement
from kubecost_engine.consolidation_executor import (
    ConsolidationExecutor,
    ConsolidationPlan,
    ConsolidationResult,
    NodeSnapshot,
    SnapshotSignature,
    build_consolidation_plan_from_cluster,
    consolidate_nodes,
    evaluate_consolidation_readiness,
    execute_consolidation,
    recover_from_interruption,
)


class TestNodeSnapshot:
    """Tests for NodeSnapshot creation and serialization."""

    def test_snapshot_from_node_dict(self):
        node = {
            "metadata": {
                "uid": "test-uid-123",
                "name": "test-node",
                "labels": {"topology.kubernetes.io/zone": "us-east-1a"},
                "annotations": {},
            },
            "spec": {
                "unschedulable": False,
                "taints": [],
                "labels": {},
            },
            "status": {
                "capacity": {
                    "cpu": "4000m",
                    "memory": "16384Mi",
                },
                "allocatable": {
                    "cpu": "4000m",
                    "memory": "16384Mi",
                },
                "conditions": [
                    {"type": "Ready", "status": "True"},
                    {"type": "MemoryPressure", "status": "False"},
                ],
            },
        }

        executor = ConsolidationExecutor(hmac_secret="test-secret")
        snapshot = executor.snapshot_node(node)

        assert snapshot.uid == "test-uid-123"
        assert snapshot.name == "test-node"
        assert snapshot.readiness_condition == "True"
        assert snapshot.cpu_capacity_millicores == 4000
        assert snapshot.memory_capacity_mib == 16384

    def test_snapshot_to_dict(self):
        snapshot = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={"zone": "us-east-1a"},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        d = snapshot.to_dict()
        assert d["uid"] == "uid-1"
        assert d["name"] == "node-1"
        assert d["ready"] is True
        assert "status" in d


class TestSnapshotSignature:
    """Tests for HMAC snapshot signing and verification."""

    def test_sign_and_verify(self):
        snapshot = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        secret = "test-hmac-secret"
        executor = ConsolidationExecutor(hmac_secret=secret)
        sig = executor.sign_snapshot(snapshot)

        assert sig.verify(secret) is True

    def test_signature_fails_with_wrong_secret(self):
        snapshot = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        executor = ConsolidationExecutor(hmac_secret="secret1")
        sig = executor.sign_snapshot(snapshot)

        assert sig.verify("secret2") is False

    def test_signature_fails_on_tampering(self):
        snapshot = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        executor = ConsolidationExecutor(hmac_secret="secret")
        sig = executor.sign_snapshot(snapshot)

        # Create a new signature object with tampered snapshot but original signature
        tampered_snapshot = NodeSnapshot(
            uid="uid-2",  # Changed UID
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        bad_sig = SnapshotSignature(
            snapshot=tampered_snapshot,
            signature=sig.signature,
            signed_at=sig.signed_at,
        )

        assert bad_sig.verify("secret") is False


class TestConsolidationPlan:
    """Tests for ConsolidationPlan creation."""

    def test_plan_from_binpacking_result(self):
        # Create test nodes
        node1 = NodeState(
            name="node-1",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=3000,
            allocated_memory_mib=10000,
            pods=[PodPlacement("pod-a", "default", 3000, 10000)],
        )

        node2 = NodeState(
            name="node-2",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=400,
            allocated_memory_mib=2000,
            pods=[PodPlacement("pod-b", "default", 400, 2000)],
        )

        packer = NodeBinPacker()
        result = packer.optimize_cluster([node1, node2])

        plan = ConsolidationPlan.from_binpacking_result(
            binpacking_result=result,
            cluster_id="test-cluster",
            nodes=[node1, node2],
            hmac_secret="test-secret",
        )

        assert plan.plan_id.startswith("plan-")
        assert plan.cluster_id == "test-cluster"
        assert "node-2" in plan.candidate_nodes
        assert plan.monthly_savings_usd > 0
        assert len(plan.snapshot_signatures) == 1
        assert "node-2" in plan.snapshot_signatures


class TestConsolidationExecutor:
    """Tests for the ConsolidationExecutor class."""

    def test_lease_acquisition(self):
        executor = ConsolidationExecutor(hmac_secret="test-secret", lease_ttl_seconds=60)

        # First acquisition should succeed
        assert executor.acquire_lease("lease-1") is True

        # Second should fail (already held)
        assert executor.acquire_lease("lease-1") is False

        # Release and re-acquire
        executor.release_lease("lease-1")
        assert executor.acquire_lease("lease-1") is True

    def test_lease_expiration(self):
        executor = ConsolidationExecutor(hmac_secret="test-secret", lease_ttl_seconds=1)

        assert executor.acquire_lease("lease-exp") is True
        assert executor.verify_lease("lease-exp") is True

        # Wait for expiration
        time.sleep(1.1)
        assert executor.verify_lease("lease-exp") is False

        # Should be able to acquire again
        assert executor.acquire_lease("lease-exp") is True

    def test_execute_drain_success(self):
        # Create a simple plan
        node = NodeState(
            name="node-1",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=400,
            allocated_memory_mib=2000,
            pods=[PodPlacement("pod-b", "default", 400, 2000)],
        )

        packer = NodeBinPacker()
        result = packer.optimize_cluster([node])

        plan = ConsolidationPlan.from_binpacking_result(
            binpacking_result=result,
            cluster_id="test-cluster",
            nodes=[node],
            hmac_secret="test-secret",
        )

        executor = ConsolidationExecutor(hmac_secret="test-secret")
        result = executor.execute_drain(plan=plan, node_name="node-1")

        assert result.success is True
        assert result.action == "cordon"


class TestPredriveSafety:
    """Tests for predrive safety checks."""

    def test_predrive_passes_for_safe_pods(self):
        executor = ConsolidationExecutor(hmac_secret="test-secret")

        node = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        pods = [{
            "metadata": {
                "name": "safe-pod",
                "namespace": "default",
                "annotations": {},
            },
            "spec": {
                "volumes": [],
            },
        }]

        safe, reason = executor.check_predrive_safety(node, pods)
        assert safe is True
        assert "passed" in reason

    def test_predrive_fails_on_pdb_protected_pod(self):
        executor = ConsolidationExecutor(hmac_secret="test-secret")

        node = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=False,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        pods = [{
            "metadata": {
                "name": "protected-pod",
                "namespace": "default",
                "annotations": {
                    "cluster-autoscaler.kubernetes.io/safe-to-evict": "false",
                },
            },
            "spec": {
                "volumes": [],
            },
        }]

        safe, reason = executor.check_predrive_safety(node, pods)
        assert safe is False
        assert "PDB" in reason or "protected" in reason


class TestRecovery:
    """Tests for interruption recovery."""

    def test_recover_same_node(self):
        expected = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=True,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        current = {
            "metadata": {"uid": "uid-1", "name": "node-1"},
            "spec": {"unschedulable": True},
        }

        can_recover, reason = recover_from_interruption(
            plan=None,
            node_name="node-1",
            current_node_state=current,
            expected_snapshot=expected,
        )

        assert can_recover is True

    def test_recover_fails_on_uid_change(self):
        expected = NodeSnapshot(
            uid="uid-1",
            name="node-1",
            labels={},
            annotations={},
            spec_unschedulable=True,
            spec_taints=[],
            spec_labels={},
            readiness_condition="True",
            memory_capacity_mib=16384,
            cpu_capacity_millicores=4000,
            allocated_cpu_millicores=2000,
            allocated_memory_mib=8192,
        )

        current = {
            "metadata": {"uid": "uid-2", "name": "node-1"},
            "spec": {"unschedulable": True},
        }

        can_recover, reason = recover_from_interruption(
            plan=None,
            node_name="node-1",
            current_node_state=current,
            expected_snapshot=expected,
        )

        assert can_recover is False
        assert "UID changed" in reason


class TestConsolidationReadiness:
    """Tests for consolidation readiness evaluation."""

    def test_ready_node(self):
        node1 = NodeState(
            name="node-1",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=3000,
            allocated_memory_mib=10000,
            pods=[PodPlacement("pod-a", "default", 3000, 10000)],
        )

        node2 = NodeState(
            name="node-2",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=400,
            allocated_memory_mib=2000,
            pods=[PodPlacement("pod-b", "default", 400, 2000)],
        )

        packer = NodeBinPacker()
        result = packer.optimize_cluster([node1, node2])

        plan = ConsolidationPlan.from_binpacking_result(
            binpacking_result=result,
            cluster_id="test-cluster",
            nodes=[node1, node2],
            hmac_secret="test-secret",
        )

        # node-2 is the drainable one
        ready, reason = evaluate_consolidation_readiness(
            plan=plan,
            node_name="node-2",
            current_node_state={"spec": {"unschedulable": False}},
        )

        assert ready is True

    def test_not_ready_already_cordoned(self):
        node1 = NodeState(
            name="node-1",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=3000,
            allocated_memory_mib=10000,
            pods=[PodPlacement("pod-a", "default", 3000, 10000)],
        )

        node2 = NodeState(
            name="node-2",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=400,
            allocated_memory_mib=2000,
            pods=[PodPlacement("pod-b", "default", 400, 2000)],
        )

        packer = NodeBinPacker()
        result = packer.optimize_cluster([node1, node2])

        plan = ConsolidationPlan.from_binpacking_result(
            binpacking_result=result,
            cluster_id="test-cluster",
            nodes=[node1, node2],
            hmac_secret="test-secret",
        )

        # Check readiness for node-2 which is the drainable one
        ready, reason = evaluate_consolidation_readiness(
            plan=plan,
            node_name="node-2",
            current_node_state={"spec": {"unschedulable": True}},
        )

        assert ready is False
        assert "already cordoned" in reason


class TestConvenienceFunctions:
    """Tests for convenience functions."""

    def test_consolidate_empty_cluster(self):
        plan = consolidate_nodes(
            nodes_data=[],
            hmac_secret="test-secret",
            cluster_id="test-cluster",
        )

        assert plan.candidate_nodes == []
        assert plan.monthly_savings_usd == 0.0

    def test_consolidate_with_nodes(self):
        nodes = [{
            "metadata": {
                "name": "node-1",
                "labels": {
                    "node.kubernetes.io/instance-type": "m6i.xlarge",
                    "topology.kubernetes.io/zone": "us-east-1a",
                },
            },
            "status": {
                "capacity": {
                    "cpu": "4000m",
                    "memory": "16384Mi",
                },
                "allocatable": {
                    "cpu": "4000m",
                    "memory": "16384Mi",
                },
                "ready": True,
            },
            "spec": {
                "unschedulable": False,
                "taints": [],
            },
            "pods": [],
            "monthly_cost_usd": 140.0,
            "cluster_id": "test-cluster",
        }]

        plan = consolidate_nodes(
            nodes_data=nodes,
            hmac_secret="test-secret",
            cluster_id="test-cluster",
        )

        assert isinstance(plan, ConsolidationPlan)
        assert plan.cluster_id == "test-cluster"


class TestExecuteConsolidation:
    """Tests for execute_consolidation function."""

    def test_execute_calls_executor(self):
        node = NodeState(
            name="node-1",
            instance_type="m6i.xlarge",
            zone="us-east-1a",
            monthly_cost_usd=140.0,
            total_cpu_millicores=4000,
            total_memory_mib=16384,
            allocated_cpu_millicores=400,
            allocated_memory_mib=2000,
            pods=[PodPlacement("pod-b", "default", 400, 2000)],
        )

        packer = NodeBinPacker()
        result = packer.optimize_cluster([node])

        plan = ConsolidationPlan.from_binpacking_result(
            binpacking_result=result,
            cluster_id="test-cluster",
            nodes=[node],
            hmac_secret="test-secret",
        )

        result = execute_consolidation(
            plan=plan,
            node_name="node-1",
            hmac_secret="test-secret",
        )

        assert isinstance(result, ConsolidationResult)
        assert result.plan_id == plan.plan_id
        assert result.node == "node-1"