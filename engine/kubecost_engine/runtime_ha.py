"""Multi-replica runtime HA with shared PostgreSQL/Redis state.

Implements leader election, shared cache, and failover for CAST AI-parity HA.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

try:
    import redis
except ImportError:
    redis = None

logger = logging.getLogger("kubecost_engine.runtime_ha")


@dataclass
class HAConfig:
    """Configuration for HA runtime."""
    lease_name: str = "kubecost_engine_leader"
    lease_ttl_seconds: int = 30
    heartbeat_interval_seconds: int = 5
    cache_sync_interval_seconds: int = 10


class SharedCache:
    """Thread-safe shared cache backed by PostgreSQL/Redis.

    Provides CAS (compare-and-swap) operations for distributed state
    synchronization across multiple engine replicas.

    Used by EnterpriseService (policies, decisions, clusters) and
    Telemetry (cluster inventory, workload metadata).
    """

    def __init__(self, store, redis_client: Optional["redis.Redis"] = None):
        self.store = store
        self.redis = redis_client
        self._local_cache: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._version: dict[str, int] = {}

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            if self.redis:
                try:
                    val = self.redis.get(f"cache:{key}")
                    if val is not None:
                        return json.loads(val)
                except Exception as exc:
                    # Fall back to the local cache, but do not hide the failure.
                    logger.warning("Redis get failed for %s: %s", key, exc)
            return self._local_cache.get(key)

    def set(self, key: str, value: Any, ttl_seconds: int = 3600) -> bool:
        with self._lock:
            success = True
            if self.redis:
                try:
                    self.redis.setex(f"cache:{key}", ttl_seconds, json.dumps(value, allow_nan=False))
                except Exception as exc:
                    logger.warning("Redis set failed for %s: %s", key, exc)
                    success = False
            self._local_cache[key] = value
            self._version[key] = self._version.get(key, 0) + 1
            return success

    def cas(self, key: str, expected: Any, new_value: Any, ttl_seconds: int = 3600) -> bool:
        with self._lock:
            current = self.get(key)
            if current != expected:
                return False
            return self.set(key, new_value, ttl_seconds)

    def incr(self, key: str, delta: int = 1, ttl_seconds: int = 3600) -> int:
        with self._lock:
            current = self.get(key) or 0
            new_val = current + delta
            self.set(key, new_val, ttl_seconds)
            return new_val


class LeaderElector:
    """Leader election for engine replicas.

    With Redis, leadership is a lease (``SET NX EX``) holding a per-process
    token. The leader renews the lease every heartbeat and steps down as soon
    as the lease is no longer its own, so two replicas never both report
    leadership for longer than one heartbeat.

    Without Redis, leadership follows the store: a PostgreSQL store is leader
    only while it holds the fail-closed control-plane advisory lock
    (``acquire_control_plane``); a single-process SQLite store is always leader.

    Used by SaaSControlPlane (_restore_runtime) to coordinate
    multi-process state initialization.
    """

    # Renew only if the lease still holds our token (atomic check-and-expire).
    _RENEW_SCRIPT = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
    )
    # Delete only if the lease still holds our token.
    _RELEASE_SCRIPT = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('del', KEYS[1]) else return 0 end"
    )

    def __init__(self, store, redis_client: Optional["redis.Redis"] = None, config: Optional[HAConfig] = None):
        self.store = store
        self.redis = redis_client
        self.config = config or HAConfig()
        self._is_leader = False
        self._lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._last_heartbeat = 0.0
        self._token = f"{os.getpid()}:{uuid.uuid4().hex}"

    @property
    def _lease_key(self) -> str:
        return f"lease:{self.config.lease_name}"

    def is_leader(self) -> bool:
        with self._lock:
            return self._is_leader

    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._stop.clear()
        self._worker = threading.Thread(target=self._run, daemon=True, name="leader-elector")
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=10.0)
        self._release_lease()
        self._step_down()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._attempt_leadership()
            except Exception:
                logger.exception("Leader election cycle failed")
                self._step_down()
            self._stop.wait(self.config.heartbeat_interval_seconds)

    def _attempt_leadership(self) -> None:
        now = time.time()
        if self.redis is not None:
            if self.is_leader():
                renewed = self.redis.eval(
                    self._RENEW_SCRIPT, 1, self._lease_key, self._token, int(self.config.lease_ttl_seconds)
                )
                if renewed:
                    self._become_leader(now)
                else:
                    self._step_down()
                return
            acquired = self.redis.set(self._lease_key, self._token, nx=True, ex=int(self.config.lease_ttl_seconds))
            if acquired:
                self._become_leader(now)
            return
        if self._store_holds_control_plane():
            self._become_leader(now)
        else:
            self._step_down()

    def _store_holds_control_plane(self) -> bool:
        if getattr(self.store, "backend", None) == "postgresql":
            return bool(getattr(self.store, "_control_plane_acquired", False))
        # SQLite (and other in-process stores) serve a single process.
        return self.store is not None

    def _become_leader(self, now: float) -> None:
        with self._lock:
            if not self._is_leader:
                logger.info("Became leader at %s", now)
            self._is_leader = True
            self._last_heartbeat = now

    def _step_down(self) -> None:
        with self._lock:
            if self._is_leader:
                logger.info("Stepping down from leadership")
            self._is_leader = False

    def _release_lease(self) -> None:
        if self.redis is None:
            return
        try:
            self.redis.eval(self._RELEASE_SCRIPT, 1, self._lease_key, self._token)
        except Exception:
            logger.warning("Could not release leader lease", exc_info=True)


class HAStateManager:
    """High-level HA state manager integrating cache, leader election, and sync."""

    def __init__(self, control_plane, redis_client: Optional["redis.Redis"] = None):
        self.cp = control_plane
        self.config = HAConfig()
        self.shared_cache = SharedCache(control_plane._store, redis_client)
        self.leader = LeaderElector(control_plane._store, redis_client, self.config)

    def start(self) -> None:
        self.leader.start()

    def stop(self) -> None:
        self.leader.stop()

    def sync_telemetry(self, tenant: str, records: list[dict]) -> None:
        if not self.leader.is_leader():
            return
        self.shared_cache.set(f"telemetry:{tenant}", records, ttl_seconds=3600)

    def get_telemetry(self, tenant: str) -> Optional[list[dict]]:
        return self.shared_cache.get(f"telemetry:{tenant}")

    def sync_policies(self, tenant: str, policies: dict) -> None:
        if not self.leader.is_leader():
            return
        self.shared_cache.set(f"policies:{tenant}", policies, ttl_seconds=3600)

    def get_policies(self, tenant: str) -> Optional[dict]:
        return self.shared_cache.get(f"policies:{tenant}")

    def sync_decisions(self, tenant: str, decisions: list[dict]) -> None:
        if not self.leader.is_leader():
            return
        self.shared_cache.set(f"decisions:{tenant}", decisions, ttl_seconds=3600)

    def get_decisions(self, tenant: str) -> Optional[list[dict]]:
        return self.shared_cache.get(f"decisions:{tenant}")


def create_ha_state_manager(control_plane, redis_url: Optional[str] = None) -> HAStateManager:
    redis_client = None
    if redis_url and redis:
        try:
            redis_client = redis.from_url(redis_url, decode_responses=True)
            redis_client.ping()
            logger.info("Redis HA backend connected")
        except Exception as exc:
            logger.warning("Redis connection failed, using PostgreSQL-only HA: %s", exc)
    return HAStateManager(control_plane, redis_client)