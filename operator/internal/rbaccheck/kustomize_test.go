package rbaccheck

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// kustomizeBuild renders a kustomization directory with the kustomize binary, or skips when it is
// missing (CI's manifests job installs it and sets REQUIRE_KUSTOMIZE=1, so the check cannot skip there).
func kustomizeBuild(t *testing.T, dir string) string {
	t.Helper()
	if _, err := exec.LookPath("kustomize"); err != nil {
		if os.Getenv("REQUIRE_KUSTOMIZE") == "1" {
			t.Fatal("kustomize is required (REQUIRE_KUSTOMIZE=1) but not on PATH")
		}
		t.Skip("kustomize not installed; this check runs in CI")
	}
	out, err := exec.Command("kustomize", "build", dir).CombinedOutput()
	if err != nil {
		t.Fatalf("kustomize build %s: %v\n%s", dir, err, out)
	}
	return string(out)
}

// grantedToOperator is the union of the rules of every ClusterRole in the manifest. Each ClusterRole
// the Kustomize config renders is bound to the operator's ServiceAccount.
func grantedToOperator(t *testing.T, manifest string) map[string]bool {
	t.Helper()
	all := map[string]bool{}
	for _, r := range clusterRoles(t, manifest) {
		neverGranted(t, "Kustomize ClusterRole "+r.Metadata.Name, r.Rules)
		for k := range flatten(r.Rules) {
			all[k] = true
		}
	}
	return all
}

// The base (observe-only, Spot draining off) must not grant what only the Spot drain controller uses.
func TestKustomizeBaseOmitsSpotDrainPermissions(t *testing.T) {
	got := grantedToOperator(t, kustomizeBuild(t, "../../config/default"))
	want := set(wantAll)
	for _, k := range spotOnly {
		delete(want, k)
	}
	diff(t, "Kustomize base (operator/config/default)", got, want)
}

// The opt-in component grants exactly the Spot-only permissions back and turns the flag on.
func TestKustomizeSpotDrainComponentRestoresThem(t *testing.T) {
	overlay := t.TempDir()
	config, err := filepath.Abs("../../config")
	if err != nil {
		t.Fatal(err)
	}
	rel, err := filepath.Rel(overlay, config)
	if err != nil {
		t.Fatal(err)
	}
	k := "resources: [" + filepath.ToSlash(filepath.Join(rel, "default")) + "]\n" +
		"components: [" + filepath.ToSlash(filepath.Join(rel, "components", "spot-drain")) + "]\n"
	if err := os.WriteFile(filepath.Join(overlay, "kustomization.yaml"), []byte(k), 0o600); err != nil {
		t.Fatal(err)
	}
	out := kustomizeBuild(t, overlay)
	diff(t, "Kustomize base + components/spot-drain", grantedToOperator(t, out), set(wantAll))
	if !strings.Contains(out, "- --enable-spot-drain") {
		t.Error("components/spot-drain must add --enable-spot-drain to the operator")
	}
	if !strings.Contains(out, "- --observe-only") {
		t.Error("components/spot-drain must not remove --observe-only: turning writes on stays a separate step")
	}
}
