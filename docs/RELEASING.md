# Releasing

The release workflow calls CI on the triggering commit before publishing images. For a version tag, each build records its verified index, platform manifests and configuration digests. Before signing, native AMD64 and ARM64 runners scan those manifests for fixable HIGH and CRITICAL vulnerabilities, check the image identity and package inventory in each report, and start all three images. They check the operator version and commit, perform an authenticated write and read against the engine, and exercise Redis with synchronous AOF. The signing job checks that the version tag still resolves to the recorded index.

The release chart embeds the signed index references. With its production values, Helm renders all three workloads as `repository@sha256:…`, including when a fork publishes under its own namespace. The mapping applies to the packaged version of each release image. A different repository or tag supplied in values takes precedence. Development values continue to select the configured upstream Redis image. The chart job verifies its own signature against the release workflow identity after pushing it.

Before chart publication, the `chart-acceptance` job installs the packaged archive and its bundled production values in a fresh Kind cluster. The nodes pull the signed images from GHCR. For every operator, engine and Redis pod, the test compares the image configuration reported by containerd with the configuration verified for that node architecture. It exercises mTLS, tenant isolation, Redis recovery and engine persistence. A Helm upgrade changes the operator replica count, then a rollback restores the original revision's configuration. Both transitions check the running images, the bound volumes, the saved engine record and the Redis quota. The publisher checks the SHA-256 of the accepted archive before uploading it.

## What `release.yml` publishes

| Trigger | Result |
|---|---|
| push to `main` | multi-arch (amd64/arm64) images `ghcr.io/<owner>/kubecost-auto-hpa-{operator,engine,redis}` tagged `sha-<short>` and `latest` |
| push of a `v*` tag | the same images tagged with the version, plus the Helm chart as an OCI artifact at `oci://ghcr.io/<owner>/charts/kubecost-auto-hpa` |

## Release rehearsals

For local image SBOMs, immutable image IDs, artifact hashes and the fixable
HIGH/CRITICAL vulnerability gate, build the operator and engine local `:dev` images,
then `docker build -t kubecost-auto-hpa-redis:dev deploy/redis` and run
`python hack/verify_release_artifacts.py --redis-image kubecost-auto-hpa-redis:dev --output .local-validation/release-artifacts-NEW`.
Use a new output directory. The verifier checks the immutable image ID and
component inventory inside each CycloneDX SBOM. It also checks the image ID,
scanned packages and filtered findings in each Trivy vulnerability report.
A missing or inconsistent report fails the check even if the scanner exits
successfully. The scanner image is pinned by digest.

| Step | Command | Needs | Status |
|---|---|---|---|
| Tag/version propagation, pinned production images, explicit overrides, invalid digest rejection and binary `--version` | `hack/release-dry-run.sh vX.Y.Z` | bash, helm, go, python | **passed** with v0.2.1-rc.local on 2026-11-30 |
| Install, upgrade, rollback, uninstall of the chart on a throwaway kind cluster with locally built images | `hack/helm-rehearsal.sh` | docker, kind, kubectl, helm | **run and passing** 2026-11-12 (kind v0.29.0, node v1.33.4; install, upgrade, rollback, uninstall) |
| SBOM and image vulnerability scan | run the `supply-chain` workflow by hand (Actions tab) | GitHub | **run and verified** |
| Workflow syntax | `actionlint` | actionlint | clean |

The enterprise CI lab also installs the `v0.1.0` chart and runs upgrade and rollback against the working commit.

To repeat package acceptance, download the release build artifacts into a directory containing `release-digest-operator`, `release-digest-engine` and `release-digest-redis`. Each contains `image-digest` and `platforms.json`. Use a registry the Kind node can reach and trust. Set `KCA_PRODUCTION_PULL_CONFIG` to a Docker authentication JSON file if it requires credentials.

For a registry with a private certificate authority, `KCA_PRODUCTION_KIND_CONFIG` accepts a Kind cluster configuration file. In the Kubernetes 1.33.4 lab the node mounted the registry's CA and `hosts.toml` under `/etc/containerd/certs.d/<registry>` and configured the containerd CRI registry `config_path` to read `/etc/containerd/certs.d`.

```sh
KCA_PRODUCTION_PROFILE=1 \
KCA_PRODUCTION_RELEASE_PACKAGE="$PWD/kubecost-auto-hpa-$VERSION.tgz" \
KCA_PRODUCTION_RELEASE_DIGESTS="$PWD/release-images" \
KCA_PRODUCTION_RELEASE_NAMESPACE="ghcr.io/$OWNER" \
KCA_PRODUCTION_EVIDENCE_DIR="$PWD/.local-validation/packaged-chart-$VERSION" \
python -m pytest -q validation/test_production_profile.py
```

For tagged images the build job fetches the OCI index by the digest returned
by Buildx. Before signing, it checks both Linux platform manifests and their
image configs, the SHA-256 of the fetched metadata, an SPDX package inventory,
and BuildKit provenance with input materials for each architecture. Each
in-toto statement must name its own platform image digest as a subject.
With ORAS installed, this command verifies the same registry metadata.

```sh
python hack/verify_release_attestations.py "ghcr.io/$OWNER/kubecost-auto-hpa-engine@$INDEX_DIGEST"
```

For an exported OCI archive use `--oci-layout "engine.tar@$INDEX_DIGEST"`.
Give the image a name when exporting so BuildKit includes its subject in the
statements. Signature verification against the expected GitHub identity is a
separate step. [Docker attestation storage](https://docs.docker.com/build/metadata/attestations/attestation-storage/)

## Publishing a new version

1. `main` is green on `ci` and the latest `release` run on `main` succeeded; the rehearsals above passed.
2. Move the `Unreleased` entries of `CHANGELOG.md` under the new version and date; keep `Chart.yaml`
   `version`/`appVersion` in step (the chart job overrides them with the tag, the file should still match).
3. Tag and push (this is the step that publishes and signs):

   ```sh
   git tag -a "$VERSION" -m "$VERSION"
   git push origin "$VERSION"
   ```

4. Follow the `release` run through `validated`, `security-validated`, all three `images` jobs, both `platform-smoke` runners, `sign`, `chart-acceptance` and `chart`. Version, commit, SBOM,
   provenance and signatures are described in `docs/SUPPLY_CHAIN.md`.
5. **Make the packages public** (first publication only): GHCR packages are created private. In the GitHub
   profile/organisation → Packages, open each of `kubecost-auto-hpa-operator`, `kubecost-auto-hpa-engine`, `kubecost-auto-hpa-redis` and
   `charts/kubecost-auto-hpa` → Package settings → Change visibility → Public. Until then clusters
   need a registry Secret in the release namespace. Set `imagePullSecrets[0].name` to that Secret when installing or upgrading.
6. Verify from a clean machine, including the signature (`docs/SUPPLY_CHAIN.md`):

   ```sh
   helm pull oci://ghcr.io/<owner>/charts/kubecost-auto-hpa --version 0.1.0
   docker pull ghcr.io/<owner>/kubecost-auto-hpa-operator:0.1.0
   cosign verify ghcr.io/<owner>/kubecost-auto-hpa-operator:0.1.0 --certificate-identity ... --certificate-oidc-issuer https://token.actions.githubusercontent.com
   ```

## First install on a real cluster

Start in `dryRun` and read the decision before letting the controller act:

1. Install the chart with `--set kubecost.url=http://<kubecost-cost-analyzer>.<ns>:9090` (and `auth.kubecost.secretName` when
   KubeCost needs a bearer token; see `docs/OPERATIONS.md` and the `kubecost-credentials.example.yaml` sample).
2. Apply a `KubeCostAutoscaler` with `spec.dryRun: true` (see
   `operator/config/samples/autoscaling_v1alpha1_kubecostautoscaler.yaml`).
3. Check `kubectl get kubecostautoscaler -o wide` and `.status.lastDecision`, `.status.cost`, and the conditions. The
   KubeCost response shape was verified against OpenCost's source, not against a live KubeCost: a
   `Malformed`/`NoData` condition here is the signal to report.
4. Set `dryRun: false` once the decisions look right.

## Upgrade and rollback

```sh
# upgrade: Helm installs CRDs from crds/ only on first install and never changes them afterwards,
# so apply CRD changes yourself, first (additive changes are safe; check the release notes)
kubectl apply -f deploy/helm/kubecost-auto-hpa/crds/
helm upgrade <release> oci://ghcr.io/<owner>/charts/kubecost-auto-hpa --version <new> -n <ns> --reuse-values

# rollback the workloads and values
helm history <release> -n <ns>
helm rollback <release> <revision> -n <ns> --wait
```

* Helm does **not** roll CRDs back. A CRD change that removed or tightened a field cannot be undone by `helm rollback`; reapply the previous CRD yourself.
* Fastest safe stop without uninstalling: `kubectl annotate kubecostautoscalers --all -A autoscaling.kubecost.io/pause=true --overwrite` (decisions
  keep being reported, nothing is written; remember that nothing then scales the workload). Or delete a `KubeCostAutoscaler`: the controller stops
  writing replicas and an operator-owned fallback HPA (`kca-<name>`) is garbage-collected through its owner reference.
* `hack/helm-rehearsal.sh` exercises install, upgrade, rollback and uninstall on a throwaway kind cluster (written, not yet run).

## Test in an isolated cluster (procedure)

1. A disposable cluster (kind 1.33 or a scratch cloud cluster) with metrics-server; for the real KubeCost check, install KubeCost/OpenCost in it.
2. `hack/helm-rehearsal.sh` for the install/upgrade/rollback path.
3. Install the chart pointing at the cluster's KubeCost; create a `KubeCostAutoscaler` with `dryRun: true` on a test Deployment; run
   `go test -tags kubecost_live -run Live ./internal/kubecost` with `KUBECOST_LIVE_*` set (this is the first real contract check of the KubeCost integration).
4. Drive load on the test Deployment, watch `status.lastDecision` and the `kubecost_autoscaler_*` metrics for a full cycle, then set `dryRun: false`.
5. Follow `docs/BENCHMARK_PROCEDURE.md` for latency and error numbers; try the pause annotation, a KubeCost outage (network policy) and an operator restart.
