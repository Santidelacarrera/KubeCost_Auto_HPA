package main

// writerModes is what each writer of the operator may do once the flags and the licence are resolved.
type writerModes struct {
	// AutoscalersObserveOnly: KubeCostAutoscaler and KubeCostHPA compute and report decisions but write nothing.
	AutoscalersObserveOnly bool
	// WebhookObserve: the Pod admission webhook never mutates.
	WebhookObserve bool
	// SpotDrain: the Spot interruption drain controller is started.
	SpotDrain bool
	// Reasons explains every restriction added here, for the log.
	Reasons []string
}

// resolveWriters applies observe-only and the licence to every writer that acts without a per-change human approval.
// observeOnly is the effective value (after licence enforcement). Under an enforced licence below enterprise
// (ForceApproval) every change needs a human approval; the autoscaling resources and the Spot drain have no approval
// step, so they report what they would do and write nothing. Nothing here can turn a writer on.
func resolveWriters(observeOnly, spotDrain bool, lic licenseState) writerModes {
	m := writerModes{AutoscalersObserveOnly: observeOnly, WebhookObserve: observeOnly, SpotDrain: spotDrain && !observeOnly}
	if observeOnly && spotDrain {
		m.Reasons = append(m.Reasons, "observe-only: the Spot drain (--enable-spot-drain) is not started")
	}
	if lic.Enforced && lic.Effective.ForceApproval && !observeOnly {
		m.AutoscalersObserveOnly, m.WebhookObserve = true, true
		m.Reasons = append(m.Reasons, "the "+string(lic.Effective.Tier)+" tier does not license changes without a human approval: "+
			"KubeCostAutoscaler and KubeCostHPA report decisions without writing")
		if m.SpotDrain {
			m.SpotDrain = false
			m.Reasons = append(m.Reasons, "the "+string(lic.Effective.Tier)+" tier does not license changes without a human approval: the Spot drain is not started")
		}
	}
	return m
}
