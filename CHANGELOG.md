# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow semver once `v0.1.0` is tagged.

## [Unreleased]

### Renamed
- **The project is now Tareline** ("cost-aware rightsizing for Kubernetes"), formerly KubeCost Auto-HPA. Kubecost is a trademark of IBM and the project must not use it as its own name. Tareline is not affiliated with, endorsed by or sponsored by IBM or Kubecost, and can still read cost data from the Kubecost or OpenCost APIs. The entries below this section, and earlier releases, keep the names that were in use when they were written.
- **Breaking: new API group and kinds.** `autoscaling.kubecost.io` is now `autoscaling.tareline.dev`; `KubeCostAutoscaler` is now `CostAutoscaler` (plural `costautoscalers`, short name `cas`, was `kca`) and `KubeCostHPA` is now `CostHPA` (plural `costhpas`, short name `chpa`, was `kchpa`); `WorkloadRecommendation` keeps its name in the new group. Annotations and labels under the old prefix (`autoscaling.kubecost.io/pause`, `/exclude`, `/safe-to-evict`, the applier's markers, ...) move to `autoscaling.tareline.dev/...`. There is no conversion: existing objects must be exported, recreated under the new kinds, and the old CRDs removed ([docs/UPGRADE.md](docs/UPGRADE.md#renamed-to-tareline-v050)).
- **Breaking: chart, images and resource names.** Chart `kubecost-auto-hpa` is now `tareline` (`deploy/helm/tareline`, `oci://ghcr.io/santidelacarrera/charts/tareline`), version `0.5.0`; images `ghcr.io/santidelacarrera/tareline-operator`, `tareline-engine` and `tareline-redis`; default namespace `tareline-system`; rendered objects `<release>-tareline-*`; RBAC roles `tareline-manager` and `tareline-rightsize-{read,apply,publish,approve}`; signed approvals use the domain `tareline-rightsize-approval/v1`; the licence Secret in the docs and the lab script is `tareline-license`.
- **Breaking: metrics, headers and environment.** The operator's and engine's own Prometheus metrics move from `kubecost_*` to `tareline_*` (for example `tareline_autoscaler_hourly_cost_usd`, `tareline_hpa_budget_frozen`, `tareline_recommendations`, `tareline_build_info`); the bundled dashboards and alerts use the new names and the alert label `tareline_release`; alerts `KubeCostAutoscaler*`/`KubeCostHPA*` become `CostAutoscaler*`/`CostHPA*` and `KubeCostRecommendation*`, `KubeCostEngineUnavailable` become `Tareline*`. The engine header `X-KubeCost-Data-Source` is now `X-Tareline-Data-Source`, and the alert webhook headers are `X-Tareline-Alert-Signature` and `X-Tareline-Alert-Idempotency-Key`. `KUBECOST_ENV` is now `TARELINE_ENV`; the old name is still read as a deprecated fallback so that a production deployment that sets only it keeps failing closed.
- **Breaking: Python packages.** `kubecost_auto_hpa` is now `tareline` (distribution `tareline`, console script `tareline`) and `kubecost_engine` is now `tareline_engine` (distribution `tareline-engine`).
- Unchanged on purpose: everything that names the third-party cost source (the `--kubecost-url` and `--kubecost-*` flags, `KUBECOST_URL`/`KUBECOST_TOKEN`, the chart values `kubecost.url` and `auth.kubecost.*`, the Go client package `operator/internal/kubecost`, and the `tareline_autoscaler_kubecost_*` metrics about that API); the Go module path, which must match the repository URL that only the owner can rename; and the repository links.

### Added
- `make demo` (`hack/demo-kind.sh`): an observe-only demo on a new kind cluster (Prometheus, the chart with images built from the checkout, a sample workload) that ends by printing the `rightsize survey` command. Not yet run end to end. Also `make rightsize` and `make test-cli`.
- CI job `cli`: ruff and pytest for the root Python package (`src/kubecost_auto_hpa`, `tests/`), which no workflow ran before.
- **Artifact Hub listing support for the Helm chart.** `Chart.yaml` carries the Artifact Hub annotations (operator, capability level, links, the three CRDs with examples, the container images, pre-release flag), `kubeVersion: >=1.33.0-0` and keywords. `hack/package_release_chart.py` points the image annotation at the packaged version and registry and sets `artifacthub.io/prerelease` for pre-release versions.
- `artifacthub-repo.yml` (Artifact Hub repository metadata); the release `chart` job pushes it with oras to the `artifacthub.io` tag of `oci://ghcr.io/<owner>/charts/kubecost-auto-hpa`. `repositoryID` is left for the owner to fill after registering the repository on Artifact Hub.
- Chart `README.md`: OCI install, signature verification, production profile, CRD upgrade notes, the observe-only default and a values table.

### Changed
- **Kustomize RBAC: Spot draining permissions are opt-in.** The base (`operator/config/default`) no longer grants `nodes` patch and `pods/eviction` create, which only the Spot drain controller uses (off by default and forced off by `--observe-only`). The new component `operator/config/components/spot-drain` grants them in a separate ClusterRole and adds `--enable-spot-drain`, as the chart grants them only with `operator.enableSpotDrain=true`. An overlay that enables Spot draining must add the component (docs/UPGRADE.md). `operator/internal/rbaccheck` now also pins the Kustomize base and the component.
- The chart icon is an original project icon (`web/icon.svg`) instead of the Kubernetes logo.
- `.github/workflows/docker-publish.yml` (now named `cli-image`) builds and runs the Python CLI image on pull requests and on `main` and pushes nothing; `release.yml` remains the only workflow that publishes images, signed and scanned. It used to push an unsigned `kubecost-auto-hpa` image on tags, its push job depended on a job that only ran on pull requests (so it never ran), and it passed an input `query` that `docker/build-push-action` does not have.
- `kubecost-auto-hpa run` describes itself as a skeleton in `--help` and in its output: it calls no API and changes nothing.
- Python package versions (`pyproject.toml`, `engine/pyproject.toml`, `kubecost_auto_hpa.__version__`) set to 0.5.0, the next release; they disagreed (0.1.0 / 0.1.1) and no workflow stamps them. The chart and the operator binary keep taking their version from the tag.
- Helm now refuses to install the chart on Kubernetes below 1.33 (`kubeVersion`), which was already the documented minimum.
- Documentation front door: `README.md` is now in English (value proposition, observe-only quickstart from the local chart, modes, maturity and evidence, neutral comparison with HPA, VPA, Goldilocks, KEDA and OpenCost); the previous Spanish README moved to `README.es.md`. Both carry a trademark notice (not affiliated with IBM or Kubecost; integrations with Kubecost are described as a cost data source). The engine API security detail moved to `docs/ENGINE_SECURITY.md`. `docs/README.md` is now an index grouped as Getting started, Operating, Reference, Security and Project, with the maintainer's commercial notes listed separately at the end. `examples/README.md` describes each example accurately (prerequisites, which ones write, how to read decisions).

### Removed
- `operator/internal/consolidation_executor.go` (package `internal`): an older copy of the consolidation executor that nothing imported. The executor in `operator/internal/controller` is unchanged (and, as before, not started by `cmd/main.go`).
- Unused imports in the engine (`alerts`, `consolidation_executor`, `economics`, `enterprise`, `predictive`, `real_billing`, `security`, `server`, `spot`).

### Security
- Go 1.27.5 and `golang.org/x/net` v0.64.0 in the operator and the audit collector: GO-2026-7052 (excessive CPU in `net/http` HTTP/2 when forwarding many trailers), reported by govulncheck.

### Fixed
- `docker/Dockerfile` (the Python CLI image) ran a module that does not exist (`kubecost_auto_hpa.server`), copied site-packages into `/usr/local/bin` and declared a port and a health check for a server it does not have. It now installs the package and runs `kubecost-auto-hpa` (default `--help`) as a non-root user.
- The Python CLI read any unrecognised boolean as false, so `DRY_RUN=ture` turned dry-run off; `DRY_RUN`, `OBSERVE_ONLY` and `ENABLE_SPOT_DRAIN` now reject such values.
- docs/INSTALL.md: the operator Deployment name did not match what the chart renders, and the OCI install pinned chart `0.1.0`; the commands now use the release name `kch` (objects `kch-kubecost-auto-hpa-*`) and the latest published chart, `0.2.0`. The CLI build left the shell in `operator/` before a command that needs the repository root; CRDs for an upgrade now come from the target chart version. docs/OSS_README.md documented a `--dry-run=false` flag, Helm values the schema rejects, manifests and paths that do not exist; it now documents the CLI as it is. docs/CONFIGURATION.md gave `--enable-spot-drain` a default of `true` (it is `false`).
- **Engine shutdown (SIGTERM) exited with code 1.** `LeaderElector.start()` created the election thread but never started it, so `stop()` raised `cannot join thread before it is started`. The thread now runs; the Redis lease carries a per-process token, is renewed by its holder and released only by its holder; without Redis, leadership follows the PostgreSQL control-plane lock (or the single SQLite process). The old fallback hashed the lease name with Python's per-process `hash()`, so each replica took a different advisory lock. Tests: `engine/tests/test_runtime_ha.py`.
- `gofmt` drift in the consolidation executor files failed the operator CI job.
- Secret scan: reviewed exclusions for SHA-256 file digests in evidence summaries and the public example JWT in the redaction test (`.gitleaksignore`).
- MVP loop: the gitleaks phase now uses the pinned gitleaks image when the binary is absent and fails on findings; `datetime.utcnow()` replaced.
- **`kubecost-auto-hpa pilot-report` printed hard-coded figures as if they were pilot results.** Without the new `--metrics-file` (a JSON file of `PilotMetrics` fields) the report is now labelled SAMPLE DATA (Markdown banner, JSON `sample_data: true`, status `sample_not_measured`, a note on stderr). A report for a pilot that was not dry-run no longer says "no cluster mutations". `--days` must be at least 1.
- `kubecost-auto-hpa run --output-format json` printed a text banner before the JSON, so the output could not be parsed; `json` and `yaml` now print only the document (`yaml` was accepted but never implemented) and `table` prints the text. An invalid environment value (for example `MIN_REPLICAS=abc`) exits 1 with `Configuration error: Invalid configuration: ...` instead of a traceback.
- `CostEvaluator`: an explicit `0.0` threshold was replaced by the default; zero replicas raised `ZeroDivisionError`; a missing CPU request read as 0 % utilization and could recommend a scale-down (both now `ABSTAIN`); a scale-down or scale-up with projected savings was reported at `min_replicas`/`max_replicas` although nothing would change (now `NO_CHANGE`).
- Importing `kubecost_auto_hpa` called `logging.basicConfig` and reconfigured the host application's root logger; only the CLI configures logging now.
- `pip install -e .` failed with setuptools 77+ (licence classifier next to the SPDX `license` expression). The package version is now read from `kubecost_auto_hpa.__version__` (metadata said 0.1.0, the CLI 0.1.1); the placeholder author e-mail is removed.
- Engine: failures of the Redis cache read, of the SQLite rate counter (which then falls back to a per-process counter) and of the optional telemetry publish were swallowed silently; they are now logged as warnings. Behaviour is otherwise unchanged.
- Code comments and the `--enable-spot-drain` help text now state exactly what can drain: only the Spot controller, off by default and forced off by `--observe-only`; the consolidation executor is not wired into the operator, and the engine's Python executor is a simulation that makes no Kubernetes calls. Nothing deletes Node objects.

## [0.2.0] - 2026-11-16

Everything below up to [0.1.0] ships in this version: the rightsize recommender and its CLI, the recommendation applier, cost sources and FOCUS billing, GitOps proposals, signed approvals, the hash-chained audit trail with WORM shipping, and the eleventh-pass review fixes.

### Removed (fourteenth pass: code nothing ran)
- **`KubeCostAutoscaler` `spec.predictive`, `spec.oomProtection`, `spec.nodeBinPacking`**, and the `UnsupportedFields` condition that reported them. No code ever read the three fields. Stored objects keep working (the fields are pruned); a manifest that still sets them is rejected by strict validation, so delete the three blocks. Predictive pre-warming and OOM protection are unchanged on `KubeCostHPA`.
- **Chart values `features.*`**: no template ever read them. The values schema now rejects them.
- Go packages `internal/castsuite`, `internal/gpu`, `internal/psi`: tested libraries that no binary imported.
- `examples/05-scaleops-predictive-oom-shield-binpack.yaml`, replaced by `examples/05-predictive-and-oom-protection.yaml` (a `KubeCostHPA` with the two experimental features that exist).

### Added (fourteenth pass, 2026-11-16)
- **`rightsize survey --context ctx --namespace ns`**: one read-only Markdown report for a namespace. It runs `plan` for every container of every Deployment and StatefulSet with the flags a single plan takes, adds the node analysis, and lists every workload it could not plan instead of stopping. `--out-dir` keeps the records for `approve` and `apply`.
- `hack/lab-license.sh`: licence enforcement on a real cluster (docs/LAB.md result 31).

### Added (thirteenth pass, 2026-11-16)
- **Licence files** (`internal/license`): Ed25519-signed, verified offline. `rightsize license issue|verify`. Operator flags `--license-file`, `--license-public-key-file`, `--enforce-license` (off by default). Under enforcement the tier sets the mode: starter observe-only, professional applies with a human approval whatever the policy says, enterprise may automate. A missing, invalid or expired licence, or a cluster over the node limit, means observe-only. Enforcement can only restrict. Metric `kubecost_license_info` (docs/LICENSE_KEYS.md).
- **`rightsize fleet --contexts a,b,c`**: a read-only report over several clusters with totals; an unreachable cluster is reported, not fatal.
- **`rightsize render`**: one Markdown report from the outputs of `plan`, `nodes`, `fleet` and `reconcile`. It copies figures and their savings level, adds none, escapes text that comes from the cluster, and names any input it could not read.
- **`rightsize nodes --plan`**: an ordered manual drain plan for the candidate nodes (preconditions, commands, verification, undo). Nothing executes it (ADR-0004).
- `hack/bench-local.sh` (one real run of the benchmark harness on the lab cluster), `hack/gcp-focus-day.sh` (one day of Google billing as a FOCUS-shaped CSV), `hack/aks-nodes-fleet.sh`.

### Fixed (thirteenth pass: found on real GKE)
- `rightsize nodes`: a static pod owned by its Node (kube-proxy on GKE) blocked every node as "required node affinity". Static and mirror pods are now treated like DaemonSet pods.
- `rightsize nodes` (found on real AKS): a disk in a region without availability zones carries its zone key with an empty value and was reported as immovable. An empty zone, or a volume with no placement restriction, now means it attaches anywhere; a `hostPath` or `local` volume stays pinned.
- `rightsize nodes`: the zone of a GKE persistent disk was not read (its CSI driver writes `topology.gke.io/zone`), so every pod with a disk was reported as immovable. Any `<domain>/zone` key is now read.

### Added (twelfth pass: audit against the code, 2026-11-15)
- **Savings levels** (`cost.Classify`): estimated, projected, observed, reconciled, with what is missing for the next level. **`rightsize reconcile --before a.csv --after b.csv [--scope text]`** compares two FOCUS billing exports per day in their billing currency; tax, credits, commitment purchases, out-of-scope and unattributable rows are kept apart; different currencies, overlapping periods and periods differing by more than 10% are refused. Simulated files can never be "reconciled" (docs/FINOPS.md).
- **Recommender insights** (experimental): daily-p95 growth trend (Theil-Sen) with a 14-day forecast that can only raise the CPU target, spike detection on CPU and memory, an OOM-risk signal when the working set reaches 90% of the limit, and countable signals in every record (docs/RECOMMENDER.md).
- **Node analysis honours scheduling constraints**: cordons, taints and tolerations, nodeSelector, zonal volumes, required hostname anti-affinity, a PodDisruptionBudget that allows no disruption now, and the last node of a zone. It also lists unschedulable pending pods and nodes under pressure. Still read-only (docs/NODES.md).
- `benchmarks/`: a reproducible benchmark harness (five scenarios, committed load traces, manifests, a Prometheus collector, a comparison table). No competitor result exists (docs/BENCHMARKING.md).
- Console: a "Platform status" panel fed by `web/status.json` (verified facts only) and a banner marking everything else as demo data.
- Documentation: `docs/README.md` (index), STATUS, INSTALL, CONFIGURATION, GKE, AKS, NODES, FINOPS, API, CRD, UPGRADE, ROLLBACK, SUPPORT, KNOWN_LIMITATIONS, BENCHMARKING; architecture diagrams; the CLI roles and a permission matrix by feature in RBAC.md.
- CI: the benchmark harness tests, a compile check of the scripts, a lint of the chart with the production values, and a check that the chart and the Kustomize base still default to observe-only with the applier off.

### Changed (twelfth pass)
- **The Kustomize base now starts the operator with `--observe-only`**, like the Helm chart. Before, `kubectl apply -k operator/config/default` installed an operator that could write. The test overlays replace the args and still write. If you relied on the base writing, remove the flag in your own overlay.
- `KubeCostAutoscaler`: `spec.predictive`, `spec.oomProtection` and `spec.nodeBinPacking` were accepted and silently ignored. They are still ignored, and the status now says so: condition `UnsupportedFields=True` and one Warning event. The CRD descriptions say "NOT IMPLEMENTED".
- Engine: `GET` answers of the endpoints that compute from built-in example inputs or static tables (`/v1/cast/*`, `/v1/gpu/optimize`, `/v1/greenops/report`, `/v1/gameday/simulate`, `/v1/cluster/topology`, `/v1/pricing/lookup`, `/v1/ui/cast-dashboard`, `/v1/billing/invoice`) carry `X-KubeCost-Data-Source: sample` and a `data_source` field. The invoice preview says `simulation: true`, `charge_created: false`.
- `rightsize nodes`: a pod with a persistent volume whose zone is known is no longer always immovable; it may move inside its zone. Needs `list persistentvolumes`, added to the read role in `deploy/rbac/rightsize.yaml`.
- README, landing page and console: removed "ScaleOps parity", "35% lower cloud spend", "guarantees p99" and similar claims that no measurement supports; AWS examples replaced by GKE and AKS ones. `docs/COMMERCIAL.md` rewritten as a design (Starter / Professional / Enterprise, pricing models, entitlement architecture) instead of an offer.
- Sixteen sales and legal drafts in `docs/` now open with a notice that their figures are not results.

### Deprecated (twelfth pass)
- Chart values `features.*`: no template ever read them. Still accepted; to be removed in the next minor version.

### Added (eleventh pass: weekday coverage)
- A window of 7 days or more no longer counts as "weekly seasonality observed" when its data misses most of a day of the week: `recommend.MissingWeekdays` checks, per day of the week (UTC), that at least half of the window's hours have a CPU sample. Otherwise it adds a risk naming the days and High confidence drops to Medium. The Prometheus source now keeps each CPU sample's timestamp (`Input.CPUTimes`). Without timestamps (other sources), only the existing window-length caveat applies. Run on the real GKE soak history: docs/LAB.md result 24.

### Security (eleventh pass: review of 2026-11-12)
- **`rightsize propose --format kustomize`** derived the patch file name from the recommendation's workload, ignored a read error on it and wrote it without re-checking the path. A tampered record with the workload `../../x` could write outside the repository. Every written path is now checked, and the workload and kind must be Kubernetes names. Regression test fails without the fix.
- **Policy `maxRecommendationAge`** (default `168h`): an approved recommendation older than this, or with no or a future generation time, is refused. Before, an approval stayed usable forever.
- **Signed approvals** refuse fields with line breaks: the payload is newline-joined, so one signature could otherwise verify for another split of approver and time.
- **`tools/audit-collector`** refuses to serve without a token except on localhost. It is now built, vetted and scanned (`govulncheck`) in CI, which it was not.

### Changed (eleventh pass)
- **`HTTPSink`** retries each event in order for up to 60 s (backoff 0.25 s to 5 s) instead of 4 attempts over about 3.5 s, and 4 s per event after `Close`. It reports each loss through `OnDrop` and counts `Dropped`/`Delivered`. The operator logs each loss and exports `kubecost_audit_events_not_delivered_total` and `kubecost_audit_events_delivered_total`; the CLI warns. Measured: docs/LAB.md result 25 (a 15 s collector outage lost 4 events before, 0 after).
- `hack/lab-audit-load.sh` and `operator/tools/auditload`: load test of the audit path.

### Fixed (eleventh pass)
- `hack/gke-soak.sh report` passed `--window 7d` to `backtest`, which Go durations reject: the day-7 backtest would have failed. Now `168h`; the report also runs a 7-day `plan` and records the weekday coverage.

### Added (tenth pass: audit into WORM storage, real FOCUS rows)
- `--audit-ca-file` (CLI and operator) and chart `operator.recommendationApplier.auditCASecret`: trust a collector's private CA for `--audit-url`, verification never off.
- `tools/audit-collector`: a reference collector (HTTPS, bearer token) that stores each audit event as one object in an S3 bucket with **Object Lock** (COMPLIANCE by default); `dump` and `probe-delete` to check it. `hack/lab-audit-worm.sh` runs it on the lab with MinIO built from source (`hack/lab/minio`): docs/LAB.md result 23.
- `--focus-cost-column ListCost`, for accounts on credits whose invoice is 0 (docs/LAB.md result 22).

### Fixed (tenth pass)
- The FOCUS notes said Google's `BilledCost` is before the credits in `x_Credits`; a real export shows it is after them (`BilledCost` 0 on an account on promotion credits). Note and COST.md corrected.

### Added (ninth pass: P1 product completeness)
- **Billing**: FOCUS exports are read as delivered: non-USD rows converted with the export's own `x_CurrencyConversionRate` (exact; refused without it), BigQuery/Azure/zone-less timestamps, Google's `ResourceName`, Azure VM scale-set items split across their nodes by CPU, `--focus-cost-column BilledCost|EffectiveCost`. Fixture from a real Google FOCUS export (CLP).
- **Outcome metrics**: the operator exports `kubecost_recommendations{phase}`, acceptance and rollback ratios, the kept request reduction and the kept ESTIMATE, computed from the objects; `rightsize report --format prometheus` gives the same from the audit trail; a dashboard row.
- **Multi-container recommendations**: `rightsize plan --container app,proxy` makes one record; the policy judges each changed container; the executor writes all of them in one update (one rollout, one rollback).
- **GitOps**: `rightsize propose --format helm-values|kustomize`, combined records, `--push` and `--open-pr` (gh), both off by default.
- **Signed approvals**: `rightsize keygen`, `approve --sign-key` (annotation and `--cr`), policy `requireSignedApproval` + `approverKeys`; CRD `status.approval.signature`.
- **Audit**: `--audit-file` is hash-chained and resumes across runs; `rightsize audit-verify`; `--audit-url` ships events to an append-only collector.
- `hack/lab-p1-verify.sh` and `hack/lab/audit-collector.py`: the operator with signed approvals, and `--audit-url` against a real collector (result 21).
- `hack/aks-costsource.sh` (Kubecost with custom pricing next to OpenCost on AKS, docs/LAB.md result 18); `hack/lab-synthetic-users.sh` and `hack/lab/synthetic-users.yaml` (a compressed week of simulated shoppers, result 19); `hack/aks-validate.sh` sets `CA_PROFILE` (result 17).

### Fixed (ninth pass)
- **`--audit-url` shipped unchained events** next to a chained `--audit-file`, so the collector's copy could not be verified; it now ships the chained events (docs/LAB.md result 21).
- **`rightsize propose` re-encoded the whole file**, re-indenting every list and rewriting other documents; it now replaces only the changed values in the text (one-line diff on a real PR, result 21).
- **The cost client asked for `window=1h`, which Kubecost and OpenCost read as the current clock hour**: the operator refused cost data during the first half of every hour (coverage below 50%). It now asks for whole minutes (`60m`); found on AKS with OpenCost and verified live (docs/LAB.md result 18).
- `hack/aks-validate.sh`: AKS's autoscaler default `skip-nodes-with-system-pods=true` kept every node holding a kube-system pod, so no node saving could ever be measured there (result 14); the script now sets the profile explicitly (result 17).
- `hack/lab-synthetic-users.sh` asked for the production 24 h minimum history on a 7 h compressed week, so the recommender (correctly) abstained; the minimum is now one simulated day.

### Added (eighth pass: applier, chart and Kubecost on AKS)
- `hack/aks-applier.sh`: the Helm lifecycle (4/4) and all 8 applier scenarios (27/27 in one run) on a real AKS 1.36.5 cluster with images in an attached Azure Container Registry (docs/LAB.md result 15).
- `hack/aks-kubecost.sh`: Kubecost 2.8.7 contract and refresh cadence on a real AKS cluster for 2 h, with per-sample diagnostics. Measured twice: Kubecost stopped serving allocation data ~10 min after its first data (HTTP 200, empty, no restarts); the client failed closed every time (docs/LAB.md result 16). Cause not determined.
- `hack/lab-applier.sh`: `REGISTRY` (push the images instead of loading them into minikube), `LAB_SMALL` (smaller lab requests for a 4-vCPU node), `PF` (re-open the Prometheus port-forward). `hack/lab-kubecost.sh`: `SKIP_MINIKUBE`.
### Fixed (eighth pass: lab scripts, found on AKS; no operator or chart defect)
- `hack/lab-applier.sh` scenario 5 predated the separation-of-duties admission policy: its unstamped object was refused at creation and never reached the operator. It now checks that refusal and tests the operator's namespace check with an honestly stamped object.
- Scenario 8 never injected its crash on a managed cluster: `MSYS_NO_PATHCONV=1` also left KUBECONFIG untranslated. The AKS scripts export KUBECONFIG as a Windows path; the injection retries until a restart is seen and dumps diagnostics otherwise. Scenarios wait for a Medium or High confidence recommendation (a Low one is correctly refused by the policy).
- `hack/helm-lifecycle.sh` no longer needs `python3` (absent on Windows) to count Helm revisions.

### Fixed (eighth pass: real billing export, found before the soak report)
- The account's Google billing exports are in **CLP**, and `ParseFOCUS` (correctly) refuses non-USD rows, so the day-7 soak report would have failed. `hack/gke-soak.sh` now converts each row to USD with Google's own per-row rate (`currency_conversion_rate`, `x_CurrencyConversionRate`) and also reports the totals in the billing currency for the invoice. Test `TestFOCUSParsesTheRealGoogleNativeExportAfterConversion` on a real export row (`testdata/gcp-native-focus-converted.csv`). The exports held only one placeholder row on 2026-11-10; no usage rows had arrived yet.

### Added (seventh pass: 7-day soak, in progress)
- `hack/gke-soak.sh` (up/status/approve/report/down) and `hack/lab/traffic-diurnal.yaml`: a seven-day run on a real GKE cluster with a synthetic daily/weekly load schedule, Prometheus with 10 days of retention on a disk, a day-1 approve/apply with production defaults, and a day-7 report (health through the cycles, node-hours before/after, 7-day backtest, cost report from Google's billing export: the native FOCUS export and the detailed export as a cross-check). Started 2026-11-10T19:37Z; **no results yet** (docs/LAB.md result 13).
- `hack/gke-validate.sh` accepts EKS (`aws://`) and AKS (`azure://`) clusters and a `PROM_PORT`, and dumps per-node requests and the autoscaler status when no node is removed.
- `hack/aks-validate.sh`: run twice on a real AKS 1.36.5 cluster: 14/15 both times; the mechanics pass, no node was freed on 2-vCPU nodes (autoscaler `NoCandidates`), so no saving was measured on AKS (docs/LAB.md result 14). EKS not run.

### Added (fourth pass)
- Applier: separation of duties enforced by three ValidatingAdmissionPolicies (no webhook), per-namespace policies (`policy.<ns>.yaml`), metrics and alerts, `rightsize publish`. Executor: reads of the workload or the SLO query may fail for up to 2 minutes during observation without a rollback, and unobserved time never counts as healthy.
### Fixed (sixth pass: real GKE)
- Executor rollback (and approval): conflict retries now 60 tries over ~12-18 s instead of `retry.DefaultBackoff` (5 tries, ~50 ms). On a real GKE cluster a rollback started during a 6-replica rollout gave up on "the object has been modified" and left a degraded change in place. Regression test `TestRollbackSurvivesABurstOfConflictsDuringARollout`; the same scenario then passed on GKE.
### Added (sixth pass)
- `hack/gke-validate.sh`: end-to-end run on a real GKE cluster with the cluster autoscaler, measuring node-hours in equivalent windows priced at list price; `hack/lab-traffic.sh` takes `REPLICAS`.
### Fixed (fifth pass: real Kubecost)
- KubeCost client: asks `/model/allocation` with `aggregate=cluster,namespace,controllerKind,controller` instead of `aggregate=controller`. A real Kubecost 2.8.7 answers the old query with the controller property only, so the workload was never found (fail closed) and same-named controllers in different namespaces were merged. Found by running a real Kubecost (`hack/lab-kubecost.sh`, docs/LAB.md result 11); real answers kept as fixtures. Re-verified against a real OpenCost.
### Fixed (fourth pass)
- Executor `Watch`: time during which the cluster could not be read no longer counts against the rollout timeout (a control-plane outage stalls the rollout too); before, a 40 s API-server outage could roll back a healthy change with "rollout did not complete". Regression test `TestWatchDoesNotCountBlindTimeAgainstTheRolloutTimeout`.
### Added (fourth pass, lab)
- `hack/lab-hardening.sh`: chart upgrade from the pre-work chart and rollback, admission checks with real users, 60 objects at once, kube-apiserver stopped for ~40 s.
### Added (third pass: the rest that can be done without cloud credentials)
- Opt-in **recommendation applier**: `WorkloadRecommendation` CRD, `rightsize plan --publish`, `rightsize approve --cr` (approval through the status subresource, own RBAC verb), operator controller behind `--enable-recommendation-applier` / chart `operator.recommendationApplier.enabled=false`, policy ConfigMap re-read on every reconcile, same-namespace rule, observe-only honoured, resume after operator restart. ADR-0003, docs/SAFETY.md. Roles in `deploy/rbac/rightsize.yaml`.
- `rightsize backtest` (replays percentile/headroom settings on history; train on the past, test on the unseen recent part), FOCUS billing adapter (`cost --billing-format focus`, provider-id mapping), `hack/cloud-validate.sh` (read-only validation of any cluster) and docs/CLOUD_VALIDATION.md.
- Lab evidence on real systems: Argo CD and Flux (15 checks), a two-node cluster compared with a real drain (9), the applier on a real cluster, real HTTP traffic and latency before/after (docs/LAB.md results 6-9).
### Fixed (third pass, found on real clusters)
- Applier: policy ConfigMap read with a direct GET (the cached client needed list/watch that the Role rightly denies); a final phase can no longer be overwritten by a stale cached read (RolledBack had been overwritten by Denied).
- Recommender: variability below the configured floors (1 MB memory, 5-15 millicores) no longer lowers confidence; the "window shorter than 7 days" note shows minutes for short windows.
- FOCUS parsing accepts negative credit rows (they are skipped and reported, not fatal).

### Added (second pass)
- `execute` supports StatefulSet and DaemonSet (OnDelete update strategies are refused; the DaemonSet replica-count check is off because the desired count follows the node count).
- `rightsize approve`: stamps the approval with the identity the API server reports (SelfSubjectReview); policy `approvers` restricts who may approve.
- `rightsize plan` (recommendation plus HPA / VPA / exclusion-label facts read from the cluster), `rightsize propose` (GitOps: commit on a new local branch, no push), `rightsize report` (acceptance, rollback rate, kept ESTIMATED savings from the audit), `--as` impersonation.
- Recommender: windows under 7 days cap confidence and add a seasonality risk; a four-quarter stationarity check lowers confidence.
- `cost`: namespace budgets and cost-per-hour deviation against an earlier report.
- `deploy/rbac/rightsize.yaml` (read and apply roles for the person running the CLI), proven by impersonation.
- Lab: `hack/lab-e2e2.sh` (23 checks: real HPA, real VPA object, StatefulSet, identity, GitOps proposal, report, nodes/cost, live contract test against a real OpenCost), `lab-rbac.sh` (14), `lab-crash.sh` (7), `lab-opencost.sh`. docs/COMPETITIVE.md with fetched sources.

### Added (policy, execution, rollback, cost, capacity, lab)
- `internal/safety` (fail-closed policy), `internal/execute` (apply with previous state on the object, observation, automatic rollback, audit JSONL), `cmd/rightsize` (`apply`, `rollback`, `nodes`, `cost`). ADR-0002, docs/SAFETY.md.
- `internal/cost` (estimated / billed / allocated kept apart, reconciliation, CSV billing adapter, observed-savings comparison), `internal/capacity` (would a node actually be released). docs/COST.md. Not validated against a real invoice.
- Reproducible lab: `hack/lab-up.sh`, `hack/lab-e2e.sh` (22 checks on a real Kubernetes 1.33.4), `hack/lab-helm.sh` (16 checks), `hack/lab-down.sh`; logs in `docs/reports/evidence/`. KubeCost is a mock there.
- Docs: ARCHITECTURE, COMPATIBILITY, GITOPS, LAB, ROADMAP, SAFETY, TROUBLESHOOTING.
### Fixed (found on the real cluster)
- Rollback failed with a resourceVersion conflict when the Deployment controller updated status at the same moment, leaving the change in place. Rollback now retries on conflict; apply retries only while the spec generation is unchanged.

### Added (read-only recommender, phase 1)
- `internal/recommend` (pure percentile/headroom algorithm with abstention and veto rules), `internal/recommend/promsrc` (Prometheus reader) and `cmd/recommend` (prints JSON; no Kubernetes client). See `docs/RECOMMENDER.md` and ADR-0001. Tested with a mock Prometheus only; defaults are untuned.

### Added (observe-only)
- Operator-wide `--observe-only` flag (Helm `operator.observeOnly`, **default `true` in the chart**; the binary default stays `false` for kustomize users). Every `KubeCostAutoscaler` and `KubeCostHPA` then behaves as if `spec.dryRun` were set whatever the spec says, the Spot drain controller is not started, and the autoscaler reports `ScalingActive=False, reason ObserveOnly`. It can only add safety. Tests: `TestObserveOnlyOperatorNeverWritesWhateverTheSpecSays`, `TestObserveOnlyOperatorDoesNotTouchPodsEvenWithoutSpecDryRun`.
- **Behaviour change for chart users:** a fresh install no longer writes anything until `--set operator.observeOnly=false`.
- Fixed `TestVersionIsInjectedAtLinkTime` on Windows (the test binary needs the `.exe` suffix).
## [0.1.0] - 2026-11-05

### Fixed
- `operator/cmd/version_test.go`: append `.exe` binary extension on Windows (`runtime.GOOS == "windows"`) so that link-time version injection test runs portably across Windows, Linux and macOS.
- `hack/helm-rehearsal.sh`: `grep -q` at the end of a pipe under `pipefail` could report a false failure (exit 141); output is now captured first. The script also checks for docker, kind, kubectl and helm before starting.
- `hack/helm-lifecycle.sh` and `hack/release-dry-run.sh`: the same `pipefail` plus `grep -q` false-failure pattern was removed; `release-dry-run.sh` passes locally on v0.1.0 and `helm-lifecycle.sh` passes against the local apiserver.
- Live KubeCost test: freshness now uses the CRD default `maxMetricAge` (5m, configurable with `KUBECOST_LIVE_MAX_AGE`) instead of a fixed 30 min.
- Stabilisation timestamps written in the future (clock skew, a restored or hand-edited status) froze the cooldown and the stability window until that time passed (observed: 20 min freeze with a 2 h future timestamp). They are now replaced with the current time once and persisted, so the window is bounded. Regression test: `TestFutureStabilisationTimestampCannotFreezeScaling`.
- Race condition in the real-apiserver manager test (the log buffer was read while the manager still wrote to it). Test-only; found by `make test-all`.

### Added (validation round)
- Real-apiserver test for the emergency pause: no writes while paused (including against an external replica change), no revert on resume. Negative control verified.
- `hack/helm-lifecycle.sh`: Helm install, upgrade, rollback and uninstall against any disposable cluster (no pods). Ran green on kube-apiserver 1.33.4.
- `docs/PILOT.md` §11: staging procedure for the live KubeCost test; `docs/RBAC.md`: namespace-scoped design evaluation (not implemented).

### Changed
- KubeCost client: honours `Retry-After` on HTTP 429/503 (delta-seconds and HTTP-date forms, capped at 30 s) and allows at most 4 concurrent requests across all workloads.
- `make envtest` fails immediately when `KUBEBUILDER_ASSETS` is unset instead of skipping every real-apiserver test. New `make test-all` runs the complete tagged suite under the race detector.

### Added
- Root `NOTICE` file specifying copyright attribution according to Apache 2.0 §4d.
- `deploy/helm/kubecost-auto-hpa/Chart.yaml`: added metadata (`icon`, `home`, `sources`, `maintainers`) providing 100% clean `helm lint` output.
- `autoscaling.kubecost.io/pause` annotation: emergency stop for a `KubeCostAutoscaler` (decisions still reported, nothing written, lifted without restart).
- `internal/sim` + `cmd/simbench`: deterministic synthetic comparison of the native HPA with the decision engine (`docs/BENCHMARKS.md`), and `docs/ENGINEERING_REPORT.md`.
- Helm: `values.schema.json` (typos and wrong types fail at install time) and an optional Grafana dashboard for
  `KubeCostAutoscaler` (`grafanaDashboard.enabled`); CI renders the chart with every optional feature on.
- Tests for the replica-ownership conflicts (native HPA, legacy `KubeCostHPA`, reader errors never read as "no conflict").
- Apache-2.0 `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `docs/RELEASING.md`.
- `KubeCostAutoscaler` (namespaced CRD): cost-aware horizontal scaling with single-writer replica ownership,
  KubeCost allocation client, deterministic policy engine, persisted stabilization, spot awareness,
  `Freeze` / `ResourceMetricsFallback` failure policies, Prometheus metrics `kubecost_autoscaler_*`.
- `KubeCostHPA` (in-place vertical resize, optional memory/replica scaling, spot cordon/drain) with the unit economics
  engine (Python) and Redis state.
- Helm chart, Kustomize bases, Docker Compose stack, Prometheus alerts and NetworkPolicy.
- CI: unit/integration/race, envtest against a real kube-apiserver, `govulncheck`, generated-files check, kind
  end-to-end for `KubeCostHPA` (`e2e-kind`) and `KubeCostAutoscaler` (`e2e-kca`, real metrics-server, stubbed KubeCost).
- Release pipeline: multi-arch images to GHCR on `main`; versioned images and OCI Helm chart on `v*` tags.

- Validation tooling: pinned RBAC allow-list tests (`internal/rbaccheck`) and real-apiserver tests that run the reconcilers and the manager as a
  user holding only the generated ClusterRole; KubeCost contract fixtures and negative tests, plus a `kubecost_live`-tagged test for a real installation.
- Observability: reconcile and KubeCost-query latency histograms, decision-reason counter, demand-metric age, recovery time, pause gauge/counter,
  build info; alerts for pause, stale demand data, slow KubeCost and slow reconciles; `docs/OBSERVABILITY.md` with proposed SLOs.
- Release preparation (nothing published): version/commit injected into the binary, `--version`, SBOM/provenance/keyless signing steps on tags,
  `hack/release-dry-run.sh`, `hack/helm-rehearsal.sh`, manual `supply-chain` workflow, `docs/SUPPLY_CHAIN.md`, `docs/RBAC.md`,
  `docs/BENCHMARK_PROCEDURE.md`, `docs/DEMAND_SIGNALS.md`.
- Simulator rewritten to run every scaler on identical traces and disturbances (cost shock, metric lag, KubeCost outage, restart, pause, external writes).

### Changed
- RBAC reduced to the verbs the code uses (for example no create/delete/patch on `kubecosthpas`, no `update` on `pods/resize`, no `patch` on
  `deployments/scale`); the Helm role no longer drifts from the generated one and drops `nodes: patch` and `pods/eviction` when Spot draining is off.
- The cost signal is also unstable for a window after replica changes made by other actors (`status.lastReplicaChangeTime`).
- The sample `KubeCostAutoscaler` uses a conservative 75/80 cost-pressure/ceiling pair.

### Fixed
- The Helm chart job in `release.yml` pushed to an OCI repository with a mixed-case owner, which helm rejects (`invalid_reference`); it would have failed the first tagged release.
- Cost pressure was judged on today's spend, which depends on the replica count the controller chooses, so constant demand with a cost policy made the replica count oscillate; it is now judged on the cost of the comfortable size.

### Known limitations
- Not validated against a live KubeCost installation (response format checked against OpenCost's source).
- The tagged-release path (versioned images, OCI chart) has not been exercised yet.
