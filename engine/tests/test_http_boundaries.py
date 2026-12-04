"""Adversarial HTTP requests must not escape filesystem or parsing boundaries."""

from contextlib import contextmanager
import http.client
import json
import socket
import threading
import time

import pytest

from kubecost_engine.server import make_server


BODY = json.dumps({"cpu_millicores": 1000, "p99_ms": 50, "slo_p99_ms": 200,
                   "rps": 100, "cpu_price_per_core_hour": 0.04,
                   "mem_price_per_gib_hour": 0.005, "memory_gib": 1}).encode()


@contextmanager
def running_server(**kwargs):
    srv = make_server("127.0.0.1", 0, **kwargs)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close(wait_for_requests=True)
        thread.join(timeout=5)


def exchange(srv, request, *, half_close=False):
    with socket.create_connection(srv.server_address, timeout=3) as conn:
        conn.sendall(request)
        if half_close:
            conn.shutdown(socket.SHUT_WR)
        response = http.client.HTTPResponse(conn)
        response.begin()
        try:
            return response.status, response.read()
        finally:
            response.close()


def test_static_sibling_prefix_cannot_escape_web_root(tmp_path, monkeypatch):
    web = tmp_path / "web"
    private = tmp_path / "web-private"
    web.mkdir()
    private.mkdir()
    (web / "index.html").write_text("public", encoding="utf-8")
    (private / "secret.txt").write_text("private-evidence", encoding="utf-8")
    monkeypatch.setenv("WEB_DIR", str(web))
    with running_server() as srv:
        status, body = exchange(srv, b"GET /../web-private/secret.txt HTTP/1.0\r\n\r\n")
        assert status == 404 and b"private-evidence" not in body
        assert exchange(srv, b"GET / HTTP/1.0\r\n\r\n") == (200, b"public")


@pytest.mark.parametrize("filename", [".env", "state.db", "private.pem"])
def test_static_server_does_not_publish_non_assets(tmp_path, monkeypatch, filename):
    (tmp_path / filename).write_text("private-evidence", encoding="utf-8")
    monkeypatch.setenv("WEB_DIR", str(tmp_path))
    with running_server() as srv:
        status, body = exchange(srv, f"GET /{filename} HTTP/1.0\r\n\r\n".encode())
        assert status == 404 and b"private-evidence" not in body


@pytest.mark.parametrize("headers", [
    f"Content-Length: {len(BODY)}\r\nContent-Length: {len(BODY)}\r\n",
    f"Content-Length: {len(BODY)}\r\nTransfer-Encoding: chunked\r\n",
    f"Content-Length: +{len(BODY)}\r\n",
])
def test_ambiguous_body_framing_is_rejected(monkeypatch, headers):
    monkeypatch.setenv("ENGINE_TOKEN", "boundary-test")
    with running_server() as srv:
        request = ("POST /v1/evaluate HTTP/1.0\r\nAuthorization: Bearer boundary-test\r\n"
                   + headers + "\r\n").encode() + BODY
        assert exchange(srv, request)[0] == 400


def test_truncated_body_is_not_evaluated(monkeypatch):
    monkeypatch.setenv("ENGINE_TOKEN", "boundary-test")
    with running_server() as srv:
        request = (f"POST /v1/evaluate HTTP/1.0\r\nAuthorization: Bearer boundary-test\r\n"
                   f"Content-Length: {len(BODY) + 10}\r\n\r\n").encode() + BODY
        assert exchange(srv, request, half_close=True)[0] == 400


def test_duplicate_json_fields_are_rejected(monkeypatch):
    monkeypatch.setenv("ENGINE_TOKEN", "boundary-test")
    body = b'{"cpu_millicores":1,' + BODY[1:]
    with running_server() as srv:
        request = (f"POST /v1/evaluate HTTP/1.0\r\nAuthorization: Bearer boundary-test\r\n"
                   f"Content-Length: {len(body)}\r\n\r\n").encode() + body
        assert exchange(srv, request)[0] == 400


def test_conflicting_repeated_tenant_query_is_rejected(monkeypatch):
    monkeypatch.setenv("ENGINE_ADMIN_TOKEN", "boundary-admin")
    with running_server() as srv:
        request = (b"GET /v1/clusters?client_id=one&client_id=two HTTP/1.0\r\n"
                   b"Authorization: Bearer boundary-admin\r\n\r\n")
        assert exchange(srv, request)[0] == 403


def test_repeated_authorization_is_rejected(monkeypatch):
    monkeypatch.setenv("ENGINE_TOKEN", "boundary-test")
    with running_server() as srv:
        request = (b"GET /v1/clusters HTTP/1.0\r\nAuthorization: Bearer boundary-test\r\n"
                   b"Authorization: Bearer other\r\n\r\n")
        assert exchange(srv, request)[0] == 401


@pytest.mark.parametrize("declared_length", [100, 1048576])
def test_unauthenticated_post_replies_before_body_and_releases_worker(monkeypatch, declared_length):
    monkeypatch.setenv("ENGINE_TOKEN", "boundary-test")
    with running_server(max_workers=1, socket_timeout=2) as srv:
        with socket.create_connection(srv.server_address, timeout=0.5) as conn:
            conn.sendall((f"POST /v1/evaluate HTTP/1.0\r\nContent-Length: {declared_length}\r\n\r\n").encode())
            response = http.client.HTTPResponse(conn)
            response.begin()
            assert response.status == 401
            assert json.loads(response.read()) == {"error": "unauthorized"}
            response.close()
            # Keep the peer open: worker release cannot depend on client EOF or
            # the ordinary two-second socket timeout.
            time.sleep(0.1)
            assert exchange(srv, b"GET /healthz HTTP/1.0\r\n\r\n")[0] == 200


def test_incomplete_headers_expire_and_capacity_recovers():
    with running_server(max_workers=1, socket_timeout=0.2) as srv:
        with socket.create_connection(srv.server_address, timeout=3) as conn:
            conn.sendall(b"GET /healthz HTTP/1.0\r\n")
            assert conn.recv(1024) == b""
        assert exchange(srv, b"GET /healthz HTTP/1.0\r\n\r\n")[0] == 200


def test_incomplete_body_times_out_without_evaluation(monkeypatch):
    monkeypatch.setenv("ENGINE_TOKEN", "boundary-test")
    with running_server(socket_timeout=0.2) as srv:
        request = (f"POST /v1/evaluate HTTP/1.0\r\nAuthorization: Bearer boundary-test\r\n"
                   f"Content-Length: {len(BODY)}\r\n\r\n").encode() + BODY[:1]
        assert exchange(srv, request)[0] == 408
        assert exchange(srv, b"GET /healthz HTTP/1.0\r\n\r\n")[0] == 200


def test_saturated_server_refuses_excess_connections_and_recovers(monkeypatch):
    from kubecost_engine.server import Handler

    entered = threading.Event()
    handle = Handler.handle_one_request

    def observe(self):
        entered.set()
        return handle(self)

    monkeypatch.setattr(Handler, "handle_one_request", observe)
    with running_server(max_workers=1, socket_timeout=2) as srv:
        with socket.create_connection(srv.server_address, timeout=3) as held:
            held.sendall(b"GET /healthz HTTP/1.0\r\n")
            assert entered.wait(2)
            try:
                assert exchange(srv, b"GET /healthz HTTP/1.0\r\n\r\n")[0] == 503
            except (ConnectionResetError, ConnectionAbortedError, http.client.RemoteDisconnected):
                pass  # TLS/unread-data overload can close without an HTTP response.
        deadline = time.monotonic() + 3
        while True:
            try:
                if exchange(srv, b"GET /healthz HTTP/1.0\r\n\r\n")[0] == 200:
                    break
            except (ConnectionResetError, ConnectionAbortedError, http.client.RemoteDisconnected):
                pass
            assert time.monotonic() < deadline
            time.sleep(0.02)


@pytest.mark.parametrize("setting,value", [("MAX_WORKERS", "0"), ("MAX_WORKERS", "1025"),
                                           ("HTTP_SOCKET_TIMEOUT_SECONDS", "nan"),
                                           ("HTTP_SOCKET_TIMEOUT_SECONDS", "0")])
def test_invalid_server_limits_fail_before_binding(monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    with pytest.raises(ValueError):
        make_server("127.0.0.1", 0)


@pytest.mark.parametrize("setting", ["TLS_CERT", "TLS_KEY", "TLS_CLIENT_CA"])
def test_partial_tls_configuration_never_falls_back_to_plaintext(monkeypatch, setting):
    for name in ("TLS_CERT", "TLS_KEY", "TLS_CLIENT_CA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(setting, "configured-without-other-required-files")
    with pytest.raises(ValueError):
        make_server("127.0.0.1", 0)
