#!/usr/bin/env python3
"""Disposable Kind resize + Helm lifecycle validation; explicit isolated kubeconfig."""

import argparse
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import time
import uuid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--release-only", action="store_true")
    parser.add_argument("--output", default=".local-validation/enterprise-lab")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = (root / args.output).resolve()
    if (output / "results.json").exists():
        raise ValueError("evidence directory already contains a run; choose a new --output path")
    output.mkdir(parents=True, exist_ok=True)
    name = "kca-v2-" + uuid.uuid4().hex[:8]
    config = output / "lab.kubeconfig"
    env = dict(os.environ, KUBECONFIG=str(config))
    steps = []

    def run(command, timeout=600, capture=False):
        start = time.monotonic()
        print(" ".join(command), flush=True)
        result = subprocess.run(
            command,
            cwd=root,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        with (output / "lab.log").open("a", encoding="utf-8") as log:
            log.write("$ " + " ".join(command) + "\n" + result.stdout + "\n")
        steps.append(
            {
                "command": command,
                "exit_code": result.returncode,
                "seconds": round(time.monotonic() - start, 2),
            }
        )
        (output / "results.json").write_text(
            json.dumps(
                {"cluster": name, "provider": "kind-local", "steps": steps}, indent=2
            )
        )
        if result.returncode:
            raise RuntimeError(
                f"command failed: {command}; inspect {output / 'lab.log'}"
            )
        return result.stdout if capture else None

    created = False
    try:
        run(["docker", "info", "--format", "{{.ServerVersion}}"])
        existing = run(["kind", "get", "clusters"], capture=True).splitlines()
        if name in existing:
            raise RuntimeError("refusing existing cluster")
        run(
            [
                "kind",
                "create",
                "cluster",
                "--name",
                name,
                "--image",
                "kindest/node:v1.33.4",
                "--kubeconfig",
                str(config),
                "--wait",
                "180s",
            ],
            timeout=600,
        )
        created = True
        for component in ("operator", "engine"):
            run(
                [
                    "docker",
                    "build",
                    "-t",
                    f"tareline-{component}:dev",
                    component,
                ],
                timeout=1200,
            )
        run(
            [
                "kind",
                "load",
                "docker-image",
                "--name",
                name,
                "tareline-operator:dev",
                "tareline-engine:dev",
            ]
        )
        image_values = [
            "--set",
            "operator.image.repository=tareline-operator",
            "--set",
            "operator.image.tag=dev",
            "--set",
            "engine.image.repository=tareline-engine",
            "--set",
            "engine.image.tag=dev",
        ]
        values = [
            *image_values,
            "--set",
            "operator.replicas=1",
            "--set",
            "engine.persistence.enabled=true",
        ]
        chart = "deploy/helm/tareline"
        # Upgrade rehearsal: install the chart from the previous release, then
        # upgrade to the working tree. Releases before v0.5.0 shipped the chart
        # under its old name, and the rename is not an in-place upgrade
        # (docs/UPGRADE.md), so until a Tareline release is tagged the first
        # revision is this checkout's chart, run with the images built above.
        previous_ref = os.environ.get("TARELINE_PREVIOUS_CHART_REF", "v0.1.0")
        has_previous = subprocess.run(
            ["git", "cat-file", "-e", f"{previous_ref}:{chart}"],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
        if has_previous:
            previous_chart = output / "previous-chart"
            archive = output / "previous-chart.tar"
            run(["git", "archive", "--output", str(archive), previous_ref, chart])
            shutil.unpack_archive(archive, previous_chart)
            first_chart = str(previous_chart / chart)
        else:
            print(
                f"{previous_ref} has no {chart}; rehearsing upgrade and rollback "
                "from this checkout's chart",
                flush=True,
            )
            first_chart = chart
        # The working-tree chart points at release images that are not
        # published yet, so its first revision runs the images built above.
        first_values = [] if has_previous else image_values
        run(
            [
                "helm",
                "install",
                "rehearsal",
                first_chart,
                "-n",
                "helm-lab",
                "--create-namespace",
                *first_values,
                "--set",
                "operator.replicas=1",
                "--wait",
                "--timeout",
                "4m",
            ]
        )
        run(["kubectl", "apply", "-f", str(Path(chart) / "crds")])
        run([
            "kubectl", "wait", "--for=condition=Established", "--timeout=60s",
            "crd/workloadrecommendations.autoscaling.tareline.dev",
        ])
        # Helm 4 SSA retains the old API-defaulted rollingUpdate fields unless
        # they are removed in the same operation that switches the strategy.
        strategy_patch = output / "engine-strategy.json"
        strategy_patch.write_text(json.dumps({
            "spec": {"strategy": {"type": "Recreate", "rollingUpdate": None}},
        }), encoding="utf-8")
        run([
            "kubectl", "-n", "helm-lab", "patch", "deployment",
            "rehearsal-tareline-engine",
            "--type=merge", "--patch-file", str(strategy_patch),
        ])
        run(
            [
                "helm",
                "upgrade",
                "rehearsal",
                chart,
                "-n",
                "helm-lab",
                *values,
                "--set",
                "grafanaDashboard.enabled=true",
                "--wait",
                "--timeout",
                "4m",
            ]
        )
        pvc_cmd = ["kubectl", "-n", "helm-lab", "get", "pvc", "rehearsal-tareline-engine", "-o", "json"]
        pvc = json.loads(run(pvc_cmd, capture=True))
        if pvc["status"].get("phase") != "Bound":
            raise RuntimeError("engine storage did not bind after upgrade")
        run(
            [
                "helm",
                "rollback",
                "rehearsal",
                "1",
                "-n",
                "helm-lab",
                "--wait",
                "--timeout",
                "4m",
            ]
        )
        retained = json.loads(run(pvc_cmd, capture=True))
        if retained["metadata"]["uid"] != pvc["metadata"]["uid"]:
            raise RuntimeError("rollback replaced the engine volume claim")
        run(["helm", "uninstall", "rehearsal", "-n", "helm-lab", "--wait"])
        if not args.release_only:
            run(
                [
                    "kubectl",
                    "wait",
                    "--for=condition=Established",
                    "--timeout=60s",
                    "crd/costhpas.autoscaling.tareline.dev",
                    "crd/costautoscalers.autoscaling.tareline.dev",
                ]
            )
            run(["kubectl", "apply", "-k", "operator/config/overlays/e2e"])
            for deployment in (
                "tareline-operator",
                "tareline-engine",
                "tareline-redis",
                "fake-prometheus",
            ):
                run(
                    [
                        "kubectl",
                        "-n",
                        "tareline-system",
                        "rollout",
                        "status",
                        "deploy/" + deployment,
                        "--timeout=180s",
                    ]
                )
            run(
                [
                    "kubectl",
                    "-n",
                    "e2e",
                    "rollout",
                    "status",
                    "deploy/web",
                    "--timeout=180s",
                ]
            )
            pods_command = [
                "kubectl",
                "-n",
                "e2e",
                "get",
                "pods",
                "-l",
                "app=web",
                "-o",
                "json",
            ]
            before = json.loads(run(pods_command, capture=True))["items"]
            for _ in range(60):
                after = json.loads(run(pods_command, capture=True))["items"]
                cpus = [
                    p["spec"]["containers"][0]["resources"]["requests"]["cpu"]
                    for p in after
                ]
                if cpus and all(c.endswith("m") and int(c[:-1]) < 500 for c in cpus):
                    break
                time.sleep(5)
            else:
                raise RuntimeError("no in-place shrink observed")
            if {p["metadata"]["uid"] for p in before} != {
                p["metadata"]["uid"] for p in after
            }:
                raise RuntimeError("pods recreated during resize")
            if any(
                s["restartCount"] for p in after for s in p["status"]["containerStatuses"]
            ):
                raise RuntimeError("container restarted during resize")
        (output / "acceptance.json").write_text(
            json.dumps(
                {
                    "resize_without_recreation": True if not args.release_only else None,
                    "container_restarts": 0 if not args.release_only else None,
                    "helm_install_upgrade_rollback": True,
                    "provider": "kind-local",
                    "upgrade_from": previous_ref if has_previous else "working-tree",
                    "version_upgrade_from_previous_release": has_previous,
                    "engine_pvc_retained_after_rollback": True,
                    "cloud_validation": False,
                },
                indent=2,
            )
        )
    finally:
        if created and not args.keep:
            run(["kind", "delete", "cluster", "--name", name], timeout=180)
    return 0


if __name__ == "__main__":
    sys.exit(main())
