package execute

// Fake clientset only (see execute_test.go). These cover findings of the 2026-12-14 audit of the rightsizing path.

import (
	"context"
	"math"
	"strings"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/recommend"
)

// podWith is a pod that runs the given CPU / memory requests (as the pods of one template revision do).
func podWith(name string, cpu, mem string, restarts int32, oom bool) *corev1.Pod {
	p := pod(name, true, restarts, oom)
	p.Spec.Containers = []corev1.Container{{Name: "app", Resources: corev1.ResourceRequirements{
		Requests: corev1.ResourceList{corev1.ResourceCPU: resource.MustParse(cpu), corev1.ResourceMemory: resource.MustParse(mem)}}}}
	return p
}

// An old pod that was OOM-killed BEFORE the change (often the reason for a memory increase) must not roll the change back while the
// rollout is still replacing it; an OOM kill of a pod of the NEW template during the rollout still must.
func TestOldPodsHistoryDoesNotRollBackDuringTheRollout(t *testing.T) {
	d := dep()
	d.Status.UpdatedReplicas = 0 // the rollout has not finished: old pods are still there
	e := newEnv(d, podWith("old", "2", "2Gi", 3, true))
	var polls int
	e.ex.Sleep = func(dur time.Duration) {
		e.clk.sleep(dur)
		polls++
		if polls == 3 { // the rollout finishes: the old pod is gone, a healthy new one runs
			_ = e.kc.CoreV1().Pods("shop").Delete(context.Background(), "old", metav1.DeleteOptions{})
			_, _ = e.kc.CoreV1().Pods("shop").Create(context.Background(), podWith("new", "1", "1Gi", 0, false), metav1.CreateOptions{})
			cur, _ := e.kc.AppsV1().Deployments("shop").Get(context.Background(), "api", metav1.GetOptions{})
			cur.Status.UpdatedReplicas = 2
			_, _ = e.kc.AppsV1().Deployments("shop").UpdateStatus(context.Background(), cur, metav1.UpdateOptions{})
		}
	}
	res, v, err := e.ex.ApplyWatchRollback(context.Background(), rec(), pol(), Thresholds{ObserveFor: time.Minute, Poll: 10 * time.Second})
	if err != nil || !res.Applied || !v.Healthy {
		t.Fatalf("the old pod's OOM kill rolled the change back: %v %+v %+v", err, res, v)
	}

	d = dep()
	d.Status.UpdatedReplicas = 0
	e = newEnv(d, podWith("old", "2", "2Gi", 0, false), podWith("new", "1", "1Gi", 1, true))
	_, v, err = e.ex.ApplyWatchRollback(context.Background(), rec(), pol(), Thresholds{ObserveFor: time.Minute, Poll: 10 * time.Second})
	// this fake rollout never completes, so the rollback reports the restored values without a finished rollout
	if (err != nil && !strings.Contains(err.Error(), "restored values are in place")) || v.Healthy || !strings.Contains(strings.Join(v.Reasons, " "), "OOMKilled") {
		t.Fatalf("an OOM kill of a NEW pod during the rollout must roll back: %v %+v", err, v)
	}
	if cpuReq(e.container(t)) != "2" {
		t.Fatal("not restored")
	}
}

func TestRunsTemplateComparesOnlyTheRequestsTheTemplateSets(t *testing.T) {
	tmpl := dep().Spec.Template // requests cpu 2, memory 2Gi
	if !runsTemplate(*podWith("p", "2", "2Gi", 0, false), &tmpl) {
		t.Fatal("a pod of this template was not recognised")
	}
	if runsTemplate(*podWith("p", "1", "2Gi", 0, false), &tmpl) {
		t.Fatal("a pod of another template was recognised")
	}
	delete(tmpl.Spec.Containers[0].Resources.Requests, corev1.ResourceMemory) // e.g. a LimitRange default fills it on the pod
	if !runsTemplate(*podWith("p", "2", "512Mi", 0, false), &tmpl) {
		t.Fatal("a request the template does not set must not count")
	}
	if runsTemplate(corev1.Pod{}, &tmpl) {
		t.Fatal("a pod without the template's container was recognised")
	}
}

func TestValuesThatCannotBeAQuantityAreNeverWritten(t *testing.T) {
	for name, mut := range map[string]func(*corev1.Container) error{
		"huge cpu":     func(c *corev1.Container) error { r := rec(); r.CPU.Recommended = 1e30; return applyRec(c, r) },
		"negative mem": func(c *corev1.Container) error { r := rec(); r.Memory.Recommended = -1; return applyRec(c, r) },
		"NaN cpu":      func(c *corev1.Container) error { r := rec(); r.CPU.Recommended = math.NaN(); return applyRec(c, r) },
		"Inf limit":    func(c *corev1.Container) error { r := rec(); r.Memory.Limit = math.Inf(1); return applyRec(c, r) },
	} {
		c := dep().Spec.Template.Spec.Containers[0]
		before := c.Resources.Requests.Cpu().String() + c.Resources.Requests.Memory().String()
		if err := mut(&c); err == nil {
			t.Errorf("%s: written", name)
		}
		if after := c.Resources.Requests.Cpu().String() + c.Resources.Requests.Memory().String(); after != before {
			t.Errorf("%s: the container was modified before the refusal: %s -> %s", name, before, after)
		}
	}
	// the policy refuses them first on the normal path
	e := newEnv(dep())
	r := rec()
	r.CPU.Recommended = -1
	res, err := e.ex.Apply(context.Background(), r, pol(), true)
	if err != nil || res.Applied || countWrites(e.kc) != 0 {
		t.Fatalf("%v %+v", err, res)
	}
}

func TestARequestAboveTheKeptLimitIsRefusedBeforeTheWrite(t *testing.T) {
	e := newEnv(dep()) // live cpu limit 4
	r := rec()
	r.CPU = recommend.ResourceResult{Action: recommend.Increase, Current: 2, Recommended: 6} // Limit 0: the record keeps the live limit
	res, err := e.ex.Apply(context.Background(), r, pol(), true)
	if err != nil || res.Applied || !strings.Contains(strings.Join(res.Decision.Reasons, " "), "above the live limit") || countWrites(e.kc) != 0 {
		t.Fatalf("%v %+v", err, res.Decision)
	}
}

func TestRollbackAuditShowsWhatItReplacedAndWhatItRestored(t *testing.T) {
	e := newEnv(dep(), pod("p1", true, 0, false))
	if res, err := e.ex.Apply(context.Background(), rec(), pol(), true); err != nil || !res.Applied {
		t.Fatalf("%v %+v", err, res)
	}
	// someone edits the request after the change; the rollback overwrites it and the audit must show both values
	d, _ := e.kc.AppsV1().Deployments("shop").Get(context.Background(), "api", metav1.GetOptions{})
	d.Spec.Template.Spec.Containers[0].Resources.Requests[corev1.ResourceCPU] = resource.MustParse("1500m")
	_, _ = e.kc.AppsV1().Deployments("shop").Update(context.Background(), d, metav1.UpdateOptions{})
	if err := e.ex.Rollback(context.Background(), "Deployment", "shop", "api", []string{"manual"}, 0); err != nil {
		t.Fatal(err)
	}
	ev := e.aud.Events[len(e.aud.Events)-1]
	if ev.Type != "rolled_back" {
		t.Fatalf("%+v", ev)
	}
	replaced, _ := ev.Details["replaced"].(map[string]ContainerResources)
	restored, _ := ev.Details["restored"].(map[string]ContainerResources)
	if replaced["app"].CPURequest != "1500m" || restored["app"].CPURequest != "2" {
		t.Fatalf("replaced %+v restored %+v", replaced, restored)
	}
}
