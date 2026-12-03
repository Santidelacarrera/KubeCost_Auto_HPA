"""Exercise production Helm values with real mTLS, auth, storage and Redis failure."""

import hashlib
import json
import os
import secrets
import socket
import ssl
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest


def verify_kind_images(kube, run, namespace, release, registry, digests):
    """Tie each ready pod's kubelet-reported image to the verified build config."""
    nodes = {n["metadata"]["name"]: n["status"]["nodeInfo"] for n in json.loads(kube("get", "nodes", "-o", "json"))["items"]}
    images = []
    for component in ("operator", "engine", "redis"):
        metadata = digests / ("release-digest-" + component)
        index = (metadata / "image-digest").read_text().strip()
        platforms = json.loads((metadata / "platforms.json").read_text())
        assert index == platforms["index"]
        repository = registry + "/kubecost-auto-hpa-" + component
        reference = repository + "@" + index
        name = release + "-kubecost-auto-hpa-" + component
        kube("-n", namespace, "rollout", "status", "deploy/" + name, "--timeout=90s")
        deployment = json.loads(kube("-n", namespace, "get", "deploy", name, "-o", "json"))
        selector = ",".join(k + "=" + v for k, v in deployment["spec"]["selector"]["matchLabels"].items())
        pods = json.loads(kube("-n", namespace, "get", "pods", "-l", selector, "-o", "json"))["items"]
        active = [pod for pod in pods if not pod["metadata"].get("deletionTimestamp")]
        assert len(active) == deployment["spec"]["replicas"] > 0
        for pod in active:
            container, = pod["spec"]["containers"]
            status, = pod["status"]["containerStatuses"]
            assert status["name"] == container["name"] and status["ready"] and container["image"] == reference
            node = pod["spec"]["nodeName"]
            platform = nodes[node]["operatingSystem"] + "/" + nodes[node]["architecture"]
            expected = platforms["platforms"][platform]
            image_id = status["imageID"].split("://")[-1]
            actual = json.loads(run("docker", "exec", node, "crictl", "inspecti", image_id))["status"]
            assert actual["id"] == expected["config"]
            assert {reference, repository + "@" + expected["manifest"]}.intersection(actual["repoDigests"])
            images.append({"name": component, "pod": pod["metadata"]["name"], "index_reference": reference,
                           "platform": platform, "manifest": expected["manifest"], "runtime_config": actual["id"],
                           "kubelet_image_id": image_id})
    return images


@pytest.fixture
def private_workspace(tmp_path):
    # Pytest retains tmp_path after a run. Remove the kubeconfig and test keys
    # after cluster cleanup, including when a remote validation fails.
    with tempfile.TemporaryDirectory(dir=tmp_path) as directory:
        yield Path(directory)


@pytest.mark.skipif(os.getenv("KCA_PRODUCTION_PROFILE") != "1", reason="requires disposable Docker/Kind production profile")
def test_production_profile_enforces_mtls_tenant_and_redis(tmp_path, private_workspace):
    root = Path(__file__).resolve().parents[1]
    name = "kca-production-" + uuid.uuid4().hex[:8]
    remote = os.getenv("KCA_PRODUCTION_REMOTE_CONTEXT", "")
    package = os.getenv("KCA_PRODUCTION_RELEASE_PACKAGE")
    assert not (package and remote), "packaged release acceptance uses a disposable Kind cluster"
    chart = Path(package).resolve() if package else root / "deploy/helm/kubecost-auto-hpa"
    if package:
        archive_sha256 = hashlib.sha256(chart.read_bytes()).hexdigest()
        digest_dir = Path(os.environ["KCA_PRODUCTION_RELEASE_DIGESTS"])
        registry = os.environ["KCA_PRODUCTION_RELEASE_NAMESPACE"]
        production_values = tmp_path / "production.yaml"
        with tarfile.open(chart, "r:gz") as archive:
            production_values.write_bytes(archive.extractfile("kubecost-auto-hpa/values-production.yaml").read())
    else:
        production_values = chart / "values-production.yaml"
    context = remote or "kind-" + name
    release, namespace, tenant = (name, name, "production-org") if remote else ("production-check", "production-lab", "production-org")
    prefix = release + "-kubecost-auto-hpa"
    env = {**os.environ, "KUBECONFIG": str(private_workspace / "kubeconfig")}
    token = secrets.token_urlsafe(32)
    token_file = private_workspace / "token"
    token_file.touch(mode=0o600)
    token_file.write_text(token, encoding="utf-8")
    evidence = Path(os.getenv("KCA_PRODUCTION_EVIDENCE_DIR", str(tmp_path / "evidence")))
    evidence.mkdir(parents=True, exist_ok=True)
    assert not (evidence / "result.json").exists(), "use a new production evidence directory"
    steps, images = [], []
    revisions = []
    created = False
    namespace_created = False

    def run(*command, timeout=120, cwd=root):
        started = time.monotonic()
        with (evidence / "commands.log").open("a", encoding="utf-8") as log:
            log.write("$ " + " ".join(command) + "\n")
        print("Running " + " ".join(command[:3]), flush=True)
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout, check=False)
        steps.append({"command": list(command), "exit_code": result.returncode,
                      "duration_seconds": round(time.monotonic() - started, 2)})
        with (evidence / "commands.log").open("a", encoding="utf-8") as log:
            log.write(result.stdout + result.stderr + "\n")
        assert result.returncode == 0, f"{command}: {result.stdout}\n{result.stderr}"
        return result.stdout

    def kube(*command, timeout=120):
        return run("kubectl", "--context", context, "--request-timeout=30s", *command, timeout=timeout)

    @contextmanager
    def forward(target=None):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
        with (evidence / "port-forward.log").open("a", encoding="utf-8") as log:
            process = subprocess.Popen(["kubectl", "--context", context, "-n", namespace,
                                        "port-forward", "--address=127.0.0.1", target or "deploy/" + prefix + "-engine",
                                        f"{port}:8000"], env=env, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    assert process.poll() is None, "port-forward stopped"
                    # A TCP-only probe aborts the TLS handshake and can make
                    # kubectl terminate the entire forwarding session.
                    output = (evidence / "port-forward.log").read_text(encoding="utf-8", errors="replace")
                    if f"127.0.0.1:{port} -> 8000" in output:
                        break
                    time.sleep(0.2)
                else:
                    pytest.fail("port-forward never started")
                yield "https://127.0.0.1:" + str(port)
            finally:
                process.terminate()
                process.wait(timeout=15)

    try:
        if remote:
            # Copy credentials only into a private temporary file. Never put
            # config view --raw output into the command/evidence log.
            config = private_workspace / "kubeconfig"
            config.touch(mode=0o600)
            with config.open("w", encoding="utf-8") as private:
                subprocess.run(["kubectl", "--context", remote, "config", "view", "--raw", "--minify"],
                               stdout=private, check=True, timeout=30)
        if not package:
            for component in ("operator", "engine", "redis"):
                tag = os.getenv("KCA_PRODUCTION_" + component.upper() + "_IMAGE", "")
                assert tag or not remote, "remote validation requires explicit tested images"
                if not tag:
                    tag = name + "-" + component + ":test"
                    run("docker", "build", "-t", tag, "deploy/redis" if component == "redis" else component, timeout=1200)
                image_id = json.loads(run("docker", "image", "inspect", tag))[0]["Id"]
                images.append({"name": component, "reference": tag, "id": image_id})
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
            "-out", "ca.crt", "-days", "1", "-subj", "/CN=KCA production test CA",
            "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=private_workspace)
        for identity, usage in (("server", "serverAuth"), ("client", "clientAuth")):
            (private_workspace / f"{identity}.key").touch(mode=0o600)
            run("openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", identity + ".key",
                "-out", identity + ".csr", "-subj", "/CN=" + identity, cwd=private_workspace)
            extension = "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=" + usage + "\n"
            if identity == "server":
                extension += f"subjectAltName=IP:127.0.0.1,DNS:localhost,DNS:{prefix}-engine,DNS:{prefix}-engine.{namespace}.svc\n"
            (private_workspace / "extensions.cnf").write_text(extension, encoding="utf-8")
            run("openssl", "x509", "-req", "-in", identity + ".csr", "-CA", "ca.crt", "-CAkey", "ca.key",
                "-CAcreateserial", "-days", "1", "-extfile", "extensions.cnf", "-out", identity + ".crt", cwd=private_workspace)
        if not remote:
            assert name not in run("kind", "get", "clusters").splitlines(), "refuse an existing cluster"
            created = True
            kind_config = os.getenv("KCA_PRODUCTION_KIND_CONFIG")
            run("kind", "create", "cluster", "--name", name, "--kubeconfig", env["KUBECONFIG"],
                *(["--config", kind_config] if kind_config else []),
                "--image", "kindest/node:v1.33.4", "--wait", "180s", timeout=600)
            if images:
                run("kind", "load", "docker-image", "--name", name, *(i["reference"] for i in images), timeout=300)
        assert not kube("get", "namespace", namespace, "--ignore-not-found", "-o", "name").strip(), "refuse an existing namespace"
        manifest = tmp_path / "namespace.json"
        manifest.write_text(json.dumps({"apiVersion": "v1", "kind": "Namespace", "metadata": {
            "name": namespace, "labels": {"autoscaling.kubecost.io/validation-run": name}}}), encoding="utf-8")
        kube("create", "-f", str(manifest))
        namespace_created = True
        pull_config = os.getenv("KCA_PRODUCTION_PULL_CONFIG")
        if pull_config:
            kube("-n", namespace, "create", "secret", "generic", "validation-image-pull",
                 "--type=kubernetes.io/dockerconfigjson", "--from-file=.dockerconfigjson=" + pull_config)
        kube("-n", namespace, "create", "secret", "generic", "kubecost-engine-auth", "--from-file=token=" + str(token_file))
        for identity, secret in (("server", "kubecost-engine-server-tls"), ("client", "kubecost-operator-client-tls")):
            kube("-n", namespace, "create", "secret", "generic", secret,
                 "--from-file=tls.crt=" + str(private_workspace / (identity + ".crt")),
                 "--from-file=tls.key=" + str(private_workspace / (identity + ".key")),
                 "--from-file=ca.crt=" + str(private_workspace / "ca.crt"))
        values = ["--set", "auth.engine.tenantId=" + tenant, "--set", "serviceMonitor.enabled=false",
                  "--set", "prometheusRule.enabled=false", "--set", "grafanaDashboard.enabled=false"]
        if pull_config:
            values += ["--set-string", "imagePullSecrets[0].name=validation-image-pull"]
        for image in images:
            if image["name"] == "redis":
                values += ["--set", "redis.image=" + image["reference"]]
                continue
            repository, tag = image["reference"].rsplit(":", 1)
            values += ["--set", f"{image['name']}.image.repository={repository}", "--set", f"{image['name']}.image.tag={tag}"]
        if remote:
            # Cloud validation exercises only this isolated engine. It never
            # starts a second controller over existing cluster workloads or
            # installs/updates cluster-wide custom resource definitions.
            values += ["--set", "operator.podDisruptionBudget.enabled=false"]
            templates = []
            for filename in ("engine.yaml", "engine-pvc.yaml", "redis.yaml", "redis-pvc.yaml", "extras.yaml"):
                templates += ["--show-only", "templates/" + filename]
            rendered = run("helm", "template", release, str(chart), "-n", namespace,
                           "-f", str(production_values), *values, *templates)
            manifest = evidence / "rendered-engine.yaml"
            manifest.write_text(rendered, encoding="utf-8")
            kube("-n", namespace, "apply", "-f", str(manifest))
            kube("-n", namespace, "rollout", "status", "deploy/" + prefix + "-engine", "--timeout=180s", timeout=210)
        else:
            run("helm", "install", release, str(chart), "-n", namespace, "-f", str(production_values),
                *values, "--wait", "--timeout", "180s", timeout=240)
            if package:
                images = verify_kind_images(kube, run, namespace, release, registry, digest_dir)
                revisions.append({"revision": 1, "images": images})
        authenticated = ssl.create_default_context(cafile=str(private_workspace / "ca.crt"))
        authenticated.load_cert_chain(str(private_workspace / "client.crt"), str(private_workspace / "client.key"))
        unauthenticated = ssl.create_default_context(cafile=str(private_workspace / "ca.crt"))

        def request(base, path, payload=None, *, bearer=True, context=authenticated):
            headers = {"Content-Type": "application/json"}
            if bearer:
                headers["Authorization"] = "Bearer " + token
            req = urllib.request.Request(base + path, headers=headers,
                                         data=None if payload is None else json.dumps(payload).encode())
            try:
                with urllib.request.urlopen(req, context=context, timeout=5) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as exc:
                try:
                    return exc.code, json.load(exc)
                finally:
                    exc.close()

        with forward() as base, pytest.raises((OSError, urllib.error.URLError)):
            request(base, "/healthz", context=unauthenticated)
        # A deliberately rejected TLS client may reset port-forward. Use a new
        # tunnel for positive assertions so that transport test cannot mask them.
        with forward() as base:
            assert request(base, "/v1/clusters", bearer=False)[0] == 401
            assert request(base, "/v1/clusters?client_id=another-org")[0] == 403
            evaluation = {"cpu_millicores": 1000, "p99_ms": 50, "slo_p99_ms": 200}
            assert request(base, "/v1/evaluate", evaluation, bearer=False)[0] == 401
            assert request(base, "/v1/evaluate", evaluation)[0] == 200
            assert request(base, "/v1/agents/register", {"cluster_id": "persisted-production-check"})[0] == 200
            # Persist a daily quota marker through the same Lua counter path the
            # engine uses. Avoid minute boundaries in the durability assertion.
            counter = "kca:validation:daily:" + name
            increment = "local c=redis.call('INCR',KEYS[1]); if c==1 then redis.call('EXPIRE',KEYS[1],86400) end; return c"
            assert kube("-n", namespace, "exec", "deploy/" + prefix + "-redis", "--", "redis-cli", "EVAL", increment, "1", counter).strip() == "1"
            kube("-n", namespace, "scale", "deploy/" + prefix + "-redis", "--replicas=0")
            deadline = time.monotonic() + 45
            while request(base, "/readyz")[0] != 503:
                assert time.monotonic() < deadline, "Redis outage must make engine unready"
                time.sleep(0.5)
            assert request(base, "/healthz")[0] == 200
            assert request(base, "/v1/evaluate", evaluation)[0] == 503
            kube("-n", namespace, "scale", "deploy/" + prefix + "-redis", "--replicas=1")
            kube("-n", namespace, "rollout", "status", "deploy/" + prefix + "-redis", "--timeout=90s")
            assert kube("-n", namespace, "exec", "deploy/" + prefix + "-redis", "--", "redis-cli", "GET", counter).strip() == "1"
            assert int(kube("-n", namespace, "exec", "deploy/" + prefix + "-redis", "--", "redis-cli", "TTL", counter).strip()) > 0
        kube("-n", namespace, "rollout", "restart", "deploy/" + prefix + "-engine")
        kube("-n", namespace, "rollout", "status", "deploy/" + prefix + "-engine", "--timeout=120s", timeout=150)
        with forward() as base:
            status, rows = request(base, "/v1/clusters")
            assert status == 200 and [c["cluster_id"] for c in rows["items"]] == ["persisted-production-check"]
        # A reference to an existing Secret is not sufficient if its service
        # credential is empty. Exercise the actual production readiness fence.
        kube("-n", namespace, "set", "env", "deploy/" + prefix + "-engine", "ENGINE_TOKEN=")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            deployment = json.loads(kube("-n", namespace, "get", "deploy", prefix + "-engine", "-o", "json"))
            observed = deployment.get("status", {})
            if (observed.get("observedGeneration", 0) >= deployment["metadata"]["generation"]
                    and observed.get("updatedReplicas") == 1 and not observed.get("readyReplicas", 0)):
                selector = ",".join(k + "=" + v for k, v in deployment["spec"]["selector"]["matchLabels"].items())
                pods = json.loads(kube("-n", namespace, "get", "pods", "-l", selector, "-o", "json"))["items"]
                running = [p for p in pods if not p["metadata"].get("deletionTimestamp")
                           and p.get("status", {}).get("phase") == "Running"
                           and any(c.get("state", {}).get("running") for c in p.get("status", {}).get("containerStatuses", []) if c["name"] == "engine")]
                if len(running) == 1:
                    unready_pod = "pod/" + running[0]["metadata"]["name"]
                    break
            time.sleep(0.5)
        else:
            pytest.fail("empty service credential did not take the new engine out of readiness")
        # Running can precede the Python listener binding. Check the loopback
        # probe before forwarding to this deliberately unready pod.
        probe = "import time,urllib.request,urllib.error\nfor _ in range(40):\n try:\n  urllib.request.urlopen('http://127.0.0.1:8001/readyz',timeout=1)\n except urllib.error.HTTPError as e:\n  assert e.code==503\n  break\n except OSError:\n  time.sleep(0.25)\nelse:\n raise RuntimeError('unready listener did not start')"
        kube("-n", namespace, "exec", unready_pod, "--", "python", "-c", probe)
        with forward(unready_pod) as base:
            assert request(base, "/readyz") == (503, {"status": "unavailable", "dependency": "engine_credential"})
            assert request(base, "/healthz")[0] == 200
            assert request(base, "/v1/clusters")[0] == 401
        restore = tmp_path / "restore-service-identity.json"
        restore.write_text(json.dumps({"spec": {"template": {"spec": {"containers": [{"name": "engine", "env": [
            {"name": "ENGINE_TOKEN", "value": None, "valueFrom": {"secretKeyRef": {"name": "kubecost-engine-auth", "key": "token"}}}
        ]}]}}}}), encoding="utf-8")
        kube("-n", namespace, "patch", "deploy", prefix + "-engine", "--type=strategic", "--patch-file", str(restore))
        kube("-n", namespace, "rollout", "status", "deploy/" + prefix + "-engine", "--timeout=120s", timeout=150)
        with forward() as base:
            assert request(base, "/readyz")[0] == 200
            assert request(base, "/v1/clusters")[1]["items"][0]["cluster_id"] == "persisted-production-check"
        if package:
            def claims():
                rows = json.loads(kube("-n", namespace, "get", "pvc", "-o", "json"))["items"]
                assert len(rows) == 2
                assert all(row["status"]["phase"] == "Bound" for row in rows)
                return {row["metadata"]["uid"]: row["spec"]["volumeName"] for row in rows}

            original_claims = claims()
            for revision, replicas in ((2, 1), (3, 2)):
                if revision == 2:
                    run("helm", "upgrade", release, str(chart), "-n", namespace, "--reuse-values", "--set", "operator.replicas=1",
                        "--wait", "--timeout", "180s", timeout=240)
                else:
                    run("helm", "rollback", release, "1", "-n", namespace, "--wait", "--timeout", "180s", timeout=240)
                observed_images = verify_kind_images(kube, run, namespace, release, registry, digest_dir)
                assert sum(image["name"] == "operator" for image in observed_images) == replicas
                assert claims() == original_claims
                with forward() as base:
                    status, rows = request(base, "/v1/clusters")
                    assert status == 200 and [c["cluster_id"] for c in rows["items"]] == ["persisted-production-check"]
                assert kube("-n", namespace, "exec", "deploy/" + prefix + "-redis", "--", "redis-cli", "GET", counter).strip() == "1"
                history = json.loads(run("helm", "history", release, "-n", namespace, "-o", "json"))
                assert int(history[-1]["revision"]) == revision and history[-1]["status"] == "deployed"
                revisions.append({"revision": revision, "images": observed_images, "bound_claims": original_claims,
                                  "engine_record_preserved": True, "redis_quota_preserved": True})
        (evidence / "result.json").write_text(json.dumps({"status": "passed", "provider": "gke" if remote else "kind-local",
            "context": context, "namespace": namespace, "operator_disabled": bool(remote),
            "images": images, "release_revisions": revisions, "archive_sha256": archive_sha256 if package else None,
            "steps": steps, "checks": ["mTLS client required", "bearer required",
                "tenant isolation", "POST without bearer rejected before evaluation", "real evaluate", "Redis outage fails closed", "Redis quota and TTL survive restart", "SQLite survives engine restart",
                "Empty service identity fails readiness and recovers after correction"],
            "limits": ["NetworkPolicy enforcement is not exercised through port-forward", "No operator cloud acceptance or multi-day soak"]}, indent=2), encoding="utf-8")
    except BaseException as exc:
        if created or namespace_created:
            for command in (("get", "pods", "-o", "wide"), ("get", "events", "--sort-by=.lastTimestamp"),
                            ("logs", "deploy/" + prefix + "-engine"),
                            ("logs", "deploy/" + prefix + "-operator")):
                diagnostic = subprocess.run(["kubectl", "--context", context, "-n", namespace, *command],
                                            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
                with (evidence / "failure.log").open("a", encoding="utf-8") as log:
                    log.write(diagnostic.stdout + diagnostic.stderr + "\n")
        (evidence / "result.json").write_text(json.dumps({"status": "failed", "error": type(exc).__name__,
            "context": context, "namespace": namespace, "images": images, "steps": steps}, indent=2), encoding="utf-8")
        raise
    finally:
        if created:
            subprocess.run(["kubectl", "--context", context, "-n", namespace, "get", "pods", "-o", "wide"],
                           env=env, capture_output=True, timeout=30, check=False)
            run("kind", "delete", "cluster", "--name", name, timeout=180)
        elif remote and namespace_created:
            owned = json.loads(kube("get", "namespace", namespace, "-o", "json"))
            assert owned["metadata"]["labels"].get("autoscaling.kubecost.io/validation-run") == name, "namespace ownership changed; refuse cleanup"
            kube("delete", "namespace", namespace, "--wait=true", timeout=180)
            deadline = time.monotonic() + 180
            while True:
                volumes = json.loads(kube("get", "pv", "-o", "json"))["items"]
                remaining = [v for v in volumes if v["spec"].get("claimRef", {}).get("namespace") == namespace]
                if not remaining:
                    break
                assert time.monotonic() < deadline, "validation persistent volume was not reclaimed"
                time.sleep(2)
