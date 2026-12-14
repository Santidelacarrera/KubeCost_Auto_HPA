//go:build unit

package controller

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	policyv1 "k8s.io/api/policy/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/apimachinery/pkg/types"
	"k8s.io/client-go/kubernetes/fake"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	clienttesting "k8s.io/client-go/testing"
	"k8s.io/client-go/tools/record"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	crfake "sigs.k8s.io/controller-runtime/pkg/client/fake"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/actuator"
)

func readyNode(name string) *corev1.Node {
	return &corev1.Node{
		ObjectMeta: metav1.ObjectMeta{Name: name},
		Status: corev1.NodeStatus{
			Conditions: []corev1.NodeCondition{{Type: corev1.NodeReady, Status: corev1.ConditionTrue}},
		},
	}
}

func pod(name, node string, ownerKind string) *corev1.Pod {
	p := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{
			Name:      name,
			Namespace: "default",
			UID:       types.UID("uid-" + name),
		},
		Spec: corev1.PodSpec{
			NodeName: node,
			Containers: []corev1.Container{{
				Name: "app",
				Resources: corev1.ResourceRequirements{
					Requests: corev1.ResourceList{
						corev1.ResourceCPU:    resource.MustParse("100m"),
						corev1.ResourceMemory: resource.MustParse("256Mi"),
					},
				},
			}},
		},
		Status: corev1.PodStatus{Phase: corev1.PodRunning},
	}
	if ownerKind != "" {
		t := true
		p.OwnerReferences = []metav1.OwnerReference{{Kind: ownerKind, Name: "o", Controller: &t}}
	}
	return p
}

func makeConsolidationPlan(planID, clusterID, node string) ConsolidationPlanData {
	plan := ConsolidationPlanData{
		PlanID:            planID,
		ClusterID:         clusterID,
		NodesCanDrain:     []string{node},
		ExecutionStrategy: "empty-only",
		SignedAt:          time.Now().Unix(),
	}
	// Create signature using same format as verifySignature
	data := fmt.Sprintf("%s:%s:%v:%s:%d", plan.PlanID, plan.ClusterID, plan.NodesCanDrain, plan.ExecutionStrategy, plan.SignedAt)
	mac := hmac.New(sha256.New, []byte("test-secret"))
	mac.Write([]byte(data))
	plan.Signature = fmt.Sprintf("%x", mac.Sum(nil))

	return plan
}

func nodeWithPlan(name string, plan ConsolidationPlanData, status string) *corev1.Node {
	n := readyNode(name)
	b, _ := json.Marshal(plan)
	if n.Annotations == nil {
		n.Annotations = map[string]string{}
	}
	n.Annotations[ConsolidationAnnotation] = string(b)
	if status != "" {
		n.Annotations[ConsolidationStatusAnnotation] = status
	}
	return n
}

func evictReactor(cs *fake.Clientset, rejectFirst int, evicted *[]string) {
	attempts := 0
	cs.PrependReactor("create", "pods", func(a clienttesting.Action) (bool, runtime.Object, error) {
		if a.GetSubresource() != "eviction" {
			return false, nil, nil
		}
		ev := a.(clienttesting.CreateAction).GetObject().(*policyv1.Eviction)
		attempts++
		if attempts <= rejectFirst {
			return true, nil, apierrors.NewTooManyRequests("pdb", 1)
		}
		*evicted = append(*evicted, ev.Name)
		_ = cs.Tracker().Delete(schema.GroupVersionResource{Version: "v1", Resource: "pods"}, ev.Namespace, ev.Name)
		return true, nil, nil
	})
}

func setupReconciler(objs ...client.Object) *ConsolidationExecutorReconciler {
	s := runtime.NewScheme()
	_ = clientgoscheme.AddToScheme(s)
	var cobjs []client.Object
	var kobjs []runtime.Object
	for _, o := range objs {
		cobjs = append(cobjs, o)
		if obj, ok := o.(runtime.Object); ok {
			kobjs = append(kobjs, obj.DeepCopyObject())
		}
	}
	cs := fake.NewSimpleClientset(kobjs...)
	c := crfake.NewClientBuilder().WithScheme(s).WithObjects(cobjs...).Build()
	d := &actuator.Drainer{Client: cs, PollInterval: time.Millisecond, Timeout: time.Second}
	return &ConsolidationExecutorReconciler{
		Client:       c,
		Clientset:    cs,
		Drainer:      d,
		HMACSecret:   "test-secret",
		MaxEvictions: 5,
		GracePeriod:  nil,
		ObserveOnly:  false,
		Recorder:     record.NewFakeRecorder(10),
	}
}

func TestConsolidationExecutorSkipsNodesWithoutPlan(t *testing.T) {
	r := setupReconciler(readyNode("node-1"))
	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}
}

func TestConsolidationExecutorRejectsInvalidSignature(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	plan.Signature = "invalid-signature"
	n := nodeWithPlan("node-1", plan, "pending")
	r := setupReconciler(n)
	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}
}

func TestConsolidationExecutorCordonsNode(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	n := nodeWithPlan("node-1", plan, "pending")
	other := readyNode("node-2")
	p := pod("web", "node-1", "ReplicaSet")
	p.Spec.Containers[0].Resources.Requests = corev1.ResourceList{
		corev1.ResourceCPU:    resource.MustParse("100m"),
		corev1.ResourceMemory: resource.MustParse("256Mi"),
	}
	r := setupReconciler(n, other, p)

	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}

	// Verify cordon through the Drainer's clientset (the Drainer writes there),
	// and the status annotation through the controller-runtime fake client.
	csNode, err := r.Clientset.CoreV1().Nodes().Get(context.Background(), "node-1", metav1.GetOptions{})
	if err != nil {
		t.Fatal(err)
	}
	if !csNode.Spec.Unschedulable {
		t.Fatal("node not cordoned")
	}

	var got corev1.Node
	if err := r.Get(context.Background(), types.NamespacedName{Name: "node-1"}, &got); err != nil {
		t.Fatal(err)
	}
	if got.Annotations[ConsolidationStatusAnnotation] != "cordoned" {
		t.Fatalf("status not updated: %s", got.Annotations[ConsolidationStatusAnnotation])
	}
}

func TestConsolidationExecutorEvacuatesPods(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	n := nodeWithPlan("node-1", plan, "cordoned")
	other := readyNode("node-2")
	p := pod("web", "node-1", "ReplicaSet")
	r := setupReconciler(n, other, p)
	var evicted []string
	evictReactor(r.Clientset.(*fake.Clientset), 0, &evicted)

	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}
	if len(evicted) != 1 || evicted[0] != "web" {
		t.Fatalf("evicted %v", evicted)
	}

	var got corev1.Node
	if err := r.Get(context.Background(), types.NamespacedName{Name: "node-1"}, &got); err != nil {
		t.Fatal(err)
	}
	if got.Annotations[ConsolidationStatusAnnotation] != "completed" {
		t.Fatalf("status not completed: %s", got.Annotations[ConsolidationStatusAnnotation])
	}
}

func TestConsolidationExecutorRetriesPDB(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	n := nodeWithPlan("node-1", plan, "cordoned")
	other := readyNode("node-2")
	p := pod("web", "node-1", "ReplicaSet")
	r := setupReconciler(n, other, p)
	var evicted []string
	evictReactor(r.Clientset.(*fake.Clientset), 2, &evicted)

	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}
	if len(evicted) != 1 {
		t.Fatalf("expected 1 eviction after retries, got %d", len(evicted))
	}
}

func TestConsolidationExecutorRefusesWithoutCapacity(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	n := nodeWithPlan("node-1", plan, "pending")
	p := pod("web", "node-1", "ReplicaSet")
	r := setupReconciler(n, p)

	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}

	var got corev1.Node
	if err := r.Get(context.Background(), types.NamespacedName{Name: "node-1"}, &got); err != nil {
		t.Fatal(err)
	}
	if got.Spec.Unschedulable {
		t.Fatal("must not cordon the last schedulable node")
	}
	if got.Annotations[ConsolidationStatusAnnotation] != "failed" {
		t.Fatalf("expected failed status, got %s", got.Annotations[ConsolidationStatusAnnotation])
	}
}

func TestConsolidationExecutorBlocksProtectedPods(t *testing.T) {
	for _, tc := range []struct {
		name       string
		makePod    func() *corev1.Pod
		wantReason string
	}{
		{
			name: "PDB annotation",
			makePod: func() *corev1.Pod {
				p := pod("web", "node-1", "ReplicaSet")
				p.Annotations = map[string]string{"cluster-autoscaler.kubernetes.io/safe-to-evict": "false"}
				return p
			},
			wantReason: "PDB",
		},
		{
			name: "StatefulSet without opt-in",
			makePod: func() *corev1.Pod {
				p := pod("web", "node-1", "StatefulSet")
				return p
			},
			wantReason: "StatefulSet",
		},
		{
			name: "PVC without opt-in",
			makePod: func() *corev1.Pod {
				p := pod("web", "node-1", "ReplicaSet")
				p.Spec.Volumes = []corev1.Volume{{Name: "data", VolumeSource: corev1.VolumeSource{PersistentVolumeClaim: &corev1.PersistentVolumeClaimVolumeSource{ClaimName: "data"}}}}
				return p
			},
			wantReason: "storage",
		},
		{
			name: "emptyDir without opt-in",
			makePod: func() *corev1.Pod {
				p := pod("web", "node-1", "ReplicaSet")
				p.Spec.Volumes = []corev1.Volume{{Name: "data", VolumeSource: corev1.VolumeSource{EmptyDir: &corev1.EmptyDirVolumeSource{}}}}
				return p
			},
			wantReason: "storage",
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
			n := nodeWithPlan("node-1", plan, "pending")
			other := readyNode("node-2")
			p := tc.makePod()
			r := setupReconciler(n, other, p)

			_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
			if err != nil {
				t.Fatal(err)
			}

			var got corev1.Node
			if err := r.Get(context.Background(), types.NamespacedName{Name: "node-1"}, &got); err != nil {
				t.Fatal(err)
			}
			if got.Spec.Unschedulable {
				t.Fatal("must not cordon when pods are protected")
			}
			if got.Annotations[ConsolidationStatusAnnotation] != "failed" {
				t.Fatalf("expected failed status, got %s", got.Annotations[ConsolidationStatusAnnotation])
			}
		})
	}
}

func TestConsolidationExecutorObserveOnly(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	n := nodeWithPlan("node-1", plan, "pending")
	other := readyNode("node-2")
	p := pod("web", "node-1", "ReplicaSet")
	r := setupReconciler(n, other, p)
	r.ObserveOnly = true

	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}

	var got corev1.Node
	if err := r.Get(context.Background(), types.NamespacedName{Name: "node-1"}, &got); err != nil {
		t.Fatal(err)
	}
	if got.Spec.Unschedulable {
		t.Fatal("must not cordon in observe-only mode")
	}
}

func TestConsolidationExecutorRollsBackOnFailure(t *testing.T) {
	plan := makeConsolidationPlan("plan-1", "cluster-1", "node-1")
	// Start with failed status
	n := nodeWithPlan("node-1", plan, "failed")
	n.Spec.Unschedulable = true
	r := setupReconciler(n)

	_, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Name: "node-1"}})
	if err != nil {
		t.Fatal(err)
	}

	// Uncordon goes through the Drainer's clientset.
	csNode, err := r.Clientset.CoreV1().Nodes().Get(context.Background(), "node-1", metav1.GetOptions{})
	if err != nil {
		t.Fatal(err)
	}
	if csNode.Spec.Unschedulable {
		t.Fatal("node must be uncordoned on failure handling")
	}
}

func TestConsolidationExecutorVerifiesHMAC(t *testing.T) {
	// Test HMAC verification directly - format matches verifySignature
	plan := ConsolidationPlanData{
		PlanID:            "plan-1",
		ClusterID:         "cluster-1",
		NodesCanDrain:     []string{"node-1"},
		ExecutionStrategy: "empty-only",
		SignedAt:          123456,
	}
	// Create signature using same format as verifySignature
	data := fmt.Sprintf("%s:%s:%v:%s:%d", plan.PlanID, plan.ClusterID, plan.NodesCanDrain, plan.ExecutionStrategy, plan.SignedAt)
	mac := hmac.New(sha256.New, []byte("test-secret"))
	mac.Write([]byte(data))
	plan.Signature = fmt.Sprintf("%x", mac.Sum(nil))

	r := &ConsolidationExecutorReconciler{HMACSecret: "test-secret"}
	if !r.verifySignature(plan) {
		t.Fatal("valid signature rejected")
	}

	plan.Signature = "wrong"
	if r.verifySignature(plan) {
		t.Fatal("invalid signature accepted")
	}
}

// matchesFieldSelector checks if a field selector matches a value
func matchesFieldSelector(selector string, key, value string) bool {
	if selector == "" {
		return true
	}
	return selector == fmt.Sprintf("%s=%s", key, value)
}
