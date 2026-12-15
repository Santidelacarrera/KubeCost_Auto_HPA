# Documentation

Start with [STATUS.md](STATUS.md): it says, per feature, what is verified, experimental or only documented. Where another
document disagrees with it, STATUS.md is right. Some documents are written in Spanish; the language column says so.

## Getting started

| Document | What it covers | Language |
|---|---|---|
| [../README.md](../README.md) | Overview, quickstart, modes, maturity | EN ([ES](../README.es.md)) |
| [STATUS.md](STATUS.md) | Feature status and maturity | EN |
| [INSTALL.md](INSTALL.md) | Helm and kubectl installation, GKE and AKS settings, upgrade, safe uninstall | EN |
| [CONFIGURATION.md](CONFIGURATION.md) | The three operating modes, chart values, operator flags, the policy file | EN |
| [PILOT.md](PILOT.md) | A supervised pilot: steps and exit criteria | EN |
| [../examples/README.md](../examples/README.md) | Example custom resources | EN |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | What it does not do, and the operational risks | EN |

## Operating

| Document | What it covers | Language |
|---|---|---|
| [OPERATIONS.md](OPERATIONS.md) | Day-2 operation, alerts, failure behaviour | EN |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Common failures | EN |
| [OBSERVABILITY.md](OBSERVABILITY.md) | Metrics, dashboards, proposed SLOs | EN |
| [UPGRADE.md](UPGRADE.md) | Versioning, supported versions, CRD compatibility, migrations | EN |
| [ROLLBACK.md](ROLLBACK.md) | Rolling back a change, a recommendation, the chart | EN |
| [GKE.md](GKE.md), [AKS.md](AKS.md) | What was validated on each provider, required permissions, what is pending | EN |
| [GITOPS.md](GITOPS.md) | Argo CD and Flux | EN |
| [CLOUD_VALIDATION.md](CLOUD_VALIDATION.md) | Runbook for validating on managed clusters and with real billing | EN |
| [SUPPORT.md](SUPPORT.md) | Supported versions, incident handling, recovery | EN |

## Reference

| Document | What it covers | Language |
|---|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, data flow, execution flow, what was deliberately not built | EN |
| [RECOMMENDER.md](RECOMMENDER.md) | The rightsizing algorithm, trend forecast, spikes, backtest | EN |
| [KUBECOST_AUTOSCALER.md](KUBECOST_AUTOSCALER.md) | `KubeCostAutoscaler`: cost-aware replica scaling | EN |
| [CRD.md](CRD.md) | Custom resources (`KubeCostAutoscaler`, `KubeCostHPA`, `WorkloadRecommendation`) | EN |
| [API.md](API.md) | CLI, engine HTTP API | EN |
| [SAFETY.md](SAFETY.md) | Policy, approvals, signed approvals, audit, rollback conditions | EN |
| [NODES.md](NODES.md) | Node analysis, what GKE and AKS do, what this product never does | EN |
| [FINOPS.md](FINOPS.md), [COST.md](COST.md) | Cost model, savings levels, billing exports, reconciliation | EN |
| [COMPATIBILITY.md](COMPATIBILITY.md) | Versions that were actually run | EN |
| [LICENSE_KEYS.md](LICENSE_KEYS.md) | Signed licence files and opt-in enforcement | EN |
| [DEMAND_SIGNALS.md](DEMAND_SIGNALS.md) | Analysis of request-rate and custom demand signals (not implemented) | EN |
| [adr/](adr/) | Architecture decision records | EN |

## Security

| Document | What it covers | Language |
|---|---|---|
| [../SECURITY.md](../SECURITY.md) | Reporting a vulnerability | EN |
| [RBAC.md](RBAC.md) | Every permission and why | EN |
| [THREAT_MODEL.md](THREAT_MODEL.md) | Threats, controls, residual risks | EN |
| [ENGINE_SECURITY.md](ENGINE_SECURITY.md) | Engine API authentication, tenant isolation, rate limits, headers, TLS | EN |
| [SUPPLY_CHAIN.md](SUPPLY_CHAIN.md) | SBOM, scanning, signing, with their real state | EN |
| [SECURITY_READINESS.md](SECURITY_READINESS.md) | Security fixes and external-readiness notes (not a pentest or certification) | ES |

## Project

| Document | What it covers | Language |
|---|---|---|
| [ROADMAP.md](ROADMAP.md) | Prioritised backlog | EN |
| [RELEASING.md](RELEASING.md), [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md), [../CHANGELOG.md](../CHANGELOG.md) | Release procedure, Release Candidate gate, history | EN, ES, EN |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | Checks to run before a pull request | EN |
| [LICENSING.md](LICENSING.md) | Open-source licence review | EN |
| [LAB.md](LAB.md), [reports/](reports/) | Every real-cluster run with its evidence file; dated review reports | EN, mostly ES |
| [ENGINEERING_REPORT.md](ENGINEERING_REPORT.md) | Validation, security and release-preparation findings | EN |
| [BENCHMARKING.md](BENCHMARKING.md), [BENCHMARK_PROCEDURE.md](BENCHMARK_PROCEDURE.md), [BENCHMARKS.md](BENCHMARKS.md) | Benchmark method and harness; procedure for a real run (not yet run); a simulated comparison | EN |
| [COMPETITIVE.md](COMPETITIVE.md) | Sourced paraphrase of other products' public pages; no comparison testing | EN |
| [MVP.md](MVP.md) | What an MVP is for this product, what is done, what is left | EN |
| [INFRASTRUCTURE_VALIDATION.md](INFRASTRUCTURE_VALIDATION.md) | Local and infrastructure validation record | ES |

### Enterprise API preview

The Python control-plane extension has its own status and evidence; its validation scope is separate from the operator's.

| Document | What it covers | Language |
|---|---|---|
| [STATUS_ENTERPRISE_API.md](STATUS_ENTERPRISE_API.md) | Technical status of the enterprise API | ES |
| [MVP_ENTERPRISE_API.md](MVP_ENTERPRISE_API.md), [ROADMAP_ENTERPRISE_API.md](ROADMAP_ENTERPRISE_API.md) | Verifiable MVP scope; gap-based roadmap | ES |
| [FOLLOWUP_IMPLEMENTATION.md](FOLLOWUP_IMPLEMENTATION.md), [MAINTENANCE_IMPLEMENTATION.md](MAINTENANCE_IMPLEMENTATION.md) | PostgreSQL persistence, API users, licences, retention, alerts | ES |
| [LOCAL_COMPLETION_V3.md](LOCAL_COMPLETION_V3.md), [ENTERPRISE_COMPLETION_REPORT.md](ENTERPRISE_COMPLETION_REPORT.md) | Work records of the enterprise branches | EN, ES |

## Commercial (maintainer notes)

Not user documentation. These are the maintainer's business notes and sales drafts. Nothing is sold today: the project is
open source under Apache-2.0. The sales drafts were written before the product was measured and are archived below; their figures are models or
targets, not results. The legal templates were not reviewed by a lawyer.

| Document | What it is | Language |
|---|---|---|
| [COMMERCIAL.md](COMMERCIAL.md) | Design of possible editions and pricing models | EN |
| [COMMERCIAL_READINESS.md](COMMERCIAL_READINESS.md) | Commercial and external readiness package | ES |
| [DATA_PROTECTION_AND_PRIVACY_COMPLIANCE.md](DATA_PROTECTION_AND_PRIVACY_COMPLIANCE.md) | Data-protection guidance for deployments | ES |
| [LOAD_TEST_AND_HIGH_CONCURRENCY_REPORT.md](LOAD_TEST_AND_HIGH_CONCURRENCY_REPORT.md) | Local load test of the engine API (not a certification) | ES |
| [ENTERPRISE_ORDER_FORM_AND_MSA_TEMPLATE.md](ENTERPRISE_ORDER_FORM_AND_MSA_TEMPLATE.md) | Order form and MSA template (not reviewed by a lawyer) | EN |
| [DATA_PROCESSING_ADDENDUM_TEMPLATE.md](DATA_PROCESSING_ADDENDUM_TEMPLATE.md) | DPA template (not reviewed by a lawyer) | ES |
| [OSS_README.md](OSS_README.md) | The small Python CLI at the repository root (`kubecost-auto-hpa`: validate-config, run skeleton, pilot-report) | EN |

### Archived sales drafts

Moved to [archive/](archive/) on 2026-12-14. They contain claims the code does not back (savings percentages, zero-downtime
and competitor-parity statements, certifications, SLAs). Kept only for history; [STATUS.md](STATUS.md) is the source of truth.

| Document | What it is | Language |
|---|---|---|
| [archive/EXECUTIVE_ONE_PAGER.md](archive/EXECUTIVE_ONE_PAGER.md) | Executive one-pager (sales draft) | EN |
| [archive/PITCH_DECK.md](archive/PITCH_DECK.md) | Pitch deck (sales draft) | EN |
| [archive/BUSINESS_CASE_AND_ROI.md](archive/BUSINESS_CASE_AND_ROI.md) | Business case and ROI model (sales draft) | EN |
| [archive/STARTUP_SPINOFF_AND_BUSINESS_PLAN.md](archive/STARTUP_SPINOFF_AND_BUSINESS_PLAN.md) | Startup spin-off and business plan | EN |
| [archive/GTM_COMMUNITY_LAUNCH_PACK.md](archive/GTM_COMMUNITY_LAUNCH_PACK.md) | Go-to-market and community launch pack | EN |
| [archive/SALES_OUTREACH_PLAYBOOK.md](archive/SALES_OUTREACH_PLAYBOOK.md) | Sales outreach playbook | ES |
| [archive/DISCOVERY_CALL_GUIDE.md](archive/DISCOVERY_CALL_GUIDE.md) | Discovery call guide | ES |
| [archive/DEMO_SCRIPT.md](archive/DEMO_SCRIPT.md) | Sales demo runbook | EN |
| [archive/POC_PLAYBOOK.md](archive/POC_PLAYBOOK.md) | Proof-of-concept playbook (sales draft) | EN |
| [archive/COMPETITIVE_BATTLECARD.md](archive/COMPETITIVE_BATTLECARD.md) | Competitive battlecard (sales draft) | EN |
| [archive/SCALEOPS_REVERSE_ENGINEERING_AND_FEATURE_PARITY.md](archive/SCALEOPS_REVERSE_ENGINEERING_AND_FEATURE_PARITY.md) | Competitive reverse-engineering notes | EN |
| [archive/ENTERPRISE_SECURITY_WHITE_PAPER.md](archive/ENTERPRISE_SECURITY_WHITE_PAPER.md) | Security white paper draft (not an attestation) | EN |
