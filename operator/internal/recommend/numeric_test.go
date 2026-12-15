package recommend

import (
	"encoding/json"
	"math"
	"strings"
	"testing"
)

// NaN passes every range comparison, so a NaN setting (a flag accepts "NaN") was accepted and produced a NaN target that the
// JSON encoder then refused to write: the run failed at the very end with an unrelated-looking error.
func TestConfigRejectsNonFiniteAndNegativeSettings(t *testing.T) {
	for name, mut := range map[string]func(*Config){
		"NaN cpu headroom":     func(c *Config) { c.CPUHeadroom = math.NaN() },
		"Inf mem headroom":     func(c *Config) { c.MemHeadroom = math.Inf(1) },
		"NaN cpu percentile":   func(c *Config) { c.CPUPercentile = math.NaN() },
		"NaN tolerance":        func(c *Config) { c.Tolerance = math.NaN() },
		"Inf max cpu":          func(c *Config) { c.MaxCPU = math.Inf(1) },
		"NaN price":            func(c *Config) { c.CPUPricePerCoreHour = math.NaN() },
		"negative min memory":  func(c *Config) { c.MinMem = -1 },
		"NaN decrease cap":     func(c *Config) { c.MaxDecreaseFraction = math.NaN() },
		"NaN throttle veto":    func(c *Config) { c.ThrottleVeto = math.NaN() },
		"Inf memory min bound": func(c *Config) { c.MinMem = math.Inf(1) },
	} {
		c := cfg()
		mut(&c)
		if err := c.Validate(); err == nil {
			t.Errorf("%s: accepted", name)
		}
		if _, err := Recommend(good(), c); err == nil {
			t.Errorf("%s: Recommend accepted it", name)
		}
	}
}

func TestNonFiniteCurrentValuesAbstainAndTheRecordStaysEncodable(t *testing.T) {
	in := good()
	in.Current.MemLimit = math.NaN()
	in.Current.CPURequest = math.Inf(1)
	r := mustRec(t, in, cfg())
	if !r.Abstained || !strings.Contains(strings.Join(r.CPU.Reasons, " "), "not finite") {
		t.Fatalf("%+v", r)
	}
	if _, err := json.Marshal(r); err != nil {
		t.Fatalf("the abstention cannot be written: %v", err)
	}
}

func TestBacktestRejectsNaNTargetAndBadSettings(t *testing.T) {
	tr, te := series(400, 1), series(200, 1)
	if _, err := Backtest(tr, te, DefaultGrid(), math.NaN(), 100); err == nil {
		t.Error("NaN target accepted")
	}
	for _, s := range []Setting{{Percentile: math.NaN()}, {Percentile: 0.9, Headroom: math.NaN()}, {Percentile: 0.9, Headroom: math.Inf(1)}} {
		if _, err := Backtest(tr, te, []Setting{s}, 0.01, 100); err == nil {
			t.Errorf("setting %+v accepted", s)
		}
	}
}
