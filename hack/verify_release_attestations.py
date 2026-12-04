#!/usr/bin/env python3
"""Check the two release platforms and their BuildKit statements before signing."""

import argparse
import hashlib
import json
import re
import subprocess

PLATFORMS = {"linux/amd64", "linux/arm64"}


def verify_release_index(digest, fetch):
    def read(kind, reference):
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", reference):
            raise ValueError("invalid OCI digest")
        content = fetch(kind, reference)
        if "sha256:" + hashlib.sha256(content).hexdigest() != reference:
            raise ValueError("downloaded content differs from its digest")
        return json.loads(content)

    index = read("manifest", digest)
    platforms, attestations = {}, {}
    for descriptor in index["manifests"]:
        annotations = descriptor.get("annotations", {})
        if annotations.get("vnd.docker.reference.type") == "attestation-manifest":
            attestations.setdefault(annotations["vnd.docker.reference.digest"], []).append(descriptor["digest"])
        else:
            platform = descriptor["platform"]
            name = platform["os"] + "/" + platform["architecture"]
            if name in platforms:
                raise ValueError(f"duplicate image for {name}")
            platforms[name] = descriptor["digest"]
    if set(platforms) != PLATFORMS or len(set(platforms.values())) != len(PLATFORMS):
        raise ValueError("expected distinct linux/amd64 and linux/arm64 images")
    if set(attestations) != set(platforms.values()):
        raise ValueError("attestation references do not match the image manifests")

    results = {}
    for name, image in platforms.items():
        manifest = read("manifest", image)
        config = read("blob", manifest["config"]["digest"])
        if config["os"] + "/" + config["architecture"] != name:
            raise ValueError(f"image config disagrees with index for {name}")
        evidence = {}
        for reference in attestations[image]:
            for layer in read("manifest", reference)["layers"]:
                if layer["mediaType"] != "application/vnd.in-toto+json":
                    continue
                statement = read("blob", layer["digest"])
                if statement["_type"] not in ("https://in-toto.io/Statement/v0.1", "https://in-toto.io/Statement/v1"):
                    raise ValueError("invalid in-toto statement type")
                if not any(subject["digest"].get("sha256") == image[7:] for subject in statement["subject"]):
                    raise ValueError(f"statement subject does not identify the {name} image")
                kind = statement["predicateType"]
                if kind != layer["annotations"]["in-toto.io/predicate-type"]:
                    raise ValueError("statement predicate disagrees with its descriptor")
                predicate = statement["predicate"]
                if kind == "https://spdx.dev/Document":
                    packages = predicate.get("packages")
                    if (not predicate["spdxVersion"].startswith("SPDX-") or not isinstance(packages, list)
                            or not packages or not all(isinstance(p, dict) and p.get("name") for p in packages)):
                        raise ValueError(f"empty SPDX inventory for {name}")
                    evidence["sbom"] = {"digest": layer["digest"], "packages": len(packages)}
                elif kind in ("https://slsa.dev/provenance/v0.2", "https://slsa.dev/provenance/v1"):
                    definition = predicate if kind.endswith("/v0.2") else predicate["buildDefinition"]
                    materials = definition.get("materials") if kind.endswith("/v0.2") else definition.get("resolvedDependencies")
                    build_types = ("https://mobyproject.org/buildkit@v1",
                                   "https://github.com/moby/buildkit/blob/master/docs/attestations/slsa-definitions.md")
                    if (definition.get("buildType") not in build_types or not isinstance(materials, list)
                            or not materials or not all(isinstance(m, dict) and m.get("uri") for m in materials)):
                        raise ValueError(f"missing BuildKit build type or inputs for {name}")
                    evidence["provenance"] = {"digest": layer["digest"], "predicate": kind, "inputs": len(materials)}
        if set(evidence) != {"sbom", "provenance"}:
            raise ValueError(f"incomplete SBOM or provenance for {name}")
        results[name] = {"manifest": image, "config": manifest["config"]["digest"], **evidence}
    return {"index": digest, "platforms": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", help="Image repository followed by @sha256:<index digest>")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--oci-layout", action="store_true", help="Read a local OCI layout with ORAS")
    source.add_argument("--plain-http", action="store_true", help="Use HTTP for a disposable local registry")
    args = parser.parse_args()
    repo, sep, digest = args.reference.rpartition("@")
    if not sep or not repo:
        parser.error("an immutable index reference is required")

    def fetch(kind, reference):
        flags = []
        if args.oci_layout:
            flags.append("--oci-layout")
        elif args.plain_http:
            flags.append("--plain-http")
        return subprocess.check_output(["oras", kind, "fetch", *flags, "--output", "-", repo + "@" + reference],
                                       timeout=120)

    print(json.dumps(verify_release_index(digest, fetch), indent=2))


if __name__ == "__main__":
    main()
