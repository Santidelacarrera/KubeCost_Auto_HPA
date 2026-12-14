package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"strings"
	"testing"

	appsv1 "k8s.io/api/apps/v1"
	authv1 "k8s.io/api/authentication/v1"
	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime"
	k8sfake "k8s.io/client-go/kubernetes/fake"
	ktesting "k8s.io/client-go/testing"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/execute"
	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/recommend"
)

var allCommands = []string{"plan", "publish", "approve", "apply", "rollback", "propose", "report", "backtest", "nodes", "cost",
	"reconcile", "survey", "fleet", "render", "license", "keygen", "audit-verify"}

// Every subcommand answers --help with exit 0 (it used to print "error: flag: help requested" and exit 1), and refuses to run
// without its required arguments with exit 1 and a message, before contacting any cluster.
func TestEveryCommandHasHelpAndFailsCleanlyWithoutArguments(t *testing.T) {
	t.Setenv("PROMETHEUS_URL", "")
	for _, c := range allCommands {
		var out, errb bytes.Buffer
		if code := run([]string{c, "--help"}, &out, &errb); code != 0 {
			t.Errorf("%s --help: exit %d, stderr %q", c, code, errb.String())
		}
		if strings.Contains(errb.String(), "error:") {
			t.Errorf("%s --help printed an error: %q", c, errb.String())
		}
		out.Reset()
		errb.Reset()
		if code := run([]string{c}, &out, &errb); code != 1 || !strings.HasPrefix(errb.String(), "error: ") {
			t.Errorf("%s without arguments: exit %d, stderr %q", c, code, errb.String())
		}
		if out.Len() != 0 {
			t.Errorf("%s without arguments wrote to stdout: %q", c, out.String())
		}
	}
	var out, errb bytes.Buffer
	if code := run(nil, &out, &errb); code != 2 || !strings.Contains(errb.String(), "usage:") {
		t.Errorf("no command: %d %q", code, errb.String())
	}
	errb.Reset()
	if code := run([]string{"bogus"}, &out, &errb); code != 2 || !strings.Contains(errb.String(), `unknown command "bogus"`) {
		t.Errorf("unknown command: %d %q", code, errb.String())
	}
	for _, h := range []string{"help", "-h", "--help"} {
		out.Reset()
		if code := run([]string{h}, &out, io.Discard); code != 0 || !strings.Contains(out.String(), "usage:") {
			t.Errorf("%s: %d %q", h, code, out.String())
		}
	}
}

func TestBacktestGuardsItsArguments(t *testing.T) {
	base := []string{"--prometheus-url", "http://127.0.0.1:1", "--namespace", "shop", "--workload", "api"}
	for name, extra := range map[string][]string{
		"several containers": {"--container", "app,proxy"},
		"target above 1":     {"--container", "app", "--target-exceed", "1.5"},
		"negative target":    {"--container", "app", "--target-exceed", "-0.1"},
		"NaN target":         {"--container", "app", "--target-exceed", "NaN"},
		"no samples":         {"--container", "app", "--min-samples", "0"},
		"holdout too long":   {"--container", "app", "--window", "24h", "--holdout", "48h"},
	} {
		err := backtestCmd(append(append([]string{}, base...), extra...), io.Discard)
		if err == nil || strings.Contains(err.Error(), "unreachable") {
			t.Errorf("%s: want an argument error before any query, got %v", name, err)
		}
	}
}

func TestSurveyUsesTheGivenKubeconfig(t *testing.T) {
	// before the fix the targets were listed through the default kubeconfig whatever --kubeconfig said
	err := surveyCmd([]string{"--kubeconfig", "/nonexistent/survey-kubeconfig", "--context", "x", "--namespace", "shop"}, io.Discard)
	if err == nil || !strings.Contains(err.Error(), "survey-kubeconfig") {
		t.Fatalf("want an error naming the given kubeconfig, got %v", err)
	}
}

func approveEnv(t *testing.T) (*execute.Executor, func() *unstructured.Unstructured) {
	t.Helper()
	two := int32(2)
	d := &appsv1.Deployment{ObjectMeta: metav1.ObjectMeta{Name: "Api", Namespace: "shop"}, Spec: appsv1.DeploymentSpec{Replicas: &two,
		Selector: &metav1.LabelSelector{MatchLabels: map[string]string{"a": "b"}},
		Template: corev1.PodTemplateSpec{Spec: corev1.PodSpec{Containers: []corev1.Container{{Name: "app", Resources: corev1.ResourceRequirements{
			Requests: corev1.ResourceList{corev1.ResourceCPU: resource.MustParse("2"), corev1.ResourceMemory: resource.MustParse("1Gi")}}}}}}}}
	kc := k8sfake.NewSimpleClientset(d)
	kc.PrependReactor("create", "selfsubjectreviews", func(ktesting.Action) (bool, runtime.Object, error) {
		return true, &authv1.SelfSubjectReview{Status: authv1.SelfSubjectReviewStatus{UserInfo: authv1.UserInfo{Username: "bob@example.com"}}}, nil
	})
	dyn := newDyn()
	ex := &execute.Executor{KC: kc, Dyn: dyn}
	return ex, func() *unstructured.Unstructured {
		o, _ := dyn.Resource(wrecGVR).Namespace("shop").Get(context.Background(), "api-rec-1", metav1.GetOptions{})
		return o
	}
}

// The approver reviews a record file and approves its ID. If the published object holds other numbers under the same ID, the approval
// must not go through: otherwise a publisher could show one record and have the operator apply another.
func TestApproveRefusesWhenThePublishedRecordDiffersFromTheReviewedFile(t *testing.T) {
	ex, get := approveEnv(t)
	published := recFor()
	published.CPU.Recommended = 0.25 // a bigger cut than the file the approver reads
	if _, err := publishRecommendation(context.Background(), ex.Dyn, published, "", "alice@example.com"); err != nil {
		t.Fatal(err)
	}
	if _, err := approveRecommendation(context.Background(), ex, recFor()); err == nil || !strings.Contains(err.Error(), "differs") {
		t.Fatalf("want a refusal, got %v", err)
	}
	if _, found, _ := unstructured.NestedMap(get().Object, "status", "approval"); found {
		t.Fatal("an approval was written")
	}
	// the record that was really published is approvable
	if who, err := approveRecommendation(context.Background(), ex, published); err != nil || who != "bob@example.com" {
		t.Fatalf("%v %q", err, who)
	}
}

func TestPublishingAgainIsIdempotentOnlyForTheSameRecord(t *testing.T) {
	dyn := newDyn()
	if _, err := publishRecommendation(context.Background(), dyn, recFor(), "", "alice@example.com"); err != nil {
		t.Fatal(err)
	}
	other := recFor()
	other.CPU.Recommended = 0.5
	if _, err := publishRecommendation(context.Background(), dyn, other, "", "alice@example.com"); err == nil || !strings.Contains(err.Error(), "different content") {
		t.Fatalf("a different record under the same name was reported as published: %v", err)
	}
	o, _ := dyn.Resource(wrecGVR).Namespace("shop").Get(context.Background(), "api-rec-1", metav1.GetOptions{})
	raw, _, _ := unstructured.NestedString(o.Object, "spec", "record")
	var kept recommend.Recommendation
	if err := json.Unmarshal([]byte(raw), &kept); err != nil || kept.CPU.Recommended != 1 {
		t.Fatalf("the published record changed: %v %+v", err, kept.CPU)
	}
}

// A combined record whose primary container is unchanged but a sidecar changes is a change: approve accepted it, publish refused it.
func TestPublishAcceptsACombinedRecordWhoseChangeIsInASidecar(t *testing.T) {
	r := recFor()
	r.CPU.Action, r.CPU.Recommended = recommend.NoChange, r.CPU.Current
	r.Additional = []recommend.ContainerResult{{Container: "proxy", Confidence: recommend.ConfMed,
		CPU:    recommend.ResourceResult{Action: recommend.Decrease, Current: 1, Recommended: 0.5},
		Memory: recommend.ResourceResult{Action: recommend.NoChange, Current: 1 << 28, Recommended: 1 << 28}}}
	if _, err := publishRecommendation(context.Background(), newDyn(), r, "", "alice@example.com"); err != nil {
		t.Fatalf("%v", err)
	}
}
