package webhook

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	admissionv1 "k8s.io/api/admission/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/types"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/execution"
)

func TestMutatePodOnAdmissionActiveVsShadow(t *testing.T) {
	pod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: "api-0", Namespace: "default"},
		Spec: corev1.PodSpec{
			Containers: []corev1.Container{
				{Name: "app"},
			},
		},
	}
	target := ContainerRightSizeTarget{
		ContainerName:        "app",
		RequestCPUMillicores: 750,
		LimitCPUMillicores:   1500,
		RequestMemoryMiB:     512,
		LimitMemoryMiB:       1024,
	}

	// 1. SHADOW mode does not mutate Pod
	shadowRes := MutatePodOnAdmission(pod.DeepCopy(), target, execution.ModeShadow)
	if !shadowRes.Allowed || shadowRes.Mutated || len(shadowRes.Patches) != 0 {
		t.Fatalf("expected SHADOW mode to skip mutation, got %+v", shadowRes)
	}

	// 2. ACTIVE mode mutates Pod and emits RFC 6902 patches
	activePod := pod.DeepCopy()
	activeRes := MutatePodOnAdmission(activePod, target, execution.ModeActive)
	if !activeRes.Allowed || !activeRes.Mutated {
		t.Fatalf("expected ACTIVE mode to mutate, got %+v", activeRes)
	}
	// The patch must apply to the Pod as the API server holds it (no requests/limits yet): RFC 6902 "replace" on a
	// missing member would make the API server reject the Pod.
	patched := applyAdds(t, pod, activeRes.Patches)
	c := patched.Spec.Containers[0].Resources
	if c.Requests.Cpu().MilliValue() != 750 || c.Limits.Cpu().MilliValue() != 1500 ||
		c.Requests.Memory().Value() != 512<<20 || c.Limits.Memory().Value() != 1<<30 {
		t.Fatalf("patched resources %+v", c)
	}
	gotCPU := activePod.Spec.Containers[0].Resources.Requests.Cpu().MilliValue()
	if gotCPU != 750 {
		t.Fatalf("expected mutated CPU request 750m, got %dm", gotCPU)
	}
}

// applyAdds applies RFC 6902 "add" operations to the Pod's JSON, failing when a parent is missing (as a real
// JSON-patch implementation does) or when another operation is used.
func applyAdds(t *testing.T, pod *corev1.Pod, ops []JSONPatchOperation) corev1.Pod {
	t.Helper()
	raw, _ := json.Marshal(pod)
	var doc any
	_ = json.Unmarshal(raw, &doc)
	for _, op := range ops {
		if op.Op != "add" {
			t.Fatalf("unexpected op %q", op.Op)
		}
		parts := strings.Split(strings.TrimPrefix(op.Path, "/"), "/")
		cur := doc
		for _, k := range parts[:len(parts)-1] {
			switch v := cur.(type) {
			case map[string]any:
				next, ok := v[k]
				if !ok {
					t.Fatalf("%s: parent %q does not exist", op.Path, k)
				}
				cur = next
			case []any:
				i, err := strconv.Atoi(k)
				if err != nil || i >= len(v) {
					t.Fatalf("%s: bad index %q", op.Path, k)
				}
				cur = v[i]
			}
		}
		m, ok := cur.(map[string]any)
		if !ok {
			t.Fatalf("%s: parent is not an object", op.Path)
		}
		val, _ := json.Marshal(op.Value)
		var anyVal any
		_ = json.Unmarshal(val, &anyVal)
		m[parts[len(parts)-1]] = anyVal
	}
	out, _ := json.Marshal(doc)
	var p corev1.Pod
	if err := json.Unmarshal(out, &p); err != nil {
		t.Fatal(err)
	}
	return p
}

func review(t *testing.T, pod *corev1.Pod) []byte {
	t.Helper()
	raw, _ := json.Marshal(pod)
	b, _ := json.Marshal(admissionv1.AdmissionReview{
		TypeMeta: metav1.TypeMeta{APIVersion: "admission.k8s.io/v1", Kind: "AdmissionReview"},
		Request:  &admissionv1.AdmissionRequest{UID: types.UID("req-1"), Object: runtime.RawExtension{Raw: raw}},
	})
	return b
}

func serve(pm *PodMutator, body []byte) (*httptest.ResponseRecorder, admissionv1.AdmissionReview) {
	rec := httptest.NewRecorder()
	pm.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/mutate-v1-pod", bytes.NewReader(body)))
	var out admissionv1.AdmissionReview
	_ = json.Unmarshal(rec.Body.Bytes(), &out)
	return rec, out
}

func TestServeHTTPSpeaksAdmissionReview(t *testing.T) {
	pod := &corev1.Pod{Spec: corev1.PodSpec{Containers: []corev1.Container{{Name: "app"}}}}
	pm := &PodMutator{DefaultExecutionMode: execution.ModeActive, DefaultTarget: ContainerRightSizeTarget{ContainerName: "app", RequestCPUMillicores: 250}}
	rec, out := serve(pm, review(t, pod))
	if rec.Code != http.StatusOK || out.Kind != "AdmissionReview" || out.Response == nil {
		t.Fatalf("code=%d body=%s", rec.Code, rec.Body.String())
	}
	r := out.Response
	if r.UID != "req-1" || !r.Allowed || r.PatchType == nil || *r.PatchType != admissionv1.PatchTypeJSONPatch {
		t.Fatalf("response %+v", r)
	}
	var ops []JSONPatchOperation
	if err := json.Unmarshal(r.Patch, &ops); err != nil {
		t.Fatal(err)
	}
	if got := applyAdds(t, pod, ops).Spec.Containers[0].Resources.Requests.Cpu().MilliValue(); got != 250 {
		t.Fatalf("cpu %dm", got)
	}
}

func TestServeHTTPObserveModeAndNoTargetNeverPatch(t *testing.T) {
	pod := &corev1.Pod{Spec: corev1.PodSpec{Containers: []corev1.Container{{Name: "app"}}}}
	for _, pm := range []*PodMutator{
		{DefaultExecutionMode: execution.ModeObserve, DefaultTarget: ContainerRightSizeTarget{RequestCPUMillicores: 250}},
		{DefaultExecutionMode: execution.ModeActive}, // what cmd/main.go configures: no target
	} {
		_, out := serve(pm, review(t, pod))
		if out.Response == nil || !out.Response.Allowed || out.Response.Patch != nil {
			t.Fatalf("mode %s: %+v", pm.DefaultExecutionMode, out.Response)
		}
	}
}

func TestServeHTTPRejectsWhatIsNotAnAdmissionReview(t *testing.T) {
	pm := &PodMutator{DefaultExecutionMode: execution.ModeActive}
	raw, _ := json.Marshal(corev1.Pod{}) // a bare Pod, as the handler used to expect
	for _, body := range [][]byte{raw, []byte("not json")} {
		rec := httptest.NewRecorder()
		pm.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/mutate-v1-pod", bytes.NewReader(body)))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("code %d for %q", rec.Code, body)
		}
	}
	rec := httptest.NewRecorder()
	pm.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/mutate-v1-pod", nil))
	if rec.Code != http.StatusMethodNotAllowed {
		t.Fatalf("GET code %d", rec.Code)
	}
}
