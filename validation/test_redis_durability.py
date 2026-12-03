"""Check the bundled Redis after a process crash and after total loss of its data volume."""

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import subprocess
import time
import uuid

import pytest
import redis

from kubecost_engine.security import DistributedRateLimiter


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.getenv("KCA_REDIS_DURABILITY") != "1", reason="requires disposable Docker volumes")


def docker(*args, timeout=60):
    return subprocess.check_output(["docker", *args], text=True, encoding="utf-8", timeout=timeout).strip()


@pytest.fixture(scope="module")
def image():
    tag = "kca-redis-durable-" + uuid.uuid4().hex + ":test"
    docker("build", "-t", tag, str(ROOT / "deploy/redis"), timeout=300)
    try:
        yield tag
    finally:
        docker("image", "rm", tag)


@contextmanager
def volume():
    name = "kca-redis-data-" + uuid.uuid4().hex
    docker("volume", "create", "--label", "kubecost-validation=redis-durability", name)
    try:
        yield name
    finally:
        docker("volume", "rm", name)


@contextmanager
def running_redis(image, data):
    name = "kca-redis-server-" + uuid.uuid4().hex
    docker("run", "-d", "--name", name, "--user", "999:999", "-p", "127.0.0.1::6379",
           "-v", data + ":/data", image, "redis-server", "--dir", "/data", "--save", "",
           "--appendonly", "yes", "--appendfsync", "always", "--maxmemory", "8mb",
           "--maxmemory-policy", "noeviction")
    try:
        port = docker("port", name, "6379/tcp").rsplit(":", 1)[1]
        url = "redis://127.0.0.1:" + port + "/0"
        with redis.Redis.from_url(url, decode_responses=True, socket_timeout=2) as client:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    if client.ping():
                        break
                except redis.exceptions.RedisError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("durable Redis did not start")
            yield name, url, client
    finally:
        docker("rm", "-fv", name)


@pytest.fixture
def quota_request(monkeypatch):
    monkeypatch.setenv("KUBECOST_ENV", "production")
    monkeypatch.setenv("RATE_LIMIT_REQUIRE_REDIS", "true")
    monkeypatch.setenv("RATE_LIMIT_DAILY_EVAL_QUOTA", "2")
    monkeypatch.setenv("RATE_LIMIT_COMPUTE_PER_MIN", "100")
    monkeypatch.setenv("RATE_LIMIT_COMPUTE_IP_PER_MIN", "100")
    # Fixed slot keeps the scenario independent of UTC midnight.
    return dict(path="/v1/evaluate", method="POST", client_ip="127.0.0.1",
                authenticated_tenant=uuid.uuid4().hex, principal="durability-test", now_ts=1728129600)


def fill_quota(url, client, params):
    limiter = DistributedRateLimiter(redis_url=url)
    assert limiter.check_request(**params).allowed
    assert limiter.check_request(**params).allowed
    quota, = client.scan_iter(match="rl:daily_eval:*")
    assert client.get(quota) == "2"
    assert client.ttl(quota) > 0
    return quota, client.pexpiretime(quota)


def assert_quota_recovered(url, client, params, quota, expiration):
    assert client.get(quota) == "2"
    assert client.pexpiretime(quota) == expiration
    decision = DistributedRateLimiter(redis_url=url).check_request(**params)
    assert not decision.allowed and decision.quota_exceeded


def test_daily_quota_and_expiration_survive_sigkill(image, quota_request):
    with volume() as data:
        with running_redis(image, data) as (name, url, client):
            quota, expiration = fill_quota(url, client, quota_request)
            with pytest.raises(redis.exceptions.ResponseError):
                client.set("oversized", "x" * (16 * 1024 * 1024))
            assert client.get(quota) == "2"
            docker("kill", "--signal=KILL", name)
        with running_redis(image, data) as (_, url, client):
            assert_quota_recovered(url, client, quota_request, quota, expiration)


def copy_aof(image, operation, source, target, *digest):
    script = str(ROOT / "hack/redis_aof_copy.sh") + ":/copy.sh:ro"
    return docker("run", "--rm", "--network", "none", "--user", "999:999",
                  "-v", script, "-v", source + ":/source:ro", "-v", target + ":/data",
                  image, "sh", "/copy.sh", operation, "/source", "/data", *digest)


def test_restore_quota_after_volume_loss(image, quota_request):
    with ExitStack() as volumes:
        backup = volumes.enter_context(volume())
        restored = volumes.enter_context(volume())
        with volume() as original:
            with running_redis(image, original) as (name, url, client):
                quota, expiration = fill_quota(url, client, quota_request)
                docker("stop", name)
            digest = copy_aof(image, "backup", original, backup)
            assert len(bytes.fromhex(digest)) == 32
            with running_redis(image, original) as (name, _, client):
                client.set("after-recovery-point", "later")
                docker("stop", name)
        # The original volume has been removed. A bad digest cannot publish a
        # partial restoration, and the same empty destination remains reusable.
        with pytest.raises(subprocess.CalledProcessError):
            copy_aof(image, "restore", backup, restored, "0" * 64)
        assert copy_aof(image, "restore", backup, restored, digest) == digest
        with pytest.raises(subprocess.CalledProcessError):
            copy_aof(image, "restore", backup, restored, digest)
        with running_redis(image, restored) as (_, url, client):
            assert not client.exists("after-recovery-point")
            assert_quota_recovered(url, client, quota_request, quota, expiration)
            other = dict(quota_request, authenticated_tenant="other")
            assert DistributedRateLimiter(redis_url=url).check_request(**other).allowed


@pytest.mark.parametrize("manifest", [
    "PING",
    "file appendonly.aof.1.incr.aof seq 1 type i",
])
def test_unusable_aof_cannot_be_published(image, manifest):
    with volume() as damaged, volume() as destination:
        docker("run", "--rm", "--network", "none", "--user", "999:999", "-v", damaged + ":/data",
               image, "sh", "-ec", 'mkdir /data/appendonlydir; printf "%s\\n" "$1" > '
               '/data/appendonlydir/appendonly.aof.manifest', "fixture", manifest)
        with pytest.raises(subprocess.CalledProcessError):
            copy_aof(image, "backup", damaged, destination)
        docker("run", "--rm", "--network", "none", "-v", destination + ":/data:ro", image,
               "sh", "-ec", "test ! -e /data/appendonlydir && test ! -e /data/.kca-redis-copy")
