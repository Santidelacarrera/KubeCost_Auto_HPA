"""Audit of the engine HTTP contract: input bounds, provenance labels, OpenAPI coverage, webhook and alert delivery."""

import hashlib
import hmac
import json
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tareline_engine import alerts, bootstrap, finops, optimization, server
from tareline_engine.auth_billing import MultiTenantAuthManager, verify_stripe_webhook_signature
from tareline_engine.enterprise import EnterpriseService
from tareline_engine.persistence import SQLiteSaaSStore
from tareline_engine.saas import SaaSControlPlane
from tareline_engine.security import DistributedRateLimiter, InputValidationError, parse_body_float

ADMIN = "audit-admin"
SERVICE = "audit-service"
HUGE = "1" + "0" * 400


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("ENGINE_TOKEN", SERVICE)
    monkeypatch.setenv("ENGINE_ADMIN_TOKEN", ADMIN)
    cp = SaaSControlPlane(str(tmp_path / "audit.db"))
    auth = MultiTenantAuthManager(cp._store)
    monkeypatch.setattr(server, "get_control_plane", lambda: cp)
    monkeypatch.setattr(server, "_auth_manager", auth)
    monkeypatch.setattr(server, "_rate_limiter", DistributedRateLimiter(sqlite_store=cp._store))
    httpd = server.make_server("127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def call(method, path, raw=None, key=SERVICE, extra_headers=None):
        headers = {"Content-Type": "application/json", **(extra_headers or {})}
        if key:
            headers["Authorization"] = "Bearer " + key
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_port}{path}", data=raw, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, json.load(res), res.headers
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc), exc.headers

    yield call, cp
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)
    cp._store.close()


EVALUATE = '{"cpu_millicores": %s, "p99_ms": 50, "slo_p99_ms": 200}'


@pytest.mark.parametrize("path,raw", [
    ("/v1/evaluate", EVALUATE % HUGE),
    ("/v1/evaluate", EVALUATE % "1e400"),
    ("/v1/evaluate", '{"cpu_millicores": 1000, "p99_ms": 50, "slo_p99_ms": 200, "memory": {"request_mib": %s, "usage_mib": 1}}' % HUGE),
    ("/v1/gpu/optimize", '{"tokens_per_second": %s}' % HUGE),
    ("/v1/finops/guardrail", '{"monthly_budget_usd": %s}' % HUGE),
    ("/v1/cast/network-storage", '{"cross_az_gb_per_day": 1e400}'),
    ("/v1/policies", '{"client_id": "t", "cluster_id": "c", "slo_p99_ms": %s}' % HUGE),
    ("/v1/rightsizing", '{"client_id": "t", "cluster_id": "c", "workload": "w", "samples": [], "policy": null,'
                        ' "current": {}}'),
    ("/v1/finops/reconcile", '{"client_id": "t", "invoice": null}'),
    ("/v1/finops/reconcile", '{"client_id": "t", "invoice": []}'),
])
def test_out_of_range_or_mistyped_input_is_a_client_error_not_a_crash(api, path, raw):
    call, _ = api
    status, body, _ = call("POST", path, raw.encode())
    assert status == 400, body


def test_numeric_helpers_reject_overflowing_integers():
    with pytest.raises(ValueError):
        server._num({"x": 10 ** 400}, "x")
    with pytest.raises(InputValidationError):
        parse_body_float({"x": 10 ** 400}, "x", 0.0)
    with pytest.raises(ValueError):
        optimization.number(10 ** 400, "x")
    with pytest.raises(ValueError):
        optimization.rightsizing({"policy": []})
    with pytest.raises(ValueError):
        finops.reconcile([], None)
    # Values inside the signed 64-bit range still parse.
    assert server._bounded_json_int(str(2 ** 62)) == 2 ** 62
    with pytest.raises(InputValidationError):
        server._finite_json_float("1e400")


@pytest.mark.parametrize("path,raw", [
    ("/v1/gpu/optimize", b"{}"),
    ("/v1/gameday/simulate", b'{"client_id": "t", "cluster_id": "sample-cluster"}'),
    ("/v1/cast/commitments", b"{}"),
    ("/v1/cast/network-storage", b"{}"),
])
def test_sample_answers_are_labelled_on_post_too(api, path, raw):
    call, _ = api
    status, body, headers = call("POST", path, raw)
    assert status == 200, body
    assert headers["X-Tareline-Data-Source"] == "sample"
    assert body["data_source"] == server.SAMPLE_DATA_NOTICE


def test_routes_that_declare_their_own_source_are_not_relabelled(api):
    call, cp = api
    cp.register_agent({"client_id": "t", "cluster_id": "lab"})
    status, body, headers = call("GET", "/v1/ui/cast-dashboard?client_id=t&cluster_id=lab")
    assert status == 200, body
    assert body["data_source"] == headers["X-Tareline-Data-Source"] == "ingested_telemetry"
    status, body, headers = call("GET", "/v1/cluster/topology?client_id=t&cluster_id=lab")
    assert status == 200, body
    assert body["data_source"] == headers["X-Tareline-Data-Source"] == "not_collected"
    assert body["nodes"] == []


def _server_route_literals():
    source = Path(server.__file__).read_text(encoding="utf-8")
    prefixes = {"/v1/", "/v1/cast/", "/v1/maintenance/", "/v1/licenses/"}  # used only with startswith()
    return {lit for lit in re.findall(r'"(/v1/[a-z0-9/._-]*)"', source) if lit not in prefixes}


def test_every_dispatched_route_is_in_the_openapi_document():
    from tareline_engine.openapi import specification

    documented = set(specification()["paths"])
    missing = sorted(_server_route_literals() - documented)
    assert not missing, f"routes served but not documented: {missing}"


def test_every_documented_operation_is_served(api):
    from tareline_engine.openapi import specification

    call, _ = api
    for path, operations in specification()["paths"].items():
        for method in operations:
            raw = b"{}" if method == "post" else None
            status, body, _ = call(method.upper(), path, raw, key=ADMIN)
            assert status not in (404, 405), (method, path, status, body)


def _sign(secret, raw, now):
    return hmac.new(secret.encode(), f"{now}.{raw}".encode(), hashlib.sha256).hexdigest()


def test_stripe_signature_accepts_any_current_secret_and_rejects_ambiguous_headers():
    raw = b'{"id": "evt_1"}'
    now = int(time.time())
    good = hmac.new(b"new-secret", f"{now}.".encode() + raw, hashlib.sha256).hexdigest()
    old = hmac.new(b"old-secret", f"{now}.".encode() + raw, hashlib.sha256).hexdigest()
    # During a secret rotation Stripe sends one v1 per secret; the order is not guaranteed.
    assert verify_stripe_webhook_signature(raw, f"t={now},v1={good},v1={old}", "new-secret")
    assert verify_stripe_webhook_signature(raw, f"t={now},v1={old},v1={good}", "new-secret")
    assert not verify_stripe_webhook_signature(raw, f"t={now},v1={old}", "new-secret")
    assert not verify_stripe_webhook_signature(raw, f"t={now},t={now},v1={good}", "new-secret")
    assert not verify_stripe_webhook_signature(raw, f"t=-{now},v1={good}", "new-secret")
    assert not verify_stripe_webhook_signature(raw, f"t={now - 301},v1={good}", "new-secret")


def test_durably_recorded_webhook_is_not_reapplied_after_a_restart(tmp_path, monkeypatch):
    from tareline_engine import stripe_checkout

    secret = "whsec_audit"
    store = SQLiteSaaSStore(str(tmp_path / "hooks.db"))
    calls = []
    monkeypatch.setattr(stripe_checkout, "reconcile_checkout_event",
                        lambda store_, event, obj: calls.append(event["id"]) or None)
    raw = json.dumps({"id": "evt_restart", "type": "checkout.session.expired", "data": {"object": {}}})
    try:
        for expected_status in ("PROCESSED_AND_AUDITED", "DUPLICATE_IGNORED"):
            monkeypatch.setattr(bootstrap, "_PROCESSED_STRIPE_EVENTS", {})  # a fresh process
            now = int(time.time())
            result = bootstrap.process_stripe_webhook_event(raw, f"t={now},v1={_sign(secret, raw, now)}",
                                                            webhook_secret=secret, store=store)
            assert result["status"] == expected_status
        assert calls == ["evt_restart"]
        assert store.stripe_event_recorded("evt_restart")
        assert not store.stripe_event_recorded("evt_other")
    finally:
        store.close()


def test_hidden_execute_action_is_not_part_of_the_execution_contract(tmp_path):
    cp = SaaSControlPlane(str(tmp_path / "exec.db"))
    try:
        plan = {"id": "p1", "status": "approved", "mode": "assisted", "nodes_can_drain": ["n1"],
                "execution_status": "claimed", "executor": "exec", "execution_node": "n1",
                "expires_at": time.time() + 300, "history": []}
        cp._store.put_object("t", "consolidation", "p1", plan)
        with pytest.raises(ValueError, match="invalid execution action"):
            EnterpriseService(cp).post("consolidation/execution", "t",
                                       {"id": "p1", "version": 1, "node": "n1", "action": "execute"}, "exec")
        assert cp._store.get_object("t", "consolidation", "p1")["execution_status"] == "claimed"
    finally:
        cp._store.close()


class _Response:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _alert(alert_id="a1"):
    return alerts.AlertPayload(id=alert_id, tenant="t", cluster_id="c", workload=None, severity="warning",
                               status="active", reason="heartbeat_missing", last_observed_at=1.0, ack_version=0)


def test_alert_delivery_failure_then_success_is_recorded(tmp_path, monkeypatch):
    store = SQLiteSaaSStore(str(tmp_path / "alerts.db"))
    outcomes = iter([urllib.error.URLError("down"), _Response(204)])
    sent = []

    def fake_urlopen(req, timeout):
        sent.append((req.full_url, req.headers))
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(alerts.urllib.request, "urlopen", fake_urlopen)
    config = alerts.WebhookConfig(url="https://hooks.example.invalid/x", secret="s", max_retries=0)
    delivery = alerts.AlertWebhookDelivery("t", config, store)
    key = delivery._idempotency_key(_alert())
    try:
        assert delivery._deliver_one(key, _alert()) is False
        assert store.get_object("t", "alert_delivery", key)["status"] == "failed"
        # A later attempt for the same key updates the record instead of failing on the existing row.
        assert delivery._deliver_one(key, _alert()) is True
        record = store.get_object("t", "alert_delivery", key)
        assert record["status"] == "delivered" and record["version"] == 2
        body_signature = sent[-1][1]["X-tareline-alert-signature"]
        assert re.fullmatch(r"[0-9a-f]{64}", body_signature)
        delivery.queue(_alert())
        assert delivery._pending == {}  # delivered alerts are not queued again
    finally:
        store.close()


def test_alert_worker_survives_storage_errors(tmp_path, monkeypatch):
    class BrokenStore:
        def get_object(self, *args):
            return None

        def put_object(self, *args):
            raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(alerts.urllib.request, "urlopen", lambda req, timeout: _Response(200))
    delivery = alerts.AlertWebhookDelivery("t", alerts.WebhookConfig(url="https://h.invalid", secret="s"), BrokenStore())
    delivery.queue(_alert("a1"))
    delivery.queue(_alert("a2"))
    delivery.start()
    try:
        deadline = time.monotonic() + 5
        while delivery._pending and time.monotonic() < deadline:
            time.sleep(0.02)
        assert delivery._worker.is_alive()
    finally:
        delivery.stop()
    assert delivery._pending == {}


def test_alert_webhook_configuration_is_validated(monkeypatch):
    monkeypatch.setenv("ALERT_WEBHOOK_GOOD", "https://hooks.example.invalid/x|secret|5")
    monkeypatch.setenv("ALERT_WEBHOOK_FILE", "file:///etc/passwd|secret|5")
    monkeypatch.setenv("ALERT_WEBHOOK_NAN", "https://hooks.example.invalid/x|secret|nan")
    monkeypatch.setenv("ALERT_WEBHOOK_NEG", "https://hooks.example.invalid/x|secret|-1")
    monkeypatch.setenv("ALERT_WEBHOOK_NOSECRET", "https://hooks.example.invalid/x||5")
    monkeypatch.setenv("ALERT_WEBHOOK_SHAPE", "https://hooks.example.invalid/x")
    configs = alerts.AlertManager(store=None)._load_configs()
    assert set(configs) == {"good"}
    assert configs["good"].timeout_seconds == 5.0


class _DatabaseDown(Exception):
    """Stands in for psycopg.OperationalError."""


class _UniqueViolation(Exception):
    """Stands in for psycopg.IntegrityError."""


class _FakePgConnection:
    closed = False

    def __init__(self, error=None, row=None):
        self.error, self.row, self.statements = error, row, []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if self.error is not None:
            raise self.error

        class Cursor:
            rowcount = 1

            def fetchone(cursor):
                return self.row

            def fetchall(cursor):
                return []
        return Cursor()

    def transaction(self):
        import contextlib

        return contextlib.nullcontext()

    def close(self):
        self.closed = True


def _postgres_store(connection):
    from tareline_engine.postgres import PostgreSQLSaaSStore, _Connection

    store = PostgreSQLSaaSStore.__new__(PostgreSQLSaaSStore)  # no network: the connection is a test double
    store.backend, store.db_path, store._lock = "postgresql", None, threading.Lock()
    store._conn = _Connection(connection, _UniqueViolation)
    return store


def test_postgres_errors_fail_closed_instead_of_reporting_success():
    store = _postgres_store(_FakePgConnection(error=_DatabaseDown("server closed the connection")))
    for operation in (
        lambda: store.put_object("t", "plan", "p", {"id": "p"}),
        lambda: store.get_object("t", "plan", "p"),
        lambda: store.list_objects("t", "plan"),
        # A webhook must never be treated as a duplicate (and acknowledged) because the database is down.
        lambda: store.record_stripe_event_if_new("evt", "t", "invoice.paid", 1),
        lambda: store.stripe_event_recorded("evt"),
        lambda: store.increment_rate_counter("k", 60),
        store.check_connection,
    ):
        with pytest.raises(_DatabaseDown):
            operation()


def test_postgres_unique_violations_become_conflicts_and_placeholders_are_bound():
    connection = _FakePgConnection(error=_UniqueViolation("duplicate key"))
    store = _postgres_store(connection)
    with pytest.raises(ValueError, match="already exists"):
        store.put_object("t", "plan", "p", {"id": "p"})
    assert store.record_stripe_event_if_new("evt", "t", "invoice.paid", 1) is False
    assert all("?" not in sql and "%s" in sql for sql in connection.statements)


def test_second_postgres_control_plane_is_refused():
    connection = _FakePgConnection(row={"acquired": False})
    store = _postgres_store(connection)
    with pytest.raises(RuntimeError, match="another control plane"):
        store.acquire_control_plane(wait=False)
    assert connection.closed


def test_engine_answers_5xx_when_its_database_fails(api, monkeypatch):
    call, cp = api
    failing = _postgres_store(_FakePgConnection(error=_DatabaseDown("connection lost")))
    monkeypatch.setattr(cp, "_store", failing)
    status, body, _ = call("GET", "/v1/rightsizing?client_id=t")
    assert status == 500 and body == {"error": "internal server error"}
    assert server.readiness() == (503, {"status": "unavailable", "dependency": "database"})

    secret = "whsec_db_down"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    monkeypatch.setattr(bootstrap, "_PROCESSED_STRIPE_EVENTS", {})
    raw = json.dumps({"id": "evt_db_down", "type": "invoice.paid"})
    now = int(time.time())
    status, body, _ = call("POST", "/v1/billing/stripe-webhook", raw.encode(), key=None,
                           extra_headers={"Stripe-Signature": f"t={now},v1={_sign(secret, raw, now)}"})
    assert status == 500, body
    assert bootstrap._PROCESSED_STRIPE_EVENTS == {}


def test_openapi_documents_the_sample_provenance_header_and_fields():
    from tareline_engine.openapi import specification

    paths = specification()["paths"]
    for path, method in (("/v1/gpu/optimize", "post"), ("/v1/pricing/lookup", "get"), ("/v1/cast/full-suite", "get")):
        response = paths[path][method]["responses"]["200"]
        assert response["headers"]["X-Tareline-Data-Source"]["schema"]["enum"] == ["sample"]
        assert "data_source" in response["content"]["application/json"]["schema"]["properties"]
    assert "headers" not in paths["/v1/evaluate"]["post"]["responses"]["200"]
