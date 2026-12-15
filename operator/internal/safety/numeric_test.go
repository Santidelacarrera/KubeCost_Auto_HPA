package safety

import (
	"math"
	"testing"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/recommend"
)

// A record is a file anyone can edit. NaN passes every comparison, so without an explicit check a NaN, an infinite, a zero or a
// negative value would sail through the change-fraction and bound checks. Increases from an unset request (Current 0) skip the
// change-fraction check, which is where a bad value hurt most.
func TestNonFiniteOrNonPositiveValuesAreDenied(t *testing.T) {
	cases := map[string]func(*recommend.Recommendation){
		"NaN recommended":  func(r *recommend.Recommendation) { r.CPU.Recommended = math.NaN() },
		"+Inf recommended": func(r *recommend.Recommendation) { r.CPU.Recommended = math.Inf(1) },
		"zero recommended": func(r *recommend.Recommendation) { r.CPU.Recommended = 0 },
		"negative from unset": func(r *recommend.Recommendation) {
			r.CPU = recommend.ResourceResult{Action: recommend.Increase, Recommended: -5}
		},
		"NaN from unset": func(r *recommend.Recommendation) {
			r.CPU = recommend.ResourceResult{Action: recommend.Increase, Recommended: math.NaN()}
		},
		"NaN current":      func(r *recommend.Recommendation) { r.CPU.Current = math.NaN() },
		"negative current": func(r *recommend.Recommendation) { r.CPU.Current = -2 },
		"NaN limit":        func(r *recommend.Recommendation) { r.CPU.Limit = math.NaN() },
		"negative memory limit": func(r *recommend.Recommendation) {
			r.Memory = recommend.ResourceResult{Action: recommend.Increase, Current: 1 << 30, Recommended: 1.2 * (1 << 30), Limit: -1}
		},
		"NaN in other container": nil,
	}
	for name, mut := range cases {
		r := rec()
		if mut != nil {
			mut(&r)
		} else {
			r.Additional = []recommend.ContainerResult{{Container: "proxy", Confidence: recommend.ConfHigh,
				CPU:    recommend.ResourceResult{Action: recommend.Decrease, Current: 1, Recommended: math.NaN()},
				Memory: recommend.ResourceResult{Action: recommend.NoChange}}}
		}
		mustDeny(t, name, eval(allow(), r, facts()), "number")
	}
	// a sound increase from an unset request is still allowed
	r := rec()
	r.CPU = recommend.ResourceResult{Action: recommend.Increase, Recommended: 0.25}
	if d := eval(allow(), r, facts()); !d.Allowed {
		t.Fatalf("%+v", d)
	}
}
