"""Opt-in PostgreSQL fencing and acknowledged-write drill on a disposable Docker host."""

import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import psycopg
import pytest

from validation.test_failover_runtime import PromotionTraffic


def docker(*args, timeout=120):
    return subprocess.check_output(["docker", *args], text=True, timeout=timeout).strip()


def wait_for(probe, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = probe()
        except psycopg.OperationalError:
            result = None
        if result:
            return result
        time.sleep(0.3)
    raise TimeoutError(f"timed out waiting for {probe.__name__}")


@pytest.mark.skipif(os.getenv("KCA_PATRONI_DRILL") != "1", reason="requires disposable Docker resources")
def test_control_partition_rejoins_as_read_only(tmp_path, record_testsuite_property):
    prefix = "kca-ha-" + uuid.uuid4().hex[:10]
    data, control = prefix + "-data", prefix + "-control"
    coordinator = prefix + "-etcd"
    nodes = [prefix + "-" + str(i) for i in range(3)]
    secret = secrets.token_hex(24)
    image = docker("build", "-q", str(Path(__file__).parent / "patroni"), timeout=600).splitlines()[-1]
    ports = {}

    def published_port(node):
        # Reconnecting a network can make Docker re-publish an ephemeral host port on a new
        # number, so look it up again for every connection instead of trusting the first one.
        try:
            ports[node] = int(docker("port", node, "5432/tcp").splitlines()[0].rsplit(":", 1)[-1])
        except (subprocess.SubprocessError, ValueError, IndexError) as exc:
            raise psycopg.OperationalError(f"no published port for {node}: {exc}") from exc
        return ports[node]

    def connect(node):
        return psycopg.connect(host="127.0.0.1", port=published_port(node), user="postgres", password=secret,
                               dbname="postgres", connect_timeout=2, autocommit=True,
                               options="-c statement_timeout=2500")

    def sql(node, query, params=None):
        with connect(node) as conn:
            result = conn.execute(query, params)
            return result.fetchall() if result.description else []

    def role(node):
        try:
            return "replica" if sql(node, "SELECT pg_is_in_recovery()")[0][0] else "primary"
        except psycopg.OperationalError:
            return "unavailable"

    def sync_pair(node):
        return sql(node, "SELECT count(*) FROM pg_stat_replication WHERE sync_state='sync' AND state='streaming'")[0][0] == 1

    def ledger(node):
        return dict(sql(node, "SELECT event_id, payload FROM drill_events"))

    def diagnostics(old, new):
        """Collect cluster state and recent Patroni logs, with the drill password redacted."""
        def safe(fn):
            try:
                return str(fn())
            except Exception as exc:  # diagnostics must never hide the original failure
                return f"<unavailable: {type(exc).__name__}: {exc}>"
        parts = ["published ports: " + safe(lambda: {n: docker("port", n, "5432/tcp") for n in nodes}),
                 f"role(old={old}): {safe(lambda: role(old))}",
                 f"role(new={new}): {safe(lambda: role(new))}",
                 "replication on new: " + safe(lambda: sql(new, "SELECT application_name, state, sync_state FROM pg_stat_replication"))]
        for node in nodes:
            parts.append(f"--- patroni REST {node}: " + safe(lambda: docker(
                "exec", new, "/usr/bin/python3", "-c",
                f"import urllib.request;print(urllib.request.urlopen('http://{node}:8008/patroni',timeout=4).read().decode())")))
        for node in (old, new):
            logs = subprocess.run(["docker", "logs", "--tail", "120", node], capture_output=True, text=True,
                                  timeout=20, check=False)
            parts.append(f"--- last log lines of {node}:\n{logs.stdout}{logs.stderr}")
        return "\n".join(parts).replace(secret, "<redacted>")

    with ExitStack() as cleanup:
        for network in (data, control):
            docker("network", "create", network)
            cleanup.callback(docker, "network", "rm", network)
        def create(name, *options):
            docker("create", "--name", name, "--label", "kca-drill=" + prefix, *options)
            cleanup.callback(docker, "rm", "-fv", name)

        create(coordinator, "--network", control, "--entrypoint", "etcd", image,
               "--data-dir=/tmp/etcd", "--listen-client-urls=http://0.0.0.0:2379",
               "--advertise-client-urls=http://" + coordinator + ":2379")
        docker("start", coordinator)
        for node in nodes:
            config = {
                "scope": prefix, "name": node, "etcd3": {"host": coordinator + ":2379"},
                "restapi": {"listen": "0.0.0.0:8008", "connect_address": node + ":8008"},
                "bootstrap": {"dcs": {"ttl": 20, "loop_wait": 2, "retry_timeout": 4,
                                       "synchronous_mode": True, "synchronous_mode_strict": True,
                                       "check_timeline": True, "postgresql": {"use_pg_rewind": True}},
                              "initdb": ["data-checksums", {"encoding": "UTF8"}],
                              "pg_hba": ["local all all trust", "host replication replicator all scram-sha-256",
                                         "host all all all scram-sha-256"]},
                "postgresql": {"listen": "0.0.0.0:5432", "connect_address": node + ":5432",
                               "data_dir": "/var/lib/postgresql/data/pgdata", "bin_dir": "/usr/lib/postgresql/17/bin",
                               "authentication": {key: {"username": user, "password": secret} for key, user in
                                                  (("superuser", "postgres"), ("replication", "replicator"))}},
            }
            # Pass the ephemeral password via stdin. Keep it out of command lines and reports.
            create(node, "--network", data, "--user", "postgres", "-p", "127.0.0.1::5432",
                   "--entrypoint", "sh", image, "-ec", "while [ ! -f /tmp/start-patroni ]; do sleep 0.2; done; exec patroni /tmp/patroni.json")
            docker("network", "connect", control, node)
            docker("start", node)
            subprocess.run(["docker", "exec", "-i", node, "sh", "-ec", "umask 077; cat >/tmp/patroni.json; touch /tmp/start-patroni"],
                           input=json.dumps(config).encode(), check=True, timeout=10)
            published_port(node)
        def initial_leader():
            roles = {n: role(n) for n in nodes}
            if list(roles.values()).count("replica") == 2:
                return next((n for n in nodes if roles[n] == "primary" and sync_pair(n)), None)
            return None
        old = wait_for(initial_leader)
        sql(old, "CREATE TABLE drill_events(event_id text PRIMARY KEY, payload text NOT NULL)")
        sql(old, "CREATE TABLE fence_probe(id text PRIMARY KEY)")
        engine_image = os.getenv("KCA_PATRONI_ENGINE_IMAGE") or docker("build", "-q", str(Path(__file__).resolve().parents[1] / "engine"), timeout=600).splitlines()[-1]
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            engine_port = reservation.getsockname()[1]
        identity = secrets.token_hex(24)
        engine_env = tmp_path / "engine.env"
        engine_env.touch(mode=0o600)
        hosts = ",".join(n + ":5432" for n in nodes)
        engine_env.write_text(f"POSTGRES_DSN=postgresql://postgres:{secret}@{hosts}/postgres?target_session_attrs=read-write&connect_timeout=2\n"
                              f"ENGINE_ADMIN_TOKEN={identity}\nPOSTGRES_STANDBY=true\n", encoding="utf-8")
        engine = prefix + "-engine"
        try:
            create(engine, "--network", data, "--restart=on-failure", "--env-file", str(engine_env),
                   "-p", f"127.0.0.1:{engine_port}:8000", engine_image)
        finally:
            engine_env.unlink()
        docker("start", engine)
        base = f"http://127.0.0.1:{engine_port}"

        def api(base, route, payload=None, token=identity):
            req = urllib.request.Request(base + route, data=json.dumps(payload).encode() if payload is not None else None,
                                         headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
            with urllib.request.urlopen(req, timeout=2) as response:
                return json.load(response)

        def available():
            try:
                return api(base, "/readyz").get("status") == "ok"
            except OSError:
                return False

        wait_for(available)
        clients = {}
        for tenant in ("alpha", "bravo"):
            cluster = tenant + "-cluster"
            api(base, "/v1/agents/register", {"client_id": tenant, "cluster_id": cluster})
            key = api(base, "/v1/auth/keys", {"client_id": tenant, "scopes": ["telemetry:read", "telemetry:write"]})
            clients[tenant] = (cluster, key["api_key"])
        traffic = PromotionTraffic(api, base, clients)
        cleanup.callback(traffic.close)
        stop = threading.Event()
        lock = threading.Lock()
        submitted, ack = {}, {}
        def write(client):
            target = old
            seq = 0
            conn = None
            try:
                while not stop.is_set():
                    seq += 1
                    key = f"{client}-{seq}"
                    value = uuid.uuid4().hex
                    with lock:
                        submitted[key] = value
                    try:
                        if conn is None:
                            conn = connect(target)
                        conn.execute("INSERT INTO drill_events VALUES (%s,%s)", (key, value))
                    except (psycopg.OperationalError, psycopg.errors.ReadOnlySqlTransaction, psycopg.errors.QueryCanceled):
                        if conn is not None:
                            conn.close()
                            conn = None
                        target = nodes[(nodes.index(target) + 1) % len(nodes)]
                    else:
                        with lock:
                            ack[key] = (target, time.monotonic())
                    stop.wait(0.25)
            finally:
                if conn is not None:
                    conn.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            workers = [pool.submit(write, c) for c in ("a", "b")]
            try:
                wait_for(lambda: len(ack) >= 40)
                traffic.wait_clients(traffic.warmed, 100)
                traffic.target = ("transition", base)
                started = time.monotonic()
                docker("network", "disconnect", control, old)
                # Prove the client path remains attached while only coordination is lost.
                attached = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", old))
                assert data in attached and control not in attached
                def elected():
                    current = [n for n in nodes if role(n) == "primary"]
                    assert len(current) <= 1, "observed two primary roles"
                    return current[0] if current and current[0] != old else None
                new = wait_for(elected)
                wait_for(lambda: any(n == new for n, _ in ack.copy().values()))
                def app_committed():
                    try:
                        return api(base, "/v1/agents/register", {"client_id": "probe", "cluster_id": "recovery"})["cluster_id"] == "recovery"
                    except urllib.error.HTTPError as exc:
                        if exc.code not in (500, 502, 503, 504):
                            raise
                    except OSError:
                        pass
                    return False
                wait_for(app_committed)
                app_recovered = time.monotonic()
                traffic.target = ("recovered", base)
                for i in range(5):
                    with pytest.raises((psycopg.OperationalError, psycopg.errors.ReadOnlySqlTransaction)):
                        sql(old, "INSERT INTO fence_probe VALUES (%s)", (f"partition-{i}",))
                    time.sleep(0.25)
                # A failure through a published Docker port alone could reflect
                # NAT changes. Contact Patroni over the surviving client network
                # and attempt a write using the former primary's Unix socket.
                status = json.loads(docker("exec", new, "/usr/bin/python3", "-c",
                    f"import urllib.request;print(urllib.request.urlopen('http://{old}:8008/patroni',timeout=4).read().decode())"))
                assert status["state"] != "running" or status["role"] in ("replica", "standby_leader")
                socket_probe = subprocess.run(["docker", "exec", old, "psql", "-X", "-v", "ON_ERROR_STOP=1",
                                               "-U", "postgres", "-c", "INSERT INTO fence_probe VALUES ('unix-socket')"],
                                              capture_output=True, text=True, timeout=8, check=False)
                assert socket_probe.returncode and any(message in socket_probe.stderr.lower() for message in
                    ("read-only", "no such file or directory", "connection refused", "database system is starting up",
                     "database system is shutting down", "not yet accepting connections")), socket_probe.stderr
                docker("network", "connect", control, old)
                try:
                    wait_for(lambda: role(old) == "replica" and sync_pair(new) and
                             sql(new, "SELECT count(*) FROM pg_stat_replication WHERE state='streaming'")[0][0] == 2)
                except TimeoutError as exc:
                    raise TimeoutError("former primary did not rejoin as a streaming replica\n" +
                                       diagnostics(old, new)) from exc
                with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                    sql(old, "INSERT INTO fence_probe VALUES ('rejoined')")
                recovered = time.monotonic()
                wait_for(lambda: sum(n == new for n, _ in ack.copy().values()) >= 30)
            finally:
                stop.set()
            for worker in workers:
                worker.result()
        original = ledger(new)
        assert ack.keys() <= original.keys() <= submitted.keys()
        assert all(original[k] == submitted[k] for k in original)
        assert not sql(new, "SELECT id FROM fence_probe")
        for key in submitted.keys() - ack.keys():
            sql(new, "INSERT INTO drill_events VALUES (%s,%s) ON CONFLICT DO NOTHING", (key, submitted[key]))
        assert ledger(new) == submitted
        wait_for(lambda: all(ledger(n) == submitted for n in nodes))
        traffic.verify(base, lambda: "\n".join(f"{a}|{b}" for a, b in sql(old, "SELECT client_id,event_id FROM telemetry_events")),
                       record_testsuite_property)
        first_new = min(t for n, t in ack.values() if n == new)
        last_old = max(t for n, t in ack.values() if n == old)
        report = {"image": image, "engine_image": docker("inspect", "--format", "{{.Image}}", engine),
                  "seconds_to_verified_engine_write": round(app_recovered-started, 3),
                  "postgres": sql(new, "SHOW server_version")[0][0], "patroni": docker("exec", new, "patroni", "--version"),
                  "nodes": 3, "dcs_members": 1, "automatic_promotion": True, "former_primary_rejoined_read_only": True,
                  "former_primary_during_partition": {"state": status["state"], "role": status["role"],
                                                      "local_socket_write_rejected": True},
                  "attempts": len(submitted), "acknowledged": len(ack), "acknowledged_missing_before_retry": len(ack.keys()-original.keys()),
                  "unacknowledged_already_committed": len(original.keys()-ack.keys()), "reconciled_on_all_nodes": len(submitted),
                  "seconds_from_partition_to_new_ack": round(first_new-started, 3), "seconds_between_commits_across_leaders": round(first_new-last_old, 3),
                  "seconds_to_verified_rejoin": round(recovered-started, 3)}
        record_testsuite_property("automatic_postgres_recovery", json.dumps(report))
