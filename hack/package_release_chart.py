#!/usr/bin/env python3
"""Package a Helm release using the image digests from the verified build jobs."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def stamp_artifacthub_annotations(chart_yaml, version, registry_namespace):
    """Point the Artifact Hub annotations at the packaged release (stdlib only: no YAML parser in CI).

    artifacthub.io/images lists the three release images with the packaged version and registry, and
    artifacthub.io/prerelease is "true" exactly when the version has a semver pre-release part.
    """
    text = chart_yaml.read_text(encoding="utf-8")
    text, count = re.subn(r"(?m)^(\s+image: )ghcr\.io/santidelacarrera/(kubecost-auto-hpa-(?:operator|engine|redis)):\S+$",
                          lambda m: f"{m.group(1)}{registry_namespace}/{m.group(2)}:{version}", text)
    if count != 3:
        raise ValueError("Chart.yaml artifacthub.io/images must list the operator, engine and redis images")
    prerelease = "true" if "-" in version.split("+", 1)[0] else "false"
    text, count = re.subn(r'(?m)^(  artifacthub\.io/prerelease: )"(?:true|false)"$', rf'\g<1>"{prerelease}"', text)
    if count != 1:
        raise ValueError("Chart.yaml must carry the artifacthub.io/prerelease annotation")
    chart_yaml.write_text(text, encoding="utf-8")


def package(chart, version, registry_namespace, digest_dir, destination):
    if destination.resolve().is_relative_to(chart.resolve()):
        raise ValueError("package destination must be outside the chart source")
    if not re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", version):
        raise ValueError("invalid chart version")
    if not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?(?:/[a-z0-9._-]+)+", registry_namespace):
        raise ValueError("expected a registry and namespace")
    references, pins = {}, {}
    for component in ("operator", "engine", "redis"):
        digest = (digest_dir / f"release-digest-{component}" / "image-digest").read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError(f"invalid {component} build digest")
        name = "kubecost-auto-hpa-" + component
        repository = registry_namespace + "/" + name
        references[component] = repository + "@" + digest
        # Match only the exact version rendered by the source chart, including
        # when a fork publishes that release to its own repository.
        pins[f"ghcr.io/santidelacarrera/{name}:{version}"] = references[component]
        pins[f"{repository}:{version}"] = references[component]
    destination.mkdir(parents=True, exist_ok=True)
    filename = f"kubecost-auto-hpa-{version}.tgz"
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        work = Path(tmp)
        staged = work / chart.name
        shutil.copytree(chart, staged)
        (staged / "release-images.json").write_text(json.dumps(pins, indent=2), encoding="utf-8")
        stamp_artifacthub_annotations(staged / "Chart.yaml", version, registry_namespace)
        subprocess.run(["helm", "package", str(staged), "--version", version, "--app-version", version,
                        "--destination", str(work)], check=True, stdout=subprocess.DEVNULL)
        rendered = subprocess.check_output(["helm", "template", "verification", str(work / filename),
                                            "-f", str(staged / "values-production.yaml")], text=True, encoding="utf-8")
        images = re.findall(r"^[ \t]*image:[ \t]*(.*)$", rendered, re.MULTILINE)
        if sorted(images) != sorted(json.dumps(ref) for ref in references.values()):
            raise ValueError("packaged production profile does not render the three verified image digests")
        os.link(work / filename, destination / filename)
    return {"package": str(destination / filename), "images": references}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--registry-namespace", required=True)
    parser.add_argument("--digests", required=True, type=Path)
    parser.add_argument("--destination", required=True, type=Path)
    args = parser.parse_args()
    chart = Path(__file__).resolve().parents[1] / "deploy/helm/kubecost-auto-hpa"
    print(json.dumps(package(chart, args.version, args.registry_namespace, args.digests, args.destination), indent=2))


if __name__ == "__main__":
    main()
