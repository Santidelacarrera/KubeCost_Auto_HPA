// Node consolidation executor.
//
// ConsolidationExecutorReconciler is NOT registered by cmd/main.go: no flag,
// Helm value or Kustomize overlay starts it, so a default install never
// cordons or evicts for consolidation. It is kept, with its tests, as the
// executor for engine-approved "assisted" consolidation plans and must stay
// opt-in if it is ever wired up.
package controller

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"time"

	corev1 "k8s.io/api/core/v1"
	policyv1 "k8s.io/api/policy/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/tools/record"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/log"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/actuator"
	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/engine"
)

// ConsolidationAnnotation marks a node being consolidated.
const ConsolidationAnnotation = "autoscaling.tareline.dev/consolidation-plan"

// ConsolidationStatusAnnotation tracks the execution status.
const ConsolidationStatusAnnotation = "autoscaling.tareline.dev/consolidation-status"

// ConsolidationExecutorReconciler executes approved consolidation plans
// by cordoning and draining candidate nodes via the Eviction API. It never
// deletes Node objects: an evacuated node is left for the cluster autoscaler.
type ConsolidationExecutorReconciler struct {
	client.Client
	Clientset    kubernetes.Interface
	Engine       engine.Evaluator
	Recorder     record.EventRecorder
	Drainer      *actuator.Drainer
	HMACSecret   string
	LeaseTTL     time.Duration
	MaxEvictions int
	GracePeriod  *int64
	ObserveOnly  bool
}

// ConsolidationPlanData represents the plan stored in node annotations.
type ConsolidationPlanData struct {
	PlanID            string   `json:"plan_id"`
	ClusterID         string   `json:"cluster_id"`
	NodesCanDrain     []string `json:"nodes_can_drain"`
	MonthlySavingsUSD float64  `json:"monthly_savings_usd"`
	ExecutionStrategy string   `json:"execution_strategy"`
	Signature         string   `json:"signature"`
	SignedAt          int64    `json:"signed_at"`
}

// NodeSnapshot represents a signed node snapshot for recovery.
type NodeSnapshot struct {
	UID                string                 `json:"uid"`
	Name               string                 `json:"name"`
	Labels             map[string]string      `json:"labels"`
	Annotations        map[string]string      `json:"annotations"`
	SpecUnschedulable  bool                   `json:"spec_unschedulable"`
	SpecTaints         []corev1.Taint         `json:"spec_taints"`
	ReadinessCondition string                 `json:"readiness_condition"`
	Conditions         []corev1.NodeCondition `json:"conditions"`
}

// +kubebuilder:rbac:groups="",resources=nodes,verbs=get;list;watch;patch
// +kubebuilder:rbac:groups="",resources=pods,verbs=get;list;watch
// +kubebuilder:rbac:groups="",resources=pods/eviction,verbs=create
// +kubebuilder:rbac:groups="",resources=events,verbs=create;patch

// Reconcile executes a single step of a consolidation plan.
func (r *ConsolidationExecutorReconciler) Reconcile(ctx context.Context, req ctrl.Request) (ctrl.Result, error) {
	lg := log.FromContext(ctx)
	var node corev1.Node
	if err := r.Get(ctx, req.NamespacedName, &node); err != nil {
		return ctrl.Result{}, client.IgnoreNotFound(err)
	}

	// Check if node has a consolidation plan
	planData, ok := node.Annotations[ConsolidationAnnotation]
	if !ok || planData == "" {
		return ctrl.Result{}, nil
	}

	var plan ConsolidationPlanData
	if err := json.Unmarshal([]byte(planData), &plan); err != nil {
		lg.Error(err, "invalid consolidation plan annotation", "node", node.Name)
		return ctrl.Result{RequeueAfter: 30 * time.Second}, nil
	}

	// Verify HMAC signature
	if !r.verifySignature(plan) {
		lg.Error(nil, "consolidation plan signature verification failed", "node", node.Name)
		r.Recorder.Event(&node, corev1.EventTypeWarning, "ConsolidationSignatureFailed", "plan signature invalid")
		return ctrl.Result{RequeueAfter: 30 * time.Second}, nil
	}

	// Check if this node is in the plan
	found := false
	for _, n := range plan.NodesCanDrain {
		if n == node.Name {
			found = true
			break
		}
	}
	if !found {
		return ctrl.Result{}, nil
	}

	// Check execution status
	status := node.Annotations[ConsolidationStatusAnnotation]
	switch status {
	case "pending":
		return r.executeCordon(ctx, &node, plan)
	case "cordoned":
		return r.executeEvacuation(ctx, &node, plan)
	case "completed":
		return ctrl.Result{}, nil
	case "failed":
		return r.handleFailure(ctx, &node, plan)
	default:
		// Unknown status, requeue
		return ctrl.Result{RequeueAfter: 10 * time.Second}, nil
	}
}

func (r *ConsolidationExecutorReconciler) verifySignature(plan ConsolidationPlanData) bool {
	data := fmt.Sprintf("%s:%s:%v:%s:%d", plan.PlanID, plan.ClusterID, plan.NodesCanDrain, plan.ExecutionStrategy, plan.SignedAt)
	mac := hmac.New(sha256.New, []byte(r.HMACSecret))
	mac.Write([]byte(data))
	expected := fmt.Sprintf("%x", mac.Sum(nil))
	return hmac.Equal([]byte(plan.Signature), []byte(expected))
}

func (r *ConsolidationExecutorReconciler) executeCordon(ctx context.Context, node *corev1.Node, plan ConsolidationPlanData) (ctrl.Result, error) {
	lg := log.FromContext(ctx)

	// Preflight: check capacity
	if err := r.Drainer.CheckCapacity(ctx, node.Name); err != nil {
		lg.Info("refusing to cordon: no capacity", "node", node.Name, "error", err)
		r.Recorder.Event(node, corev1.EventTypeWarning, "ConsolidationNoCapacity", err.Error())
		return r.patchStatus(ctx, node, "failed", fmt.Sprintf("no capacity: %v", err))
	}

	// Preflight: check pods are safe to evict (predrive)
	if err := r.predriveCheck(ctx, node); err != nil {
		lg.Info("predrive check failed", "node", node.Name, "error", err)
		r.Recorder.Event(node, corev1.EventTypeWarning, "ConsolidationPredriveFailed", err.Error())
		return r.patchStatus(ctx, node, "failed", fmt.Sprintf("predrive: %v", err))
	}

	// Check if observe-only mode
	if r.ObserveOnly {
		lg.Info("observe-only: would cordon node", "node", node.Name)
		return ctrl.Result{}, nil
	}

	// Cordon the node
	if err := r.Drainer.Cordon(ctx, node.Name); err != nil {
		lg.Error(err, "failed to cordon node", "node", node.Name)
		return r.patchStatus(ctx, node, "failed", fmt.Sprintf("cordon failed: %v", err))
	}

	lg.Info("node cordoned for consolidation", "node", node.Name)
	r.Recorder.Event(node, corev1.EventTypeNormal, "ConsolidationCordoned", "node cordoned for consolidation")
	return r.patchStatus(ctx, node, "cordoned", "node cordoned, proceeding to evacuation")
}

func (r *ConsolidationExecutorReconciler) predriveCheck(ctx context.Context, node *corev1.Node) error {
	pods, err := r.Clientset.CoreV1().Pods(metav1.NamespaceAll).List(ctx, metav1.ListOptions{
		FieldSelector: "spec.nodeName=" + node.Name,
	})
	if err != nil {
		return fmt.Errorf("list pods: %w", err)
	}

	for _, p := range pods.Items {
		// Skip terminated pods
		if p.Status.Phase == corev1.PodSucceeded || p.Status.Phase == corev1.PodFailed {
			continue
		}
		// Skip mirror pods
		if _, ok := p.Annotations[corev1.MirrorPodAnnotationKey]; ok {
			continue
		}
		// Skip DaemonSets
		if owner := metav1.GetControllerOf(&p); owner != nil && owner.Kind == "DaemonSet" {
			continue
		}

		// Check PDB/safe-to-evict
		if p.Annotations["cluster-autoscaler.kubernetes.io/safe-to-evict"] == "false" ||
			p.Annotations["autoscaling.tareline.dev/safe-to-evict"] == "false" {
			return fmt.Errorf("pod %s/%s is protected by PDB or safe-to-evict=false", p.Namespace, p.Name)
		}

		// Check StatefulSet
		if owner := metav1.GetControllerOf(&p); owner != nil && owner.Kind == "StatefulSet" {
			if p.Annotations["autoscaling.tareline.dev/safe-to-evict"] != "true" {
				return fmt.Errorf("pod %s/%s is owned by StatefulSet without explicit opt-in", p.Namespace, p.Name)
			}
		}

		// Check local storage
		for _, vol := range p.Spec.Volumes {
			if vol.HostPath != nil || vol.EmptyDir != nil || vol.PersistentVolumeClaim != nil {
				if p.Annotations["autoscaling.tareline.dev/safe-to-evict"] != "true" {
					return fmt.Errorf("pod %s/%s uses local/persistent storage without explicit opt-in", p.Namespace, p.Name)
				}
			}
		}
	}
	return nil
}

func (r *ConsolidationExecutorReconciler) executeEvacuation(ctx context.Context, node *corev1.Node, plan ConsolidationPlanData) (ctrl.Result, error) {
	lg := log.FromContext(ctx)

	if r.ObserveOnly {
		lg.Info("observe-only: would evacuate node", "node", node.Name)
		return r.patchStatus(ctx, node, "completed", "observe-only: evacuation simulated")
	}

	// List pods to evict
	pods, err := r.Clientset.CoreV1().Pods(metav1.NamespaceAll).List(ctx, metav1.ListOptions{
		FieldSelector: "spec.nodeName=" + node.Name,
	})
	if err != nil {
		return r.patchStatus(ctx, node, "failed", fmt.Sprintf("list pods: %v", err))
	}

	var toEvict []corev1.Pod
	for _, p := range pods.Items {
		if p.Status.Phase == corev1.PodSucceeded || p.Status.Phase == corev1.PodFailed {
			continue
		}
		if _, ok := p.Annotations[corev1.MirrorPodAnnotationKey]; ok {
			continue
		}
		if owner := metav1.GetControllerOf(&p); owner != nil && owner.Kind == "DaemonSet" {
			continue
		}
		if p.Annotations["cluster-autoscaler.kubernetes.io/safe-to-evict"] == "false" ||
			p.Annotations["autoscaling.tareline.dev/safe-to-evict"] == "false" {
			continue // already checked in predrive
		}
		toEvict = append(toEvict, p)
	}

	// Check eviction limit
	if len(toEvict) > r.MaxEvictions {
		return r.patchStatus(ctx, node, "failed", fmt.Sprintf("too many pods to evict (%d > %d)", len(toEvict), r.MaxEvictions))
	}

	// Evict pods with PDB retry
	timeout := r.Drainer.Timeout
	if timeout <= 0 {
		timeout = 5 * time.Minute
	}
	poll := r.Drainer.PollInterval
	if poll <= 0 {
		poll = 2 * time.Second
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()

	pending := toEvict
	for len(pending) > 0 {
		var retry []corev1.Pod
		for _, p := range pending {
			grace := r.GracePeriod
			if grace == nil {
				g := int64(30)
				grace = &g
			}
			err := r.Clientset.CoreV1().Pods(p.Namespace).EvictV1(ctx, &policyv1.Eviction{
				ObjectMeta:    metav1.ObjectMeta{Name: p.Name, Namespace: p.Namespace},
				DeleteOptions: &metav1.DeleteOptions{GracePeriodSeconds: grace, Preconditions: &metav1.Preconditions{UID: &p.UID}},
			})
			switch {
			case err == nil, apierrors.IsNotFound(err):
			case apierrors.IsTooManyRequests(err):
				retry = append(retry, p)
			default:
				return r.patchStatus(ctx, node, "failed", fmt.Sprintf("evict %s/%s: %v", p.Namespace, p.Name, err))
			}
		}
		pending = retry
		if len(pending) == 0 {
			break
		}
		select {
		case <-ctx.Done():
			return r.patchStatus(ctx, node, "failed", fmt.Sprintf("eviction timed out with %d pods blocked by PDB", len(pending)))
		case <-time.After(poll):
		}
	}

	// Wait for pods to be gone
	for _, p := range toEvict {
		for {
			cur, err := r.Clientset.CoreV1().Pods(p.Namespace).Get(ctx, p.Name, metav1.GetOptions{})
			if apierrors.IsNotFound(err) || (err == nil && cur.UID != p.UID) {
				break
			}
			if err != nil {
				return r.patchStatus(ctx, node, "failed", fmt.Sprintf("wait for %s/%s: %v", p.Namespace, p.Name, err))
			}
			select {
			case <-ctx.Done():
				return r.patchStatus(ctx, node, "failed", fmt.Sprintf("timed out waiting for %s/%s", p.Namespace, p.Name))
			case <-time.After(2 * time.Second):
			}
		}
	}

	lg.Info("node evacuated successfully", "node", node.Name)
	r.Recorder.Event(node, corev1.EventTypeNormal, "ConsolidationCompleted", "node evacuated, releasing to cluster autoscaler")
	return r.patchStatus(ctx, node, "completed", "node evacuated successfully")
}

func (r *ConsolidationExecutorReconciler) handleFailure(ctx context.Context, node *corev1.Node, plan ConsolidationPlanData) (ctrl.Result, error) {
	// Uncordon on failure to restore capacity
	if err := r.Drainer.Uncordon(ctx, node.Name); err != nil {
		return ctrl.Result{RequeueAfter: 10 * time.Second}, fmt.Errorf("uncordon failed: %w", err)
	}
	return ctrl.Result{}, nil
}

func (r *ConsolidationExecutorReconciler) patchStatus(ctx context.Context, node *corev1.Node, status, message string) (ctrl.Result, error) {
	patch := client.MergeFrom(node.DeepCopy())
	if node.Annotations == nil {
		node.Annotations = map[string]string{}
	}
	node.Annotations[ConsolidationStatusAnnotation] = status
	node.Annotations["autoscaling.tareline.dev/consolidation-message"] = message
	if err := r.Patch(ctx, node, patch); err != nil {
		return ctrl.Result{}, err
	}
	return ctrl.Result{RequeueAfter: 10 * time.Second}, nil
}

// SetupWithManager registers the controller.
func (r *ConsolidationExecutorReconciler) SetupWithManager(mgr ctrl.Manager) error {
	return ctrl.NewControllerManagedBy(mgr).
		For(&corev1.Node{}).
		Named("consolidation-executor").
		Complete(r)
}
