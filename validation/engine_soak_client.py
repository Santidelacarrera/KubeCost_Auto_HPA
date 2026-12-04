"""Exercise an isolated engine from inside its pod and check each acknowledged payload."""

import argparse
import json
import math
import os
import time
import urllib.request
import uuid


def run(seconds):
    tenant = os.environ["ENGINE_TOKEN_TENANT_ID"]
    prefix = "soak-" + uuid.uuid4().hex[:10]
    headers = {"Authorization": "Bearer " + os.environ["ENGINE_TOKEN"], "Content-Type": "application/json"}

    def api(route, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request("http://127.0.0.1:8000/v1/" + route, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.load(response)

    api("agents/register", {"client_id": tenant, "cluster_id": prefix})
    latencies = {"write": [], "read": []}
    started = time.monotonic()
    count = 0
    while time.monotonic() - started < seconds:
        count += 1
        event = f"{prefix}-{count}"
        payload = {"client_id": tenant, "cluster_id": prefix, "event_id": event,
                   "timestamp": int(time.time()), "metrics": {"rps": count}}
        sent = time.monotonic()
        assert api("telemetry/ingest", payload)["status"] == "ingested"
        read = time.monotonic()
        latencies["write"].append((read - sent) * 1000)
        row, = api("telemetry/events?event_id=" + event)["events"]
        assert (row["client_id"], row["cluster_id"], row["timestamp"], row["rps"]) == (tenant, prefix, payload["timestamp"], count)
        latencies["read"].append((time.monotonic() - read) * 1000)
        time.sleep(max(0, min(2 - (time.monotonic() - sent), seconds - (time.monotonic() - started))))
    return {"duration_seconds": round(time.monotonic() - started, 2), "acknowledged": count, "read_back": count,
            "client": "one closed-loop client; one write/read pair every two seconds",
            "latency_ms": {operation: {f"p{p}": round(sorted(samples)[math.ceil(p * len(samples) / 100) - 1], 2)
                                       for p in (50, 95, 99, 100)} for operation, samples in latencies.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, required=True)
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("duration must be positive")
    print(json.dumps(run(args.seconds)))
