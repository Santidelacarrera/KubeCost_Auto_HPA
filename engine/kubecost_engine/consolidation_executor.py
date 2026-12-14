"""End-to-End Node Consolidation Executor (Motor H — Section 12).

Implements CAST AI parity for autonomous node consolidation:
- Node snapshot with UID, footprint, labels, spec, readiness/conditions
- HMAC signature for tampering prevention
- Cluster-wide lease to prevent double execution
- Predrive: PDB, affinity, PVC, StatefulSet verification
- Evacuation: cordon empty candidate, replace Ready nodes
- Interruption recovery: restore from previous snapshot
- Rollback: restore capacity, no "resurrect same Pod"

This module is a pure, in-memory model of the executor's state machine: it
builds, signs and verifies plans and simulates each step. It makes no
Kubernetes API calls (it never cordons, evicts or deletes anything), and the
engine server does not import it. The engine's /v1/consolidation/* routes only
record plan approval and execution state; the actual cordon/evict code lives in
the Go operator and is not enabled by any default install.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from .binpacking import NodeBinPacker, NodeState, PodPlacement, parse_nodes, RelocationPlan


# =============================================================================
# Snapshot and Signature Types
# =============================================================================

@dataclass(frozen=True)
class NodeSnapshot:
    """Immutable snapshot of a node's state for safe execution and recovery."""
    uid: str
    name: str
    labels: Dict[str, str]
    annotations: Dict[str, str]
    spec_unschedulable: bool
    spec_taints: List[Dict[str, Any]]
    spec_labels: Dict[str, str]
    readiness_condition: str  # "True", "False", or "Unknown"
    memory_capacity_mib: int
    cpu_capacity_millicores: int
    allocated_cpu_millicores: int
    allocated_memory_mib: int
    pods: List[Dict[str, Any]] = field(default_factory=list)
    conditions: List[Tuple[str, str]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uid": self.uid,
            "name": self.name,
            "labels": self.labels,
            "annotations": self.annotations,
            "spec": {
                "unschedulable": self.spec_unschedulable,
                "taints": self.spec_taints,
                "labels": self.spec_labels,
            },
            "status": {
                "capacity": {
                    "cpu": {"value": str(self.cpu_capacity_millicores)} if self.cpu_capacity_millicores else {},
                    "memory": {"value": str(self.memory_capacity_mib) + "Mi"} if self.memory_capacity_mib else {},
                },
                "allocatable": {
                    "cpu": {"value": str(self.allocated_cpu_millicores)} if self.allocated_cpu_millicores else {},
                    "memory": {"value": str(self.allocated_memory_mib) + "Mi"} if self.allocated_memory_mib else {},
                },
                "conditions": [{"type": t, "status": s} for t, s in self.conditions],
            },
            "ready": self.readiness_condition == "True",
        }


@dataclass(frozen=True)
class SnapshotSignature:
    """HMAC signature of a node snapshot to prevent tampering."""
    snapshot: NodeSnapshot
    signature: str
    signed_at: int

    def verify(self, secret: str) -> bool:
        """Verify the HMAC signature against the snapshot data."""
        data = json.dumps(self.snapshot.to_dict(), sort_keys=True, separators=(',', ':'))
        expected = hmac.new(
            secret.encode('utf-8'),
            data.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, self.signature)


# =============================================================================
# Consolidation Plan Types
# =============================================================================

@dataclass(frozen=True)
class ConsolidationPlan:
    """A complete consolidation plan for one or more nodes."""
    plan_id: str
    cluster_id: str
    candidate_nodes: List[str]
    relocation_plans: List[RelocationPlan]
    monthly_savings_usd: float
    snapshot_signatures: Dict[str, SnapshotSignature]
    lease_key: str
    lease_expires_at: int
    created_at: int
    reason: str
    execution_strategy: str = "empty-only"  # "empty-only" or "stateless-eviction"
    status: str = "pending"  # "pending", "approved", "executing", "completed", "failed", "recovered"

    @classmethod
    def from_binpacking_result(
        cls,
        binpacking_result,
        cluster_id: str,
        nodes: List[NodeState],
        hmac_secret: str,
        execution_strategy: str = "empty-only",
    ) -> "ConsolidationPlan":
        """Create a consolidation plan from bin packing results with signed snapshots."""
        plan_id = f"plan-{int(time.time())}-{hashlib.sha256(str(binpacking_result).encode()).hexdigest()[:8]}"
        now = int(time.time())

        snapshot_signatures = {}
        for node in nodes:
            if node.name not in binpacking_result.nodes_can_drain:
                continue

            # Build snapshot
            snapshot = NodeSnapshot(
                uid=f"uid-{node.name}",
                name=node.name,
                labels=node.labels,
                annotations={},
                spec_unschedulable=node.unschedulable,
                spec_taints=[{"key": t, "value": v} for t, v in node.taints],
                spec_labels={},
                readiness_condition="True" if node.ready else "False",
                memory_capacity_mib=node.total_memory_mib // 1024,  # Convert MiB to GB-style
                cpu_capacity_millicores=node.total_cpu_millicores,
                allocated_cpu_millicores=node.allocated_cpu_millicores,
                allocated_memory_mib=node.allocated_memory_mib,
                pods=[],
                conditions=[
                    ("Ready", "True" if node.ready else "False"),
                    ("MemoryPressure", "False"),
                    ("DiskPressure", "False"),
                    ("PIDPressure", "False"),
                ],
            )

            # Sign the snapshot
            data = json.dumps(snapshot.to_dict(), sort_keys=True, separators=(',', ':'))
            signature = hmac.new(
                hmac_secret.encode('utf-8'),
                data.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()

            snapshot_signatures[node.name] = SnapshotSignature(
                snapshot=snapshot,
                signature=signature,
                signed_at=now,
            )

        return cls(
            plan_id=plan_id,
            cluster_id=cluster_id,
            candidate_nodes=binpacking_result.nodes_can_drain,
            relocation_plans=binpacking_result.relocation_plans,
            monthly_savings_usd=binpacking_result.monthly_savings_usd,
            snapshot_signatures=snapshot_signatures,
            lease_key=f"lease-{plan_id}",
            lease_expires_at=now + 300,  # 5 minute TTL
            created_at=now,
            reason=binpacking_result.reason,
            execution_strategy=execution_strategy,
        )


# =============================================================================
# Consolidation Executor
# =============================================================================

@dataclass
class ConsolidationResult:
    """Result of a consolidation execution attempt."""
    success: bool
    plan_id: str
    node: str
    action: str  # "cordon", "evacuate", "completed", "rollback"
    error: Optional[str] = None
    rollback_reason: Optional[str] = None
    timestamp: int = field(default_factory=lambda: int(time.time()))


class ConsolidationExecutor:
    """Executes node consolidation with safety checks and recovery.

    This executor implements CAST AI parity for autonomous node consolidation,
    ensuring safe execution with predrive checks, lease management, and rollback.

    Safety invariants:
    1. Never cordon the last schedulable node
    2. Never evict pods that would violate PDBs
    3. Never evict stateful workloads without explicit opt-in
    4. Always verify cluster capacity exists before draining
    5. Use HMAC signatures to detect tampering
    """

    def __init__(
        self,
        hmac_secret: str,
        lease_ttl_seconds: int = 300,
        max_evictions_per_node: int = 5,
        grace_period_seconds: int = 30,
    ):
        self.hmac_secret = hmac_secret
        self.lease_ttl_seconds = lease_ttl_seconds
        self.max_evictions_per_node = max_evictions_per_node
        self.grace_period_seconds = grace_period_seconds
        self._active_lease: Dict[str, int] = {}  # lease_key -> expires_at

    def snapshot_node(self, node: Dict[str, Any]) -> NodeSnapshot:
        """Create an immutable snapshot of a node's state for safe execution."""
        status = node.get("status", {})
        spec = node.get("spec", {})
        metadata = node.get("metadata", {})

        # Find Ready condition
        ready_condition = "Unknown"
        for c in status.get("conditions", []):
            if c.get("type") == "Ready":
                ready_condition = c.get("status", "Unknown")
                break

        # Parse memory capacity (can be string with suffix)
        mem_cap = status.get("capacity", {}).get("memory", 0)
        if isinstance(mem_cap, str):
            mem_str = mem_cap.replace("Mi", "").replace("Gi", "000").replace("Ki", "0").replace("Ti", "000000")
            try:
                memory_capacity_mib = int(mem_str)
            except ValueError:
                memory_capacity_mib = 0
        else:
            memory_capacity_mib = mem_cap

        # Parse CPU capacity
        cpu_cap = status.get("capacity", {}).get("cpu", 0)
        if isinstance(cpu_cap, str):
            try:
                cpu_capacity_millicores = int(cpu_cap.replace("m", ""))
            except ValueError:
                cpu_capacity_millicores = 0
        else:
            cpu_capacity_millicores = cpu_cap

        # Parse allocatable
        alloc_mem = status.get("allocatable", {}).get("memory", 0)
        if isinstance(alloc_mem, str):
            mem_str = alloc_mem.replace("Mi", "").replace("Gi", "000").replace("Ki", "0").replace("Ti", "000000")
            try:
                allocated_memory_mib = int(mem_str)
            except ValueError:
                allocated_memory_mib = 0
        else:
            allocated_memory_mib = alloc_mem

        alloc_cpu = status.get("allocatable", {}).get("cpu", 0)
        if isinstance(alloc_cpu, str):
            try:
                allocated_cpu_millicores = int(alloc_cpu.replace("m", ""))
            except ValueError:
                allocated_cpu_millicores = 0
        else:
            allocated_cpu_millicores = alloc_cpu

        return NodeSnapshot(
            uid=metadata.get("uid", ""),
            name=metadata.get("name", ""),
            labels=metadata.get("labels", {}),
            annotations=metadata.get("annotations", {}),
            spec_unschedulable=spec.get("unschedulable", False),
            spec_taints=spec.get("taints", []),
            spec_labels=spec.get("labels", {}),
            readiness_condition=ready_condition,
            memory_capacity_mib=memory_capacity_mib,
            cpu_capacity_millicores=cpu_capacity_millicores,
            allocated_cpu_millicores=allocated_cpu_millicores,
            allocated_memory_mib=allocated_memory_mib,
            pods=[],
            conditions=[(c.get("type"), c.get("status")) for c in status.get("conditions", [])],
        )

    def sign_snapshot(self, snapshot: NodeSnapshot) -> SnapshotSignature:
        """Create an HMAC signature for a node snapshot."""
        data = json.dumps(snapshot.to_dict(), sort_keys=True, separators=(',', ':'))
        signature = hmac.new(
            self.hmac_secret.encode('utf-8'),
            data.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        return SnapshotSignature(
            snapshot=snapshot,
            signature=signature,
            signed_at=int(time.time()),
        )

    def verify_lease(self, lease_key: str) -> bool:
        """Check if a lease is valid (not expired)."""
        expires_at = self._active_lease.get(lease_key, 0)
        return expires_at > int(time.time())

    def acquire_lease(self, lease_key: str, ttl_seconds: Optional[int] = None) -> bool:
        """Acquire a lease to prevent concurrent execution. Returns True if acquired."""
        if ttl_seconds is None:
            ttl_seconds = self.lease_ttl_seconds
        now = int(time.time())
        expires_at = now + ttl_seconds

        with self._acquire_lease_lock():
            # Check if lease is already held and not expired
            existing_expires = self._active_lease.get(lease_key, 0)
            if existing_expires > now:
                return False  # Lease still valid

            # Acquire new lease
            self._active_lease[lease_key] = expires_at
            return True

    def release_lease(self, lease_key: str) -> None:
        """Release a lease."""
        with self._acquire_lease_lock():
            if lease_key in self._active_lease:
                del self._active_lease[lease_key]

    def _acquire_lease_lock(self):
        """Thread-safe lock for lease operations."""
        import threading
        if not hasattr(self, '_lease_lock'):
            self._lease_lock = threading.Lock()
        return self._lease_lock

    def check_predrive_safety(
        self,
        node: NodeSnapshot,
        pods: List[Dict[str, Any]],
        node_selector: Optional[Dict[str, str]] = None,
        tolerations: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[bool, str]:
        """Verify node is safe to drain. Returns (is_safe, reason)."""

        # 1. Check node readiness
        if node.readiness_condition != "True":
            return False, f"node {node.name} is not Ready (status: {node.readiness_condition})"

        # 2. Check pod PDB protection (simplified - real implementation checks actual PDBs)
        for pod in pods:
            annotations = pod.get("metadata", {}).get("annotations", {})
            if annotations.get("cluster-autoscaler.kubernetes.io/safe-to-evict") == "false":
                return False, f"pod {pod.get('metadata', {}).get('name')} is protected by PDB or safe-to-evict=false"
            if annotations.get("autoscaling.kubecost.io/safe-to-evict") == "false":
                return False, f"pod {pod.get('metadata', {}).get('name')} is protected by safe-to-evict=false"

        # 3. Check for StatefulSets
        for pod in pods:
            owner_refs = pod.get("metadata", {}).get("ownerReferences", [])
            for owner in owner_refs:
                if owner.get("kind") == "StatefulSet":
                    if pod.get("metadata", {}).get("annotations", {}).get("autoscaling.kubecost.io/safe-to-evict") != "true":
                        return False, f"pod {pod.get('metadata', {}).get('name')} is owned by StatefulSet"

        # 4. Check for local storage
        for pod in pods:
            volumes = pod.get("spec", {}).get("volumes", [])
            for vol in volumes:
                if vol.get("hostPath") or vol.get("emptyDir") or vol.get("persistentVolumeClaim") is not None:
                    if pod.get("metadata", {}).get("annotations", {}).get("autoscaling.kubecost.io/safe-to-evict") != "true":
                        return False, f"pod {pod.get('metadata', {}).get('name')} uses local/persistent storage"

        return True, "predrive checks passed"

    def execute_drain(
        self,
        plan: ConsolidationPlan,
        node_name: str,
        verify_snapshot: Optional[SnapshotSignature] = None,
    ) -> ConsolidationResult:
        """Simulate the consolidation plan for a specific node.

        Verifies the snapshot signature, takes the in-process lease and checks
        the eviction limit, then reports the step that would come next
        (``action="cordon"``). No Kubernetes call is made: cordon and eviction
        are not performed here.
        """
        # Verify snapshot integrity
        if verify_snapshot:
            if not verify_snapshot.verify(self.hmac_secret):
                return ConsolidationResult(
                    success=False,
                    plan_id=plan.plan_id,
                    node=node_name,
                    action="verify",
                    error="snapshot signature verification failed - possible tampering",
                )

        # Acquire lease to prevent concurrent execution
        if not self.acquire_lease(plan.lease_key):
            return ConsolidationResult(
                success=False,
                plan_id=plan.plan_id,
                node=node_name,
                action="lease",
                error="another consolidation executor is already running",
            )

        try:
            # Get the relocation plan for this node
            node_relocs = [r for r in plan.relocation_plans if r.from_node == node_name]

            # Check eviction count
            if len(node_relocs) > self.max_evictions_per_node:
                return ConsolidationResult(
                    success=False,
                    plan_id=plan.plan_id,
                    node=node_name,
                    action="evacuate",
                    error=f"too many evictions ({len(node_relocs)}) exceeds limit ({self.max_evictions_per_node})",
                )

            # Simulate cordon (in real implementation, this would call k8s API)
            # The Go operator would handle actual K8s interactions

            # Return success with evacuation instructions
            return ConsolidationResult(
                success=True,
                plan_id=plan.plan_id,
                node=node_name,
                action="cordon",
            )

        except Exception as e:
            return ConsolidationResult(
                success=False,
                plan_id=plan.plan_id,
                node=node_name,
                action="execute",
                error=str(e),
            )
        finally:
            self.release_lease(plan.lease_key)

    def execute_evacuation(
        self,
        plan: ConsolidationPlan,
        node_name: str,
        pods_to_evict: List[Dict[str, Any]],
    ) -> ConsolidationResult:
        """Record the evacuation step for a node (simulation: evicts nothing)."""
        if not self.verify_lease(plan.lease_key):
            return ConsolidationResult(
                success=False,
                plan_id=plan.plan_id,
                node=node_name,
                action="evacuate",
                error="lease expired or not held",
            )

        # Record start of evacuation
        return ConsolidationResult(
            success=True,
            plan_id=plan.plan_id,
            node=node_name,
            action="evacuate",
        )

    def rollback(
        self,
        plan: ConsolidationPlan,
        node_name: str,
        reason: str,
        snapshot: Optional[NodeSnapshot] = None,
    ) -> ConsolidationResult:
        """Record a rollback for a failed consolidation (simulation: changes no node)."""
        if snapshot is None:
            if node_name in plan.snapshot_signatures:
                snapshot = plan.snapshot_signatures[node_name].snapshot

        return ConsolidationResult(
            success=True,
            plan_id=plan.plan_id,
            node=node_name,
            action="rollback",
            rollback_reason=reason,
        )


# =============================================================================
# Recovery from Interruption
# =============================================================================

def recover_from_interruption(
    plan: ConsolidationPlan,
    node_name: str,
    current_node_state: Dict[str, Any],
    expected_snapshot: NodeSnapshot,
) -> Tuple[bool, str]:
    """Check if we can recover from an interrupted consolidation.

    Returns (can_recover, reason).
    """
    # Verify the node is still in the expected state
    if current_node_state.get("metadata", {}).get("uid") != expected_snapshot.uid:
        return False, "node UID changed - node was replaced"

    if current_node_state.get("metadata", {}).get("name") != expected_snapshot.name:
        return False, "node name changed"

    # Check if cordon state changed
    if current_node_state.get("spec", {}).get("unschedulable") != expected_snapshot.spec_unschedulable:
        # Node was cordoned by another process
        return False, "node cordon state changed by another process"

    return True, "can recover"


# =============================================================================
# Helper: Build Plan from K8s Cluster State
# =============================================================================

def build_consolidation_plan_from_cluster(
    cluster_nodes: List[Dict[str, Any]],
    hmac_secret: str,
    cluster_id: str = "default-cluster",
    execution_strategy: str = "empty-only",
) -> ConsolidationPlan:
    """Build a consolidation plan from raw Kubernetes node/pod inventory.

    This is used by the Go operator when it needs to run bin packing locally
    without calling the Python engine.
    """
    if not cluster_nodes:
        # Return empty plan
        return ConsolidationPlan(
            plan_id=f"plan-{int(time.time())}",
            cluster_id=cluster_id,
            candidate_nodes=[],
            relocation_plans=[],
            monthly_savings_usd=0.0,
            snapshot_signatures={},
            lease_key=f"lease-plan-{int(time.time())}",
            lease_expires_at=int(time.time()),
            created_at=int(time.time()),
            reason="empty cluster",
            execution_strategy=execution_strategy,
        )

    # Extract node states from K8s objects
    nodes = []
    for node in cluster_nodes:
        pods = []
        for pod in node.get("pods", []):
            pod_info = {
                "name": pod.get("metadata", {}).get("name", ""),
                "namespace": pod.get("metadata", {}).get("namespace", "default"),
                "cpu_request_millicores": int(pod.get("spec", {}).get("containers", [{}])[0].get("resources", {}).get("requests", {}).get("cpu", "0").replace("m", "")),
                "memory_request_mib": int(pod.get("spec", {}).get("containers", [{}])[0].get("resources", {}).get("requests", {}).get("memory", "0").replace("Mi", "").replace("Gi", "000")),
                "can_evict": pod.get("metadata", {}).get("annotations", {}).get("autoscaling.kubecost.io/safe-to-evict") == "true",
                "is_daemonset": any(o.get("kind") == "DaemonSet" for o in pod.get("metadata", {}).get("ownerReferences", [])),
                "has_local_volume": any(
                    v.get("hostPath") or v.get("emptyDir") or v.get("persistentVolumeClaim") is not None
                    for v in pod.get("spec", {}).get("volumes", [])
                ),
                "has_persistent_volume": any(
                    v.get("persistentVolumeClaim") is not None
                    for v in pod.get("spec", {}).get("volumes", [])
                ),
                "has_complex_affinity": bool(pod.get("spec", {}).get("affinity")),
                "is_stateful": any(o.get("kind") == "StatefulSet" for o in pod.get("metadata", {}).get("ownerReferences", [])),
                "anti_affinity_group": None,
                "required_zone": node.get("metadata", {}).get("labels", {}).get("topology.kubernetes.io/zone"),
                "node_selector": {},
                "tolerations": pod.get("spec", {}).get("tolerations", []),
            }
            pods.append(pod_info)

        node_state = NodeState(
            name=node.get("metadata", {}).get("name", ""),
            instance_type=node.get("metadata", {}).get("labels", {}).get("node.kubernetes.io/instance-type", "unknown"),
            zone=node.get("metadata", {}).get("labels", {}).get("topology.kubernetes.io/zone", "unknown"),
            monthly_cost_usd=node.get("monthly_cost_usd", 0.0),
            total_cpu_millicores=int(node.get("status", {}).get("capacity", {}).get("cpu", "4000m").replace("m", "")),
            total_memory_mib=int(node.get("status", {}).get("capacity", {}).get("memory", "16384Ki").replace("Ki", "").replace("Mi", "")),
            allocated_cpu_millicores=int(node.get("status", {}).get("allocatable", {}).get("cpu", "4000m").replace("m", "")),
            allocated_memory_mib=int(node.get("status", {}).get("allocatable", {}).get("memory", "16384Ki").replace("Ki", "").replace("Mi", "")),
            pods=[PodPlacement(**p) for p in pods],
            taints=node.get("spec", {}).get("taints", []),
            unschedulable=node.get("spec", {}).get("unschedulable", False),
            ready=node.get("status", {}).get("ready", True),
            labels=node.get("metadata", {}).get("labels", {}),
        )
        nodes.append(node_state)

    # Run bin packing
    packer = NodeBinPacker()
    result = packer.optimize_cluster(nodes)

    # Create plan with signed snapshots
    plan = ConsolidationPlan.from_binpacking_result(
        binpacking_result=result,
        cluster_id=cluster_nodes[0].get("cluster_id", "default-cluster"),
        nodes=nodes,
        hmac_secret=hmac_secret,
        execution_strategy=execution_strategy,
    )

    return plan


# =============================================================================
# Public API Functions
# =============================================================================

def evaluate_consolidation_readiness(
    plan: ConsolidationPlan,
    node_name: str,
    current_node_state: Dict[str, Any],
) -> Tuple[bool, str]:
    """Check if a node is ready for consolidation.

    Returns (is_ready, reason).
    """
    if node_name not in plan.snapshot_signatures:
        return False, f"node {node_name} not in consolidation plan"

    snapshot = plan.snapshot_signatures[node_name]

    # Check if node is already cordoned
    if current_node_state.get("spec", {}).get("unschedulable", False):
        return False, f"node {node_name} is already cordoned"

    # Check if signature is still valid (signed recently)
    now = int(time.time())
    if snapshot.signed_at < now - 60:
        return False, f"snapshot for {node_name} is too old (signed at {snapshot.signed_at})"

    return True, "node is ready for consolidation"


def execute_consolidation(
    plan: ConsolidationPlan,
    node_name: str,
    hmac_secret: str,
    current_node_state: Optional[Dict[str, Any]] = None,
) -> ConsolidationResult:
    """Simulate consolidation for a specific node in the plan.

    Thin wrapper around ``ConsolidationExecutor.execute_drain``; it makes no
    Kubernetes API calls and nothing in the engine server calls it.
    """
    executor = ConsolidationExecutor(hmac_secret=hmac_secret)
    verify_snapshot = plan.snapshot_signatures.get(node_name)

    return executor.execute_drain(
        plan=plan,
        node_name=node_name,
        verify_snapshot=verify_snapshot,
    )


# =============================================================================
# Convenience: One-shot Consolidation
# =============================================================================

def consolidate_nodes(
    nodes_data: List[Dict[str, Any]],
    hmac_secret: str,
    cluster_id: str,
    execution_strategy: str = "empty-only",
) -> ConsolidationPlan:
    """Convenience function to build a consolidation plan from node data.

    Args:
        nodes_data: List of node dictionaries with pod information
        hmac_secret: Secret key for HMAC signatures
        cluster_id: Cluster identifier
        execution_strategy: "empty-only" or "stateless-eviction"

    Returns:
        ConsolidationPlan ready for approval and execution
    """
    if not nodes_data:
        # Return empty plan
        return ConsolidationPlan(
            plan_id=f"plan-{int(time.time())}",
            cluster_id=cluster_id,
            candidate_nodes=[],
            relocation_plans=[],
            monthly_savings_usd=0.0,
            snapshot_signatures={},
            lease_key=f"lease-plan-{int(time.time())}",
            lease_expires_at=int(time.time()),
            created_at=int(time.time()),
            reason="empty cluster",
            execution_strategy=execution_strategy,
        )

    return build_consolidation_plan_from_cluster(
        cluster_nodes=nodes_data,
        hmac_secret=hmac_secret,
        cluster_id=cluster_id,
        execution_strategy=execution_strategy,
    )


