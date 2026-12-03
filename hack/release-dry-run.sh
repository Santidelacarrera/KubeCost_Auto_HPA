#!/usr/bin/env bash
# Offline rehearsal of what a v* tag would produce. It publishes NOTHING and creates no tag: it
# builds in a temp dir and uses a closed local port to check OCI reference syntax.
# Needs: helm, go, python3. Usage: hack/release-dry-run.sh [vX.Y.Z]   (default v0.1.0)
set -euo pipefail
cd "$(dirname "$0")/.."
TAG=${1:-v0.1.0}
OWNER=${OWNER:-Santidelacarrera}   # as GitHub reports it (mixed case on purpose)
fail() { echo "FAIL: $*" >&2; exit 1; }
ok()   { echo "ok:   $*"; }

[[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]] || fail "tag $TAG is not vMAJOR.MINOR.PATCH[-pre]"
VERSION=${TAG#v}
OWNER_LC=$(echo "$OWNER" | tr '[:upper:]' '[:lower:]')
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
ok "tag $TAG -> version $VERSION, registry owner $OWNER_LC"

# 1. Exercise the release packager with three distinct fixture build digests.
PYTHON_BIN=$(command -v python || command -v python3)
for c in operator engine redis; do
  dir="$WORK/build/release-digest-$c"
  mkdir -p "$dir"
  printf 'sha256:%s\n' "$(printf %s "$c" | sha256sum | cut -d' ' -f1)" > "$dir/image-digest"
done
package_chart() {
  "$PYTHON_BIN" hack/package_release_chart.py --version "$VERSION" --registry-namespace "ghcr.io/$OWNER_LC" \
    --digests "$WORK/build" --destination "$1"
}
package_chart "$WORK" >/dev/null
PKG="$WORK/kubecost-auto-hpa-$VERSION.tgz"; [[ -f $PKG ]] || fail "chart package $PKG not produced"
CHART_META=$(helm show chart "$PKG")
grep -q "^version: $VERSION$" <<<"$CHART_META" || fail "chart version is not $VERSION"
grep -q "^appVersion: \"\?$VERSION\"\?$" <<<"$CHART_META" || fail "chart appVersion is not $VERSION"
ok "chart packaged as kubecost-auto-hpa-$VERSION.tgz with version and appVersion $VERSION"

# 2. Check the default images, production profile and explicit overrides.
helm lint "$PKG" >/dev/null
RENDER=$(helm template r "$PKG")
grep -Fq 'image: "redis:7.4-alpine"' <<<"$RENDER" || fail "development Redis image changed"
tar -xOzf "$PKG" kubecost-auto-hpa/values-production.yaml > "$WORK/production.yaml"
PRODUCTION=$(helm template r "$PKG" -f "$WORK/production.yaml")
for c in operator engine redis; do
  digest=$(cat "$WORK/build/release-digest-$c/image-digest")
  image="image: \"ghcr.io/$OWNER_LC/kubecost-auto-hpa-$c@$digest\""
  grep -Fq "$image" <<<"$PRODUCTION" || fail "$c production digest missing"
  if [[ $c != redis ]]; then grep -Fq "$image" <<<"$RENDER" || fail "$c default digest missing"; fi
done
OVERRIDES=$(helm template r "$PKG" -f "$WORK/production.yaml" --set-string operator.image.tag=custom \
  --set-string engine.image.repository=example.test/engine --set-string redis.image=example.test/redis:custom)
for image in ghcr.io/santidelacarrera/kubecost-auto-hpa-operator:custom "example.test/engine:$VERSION" example.test/redis:custom; do
  grep -Fq "image: \"$image\"" <<<"$OVERRIDES" || fail "image override missing: $image"
done
echo invalid > "$WORK/build/release-digest-engine/image-digest"
if package_chart "$WORK/invalid" >"$WORK/rejected.log" 2>&1; then fail "accepted invalid engine digest"; fi
grep -Fq 'invalid engine build digest' "$WORK/rejected.log" || fail "unexpected rejection reason"
[[ ! -e "$WORK/invalid/kubecost-auto-hpa-$VERSION.tgz" ]] || fail "packaged an invalid digest"
ok "three pinned production images, explicit overrides and invalid digest rejection"

# 3. the OCI reference the chart job pushes to is syntactically valid (lower-case) and the mixed-case one is not
MIXED=$(helm push "$PKG" "oci://localhost:1/$OWNER/charts" 2>&1 || true)
LOWER=$(helm push "$PKG" "oci://localhost:1/$OWNER_LC/charts" 2>&1 || true)
if [[ $OWNER != "$OWNER_LC" ]]; then
  [[ $MIXED == *invalid_reference* || $MIXED == *"invalid reference"* ]] || fail "expected helm to reject the mixed-case OCI repository, got: $MIXED"
  ok "mixed-case owner is rejected by helm (release.yml lower-cases it, as required)"
fi
[[ $LOWER != *invalid_reference* && $LOWER != *"invalid reference"* ]] || fail "the lower-case OCI reference was rejected: $LOWER"
[[ $LOWER == *"connection refused"* || $LOWER == *"actively refused"* ]] || fail "expected a refused local connection, got: $LOWER"
ok "lower-case OCI reference is accepted by helm (no registry contacted: connection refused is the expected outcome)"

# 4. version and commit reach the operator binary (the Dockerfile uses the same -ldflags)
COMMIT=$(git rev-parse HEAD)
( cd operator && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w -X main.version=$VERSION -X main.commit=$COMMIT" -o "$WORK/manager" ./cmd )
OUT=$("$WORK/manager" --version)
[[ $OUT == *"$VERSION"* && $OUT == *"$COMMIT"* ]] || fail "binary --version is '$OUT'"
ok "operator binary reports: $OUT"

# 5. the Dockerfile passes the same build args the workflow sets
grep -q 'ARG VERSION' operator/Dockerfile && grep -q 'ARG COMMIT' operator/Dockerfile && grep -q 'build-args' .github/workflows/release.yml \
  || fail "Dockerfile/workflow build-arg wiring is missing"
ok "Dockerfile ARG VERSION/COMMIT and release.yml build-args are present"

echo "release dry-run passed for $TAG (nothing was built as an image, signed or published)"
