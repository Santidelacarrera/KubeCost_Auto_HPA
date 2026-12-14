"""Leader election in the engine's HA runtime."""
from __future__ import annotations

import threading
import time

from kubecost_engine.runtime_ha import HAConfig, LeaderElector


class FakeRedis:
    """Just enough of redis-py for the lease: SET NX EX, GET, and the two Lua scripts."""

    def __init__(self):
        self.data: dict[str, tuple[str, float]] = {}
        self.lock = threading.Lock()

    def _live(self, key):
        item = self.data.get(key)
        if item and item[1] > time.monotonic():
            return item[0]
        self.data.pop(key, None)
        return None

    def set(self, key, value, nx=False, ex=None):
        with self.lock:
            if nx and self._live(key) is not None:
                return None
            self.data[key] = (value, time.monotonic() + (ex or 10**9))
            return True

    def get(self, key):
        with self.lock:
            return self._live(key)

    def expire_now(self, key):
        with self.lock:
            self.data.pop(key, None)

    def eval(self, script, numkeys, key, token, *args):
        with self.lock:
            if self._live(key) != token:
                return 0
            if "expire" in script:
                self.data[key] = (token, time.monotonic() + int(args[0]))
            else:
                self.data.pop(key, None)
            return 1


class SQLiteLikeStore:
    backend = "sqlite"


class PostgresLikeStore:
    backend = "postgresql"
    _control_plane_acquired = False


def _config():
    return HAConfig(lease_ttl_seconds=30, heartbeat_interval_seconds=1)


def test_stop_before_start_does_not_raise():
    # Regression: stop() used to join a thread that was never started and
    # crashed the engine on SIGTERM.
    LeaderElector(SQLiteLikeStore(), None, _config()).stop()


def test_start_runs_the_election_thread_and_stop_joins_it():
    elector = LeaderElector(SQLiteLikeStore(), None, _config())
    elector.start()
    try:
        deadline = time.monotonic() + 5
        while not elector.is_leader() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert elector.is_leader()
    finally:
        elector.stop()
    assert not elector.is_leader()
    assert not elector._worker.is_alive()


def test_postgres_leadership_follows_the_control_plane_lock():
    store = PostgresLikeStore()
    elector = LeaderElector(store, None, _config())
    elector._attempt_leadership()
    assert not elector.is_leader()
    store._control_plane_acquired = True
    elector._attempt_leadership()
    assert elector.is_leader()
    store._control_plane_acquired = False
    elector._attempt_leadership()
    assert not elector.is_leader()


def test_only_one_replica_holds_the_redis_lease():
    fake = FakeRedis()
    first = LeaderElector(SQLiteLikeStore(), fake, _config())
    second = LeaderElector(SQLiteLikeStore(), fake, _config())
    first._attempt_leadership()
    second._attempt_leadership()
    assert first.is_leader()
    assert not second.is_leader()
    # The leader renews its own lease.
    first._attempt_leadership()
    assert first.is_leader()


def test_leader_steps_down_when_its_lease_is_lost_and_another_takes_over():
    fake = FakeRedis()
    first = LeaderElector(SQLiteLikeStore(), fake, _config())
    second = LeaderElector(SQLiteLikeStore(), fake, _config())
    first._attempt_leadership()
    fake.expire_now("lease:kubecost_engine_leader")
    second._attempt_leadership()
    assert second.is_leader()
    first._attempt_leadership()
    assert not first.is_leader()


def test_stop_releases_only_its_own_lease():
    fake = FakeRedis()
    first = LeaderElector(SQLiteLikeStore(), fake, _config())
    second = LeaderElector(SQLiteLikeStore(), fake, _config())
    first._attempt_leadership()
    second.stop()  # not the holder: must not delete the leader's lease
    assert fake.get("lease:kubecost_engine_leader") == first._token
    first.stop()
    assert fake.get("lease:kubecost_engine_leader") is None
    second._attempt_leadership()
    assert second.is_leader()


def test_redis_errors_make_the_replica_step_down():
    class BrokenRedis(FakeRedis):
        def eval(self, *args, **kwargs):
            raise ConnectionError("redis down")

    fake = BrokenRedis()
    elector = LeaderElector(SQLiteLikeStore(), fake, _config())
    elector._attempt_leadership()
    assert elector.is_leader()
    elector.start()
    try:
        deadline = time.monotonic() + 5
        while elector.is_leader() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not elector.is_leader()
    finally:
        elector.stop()
