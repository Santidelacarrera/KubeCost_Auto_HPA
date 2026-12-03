import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from kubecost_engine import server
from kubecost_engine.auth_billing import MultiTenantAuthManager
from kubecost_engine.saas import SaaSControlPlane
from kubecost_engine.security import DistributedRateLimiter


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("ENGINE_TOKEN", "local-test")
    cp = SaaSControlPlane(str(tmp_path / "api.db"))
    auth = MultiTenantAuthManager(cp._store)
    monkeypatch.setattr(server, "get_control_plane", lambda: cp)
    monkeypatch.setattr(server, "_auth_manager", auth)
    monkeypatch.setattr(
        server, "_rate_limiter", DistributedRateLimiter(sqlite_store=cp._store)
    )
    server.get_rate_limiter().reset_local()
    httpd = server.make_server("127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def request(path, payload=None, key="local-test", *, headers=None, include_headers=False, headers_only=False):
        request_headers = {"Content-Type": "application/json"}
        if key is not None:
            request_headers["Authorization"] = "Bearer " + key
        if headers:
            request_headers.update(headers)
        if headers_only:
            # An unauthenticated POST is rejected before reading its body. Send
            # only headers so a late body write cannot race the server's close.
            import http.client
            assert payload is not None
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
            try:
                connection.putrequest("POST", "/v1/" + path)
                for name, value in request_headers.items():
                    connection.putheader(name, value)
                connection.putheader("Content-Length", str(len(json.dumps(payload).encode())))
                connection.endheaders()
                response = connection.getresponse()
                result = response.status, json.loads(response.read())
                return (*result, response.headers) if include_headers else result
            finally:
                connection.close()
        req = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/v1/{path}",
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=request_headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                if include_headers:
                    return res.status, json.load(res), res.headers
                return res.status, json.load(res)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    yield request, auth, cp
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)
    cp._store.close()


def test_versioned_enterprise_auth_scopes_and_tenant_isolation(api):
    request, auth, cp = api
    reader = auth.issue_api_key("a", scopes=["enterprise:read"])["api_key"]
    assert request("clusters", key="invalid")[0] == 401
    assert request("clusters", key=reader)[1]["items"] == []
    assert request("clusters?client_id=b", key=reader)[0] == 403
    assert request("rightsizing", {}, reader)[0] == 403
    assert request("policies", {"cluster_id": "private"}, reader)[0] == 403
    assert request("openapi.json", key=reader)[1]["openapi"] == "3.0.3"
    assert request("clusters?limit=500", key=reader)[0] == 400


def test_agent_registration_uses_verified_tenant_when_client_id_is_omitted(api):
    request, auth, _ = api
    key = auth.issue_api_key("bound-org", scopes=["agents:write", "enterprise:read"])["api_key"]
    assert request("agents/register", {"cluster_id": "bound-cluster"}, key)[0] == 200
    status, clusters = request("clusters", key=key)
    assert status == 200
    assert [(c["cluster_id"], c["client_id"]) for c in clusters["items"]] == [("bound-cluster", "bound-org")]
    assert request("agents/register", {"cluster_id": "forged-cluster", "client_id": "other-org"}, key)[0] == 403


def test_api_key_delegation_cannot_escalate(api):
    request, auth, _ = api
    manager = auth.issue_api_key("a", scopes=["keys:manage", "enterprise:read"])[
        "api_key"
    ]
    assert request("auth/keys", {"scopes": ["admin:*"]}, manager)[0] == 403
    assert request("auth/keys", {"scopes": ["enterprise:read"]}, manager)[0] == 200
    assert request("auth/keys", {}, manager)[0] == 403
    tenant_admin = auth.issue_api_key("a", scopes=["admin:*"])["api_key"]
    assert request("clusters?client_id=b", key=tenant_admin)[0] == 403


def test_actual_http_forecast_round_trip_and_financial_empty_state(api):
    request, _, cp = api
    now = time.time()
    payload = {
        "client_id": "a",
        "cluster_id": "lab",
        "workload": "default/api",
        "samples": [
            {"timestamp": now - (19 - i) * 60, "demand": 100 + i} for i in range(20)
        ],
    }
    status, prediction = request("predictions", payload)
    assert status == 200
    status, listing = request("predictions?client_id=a")
    assert listing["items"][0]["id"] == prediction["id"]
    assert request("predictions?client_id=b")[1]["items"] == []
    assert (
        request("finops/costs?client_id=a")[1]["savings"]["invoice_reconciled"] is None
    )
    assert request("system/readiness")[1]["certified_subsystems"] == 0


def test_financial_import_reconcile_and_duplicate_api(api):
    request, _, _ = api
    row = {
        "record_id": "line-1",
        "BilledCost": "10.10",
        "EffectiveCost": "9.00",
        "BillingCurrency": "USD",
        "ChargePeriodStart": "2026-10-01T00:00:00Z",
        "ChargePeriodEnd": "2026-11-01T00:00:00Z",
        "cluster_id": "lab",
    }
    payload = {"client_id": "a", "provider": "focus", "records": [row]}
    assert request("finops/import", payload)[1]["status"] == "imported"
    assert request("finops/import", payload)[0] == 400
    assert request("finops/costs?client_id=a")[1]["groups"][0]["billed_cost"] == "10.10"
    invoice = {
        "invoice_id": "test-invoice",
        "source_sha256": "a" * 64,
        "currency": "USD",
        "start": row["ChargePeriodStart"],
        "end": row["ChargePeriodEnd"],
        "total": "10.10",
    }
    status, result = request("finops/reconcile", {"client_id": "a", "invoice": invoice})
    assert status == 200
    assert result["status"] == "matched"
    assert result["invoice_reconciled_savings"] is None
    assert request("finops/reconciliations?client_id=b")[1]["items"] == []


def test_user_roles_disable_and_credential_rotation(api):
    request, auth, _ = api
    assert request("users", {"client_id": "a", "id": "alice", "role": "operator"})[0] == 200
    status, issued = request("users/credentials", {"client_id": "a", "id": "alice"})
    assert status == 200
    key = issued["api_key"]
    assert request("clusters", key=key)[0] == 200
    assert request("users", {"id": "mallory", "role": "owner"}, key)[0] == 403
    assert request("licenses/revoke", {}, key)[0] == 403
    assert request("users?client_id=b", key=key)[0] == 403
    rotated = auth.rotate_api_key("a", issued["key_id"])["api_key"]
    assert request("clusters", key=key)[0] == 401
    assert request("clusters", key=rotated)[0] == 200
    update = {"client_id": "a", "id": "alice", "role": "viewer", "status": "active", "version": 1}
    assert request("users/update", update)[0] == 200
    assert request("predictions", {}, rotated)[0] == 403
    assert request("users/update", {**update, "version": 2, "status": "disabled"})[0] == 200
    assert request("clusters", key=rotated)[0] == 401


def test_personal_profile_export_and_correction(api):
    request, auth, _ = api
    for tenant in ("a", "b"):
        assert request("users", {"client_id": tenant, "id": "alice", "role": "viewer"})[0] == 200
    key = request("users/credentials", {"client_id": "a", "id": "alice"})[1]["api_key"]
    status, profile = request("users/me", key=key)
    assert status == 200
    assert set(profile) == {"id", "display_name", "role", "status", "created_at", "version"}
    update = {"version": profile["version"], "display_name": "A."}
    status, updated = request("users/me", update, key)
    assert status == 200 and updated["display_name"] == "A."
    assert request("users/me", update, key)[0] == 400
    assert request("users/me", {**update, "version": updated["version"], "role": "owner"}, key)[0] == 400
    assert request("users/me", {**update, "client_id": "b"}, key)[0] == 403
    assert request("users/me?client_id=b", key=key)[0] == 403
    assert request("users/me", key=auth.issue_api_key("a", scopes=["admin:*"])["api_key"])[0] == 403
    assert request("users?client_id=b")[1]["items"][0]["display_name"] == "alice"


def test_credential_expiry_machine_key_and_key_inventory(api):
    request, auth, _ = api
    route = "auth/credential-expiry"
    now = int(time.time())
    issued = auth.issue_api_key("a", scopes=[], expires_at=now + 3600)
    key = issued["api_key"]
    status, data, headers = request(route, key=None, headers={"X-API-Key": key}, include_headers=True)
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert set(data) == {"credential_type", "expires_at", "remaining_seconds"}
    assert data["credential_type"] == "api_key"
    assert data["expires_at"] == issued["expires_at"]
    assert issued["expires_at"] - int(time.time()) <= data["remaining_seconds"] <= 3600
    operation = request("openapi.json", key=key)[1]["paths"]["/v1/" + route]["get"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert set(schema["required"]) == data.keys()
    assert schema["additionalProperties"] is False
    assert request(route + "?tenant_id=b", key=key)[0] == 403
    assert request(route, key=key, headers={"X-Tenant-ID": "b"})[0] == 403
    assert request(route + "?key_id=" + issued["key_id"], key=key)[0] == 400

    assert request("auth/keys", key=key)[0] == 403
    manager = auth.issue_api_key("a", scopes=["keys:manage"])["api_key"]
    assert request("auth/keys", key=manager)[0] == 200
    assert request("auth/keys?client_id=b", key=manager)[0] == 403
    assert request("auth/keys?client_id=a")[0] == 200

    legacy_key = auth.issue_api_key("a", scopes=[], created_at=now, expires_at=0)
    legacy_expiry = request(route, key=legacy_key["api_key"])[1]["expires_at"]
    assert legacy_expiry == now + 90 * 86400
    rotated_legacy = auth.rotate_api_key("a", legacy_key["key_id"], preserve_expiry=True)
    assert request(route, key=rotated_legacy["api_key"])[1]["expires_at"] == legacy_expiry
    expired_key = auth.issue_api_key("a", scopes=[], created_at=now - 1, expires_at=now)
    assert request(route, key=expired_key["api_key"])[0] == 401
    auth.revoke_api_key("a", issued["key_id"])
    assert request(route, key=key)[0] == 401


def test_credential_expiry_tokens_and_anonymous_access(api, monkeypatch):
    request, _, _ = api
    route = "auth/credential-expiry"
    monkeypatch.setenv("ENGINE_ADMIN_TOKEN", "local-admin")
    for credential_type, key in (("engine_token", "local-test"), ("admin_token", "local-admin")):
        assert request(route, key=key) == (
            200, {"credential_type": credential_type, "expires_at": None, "remaining_seconds": None}
        )
    assert request(route, key="invalid")[0] == 401
    monkeypatch.delenv("ENGINE_TOKEN")
    monkeypatch.delenv("ENGINE_ADMIN_TOKEN")
    assert request(route, key=None)[0] == 401
    assert request("auth/keys", key=None)[0] == 401


def test_personal_rotation_serializes_and_preserves_account_updates(api):
    from concurrent.futures import ThreadPoolExecutor

    request, auth, cp = api
    base = {"client_id": "a", "id": "alice"}
    assert request("users", {**base, "role": "operator", "display_name": "Ops"})[0] == 200
    issued = request("users/credentials", base)[1]
    assert request("auth/credential-expiry", key=issued["api_key"])[1]["expires_at"] == issued["expires_at"]
    from kubecost_engine.users import ROLES
    limited = auth.issue_api_key("a", scopes=["users:manage", *ROLES["viewer"]])["api_key"]
    assert request("users/update", {**base, "role": "viewer", "version": 1}, limited)[0] == 403
    assert request("users/update", {**base, "role": "viewer", "version": 1})[0] == 200
    assert request("users/update", {**base, "role": "operator", "version": 1})[0] == 400
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: request("users/me/rotate", {}, issued["api_key"]), range(2)))
    successes = [r for status, r in responses if status == 200]
    assert len(successes) == 1
    replacement = successes[0]
    assert replacement["expires_at"] == issued["expires_at"]
    assert "enterprise:write" not in replacement["scopes"]
    assert request("users/me", key=issued["api_key"])[0] == 401
    assert request("auth/credential-expiry", key=issued["api_key"])[0] == 401
    assert request("users/me", key=replacement["api_key"])[1]["display_name"] == "Ops"
    assert request("auth/credential-expiry", key=replacement["api_key"])[1]["expires_at"] == issued["expires_at"]
    persisted = MultiTenantAuthManager(cp._store)
    assert persisted.verify_api_key(replacement["api_key"]).user_id == "alice"
    assert request("users/update", {**base, "status": "disabled", "version": 2})[0] == 200
    assert request("users/update", {**base, "display_name": "New", "version": 3})[1]["status"] == "disabled"
    assert request("users/me", key=replacement["api_key"])[0] == 401
    assert request("auth/credential-expiry", key=replacement["api_key"])[0] == 401


def test_decision_telemetry_uses_authenticated_tenant(api, monkeypatch):
    from unittest.mock import Mock
    from kubecost_engine import telemetry

    request, auth, _ = api
    key = auth.issue_api_key("a", scopes=["compute:evaluate"])["api_key"]
    publisher = Mock()
    monkeypatch.setattr(telemetry, "get_telemetry_client", lambda: publisher)
    monkeypatch.setenv("NEXUS_TELEMETRY_ENABLED", "true")
    decision = {"cpu_millicores": 200, "p99_ms": 20, "slo_p99_ms": 100}
    assert request("evaluate", decision, key)[0] == 200
    assert publisher.publish_scaling_decision.call_args.kwargs["tenant_id"] == "a"
    monkeypatch.setenv("NEXUS_TELEMETRY_ENABLED", "false")
    assert request("evaluate", decision, key)[0] == 200
    publisher.publish_scaling_decision.assert_called_once()


def test_operational_data_requires_read_scopes(api):
    request, auth, _ = api
    writer = auth.issue_api_key("a", scopes=["compute:evaluate"])["api_key"]
    for route, scope in (
        ("audit/decisions", "audit:read"), ("commands/pending", "commands:read"),
        ("policies", "policies:read"), ("telemetry/events", "telemetry:read"),
        ("ui/cast-dashboard", "telemetry:read"), ("billing/invoice", "billing:read"),
    ):
        assert request(route, key=writer)[0] == 403
        reader = auth.issue_api_key("a", scopes=[scope])["api_key"]
        assert request(route, key=reader)[0] == 200


def test_legacy_contract_matches_operational_http(api):
    request, _, _ = api
    paths = request("openapi.json")[1]["paths"]
    for route in ("pricing/lookup", "gpu/optimize", "finops/guardrail", "gameday/simulate"):
        status, result = request(route)
        assert status == 200
        schema = paths["/v1/" + route]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        assert set(schema["required"]) <= result.keys()
    command = paths["/v1/commands/prewarm"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert set(command["required"]) == {"cluster_id", "workload"}
    planner = paths["/v1/cluster/binpack"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    pod = planner["properties"]["nodes"]["items"]["properties"]["pods"]["items"]
    assert pod["properties"]["can_evict"]["type"] == "boolean"
    assert "200" not in paths["/v1/ui/recommendations/execute"]["post"]["responses"]


def test_two_credentials_of_same_user_cannot_self_approve(api):
    request, _, _ = api
    assert request("users", {"client_id": "a", "id": "alice", "role": "owner"})[0] == 200
    keys = [request("users/credentials", {"client_id": "a", "id": "alice"})[1]["api_key"] for _ in range(2)]
    status, plan = request("consolidation/plans", {"cluster_id": "lab", "nodes": [], "mode": "assisted"}, keys[0])
    assert status == 200
    assert request("consolidation/decision", {"id": plan["id"], "version": plan["version"], "decision": "approve"}, keys[1])[0] == 403
    assert request("auth/keys", {"scopes": ["enterprise:read"]}, keys[0])[0] == 403


def test_policy_booleans_and_offline_alerts(api):
    request, _, cp = api
    payload = {"client_id": "a", "cluster_id": "alerts-lab"}
    assert request("policies", {**payload, "enable_spot_drain": "false"})[0] == 400
    assert request("policies", payload)[1]["enable_spot_drain"] is False
    cp.register_agent(payload)
    cp._agents["a"]["alerts-lab"].last_heartbeat_at = time.time() - 180
    assert request("alerts?client_id=a")[1]["items"][0]["reason"] == "heartbeat_missing"
    assert request("alerts?client_id=b")[1]["total"] == 0
    alert = request("alerts?client_id=a")[1]["items"][0]
    assert request("alerts/ack", {"client_id": "a", "id": alert["id"], "version": 0})[0] == 200
    assert request("alerts?client_id=a")[1]["items"][0]["status"] == "acknowledged"
    assert request("alerts/ack", {"client_id": "b", "id": alert["id"]})[0] == 400
    cp._agents["a"]["alerts-lab"].last_heartbeat_at -= 1
    assert request("alerts?client_id=a")[1]["items"][0]["status"] == "active"


def test_retention_requires_explicit_scope_and_defaults_preview(api):
    request, auth, _ = api
    writer = auth.issue_api_key("a", scopes=["enterprise:write"])["api_key"]
    assert request("maintenance/retention", {"days": 1}, writer)[0] == 403
    assert request("maintenance/retention", {"client_id": "a", "days": 1})[1]["dry_run"] is True


def test_backtest_api_and_license_management_scope(api):
    request, auth, _ = api
    now = time.time()
    payload = {"client_id": "a", "cluster_id": "lab", "workload": "api", "samples": [{"timestamp": now - (29-i)*60, "demand": 100+i} for i in range(30)]}
    assert request("predictions/backtest", payload)[1]["evaluated_folds"] == 18
    assert request("predictions/backtests?client_id=a")[1]["total"] == 1
    writer = auth.issue_api_key("a", scopes=["enterprise:write"])["api_key"]
    assert request("licenses/activate", {"license": "invalid"}, writer)[0] == 403


def _validate_contract(value, schema):
    """Validate the wire value, including nested OpenAPI 3.0 nullable fields."""
    from jsonschema import Draft7Validator

    def json_schema(item):
        if isinstance(item, list):
            return [json_schema(v) for v in item]
        if not isinstance(item, dict):
            return item
        result = {k: json_schema(v) for k, v in item.items() if k != "nullable"}
        if item.get("nullable") and isinstance(result.get("type"), str):
            result["type"] = [result["type"], "null"]
        return result

    converted = json_schema(schema)
    Draft7Validator.check_schema(converted)
    errors = list(Draft7Validator(converted).iter_errors(value))
    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message}" for e in errors)


@pytest.fixture
def contract_api(api):
    request, auth, _ = api
    tenant = {"client_id": "a", "cluster_id": "contract-cluster"}
    assert request("agents/register", tenant)[0] == 200
    key = auth.issue_api_key("a", scopes=["enterprise:read", "audit:read", "commands:read", "policies:read",
                                           "telemetry:read", "billing:read", "keys:manage"])
    command = {**tenant, "command_id": "contract-command", "workload": "shop/api"}
    assert request("commands/prewarm", command)[0] == 200
    telemetry = {**tenant, "event_id": "contract-seed", "metrics": {
        "rps": 10.0, "p99_latency_ms": 12.0, "cpu_usage_cores": 0.2, "mem_usage_bytes": 1234,
        "namespace": "shop", "workload_name": "api", "current_replicas": 2,
    }}
    assert request("telemetry/ingest", telemetry)[0] == 200
    audit = {**tenant, "decision_id": "contract-audit", "workload": "shop/api",
             "decision_type": "resize", "before_state": {"cpu": "200m"}, "after_state": {"cpu": "100m"}}
    assert request("audit/decisions", audit)[0] == 200
    return request, request("openapi.json")[1], {"tenant": tenant, "key": key, "command": command,
                                                  "telemetry": telemetry, "audit": audit}


@pytest.mark.parametrize("route", (
    "policies commands/pending audit/decisions telemetry/events ui/cast-dashboard "
    "pricing/lookup billing/invoice auth/keys gpu/optimize greenops/report finops/guardrail "
    "gameday/simulate system/readiness cast/commitments cast/hibernation cast/network-storage "
    "cast/security cast/onboarding cast/full-suite cluster/topology openapi.json"
).split())
def test_legacy_get_response_matches_full_wire_schema(contract_api, route):
    request, specification, _ = contract_api
    status, body = request(route + "?client_id=a&cluster_id=contract-cluster")
    assert status == 200, body
    schema = specification["paths"]["/v1/" + route]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    _validate_contract(body, schema)
    operation = specification["paths"]["/v1/" + route]["get"]
    assert operation["security"] == [{"bearerAuth": []}, {"apiKeyAuth": []}]
    status, keyed = request(route + "?client_id=a&cluster_id=contract-cluster", key=None,
                            headers={"X-API-Key": contract_api[2]["key"]["api_key"]})
    assert status == 200, keyed
    _validate_contract(keyed, schema)
    for key, query, expected in ((None, "client_id=a", 401),
                                 (contract_api[2]["key"]["api_key"], "client_id=b", 403)):
        status, rejected = request(route + "?" + query, key=key)
        assert status == expected, rejected
        _validate_contract(rejected, operation["responses"][str(status)]["content"]["application/json"]["schema"])


@pytest.mark.parametrize("route", (
    "evaluate cluster/binpack auth/keys auth/keys/revoke agents/heartbeat telemetry/ingest "
    "commands/prewarm commands/ack audit/decisions gpu/optimize finops/guardrail "
    "gameday/simulate cast/commitments cast/hibernation cast/network-storage"
).split())
def test_legacy_post_request_and_response_match_wire_schema(contract_api, route):
    request, specification, seed = contract_api
    tenant = seed["tenant"]
    payloads = {
        "evaluate": {"cpu_millicores": 1000.0, "p99_ms": 50.0, "slo_p99_ms": 200.0},
        "cluster/binpack": {"nodes": []},
        "auth/keys": {"scopes": ["enterprise:read"]},
        "auth/keys/revoke": {"key_id": seed["key"]["key_id"]},
        "agents/heartbeat": tenant,
        "telemetry/ingest": {**seed["telemetry"], "event_id": "contract-ingest"},
        "commands/prewarm": {**seed["command"], "command_id": "contract-second-command"},
        "commands/ack": {"command_id": seed["command"]["command_id"]},
        "audit/decisions": {**seed["audit"], "decision_id": "contract-second-audit"},
        "gpu/optimize": {"workload": "shop/api", "requested_gpus": 1, "spot_tolerant": False},
        "finops/guardrail": {"monthly_budget_usd": 1000.0, "mtd_spend_usd": 100.0, "day_of_month": 10},
        "gameday/simulate": tenant, "cast/commitments": {}, "cast/hibernation": tenant, "cast/network-storage": {},
    }
    operation = specification["paths"]["/v1/" + route]["post"]
    payload = {"client_id": "a", **payloads[route]}
    assert payload.keys() <= operation["requestBody"]["content"]["application/json"]["schema"]["properties"].keys()
    _validate_contract(payload, operation["requestBody"]["content"]["application/json"]["schema"])
    for key, data, expected in ((None, payload, 401),
                                (seed["key"]["api_key"], {**payload, "client_id": "b"}, 403)):
        status, rejected = request(route, data, key=key, headers_only=key is None)
        assert status == expected, rejected
        _validate_contract(rejected, operation["responses"][str(status)]["content"]["application/json"]["schema"])
    status, body = request(route, payload)
    assert status == 200, body
    _validate_contract(body, operation["responses"]["200"]["content"]["application/json"]["schema"])


def test_disabled_ui_execution_has_only_error_contract(contract_api):
    request, specification, seed = contract_api
    operation = specification["paths"]["/v1/ui/recommendations/execute"]["post"]
    assert "200" not in operation["responses"]
    payload = {**seed["tenant"], "recommendation_id": "contract-disabled"}
    _validate_contract(payload, operation["requestBody"]["content"]["application/json"]["schema"])
    status, body = request("ui/recommendations/execute", payload)
    assert status == 400, body
    _validate_contract(body, operation["responses"]["400"]["content"]["application/json"]["schema"])


def test_signed_webhook_wire_contract_and_replay(contract_api, monkeypatch):
    import hashlib
    import hmac
    from kubecost_engine import bootstrap

    request, specification, _ = contract_api
    secret = "contract-test-webhook-secret"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    monkeypatch.setattr(bootstrap, "_PROCESSED_STRIPE_EVENTS", {})
    operation = specification["paths"]["/v1/billing/stripe-webhook"]["post"]
    assert operation["security"] == [{"stripeSignature": []}]
    for index, data in enumerate(({}, {"data": None}, {"data": {"object": None}})):
        payload = {"id": f"evt_contract_{index}", "type": "invoice.paid", **data}
        _validate_contract(payload, operation["requestBody"]["content"]["application/json"]["schema"])
        now = int(time.time())
        digest = hmac.new(secret.encode(), f"{now}.{json.dumps(payload)}".encode(), hashlib.sha256).hexdigest()
        headers = {"Stripe-Signature": f"t={now},v1={digest}"}
        for replay in (False, True):
            status, body = request("billing/stripe-webhook", payload, key=None, headers=headers)
            assert status == 200, body
            assert body["idempotent_replay"] is replay
            _validate_contract(body, operation["responses"]["200"]["content"]["application/json"]["schema"])
    status, body = request("billing/stripe-webhook", payload, key=None, headers={"Stripe-Signature": "invalid"})
    assert status == 401, body
    _validate_contract(body, operation["responses"]["401"]["content"]["application/json"]["schema"])
