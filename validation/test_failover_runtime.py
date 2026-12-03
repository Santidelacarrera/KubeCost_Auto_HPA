"""Measure a real PostgreSQL leader handoff between engine containers."""

import json
import math
import os
import subprocess
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.client import IncompleteRead
from pathlib import Path

import pytest


class PromotionTraffic:
    """Keep an independent client ledger across a disposable database promotion."""

    def __init__(self, request, base, clients):
        self.request = request
        self.target = ("before", base)
        self.stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=len(clients))
        self.clients = clients
        self.warmed = {tenant: threading.Event() for tenant in clients}
        self.resumed = {tenant: threading.Event() for tenant in clients}
        self.workers = {tenant: self.pool.submit(self.send, tenant, *config)
                        for tenant, config in clients.items()}

    def send(self, tenant, cluster, token):
        submitted, acknowledged = {}, set()
        successes = {"before": 0, "transition": 0, "recovered": 0}
        response_ms = []
        begin = time.monotonic()
        while not self.stop.is_set():
            phase, base = self.target
            number = len(submitted) + 1
            event_id = f"promotion-{tenant}-{number}"
            payload = {"client_id": tenant, "cluster_id": cluster, "event_id": event_id,
                       "timestamp": int(time.time()), "metrics": {"rps": number}}
            submitted[event_id] = payload
            sent = time.monotonic()
            try:
                result = self.request(base, "/v1/telemetry/ingest", payload, token)
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code not in (500, 502, 503, 504) or phase == "recovered" or self.target[0] == "before":
                        raise
            except (OSError, IncompleteRead):
                if phase == "recovered" or self.target[0] == "before":
                    raise
            else:
                assert (result["status"], result["client_id"], result["event_id"]) == ("ingested", tenant, event_id)
                acknowledged.add(event_id)
                response_ms.append(1000 * (time.monotonic() - sent))
                successes[phase] += 1
                if successes["before"] >= 30 and time.monotonic() - begin >= 60:
                    self.warmed[tenant].set()
                if successes["recovered"] >= 5:
                    self.resumed[tenant].set()
            self.stop.wait(0.5)
        return submitted, acknowledged, successes, sorted(response_ms)

    def wait_clients(self, events, timeout):
        deadline = time.monotonic() + timeout
        for tenant, event in events.items():
            while not event.wait(0.25):
                if self.workers[tenant].done():
                    self.workers[tenant].result()
                assert time.monotonic() < deadline, f"telemetry client {tenant} did not reach the target"

    def close(self):
        self.stop.set()
        self.pool.shutdown(wait=True)

    def read_events(self, base, tenant, cluster, token):
        rows = self.request(base, "/v1/telemetry/events", token=token)["events"]
        assert all(row["client_id"] == tenant and row["cluster_id"] == cluster for row in rows)
        events = {row["event_id"]: row for row in rows}
        assert len(events) == len(rows)
        return events

    def verify(self, base, standby_events, record):
        self.wait_clients(self.resumed, 15)
        self.close()
        expected_on_standby = set()
        for tenant, (cluster, token) in self.clients.items():
            submitted, acknowledged, successes, response_ms = self.workers[tenant].result()

            persisted = self.read_events(base, tenant, cluster, token)
            # Check acknowledged data BEFORE any replay could mask its loss.
            assert acknowledged <= persisted.keys() <= submitted.keys()
            # Reuse a known committed ID even if every interrupted request
            # happened to fail before the database accepted it.
            confirmed = min(acknowledged)
            assert self.request(base, "/v1/telemetry/ingest", submitted[confirmed], token)["status"] == "duplicate_ignored"
            for event_id in submitted.keys() - acknowledged:
                result = self.request(base, "/v1/telemetry/ingest", submitted[event_id], token)
                assert result["status"] == ("duplicate_ignored" if event_id in persisted else "ingested")
            final = self.read_events(base, tenant, cluster, token)
            assert final.keys() == submitted.keys()
            for event_id, payload in submitted.items():
                assert final[event_id]["rps"] == payload["metrics"]["rps"]
                assert final[event_id]["timestamp"] == payload["timestamp"]
                expected_on_standby.add(f"{tenant}|{event_id}")
            record("pg_traffic_" + tenant, json.dumps({
                "submitted": len(submitted), "acknowledged": len(acknowledged),
                "without_ack": len(submitted) - len(acknowledged), "originally_persisted": len(persisted),
                "reconciled": len(final), "acknowledged_by_phase": successes,
                "ack_latency_ms": {f"p{p}": round(response_ms[math.ceil(p * len(response_ms) / 100) - 1], 2)
                                   for p in (50, 95, 99, 100)},
            }))
        deadline = time.monotonic() + 10
        while set(standby_events().splitlines()) != expected_on_standby:
            assert time.monotonic() < deadline, "replacement standby did not replay the complete client ledger"
            time.sleep(0.1)


def psql(docker, server, sql):
    return docker("exec", server, "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-Atc", sql)


def start_sync_replica(docker, network, primary, replica):
    def wait_streaming(sync_state):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if psql(docker, primary, "SELECT sync_state FROM pg_stat_replication WHERE application_name='kca_replica' "
                    "AND state='streaming'") == sync_state:
                return
            time.sleep(0.25)
        pytest.fail(f"physical standby did not reach {sync_state} streaming")

    docker("run", "-d", "--name", replica, "--network", network, "--user", "postgres",
           "-e", "PGPASSWORD=validation-only", "-e", "PRIMARY=" + primary, "postgres:17", "sh", "-ec",
           'chmod 0700 "$PGDATA"; pg_basebackup -d "host=$PRIMARY user=kca_replica application_name=kca_replica" '
           '-D "$PGDATA" --checkpoint=fast --wal-method=stream --write-recovery-conf; exec postgres -D "$PGDATA"')
    # Configure the primary after cloning. The promoted node can accept writes
    # while a replacement synchronous standby is provisioned.
    for _ in range(60):
        try:
            docker("exec", replica, "pg_isready", "-U", "postgres")
            break
        except subprocess.CalledProcessError:
            if docker("inspect", "--format", "{{.State.Running}}", replica) != "true":
                pytest.fail("standby exited during bootstrap")
            time.sleep(0.5)
    else:
        pytest.fail("standby did not finish the base backup")
    wait_streaming("async")
    psql(docker, primary, "ALTER SYSTEM SET synchronous_standby_names = 'FIRST 1 (kca_replica)'")
    assert psql(docker, primary, "SELECT pg_reload_conf()") == "t"
    wait_streaming("sync")
    assert psql(docker, primary, "SHOW synchronous_commit") == "on"
    assert psql(docker, replica, "SELECT pg_is_in_recovery()") == "t"


@pytest.mark.skipif(os.getenv("KCA_FAILOVER_SMOKE") != "1", reason="requires Docker")
@pytest.mark.parametrize("failure", ["sigterm", "sigkill", "database-session-loss", "network-disconnect",
                                     "database-server-restart", "database-replica-promotion"])
def test_engine_signals_release_postgres_and_preserve_state(failure, record_testsuite_property):
    name = "kca-failover-" + uuid.uuid4().hex[:8]
    pg, active, standby = [f"{name}-{role}" for role in ("pg", "active", "standby")]
    tag = name + ":test"
    requested_image = os.environ.get("KCA_FAILOVER_ENGINE_IMAGE")
    root = Path(__file__).resolve().parents[1]
    replica = name + "-pg-replica"
    promotion = failure == "database-replica-promotion"
    database_failure = promotion or failure == "database-server-restart"
    databases = [pg, replica] if promotion else [pg]
    traffic = None

    def docker(*args, timeout=30):
        return subprocess.check_output(["docker", *args], text=True, encoding="utf-8", timeout=timeout).strip()

    def engine(container):
        dsn = f"postgresql://postgres:validation-only@{pg}:5432/postgres"
        if promotion:
            # Try the read-only host first so startup exercises role selection.
            dsn = f"postgresql://postgres:validation-only@{replica}:5432,{pg}:5432/postgres?target_session_attrs=read-write"
        restart = ["--restart=on-failure"] if database_failure else []
        docker("run", "-d", "--name", container, "--network", name, "-p", "127.0.0.1::8000", *restart,
               "-e", f"POSTGRES_DSN={dsn}", "-e", "POSTGRES_STANDBY=true",
               "-e", "ENGINE_ADMIN_TOKEN=local-failover-test", engine_id)
        return endpoint(container)

    def endpoint(container):
        # Docker may allocate a new ephemeral host port on automatic restart.
        port = docker("port", container, "8000/tcp").rsplit(":", 1)[1]
        return f"http://127.0.0.1:{port}"

    def request(base, path, payload=None, token="local-failover-test"):
        req = urllib.request.Request(base + path, data=json.dumps(payload).encode() if payload else None,
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=2) as response:
            return json.load(response)

    def ready(base, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if request(base, "/readyz")["status"] == "ok":
                    return
            except OSError:
                pass
            time.sleep(0.25)
        pytest.fail("engine did not become ready")

    try:
        docker("network", "create", name)
        if not requested_image:
            docker("build", "-t", tag, str(root / "engine"), timeout=300)
        engine_id = docker("image", "inspect", "--format", "{{.Id}}", requested_image or tag)
        docker("run", "-d", "--name", pg, "--network", name, "-e", "POSTGRES_PASSWORD=validation-only", "postgres:17")
        for _ in range(30):
            try:
                docker("exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            pytest.fail("PostgreSQL did not become ready")
        if promotion:
            psql(docker, pg, "CREATE ROLE kca_replica REPLICATION LOGIN PASSWORD 'validation-only'")
            docker("exec", "-u", "postgres", pg, "sh", "-ec",
                   "echo 'host replication kca_replica samenet scram-sha-256' >> \"$PGDATA/pg_hba.conf\"")
            assert psql(docker, pg, "SELECT pg_reload_conf()") == "t"
            start_sync_replica(docker, name, pg, replica)
            volumes = [docker("inspect", "--format",
                              '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}',
                              c) for c in databases]
            assert all(volumes) and len(set(volumes)) == 2
        first = engine(active)
        ready(first)
        if promotion:
            record_testsuite_property("pg_promotion_engine_image_id", docker("inspect", "--format", "{{.Image}}", active))
            record_testsuite_property("pg_promotion_database_image_id", docker("inspect", "--format", "{{.Image}}", pg))
            record_testsuite_property("pg_promotion_database_version", psql(docker, pg, "SHOW server_version"))
        request(first, "/v1/agents/register", {"client_id": "lab", "cluster_id": "before-failover"})
        key = request(first, "/v1/auth/keys", {"client_id": "lab", "scopes": ["enterprise:read"]})
        revoked = request(first, "/v1/auth/keys", {"client_id": "lab", "scopes": ["enterprise:read"]})
        request(first, "/v1/auth/keys/revoke", {"client_id": "lab", "key_id": revoked["key_id"]})
        if promotion:
            request(first, "/v1/agents/register", {"client_id": "other", "cluster_id": "other-private"})
            other = request(first, "/v1/auth/keys", {"client_id": "other", "scopes": ["enterprise:read"]})
        second = engine(standby)
        with pytest.raises(OSError):
            request(second, "/readyz")
        if promotion:
            clients = {}
            for tenant, cluster in (("lab", "before-failover"), ("other", "other-private")):
                issued = request(first, "/v1/auth/keys", {"client_id": tenant, "scopes": ["telemetry:read", "telemetry:write"]})
                clients[tenant] = (cluster, issued["api_key"])
            traffic = PromotionTraffic(request, first, clients)
            traffic.wait_clients(traffic.warmed, 90)
            traffic.target = ("transition", first)
        started = time.monotonic()
        if database_failure:
            docker("kill", "--signal=KILL", pg)
            for base in (first, second):
                with pytest.raises(OSError):
                    request(base, "/readyz")
            # Restart policies must recover both crashed sessions. The advisory
            # lock still permits only one ready writer after PostgreSQL recovers.
            if promotion:
                # Fence the old primary and remove its anonymous data volume
                # before explicitly promoting the independent physical copy.
                docker("rm", "-v", pg)
                assert volumes[0] not in docker("volume", "ls", "-q").splitlines()
                docker("exec", "-u", "postgres", replica, "pg_ctl", "-D", "/var/lib/postgresql/data",
                       "promote", "-w", "-t", "30", timeout=40)
                assert psql(docker, replica, "SELECT pg_is_in_recovery()") == "f"
            else:
                docker("start", pg)
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                live = []
                for container in (active, standby):
                    try:
                        base = endpoint(container)
                        if request(base, "/readyz")["status"] == "ok":
                            live.append(base)
                    except (OSError, subprocess.SubprocessError, IndexError):
                        pass
                if len(live) == 1:
                    second = live[0]
                    if traffic:
                        traffic.target = ("recovered", second)
                    break
                assert len(live) <= 1, "database recovery must not create two writers"
                time.sleep(0.5)
            else:
                pytest.fail("engines did not recover after database server restart")
            expected_exit = None
        elif failure == "sigterm":
            docker("stop", "-t", "15", active)
            expected_exit = "0"
        elif failure == "sigkill":
            docker("kill", active)
            expected_exit = "137"
        elif failure == "network-disconnect":
            docker("network", "disconnect", name, active)
            expected_exit = "1"
        else:
            # Only the lock-owning connection in this disposable database is
            # terminated. The waiting replica must reload committed state.
            terminated = docker("exec", pg, "psql", "-U", "postgres", "-Atc",
                                "SELECT pg_terminate_backend(pid) FROM pg_locks "
                                "WHERE locktype='advisory' AND objid=1262698833 AND granted")
            assert terminated == "t"
            expected_exit = "1"
        ready(second, timeout=60 if failure == "network-disconnect" else 30)
        print(f"Engine available on standby after {failure}: {time.monotonic() - started:.2f}s")
        if expected_exit is not None:
            assert docker("wait", active) == expected_exit
        clusters = request(second, "/v1/clusters?client_id=lab")["items"]
        assert [c["cluster_id"] for c in clusters] == ["before-failover"]
        assert [c["cluster_id"] for c in request(second, "/v1/clusters", token=key["api_key"])["items"]] == [
            "before-failover",
        ]
        with pytest.raises(OSError) as denied:
            request(second, "/v1/clusters", token=revoked["api_key"])
        assert denied.value.code == 401
        request(second, "/v1/agents/register", {"client_id": "lab", "cluster_id": "after-failover"})
        assert {c["cluster_id"] for c in request(second, "/v1/clusters?client_id=lab")["items"]} == {
            "before-failover", "after-failover",
        }
        if promotion:
            assert [c["cluster_id"] for c in request(second, "/v1/clusters", token=other["api_key"])["items"]] == [
                "other-private",
            ]
            lock_count = psql(docker, replica, "SELECT count(*) FROM pg_locks WHERE locktype='advisory' "
                              "AND objid=1262698833 AND granted")
            assert lock_count == "1"
            record_testsuite_property("pg_promotion_seconds_from_kill_to_verified_service",
                                      round(time.monotonic() - started, 2))
            # Rebuild redundancy on fresh storage at the fenced primary's old
            # address. Observe a new revocation on the replacement standby.
            start_sync_replica(docker, name, replica, pg)
            assert psql(docker, pg, "SELECT count(*) FROM tenant_api_keys WHERE client_id='other' AND revoked=1") == "0"
            request(second, "/v1/auth/keys/revoke", {"client_id": "other", "key_id": other["key_id"]})
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if psql(docker, pg, "SELECT count(*) FROM tenant_api_keys WHERE client_id='other' AND revoked=1") == "1":
                    break
                time.sleep(0.1)
            else:
                pytest.fail("new standby did not replay the acknowledged revocation")
            record_testsuite_property("pg_promotion_seconds_from_kill_to_verified_redundancy",
                                      round(time.monotonic() - started, 2))
            traffic.verify(second, lambda: psql(docker, pg, "SELECT client_id,event_id FROM telemetry_events"),
                           record_testsuite_property)
    except BaseException:
        for container in (active, standby, *databases):
            for args in (("inspect", "--format", '{"restarts":{{.RestartCount}},"state":{{json .State}},"ports":{{json .NetworkSettings.Ports}}}', container),
                         ("logs", "--tail", "60", container)):
                diagnostic = subprocess.run(["docker", *args], capture_output=True, text=True,
                                            encoding="utf-8", errors="replace", timeout=30, check=False)
                print(container + ": " + diagnostic.stdout + diagnostic.stderr)
        raise
    finally:
        if traffic:
            traffic.close()
        cleanup = [("rm", "-fv", active, standby, *databases), ("network", "rm", name)]
        if not requested_image:
            cleanup.append(("image", "rm", tag))
        for args in cleanup:
            subprocess.run(["docker", *args], capture_output=True, timeout=45, check=False)
