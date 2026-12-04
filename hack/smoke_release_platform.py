#!/usr/bin/env python3
"""Exercise one immutable release image on the selected Docker platform."""

import argparse
import re
import subprocess

ENGINE_SMOKE = """
import json
import os
import subprocess
import sys
import time
import urllib.request

def api(path, payload=None):
    req = urllib.request.Request("http://127.0.0.1:8000" + path,
        headers={"Authorization": "Bearer " + os.environ["ENGINE_ADMIN_TOKEN"], "Content-Type": "application/json"},
        data=json.dumps(payload).encode() if payload else None)
    with urllib.request.urlopen(req, timeout=2) as response:
        return json.load(response)

server = subprocess.Popen([sys.executable, "-m", "kubecost_engine.server"])
try:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError("engine exited during startup")
        try:
            if api("/readyz")["status"] == "ok":
                break
        except OSError:
            pass
        time.sleep(0.2)
    else:
        raise RuntimeError("engine readiness timed out")
    assert api("/v1/agents/register", {"client_id":"local", "cluster_id":"smoke"})["cluster_id"] == "smoke"
    assert [c["cluster_id"] for c in api("/v1/clusters?client_id=local")["items"]] == ["smoke"]
finally:
    server.terminate()
    server.wait(timeout=15)
"""

REDIS_SMOKE = """
redis-server --port 0 --unixsocket /tmp/redis.sock --dir /data --save '' --appendonly yes --appendfsync always &
pid=$!
for i in $(seq 1 30); do
    kill -0 "$pid" || { wait "$pid"; exit 1; }
    if redis-cli -s /tmp/redis.sock ping 2>/dev/null | grep -qx PONG; then break; fi
    sleep 1
done
test "$(redis-cli -s /tmp/redis.sock SET smoke verified)" = OK
test "$(redis-cli -s /tmp/redis.sock GET smoke)" = verified
redis-cli -s /tmp/redis.sock SHUTDOWN NOSAVE
wait "$pid"
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=["engine", "operator", "redis"])
    parser.add_argument("reference")
    parser.add_argument("--platform", required=True, choices=["linux/amd64", "linux/arm64"])
    parser.add_argument("--version", help="Expected release version for the operator")
    parser.add_argument("--commit", help="Expected commit for the operator")
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[^@\s]+@)?sha256:[0-9a-f]{64}", args.reference):
        parser.error("an immutable SHA-256 image reference is required")
    run = ["docker", "run", "--rm", "--network", "none", "--platform", args.platform]
    if args.component == "operator":
        if not args.version or not args.commit:
            parser.error("the operator check requires --version and --commit")
        version = subprocess.check_output([*run, args.reference, "--version"], text=True, timeout=120).strip()
        if not version.startswith(f"kubecost-auto-hpa-operator {args.version} (commit {args.commit},"):
            raise ValueError(f"unexpected operator build: {version}")
    elif args.component == "engine":
        subprocess.run([*run, "-e", "ENGINE_ADMIN_TOKEN=local-platform-test", "-e", "SAAS_DB_PATH=/tmp/engine.db",
                        args.reference, "python", "-c", ENGINE_SMOKE], check=True, timeout=120)
    else:
        subprocess.run([*run, "--user", "999:999", args.reference, "sh", "-ec", REDIS_SMOKE], check=True, timeout=120)
    print(f"{args.component} passed on {args.platform}")


if __name__ == "__main__":
    main()
