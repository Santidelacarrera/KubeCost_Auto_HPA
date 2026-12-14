package actuator

import (
	"context"
	"errors"
	"testing"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/version"
	fakediscovery "k8s.io/client-go/discovery/fake"
	"k8s.io/client-go/kubernetes/fake"
)

// newResizer returns a Resizer whose fake API server reports Kubernetes 1.33 (in-place resize available).
func newResizer(cs *fake.Clientset) *Resizer {
	setServerVersion(cs, "1", "33", "v1.33.1")
	return &Resizer{Client: cs}
}

func setServerVersion(cs *fake.Clientset, major, minor, git string) {
	cs.Discovery().(*fakediscovery.FakeDiscovery).FakedServerVersion = &version.Info{Major: major, Minor: minor, GitVersion: git}
}

func patchCount(cs *fake.Clientset) int {
	n := 0
	for _, a := range cs.Actions() {
		if a.GetVerb() == "patch" {
			n++
		}
	}
	return n
}

func TestResizeRefusedBeforeKubernetes133(t *testing.T) {
	for _, v := range []struct{ major, minor, git string }{
		{"1", "32", "v1.32.4"},
		{"1", "27", "v1.27.0"},
		{"", "", "v0.0.0-master+$Format:%H$"}, // unparsable: fail closed
	} {
		p := pod("api-1", "n", "1", "", "ReplicaSet")
		cs := fake.NewSimpleClientset(p)
		setServerVersion(cs, v.major, v.minor, v.git)
		r := &Resizer{Client: cs}
		changed, err := r.ResizeCPU(context.Background(), p, "app", 500)
		if changed || !errors.Is(err, ErrResizeUnsupported) {
			t.Fatalf("%s: changed=%v err=%v, want ErrResizeUnsupported", v.git, changed, err)
		}
		if patchCount(cs) != 0 {
			t.Fatalf("%s: a pod was patched on a cluster without in-place resize", v.git)
		}
	}
}

func TestResizeAcceptsProviderVersionStrings(t *testing.T) {
	for _, v := range []struct{ major, minor, git string }{
		{"1", "33+", "v1.33.2-gke.1000"},
		{"1", "36", "v1.36.5"},
		{"", "", "v1.34.0-eks-abc"}, // minor only in GitVersion
	} {
		p := pod("api-1", "n", "1", "", "ReplicaSet")
		cs := fake.NewSimpleClientset(p)
		setServerVersion(cs, v.major, v.minor, v.git)
		changed, err := (&Resizer{Client: cs}).ResizeCPU(context.Background(), p, "app", 500)
		if err != nil || !changed {
			t.Fatalf("%s: changed=%v err=%v", v.git, changed, err)
		}
	}
}

func TestNoOpResizeDoesNotNeedTheVersion(t *testing.T) {
	p := pod("api-1", "n", "500m", "", "ReplicaSet")
	cs := fake.NewSimpleClientset(p)
	setServerVersion(cs, "1", "30", "v1.30.0")
	changed, err := (&Resizer{Client: cs}).ResizeCPU(context.Background(), p, "app", 500)
	if changed || err != nil {
		t.Fatalf("an already-converged pod must be a no-op on any version: changed=%v err=%v", changed, err)
	}
}

func memPod(req, lim string) *corev1.Pod {
	p := pod("api-1", "n", "1", "", "ReplicaSet")
	p.Spec.Containers[0].Resources.Requests[corev1.ResourceMemory] = resource.MustParse(req)
	if lim != "" {
		p.Spec.Containers[0].Resources.Limits = corev1.ResourceList{corev1.ResourceMemory: resource.MustParse(lim)}
	}
	return p
}

func TestMemoryLimitFloorRaisesOnlyTheLimit(t *testing.T) {
	p := memPod("1Gi", "2Gi")
	cs := fake.NewSimpleClientset(p)
	r := newResizer(cs)
	changed, err := r.Resize(context.Background(), p, "app", Target{MemoryLimitBytes: 3 << 30})
	if err != nil || !changed {
		t.Fatalf("changed=%v err=%v", changed, err)
	}
	got, _ := cs.CoreV1().Pods("shop").Get(context.Background(), "api-1", metav1.GetOptions{})
	c := got.Spec.Containers[0]
	if c.Resources.Limits.Memory().Value() != 3<<30 {
		t.Fatalf("limit = %s, want 3Gi", c.Resources.Limits.Memory())
	}
	if c.Resources.Requests.Memory().Value() != 1<<30 {
		t.Fatalf("the request must be left alone, got %s", c.Resources.Requests.Memory())
	}
}

func TestMemoryLimitFloorNeverLowersAndNeedsALimit(t *testing.T) {
	for _, p := range []*corev1.Pod{memPod("1Gi", "4Gi"), memPod("1Gi", "")} {
		cs := fake.NewSimpleClientset(p)
		changed, err := newResizer(cs).Resize(context.Background(), p, "app", Target{MemoryLimitBytes: 3 << 30})
		if changed || err != nil || patchCount(cs) != 0 {
			t.Fatalf("limit %v: changed=%v err=%v patches=%d", p.Spec.Containers[0].Resources.Limits, changed, err, patchCount(cs))
		}
	}
}

func TestMemoryLimitFloorWithRequestGrowth(t *testing.T) {
	p := memPod("1Gi", "2Gi") // ratio 2: a 1.5Gi request alone would give a 3Gi limit
	cs := fake.NewSimpleClientset(p)
	r := newResizer(cs)
	if _, err := r.Resize(context.Background(), p, "app", Target{MemoryBytes: 1536 << 20, MemoryLimitBytes: 4 << 30}); err != nil {
		t.Fatal(err)
	}
	got, _ := cs.CoreV1().Pods("shop").Get(context.Background(), "api-1", metav1.GetOptions{})
	c := got.Spec.Containers[0]
	if c.Resources.Requests.Memory().Value() != 1536<<20 || c.Resources.Limits.Memory().Value() != 4<<30 {
		t.Fatalf("request %s limit %s, want 1536Mi / 4Gi", c.Resources.Requests.Memory(), c.Resources.Limits.Memory())
	}
}

func TestMemoryLimitRaiseRefusedWhenItWouldRestart(t *testing.T) {
	p := memPod("1Gi", "2Gi")
	p.Spec.Containers[0].ResizePolicy = []corev1.ContainerResizePolicy{{ResourceName: corev1.ResourceMemory, RestartPolicy: corev1.RestartContainer}}
	cs := fake.NewSimpleClientset(p)
	if _, err := newResizer(cs).Resize(context.Background(), p, "app", Target{MemoryLimitBytes: 3 << 30}); !errors.Is(err, ErrWouldRestart) {
		t.Fatalf("err=%v, want ErrWouldRestart", err)
	}
}
