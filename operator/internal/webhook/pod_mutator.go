// Package webhook implements a Pod MutatingAdmissionWebhook handler that can set
// container resources at admission time.
//
// Scope today: the handler speaks admission.k8s.io/v1 AdmissionReview and always
// allows the Pod. The operator serves it over plain HTTP (--webhook-bind-address)
// and configures no right-sizing target, so it never mutates a Pod; the API server
// only calls HTTPS webhooks, so registering it needs a TLS front end that is not
// part of this repository. It is not installed by the Helm chart or Kustomize.
package webhook

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"

	admissionv1 "k8s.io/api/admission/v1"
	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/execution"
)

// JSONPatchOperation represents a single RFC 6902 JSON Patch operation.
type JSONPatchOperation struct {
	Op    string `json:"op"`
	Path  string `json:"path"`
	Value any    `json:"value"`
}

// ContainerRightSizeTarget specifies recommended admission-time resources for a container.
type ContainerRightSizeTarget struct {
	ContainerName        string
	RequestCPUMillicores int64
	LimitCPUMillicores   int64
	RequestMemoryMiB     int64
	LimitMemoryMiB       int64
}

// AdmissionMutationResult summarizes the webhook evaluation for a Pod creation event.
type AdmissionMutationResult struct {
	Allowed     bool
	Mutated     bool
	Patches     []JSONPatchOperation
	AuditReason string
}

// MutatePodOnAdmission evaluates a newly created Pod and generates RFC 6902 JSON patches
// when executionMode is ACTIVE or CANARY. In OBSERVE, SHADOW, DRY_RUN, or EMERGENCY_STOP
// modes, it records the audit recommendation without mutating the Pod.
func MutatePodOnAdmission(
	pod *corev1.Pod,
	target ContainerRightSizeTarget,
	mode execution.Mode,
) AdmissionMutationResult {
	if pod == nil || len(pod.Spec.Containers) == 0 {
		return AdmissionMutationResult{
			Allowed:     true,
			Mutated:     false,
			AuditReason: "pod has no containers; skipping admission mutation",
		}
	}

	normMode := execution.ParseMode(string(mode), false, false)
	if normMode != execution.ModeActive && normMode != execution.ModeCanary {
		return AdmissionMutationResult{
			Allowed: true,
			Mutated: false,
			AuditReason: fmt.Sprintf(
				"mode %s blocks admission mutation; would right-size container %q to %dm CPU / %dMi Memory",
				normMode, target.ContainerName, target.RequestCPUMillicores, target.RequestMemoryMiB,
			),
		}
	}

	containerIdx := -1
	for i := range pod.Spec.Containers {
		if pod.Spec.Containers[i].Name == target.ContainerName || (target.ContainerName == "" && i == 0) {
			containerIdx = i
			break
		}
	}
	if containerIdx < 0 {
		return AdmissionMutationResult{
			Allowed:     true,
			Mutated:     false,
			AuditReason: fmt.Sprintf("container %q not found in pod", target.ContainerName),
		}
	}

	c := &pod.Spec.Containers[containerIdx]
	base := fmt.Sprintf("/spec/containers/%d/resources", containerIdx)

	// RFC 6902: "replace" fails on a member that does not exist, and "add" needs the parent to exist. Every leaf is
	// therefore an "add" (which also replaces an existing member), after the missing parent objects are added.
	// The "resources" object itself always exists: the API server serialises an empty one as {}.
	var patches []JSONPatchOperation
	ensure := func(list *corev1.ResourceList, name string) {
		if *list != nil {
			return
		}
		*list = corev1.ResourceList{}
		patches = append(patches, JSONPatchOperation{Op: "add", Path: base + "/" + name, Value: map[string]string{}})
	}
	set := func(list *corev1.ResourceList, listName string, res corev1.ResourceName, q resource.Quantity) {
		ensure(list, listName)
		(*list)[res] = q
		patches = append(patches, JSONPatchOperation{Op: "add", Path: base + "/" + listName + "/" + string(res), Value: q.String()})
	}
	if target.RequestCPUMillicores > 0 {
		set(&c.Resources.Requests, "requests", corev1.ResourceCPU, *resource.NewMilliQuantity(target.RequestCPUMillicores, resource.DecimalSI))
	}
	if target.LimitCPUMillicores > 0 {
		set(&c.Resources.Limits, "limits", corev1.ResourceCPU, *resource.NewMilliQuantity(target.LimitCPUMillicores, resource.DecimalSI))
	}
	if target.RequestMemoryMiB > 0 {
		set(&c.Resources.Requests, "requests", corev1.ResourceMemory, *resource.NewQuantity(target.RequestMemoryMiB*1024*1024, resource.BinarySI))
	}
	if target.LimitMemoryMiB > 0 {
		set(&c.Resources.Limits, "limits", corev1.ResourceMemory, *resource.NewQuantity(target.LimitMemoryMiB*1024*1024, resource.BinarySI))
	}

	return AdmissionMutationResult{
		Allowed: true,
		Mutated: len(patches) > 0,
		Patches: patches,
		AuditReason: fmt.Sprintf(
			"admission webhook right-sized container %q to %dm CPU / %dMi Memory",
			c.Name, target.RequestCPUMillicores, target.RequestMemoryMiB,
		),
	}
}

// PodMutator implements http.Handler for the /mutate-v1-pod AdmissionWebhook endpoint.
type PodMutator struct {
	DefaultExecutionMode execution.Mode
	DefaultTarget        ContainerRightSizeTarget
}

// maxReview bounds the request body: an AdmissionReview of one Pod is far smaller.
const maxReview = 3 << 20

// ServeHTTP answers an admission.k8s.io/v1 AdmissionReview. It never denies a Pod: a body it cannot read is a 400
// (the API server then applies the webhook's failurePolicy), anything else is allowed, with a JSON patch only when
// the mode permits mutation and a target is configured.
func (pm *PodMutator) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	var review admissionv1.AdmissionReview
	if err := json.NewDecoder(io.LimitReader(r.Body, maxReview)).Decode(&review); err != nil || review.Request == nil {
		http.Error(w, "expected an admission.k8s.io/v1 AdmissionReview", http.StatusBadRequest)
		return
	}
	resp := &admissionv1.AdmissionResponse{UID: review.Request.UID, Allowed: true}
	var pod corev1.Pod
	if err := json.Unmarshal(review.Request.Object.Raw, &pod); err == nil {
		res := MutatePodOnAdmission(&pod, pm.DefaultTarget, pm.DefaultExecutionMode)
		if res.Mutated {
			if patch, err := json.Marshal(res.Patches); err == nil {
				pt := admissionv1.PatchTypeJSONPatch
				resp.Patch, resp.PatchType = patch, &pt
			}
		}
		resp.Result = &metav1.Status{Message: res.AuditReason}
	}
	out := admissionv1.AdmissionReview{TypeMeta: metav1.TypeMeta{APIVersion: "admission.k8s.io/v1", Kind: "AdmissionReview"}, Response: resp}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(out)
}
