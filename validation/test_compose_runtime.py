"""Exercise the documented local stack, including durable state on recreation."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import urllib.error
import urllib.request
import uuid

import pytest


@pytest.mark.skipif(os.getenv("KCA_COMPOSE_SMOKE") != "1", reason="requires disposable Docker Compose stack")
def test_console_authentication_and_state_survive_container_recreation():
    root = Path(__file__).resolve().parents[1]
    project = "kca-compose-" + uuid.uuid4().hex[:10]
    token = secrets.token_urlsafe(32)
    env = {**os.environ, "ENGINE_PORT": "0", "REDIS_PORT": "0", "ENGINE_TOKEN": token,
           "ENGINE_ADMIN_TOKEN": "", "ENGINE_TOKEN_TENANT_ID": "compose-lab", "KUBECOST_ENV": "development"}

    def compose(*args, timeout=120):
        return subprocess.run(["docker", "compose", "--project-name", project, "--file",
                               str(root / "docker-compose.yml"), *args], cwd=root, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=timeout, check=True)

    def origin():
        port = compose("port", "engine", "8000").stdout.strip().rsplit(":", 1)[1]
        return "http://127.0.0.1:" + port

    def request(base, path, payload=None, authenticated=True):
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(base + path, data=None if payload is None else json.dumps(payload).encode(),
                                     headers=headers)
        return urllib.request.urlopen(req, timeout=5)

    try:
        compose("up", "--detach", "--build", "--wait", "--wait-timeout", "90", "engine", "redis", timeout=420)
        base = origin()
        with request(base, "/readyz", authenticated=False) as response:
            assert response.status == 200
        with request(base, "/app.html", authenticated=False) as response:
            assert b"console.js" in response.read()
        with request(base, "/console.js", authenticated=False) as response:
            assert response.headers.get_content_type() in ("application/javascript", "text/javascript")
            assert response.read()
        with pytest.raises(urllib.error.HTTPError) as denied:
            request(base, "/v1/clusters?client_id=compose-lab", authenticated=False)
        assert denied.value.code == 401
        denied.value.close()
        with request(base, "/v1/agents/register", {"client_id": "compose-lab", "cluster_id": "durable-cluster"}) as response:
            assert response.status == 200
        compose("up", "--detach", "--force-recreate", "--no-deps", "--wait", "--wait-timeout", "90", "engine")
        with request(origin(), "/v1/clusters?client_id=compose-lab") as response:
            assert [c["cluster_id"] for c in json.load(response)["items"]] == ["durable-cluster"]
    except Exception:
        # Include diagnostics in pytest's captured output without exposing env secrets.
        print(compose("logs", "--no-color").stdout)
        raise
    finally:
        compose("down", "--volumes", "--rmi", "local", "--remove-orphans")
