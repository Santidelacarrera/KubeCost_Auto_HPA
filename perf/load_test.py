"""API load testing for KubeCost Auto-HPA engine.

Generates load with configurable RPS, collects latency percentiles and error rates.
Standard library only - no external dependencies.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import threading
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class LoadTestConfig:
    target_url: str = "http://localhost:8000"
    duration_seconds: int = 60
    target_rps: int = 100
    num_threads: int = 8
    endpoints: List[Dict] = field(default_factory=lambda: [
        {"path": "/health", "method": "GET", "weight": 30},
        {"path": "/v1/rightsizing?limit=10", "method": "GET", "weight": 40},
        {"path": "/v1/alerts?limit=10", "method": "GET", "weight": 20},
        {"path": "/metrics", "method": "GET", "weight": 10},
    ])
    token: Optional[str] = None
    output_dir: str = "/tmp/loadtest"


@dataclass
class RequestResult:
    path: str
    status_code: int
    duration_ms: float
    timestamp: float
    error: Optional[str] = None


class LoadTester:
    """Thread-based load tester with percentile tracking."""

    def __init__(self, config: LoadTestConfig):
        self.config = config
        self.results: List[RequestResult] = []
        self.results_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.output_dir = Path(config.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def run(self) -> Dict[str, Any]:
        print("=" * 60)
        print("Load Test")
        print(f"Target: {self.config.target_url}")
        print(f"Duration: {self.config.duration_seconds}s at {self.config.target_rps} RPS")
        print("=" * 60)

        start_time = time.monotonic()
        threads = []

        for i in range(self.config.num_threads):
            t = threading.Thread(target=self._worker, daemon=True, name=f"load-{i}")
            threads.append(t)
            t.start()

        while not self.stop_event.is_set():
            elapsed = time.monotonic() - start_time
            if elapsed >= self.config.duration_seconds:
                break
            time.sleep(min(5.0, max(self.config.duration_seconds - elapsed, 0.1)))
            with self.results_lock:
                count = len(self.results)
            print(f"  {elapsed:.0f}s: {count} requests completed")

        self.stop_event.set()
        for t in threads:
            t.join(timeout=10)

        end_time = time.monotonic()
        duration = end_time - start_time

        return self._analyze(duration)

    def _worker(self) -> None:
        weights = [e.get("weight", 1) for e in self.config.endpoints]
        total_weight = sum(weights)
        request_num = 0

        while not self.stop_event.is_set():
            pick = request_num % total_weight
            cumulative = 0
            endpoint = self.config.endpoints[0]
            for i, w in enumerate(weights):
                cumulative += w
                if pick < cumulative:
                    endpoint = self.config.endpoints[i]
                    break

            self._make_request(endpoint["path"], endpoint.get("method", "GET"))
            request_num += 1

            # Pacing to hit target RPS
            time.sleep(self.config.num_threads / max(self.config.target_rps, 1))

    def _make_request(self, path: str, method: str) -> None:
        url = f"{self.config.target_url}{path}"
        headers = {}
        if self.config.token:
            headers["Authorization"] = f"Bearer {self.config.token}"

        req = urllib.request.Request(url, headers=headers, method=method)
        start = time.monotonic()
        result = RequestResult(path=path, status_code=0, duration_ms=0, timestamp=start)

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result.status_code = resp.status
                resp.read()
        except urllib.error.HTTPError as e:
            result.status_code = e.code
            result.error = str(e)
        except Exception as e:
            result.error = str(e)
        finally:
            result.duration_ms = (time.monotonic() - start) * 1000

        with self.results_lock:
            self.results.append(result)

    def _analyze(self, duration: float) -> Dict[str, Any]:
        with self.results_lock:
            results = list(self.results)

        if not results:
            return {"error": "no results collected"}

        durations = sorted(r.duration_ms for r in results)

        def pct(p: float) -> float:
            idx = min(int(len(durations) * p), len(durations) - 1)
            return durations[idx]

        errors = [r for r in results if r.error or r.status_code >= 500]
        error_rate = len(errors) / len(results) * 100

        by_path: Dict[str, List[float]] = {}
        for r in results:
            by_path.setdefault(r.path, []).append(r.duration_ms)

        per_endpoint = {}
        for path, ds in by_path.items():
            ds.sort()
            per_endpoint[path] = {
                "count": len(ds),
                "p50_ms": round(ds[int(len(ds) * 0.5)], 1),
                "p99_ms": round(ds[min(int(len(ds) * 0.99), len(ds) - 1)], 1),
                "mean_ms": round(statistics.mean(ds), 1),
            }

        summary = {
            "timestamp": datetime.utcnow().isoformat(),
            "target": self.config.target_url,
            "duration_seconds": round(duration, 1),
            "target_rps": self.config.target_rps,
            "actual_rps": round(len(results) / duration, 1),
            "total_requests": len(results),
            "latency_ms": {
                "p50": round(pct(0.50), 1),
                "p95": round(pct(0.95), 1),
                "p99": round(pct(0.99), 1),
                "p999": round(pct(0.999), 1),
                "max": round(durations[-1], 1),
                "mean": round(statistics.mean(durations), 1),
            },
            "error_rate_pct": round(error_rate, 2),
            "errors_5xx": sum(1 for r in results if r.status_code >= 500),
            "errors_4xx": sum(1 for r in results if 400 <= r.status_code < 500),
            "per_endpoint": per_endpoint,
        }

        output_file = self.output_dir / f"loadtest_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
        with open(output_file, "w") as f:
            json.dump(summary, f, indent=2)
        summary["output"] = str(output_file)

        print(f"\nResults: {len(results)} requests, {summary['actual_rps']} RPS")
        print(f"Latency: p50={summary['latency_ms']['p50']}ms p95={summary['latency_ms']['p95']}ms p99={summary['latency_ms']['p99']}ms")
        print(f"Error rate: {summary['error_rate_pct']}%")
        print(f"Saved: {output_file}")

        return summary


def main():
    import argparse
    parser = argparse.ArgumentParser(description="API Load Test")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--rps", type=int, default=100)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--token", help="Bearer token")
    parser.add_argument("--output", default="/tmp/loadtest")
    args = parser.parse_args()

    config = LoadTestConfig(
        target_url=args.url,
        duration_seconds=args.duration,
        target_rps=args.rps,
        num_threads=args.threads,
        token=args.token,
        output_dir=args.output,
    )

    tester = LoadTester(config)
    result = tester.run()

    if result.get("latency_ms", {}).get("p99", 0) > 2000:
        sys.exit(1)
    if result.get("error_rate_pct", 0) > 5:
        sys.exit(1)


if __name__ == "__main__":
    main()