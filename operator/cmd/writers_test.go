package main

import (
	"testing"
	"time"

	"github.com/santidelacarrera/kubecost_auto_hpa/operator/internal/license"
)

func TestObserveOnlyTurnsEveryWriterOff(t *testing.T) {
	m := resolveWriters(true, true, licenseState{})
	if !m.AutoscalersObserveOnly || !m.WebhookObserve || m.SpotDrain {
		t.Fatalf("observe-only must force every writer off, Spot drain included: %+v", m)
	}
	if len(m.Reasons) == 0 {
		t.Fatal("dropping a requested Spot drain must be logged")
	}
}

func TestSpotDrainIsOffUnlessRequested(t *testing.T) {
	if m := resolveWriters(false, false, licenseState{}); m.SpotDrain || m.AutoscalersObserveOnly {
		t.Fatalf("%+v", m)
	}
	if m := resolveWriters(false, true, licenseState{}); !m.SpotDrain {
		t.Fatalf("an explicit --enable-spot-drain without observe-only starts the drain: %+v", m)
	}
}

// Licence enforcement: below enterprise every change needs a human approval, and the autoscalers and the Spot drain
// have none. Without enforcement the licence changes nothing.
func TestLicenceGatesWritersWithoutApproval(t *testing.T) {
	file, pub := writeLicense(t, license.Professional, 0, licNow.Add(24*time.Hour))
	pro := resolveLicense(file, pub, true, writing, fiveNodes, licNow)
	m := resolveWriters(pro.Effective.ObserveOnly, true, pro)
	if !m.AutoscalersObserveOnly || m.SpotDrain || !m.WebhookObserve || len(m.Reasons) == 0 {
		t.Fatalf("professional: %+v", m)
	}
	if pro.Effective.ObserveOnly || !pro.Effective.Applier {
		t.Fatalf("professional still runs the applier with approvals: %+v", pro.Effective)
	}

	file, pub = writeLicense(t, license.Enterprise, 0, licNow.Add(24*time.Hour))
	ent := resolveLicense(file, pub, true, writing, fiveNodes, licNow)
	if m := resolveWriters(ent.Effective.ObserveOnly, true, ent); m.AutoscalersObserveOnly || !m.SpotDrain {
		t.Fatalf("enterprise restricts nothing: %+v", m)
	}

	notEnforced := resolveLicense(file, pub, false, writing, fiveNodes, licNow)
	if m := resolveWriters(false, true, notEnforced); m.AutoscalersObserveOnly || !m.SpotDrain {
		t.Fatalf("without --enforce-license the licence is only reported: %+v", m)
	}

	starter := resolveLicense("", "", true, writing, fiveNodes, licNow)
	if m := resolveWriters(starter.Effective.ObserveOnly, true, starter); !m.AutoscalersObserveOnly || m.SpotDrain {
		t.Fatalf("no licence under enforcement is observe-only: %+v", m)
	}
}
