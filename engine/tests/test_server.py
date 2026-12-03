import json
import threading
import urllib.error
import urllib.request

import pytest

from kubecost_engine.server import evaluate, make_server

BASE = dict(cpu_millicores=1000, p99_ms=50, slo_p99_ms=200, rps=100,
            cpu_price_per_core_hour=0.04, mem_price_per_gib_hour=0.005, memory_gib=1)


def test_production_readiness_detects_empty_bound_service_secret(monkeypatch):
    from kubecost_engine import server

    monkeypatch.setenv("KUBECOST_ENV", "production")
    monkeypatch.setenv("ENGINE_TOKEN_TENANT_ID", "readiness-org")
    monkeypatch.setenv("ENGINE_TOKEN", "   ")
    monkeypatch.setenv("ENGINE_ADMIN_TOKEN", "separate-admin-does-not-replace-service-identity")
    monkeypatch.setattr(server._rate_limiter, "check_redis", lambda: True)
    assert server.readiness() == (503, {"status": "unavailable", "dependency": "engine_credential"})
    monkeypatch.setenv("ENGINE_TOKEN", "configured-service-identity")
    assert server.readiness() == (200, {"status": "ok"})


def test_evaluate_shrink_and_cost():
    r = evaluate(BASE)
    assert r["action"] == "shrink" and r["cpu_millicores"] == 800
    assert r["cost_per_request_after"] < r["cost_per_request"]


def test_usage_floor_prevents_unsafe_shrink():
    r = evaluate({**BASE, "cpu_usage_millicores": 900})
    assert r["action"] == "hold"  # floor = 900/0.7 = 1286 > current


def test_cost_over_target_shrinks_in_band():
    base = {**BASE, "p99_ms": 120}
    assert evaluate(base)["action"] == "hold"
    assert evaluate({**base, "max_cost_per_request": 1e-9})["action"] == "shrink"


def test_budget_frozen_blocks_growth_only():
    grow = {**BASE, "p99_ms": 195, "budget": {"monthly_limit": 100, "spent": 100}}
    r = evaluate(grow)
    assert r["action"] == "hold" and r["budget_frozen"]
    assert evaluate({**BASE, "budget": {"monthly_limit": 100, "spent": 100}})["action"] == "shrink"


def test_spot_flag():
    r = evaluate({**BASE, "spot": {"fault_tolerant": True, "replicas": 3, "has_pdb": True}})
    assert r["spot_eligible"] is True


@pytest.mark.parametrize("spot", ["false", [], {"has_pdb": "false"}, {"stateful": 0}])
def test_spot_requires_structured_safety_inputs(spot):
    with pytest.raises(ValueError):
        evaluate({**BASE, "spot": spot})


def test_missing_field():
    with pytest.raises(KeyError):
        evaluate({"cpu_millicores": 1})


def test_http_roundtrip():
    srv = make_server("127.0.0.1", 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{port}"
        req = urllib.request.Request(url + "/v1/evaluate", json.dumps(BASE).encode(),
                                     {"Content-Type": "application/json"})
        assert json.load(urllib.request.urlopen(req))["action"] == "shrink"
        assert json.load(urllib.request.urlopen(url + "/healthz"))["status"] == "ok"
        assert b"kubecost_engine_decisions_total" in urllib.request.urlopen(url + "/metrics").read()
        bad = urllib.request.Request(url + "/v1/evaluate", b"{}", {"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad)
        assert e.value.code == 400
    finally:
        srv.shutdown()


def test_memory_and_replicas_in_response():
    r = evaluate({**BASE, "memory": {"request_mib": 1000, "usage_mib": 900}})
    assert r["memory"]["action"] == "grow" and r["memory"]["mib"] == 1250
    r = evaluate({**BASE, "cpu_millicores": 8000, "max_millicores": 8000, "p99_ms": 195,
                  "replicas": {"current": 3, "min": 1, "max": 10}})
    assert r["replicas"]["target"] == 4
    frozen = evaluate({**BASE, "cpu_millicores": 8000, "max_millicores": 8000, "p99_ms": 195,
                       "replicas": {"current": 3, "min": 1, "max": 10},
                       "budget": {"monthly_limit": 10, "spent": 10}})
    assert frozen["replicas"]["target"] == 3
    assert evaluate(BASE)["memory"] is None and evaluate(BASE)["replicas"] is None


def _serve(monkeypatch=None):
    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_readiness_fails_when_persistent_store_closes(monkeypatch, tmp_path):
    from kubecost_engine import server
    from kubecost_engine.saas import SaaSControlPlane

    cp = SaaSControlPlane(str(tmp_path / "readiness.db"))
    monkeypatch.setattr(server, "get_control_plane", lambda: cp)
    srv, url = _serve()
    try:
        assert urllib.request.urlopen(url + "/readyz", timeout=5).status == 200
        cp._store.close()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url + "/readyz", timeout=5)
        assert error.value.code == 503
        assert json.load(error.value)["dependency"] == "database"
        assert urllib.request.urlopen(url + "/healthz", timeout=5).status == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_bearer_token(monkeypatch):
    monkeypatch.setenv("ENGINE_TOKEN", "s3cret")
    srv, url = _serve()
    try:
        def post(h):
            return urllib.request.Request(url + "/v1/evaluate", json.dumps(BASE).encode(),
                                          {"Content-Type": "application/json", **h})
        for _ in range(10):
            for headers in ({}, {"Authorization": "Bearer nope"}):
                with pytest.raises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(post(headers), timeout=3)
                assert e.value.code == 401
                e.value.close()
        assert json.load(urllib.request.urlopen(post({"Authorization": "Bearer s3cret"})))["action"] == "shrink"
        assert urllib.request.urlopen(url + "/healthz").status == 200  # probes stay open
    finally:
        srv.shutdown()


def test_tls_and_mtls(monkeypatch, tmp_path):
    import shutil, ssl, subprocess
    if not shutil.which("openssl"):
        pytest.skip("openssl not available")
    def run(*a):
        subprocess.run(a, check=True, cwd=tmp_path, capture_output=True)
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt",
        "-days", "1", "-subj", "/CN=test-ca",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    for name, ext in (("server", "subjectAltName=IP:127.0.0.1"), ("client", "extendedKeyUsage=clientAuth")):
        run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", f"/CN={name}")
        (tmp_path / f"{name}.ext").write_text(ext)
        run("openssl", "x509", "-req", "-in", f"{name}.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
            "-out", f"{name}.crt", "-days", "1", "-extfile", f"{name}.ext")
    monkeypatch.setenv("TLS_CERT", str(tmp_path / "server.crt"))
    monkeypatch.setenv("TLS_KEY", str(tmp_path / "server.key"))
    monkeypatch.setenv("TLS_CLIENT_CA", str(tmp_path / "ca.crt"))
    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"https://127.0.0.1:{srv.server_address[1]}/healthz"
    try:
        good = ssl.create_default_context(cafile=str(tmp_path / "ca.crt"))
        good.load_cert_chain(str(tmp_path / "client.crt"), str(tmp_path / "client.key"))
        # A client that never completes its TLS handshake must not block accept.
        import socket
        with socket.create_connection(srv.server_address, timeout=3) as incomplete_tls:
            incomplete_tls.sendall(b"\x16")
            assert urllib.request.urlopen(url, context=good, timeout=3).status == 200
        no_cert = ssl.create_default_context(cafile=str(tmp_path / "ca.crt"))
        with pytest.raises(Exception):
            urllib.request.urlopen(url, context=no_cert).read()
    finally:
        srv.shutdown()


@pytest.mark.parametrize("patch", [
    {"p99_ms": -1}, {"rps": -5}, {"cpu_millicores": 0}, {"slo_p99_ms": 0},
    {"min_millicores": 9000}, {"p99_ms": "50"}, {"p99_ms": True}, {"cpu_usage_millicores": -3},
])
def test_invalid_input_rejected(patch):
    with pytest.raises((ValueError, KeyError)):
        evaluate({**BASE, **patch})


def test_nan_and_infinity_rejected_over_http():
    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/v1/evaluate"
    try:
        for raw in (b'{"cpu_millicores":1000,"p99_ms":NaN,"slo_p99_ms":200}',
                    b'{"cpu_millicores":1000,"p99_ms":Infinity,"slo_p99_ms":200}', b'[1,2]'):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(urllib.request.Request(url, raw, {"Content-Type": "application/json"}))
            assert e.value.code == 400
    finally:
        srv.shutdown()


def test_cors_options_and_static_serving(tmp_path, monkeypatch):
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<!DOCTYPE html><html><body>KubeCost Auto-HPA</body></html>", encoding="utf-8")
    (web_dir / "app.html").write_text("<!DOCTYPE html><html><body>Enterprise Console</body></html>", encoding="utf-8")
    monkeypatch.setenv("WEB_DIR", str(web_dir))

    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}"

    try:
        # Test OPTIONS preflight
        opt_req = urllib.request.Request(url + "/v1/evaluate", method="OPTIONS")
        with urllib.request.urlopen(opt_req) as resp:
            assert resp.status == 204
            assert resp.headers.get("Access-Control-Allow-Origin") == "*"
            assert "POST" in resp.headers.get("Access-Control-Allow-Methods")

        # Test index.html serving
        with urllib.request.urlopen(url + "/") as resp:
            assert resp.status == 200
            assert "text/html" in resp.headers.get("Content-Type")
            assert b"KubeCost Auto-HPA" in resp.read()

        # Test app.html serving
        with urllib.request.urlopen(url + "/app.html") as resp:
            assert resp.status == 200
            assert b"Enterprise Console" in resp.read()

        # Test 404
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + "/nonexistent-page.html")
        assert e.value.code == 404
    finally:
        srv.shutdown()

