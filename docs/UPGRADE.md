# Versioning and upgrades

## Versions

The project follows [Semantic Versioning](https://semver.org). One version number covers the operator image, the engine image,
the `rightsize` binary and the Helm chart: the chart's `version` and `appVersion` are set to the tag at release time
([RELEASING.md](RELEASING.md)).

| Version | State | Notes |
|---|---|---|
| `v0.1.0` | Published 2026-11-05 | Superseded |
| `v0.2.0` | Published 2026-11-16 (images and chart on GHCR, signed), as KubeCost Auto-HPA: chart `charts/kubecost-auto-hpa`, images `kubecost-auto-hpa-*` | Everything since `v0.1.0`: [CHANGELOG.md](../CHANGELOG.md) |
| `v0.5.0` | Not yet published | First release as **Tareline**: new chart name, image names, API group and kinds. Not an in-place upgrade: see [Renamed to Tareline](#renamed-to-tareline-v050) |

While the major version is 0, a minor version (0.x) may change behaviour. Every such change is listed under "Changed" in the
changelog with what to do. Patch versions (0.x.y) contain fixes only.

## What "supported" means

| Version | Support |
|---|---|
| Latest minor | Fixes and security fixes |
| Previous minor | Security fixes for 90 days after the next minor is released |
| Older | None. Upgrade first |

Kubernetes: the versions the project runs in CI and validation, currently **1.33 to 1.36**. A Kubernetes minor is added once
the suite passes on it and dropped when upstream stops supporting it. See [COMPATIBILITY.md](COMPATIBILITY.md) for exactly
what ran where.

This is the policy the project commits to. There is no contractual SLA behind it ([SUPPORT.md](SUPPORT.md)).

## Upgrade procedure

1. Read the changelog between your version and the target, especially "Changed" and "Security".
2. Put the operator in observe-only if it is not (`operator.observeOnly=true`) and wait until no `WorkloadRecommendation` is in
   `Applying`.
3. Apply the CRDs of the target version. Helm installs CRDs once and never upgrades them:

   ```bash
   helm pull oci://ghcr.io/santidelacarrera/charts/tareline --version <target> --untar --untardir /tmp/kch-<target>
   kubectl apply -f /tmp/kch-<target>/tareline/crds/
   ```

   (From a checkout of the target tag: `kubectl apply -f deploy/helm/tareline/crds/`.)

4. Upgrade the release (`<release>` is your release name, `kch` in [INSTALL.md](INSTALL.md); `helm list -A` shows it):

   For a single-replica engine upgrading from a chart that used `RollingUpdate`,
   switch strategies explicitly before the Helm upgrade. Kubernetes rejects
   `Recreate` if the old defaulted `rollingUpdate` fields remain.

   ```bash
   kubectl -n tareline-system patch deployment <release>-tareline-engine \
     --type=merge -p '{"spec":{"strategy":{"type":"Recreate","rollingUpdate":null}}}'
   ```

   ```bash
   helm upgrade <release> oci://ghcr.io/santidelacarrera/charts/tareline --version <target> \
     -n tareline-system --reset-values -f reviewed-values.yaml
   ```

5. Check: pods ready, no restart loop, `kubectl get costautoscaler,costhpa,wrec -A` shows the same objects, conditions
   healthy.
6. Restore your previous mode.

   Review the supported keys in your values file before upgrading, especially Redis
   and PostgreSQL. Multiple engine replicas require a shared PostgreSQL database.
   Back up the active database before upgrading and verify that you can restore it
   independently of Helm rollback.

Skipping step 3 is the one known way to break an upgrade: an operator that expects a CRD the cluster does not have restarts
until the CRD is applied. This was reproduced and is documented in [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

Verified: upgrade from the chart before the applier existed, rollback, and re-upgrade, on the lab cluster ([LAB.md](LAB.md)
result 10); install, upgrade, rollback, uninstall on AKS (result 15). Not verified: an upgrade from the published `v0.1.0` chart to the published `v0.2.0` chart on a cluster.

## Rolling back an upgrade

```bash
helm rollback <release> <revision> -n tareline-system
```

CRDs are not rolled back by Helm. That is safe while fields are only added: the older operator ignores fields it does not
know. More in [ROLLBACK.md](ROLLBACK.md).

## CRD compatibility

* All kinds are `v1alpha1`, a single served and stored version. No conversion webhook.
* Minor versions add optional fields only. Objects written by an older version stay valid.
* A removal or rename will come as a new API version, with both served for at least one minor release. The one exception is
  the project rename in `v0.5.0`, which moved every kind to a new API group ([below](#renamed-to-tareline-v050)).
* Recommendation records (the JSON in `spec.record` and in audit files) are additive too: a test checks that records written
  before a field existed still parse.

## Migrations

| From | To | What to do |
|---|---|---|
| `v0.1.0` | `v0.2.0` | Apply the CRDs first (the `WorkloadRecommendation` kind is new, and `KubeCostAutoscaler` lost three fields). **Remove `spec.predictive`, `spec.oomProtection` and `spec.nodeBinPacking` from `KubeCostAutoscaler` manifests**: they never had an effect and are no longer in the schema (objects already stored keep working; the fields are pruned). **Remove `features.*` from your Helm values**: nothing read them and the schema now rejects them. Policies gain `maxRecommendationAge` (default 7 days): re-plan anything older. The Kustomize base now starts in observe-only: if you relied on it writing, remove `--observe-only` in your overlay deliberately. `deploy/rbac/rightsize.yaml` adds `list persistentvolumes` to the read role: re-apply it |
| `v0.2.0` | `v0.5.0` | **The project was renamed: follow [Renamed to Tareline](#renamed-to-tareline-v050) first.** Then, for **Kustomize installs only:** the base no longer grants `nodes` patch and `pods/eviction` create, which only Spot draining uses. If your overlay enables Spot draining (`--enable-spot-drain` with `--observe-only` removed), add the component `operator/config/components/spot-drain` to it ([INSTALL.md](INSTALL.md#kubectl-kustomize)). The Helm chart already granted them only with `operator.enableSpotDrain=true` |

## Renamed to Tareline (v0.5.0)

The project was called **KubeCost Auto-HPA** up to `v0.2.0`. Kubecost is a trademark of IBM, so the project now uses its own
name, **Tareline**. Tareline is not affiliated with, endorsed by or sponsored by IBM or Kubecost; it still reads cost data from
the Kubecost or OpenCost APIs, and the settings for that cost source keep their names (`kubecost.url`, `auth.kubecost.*`,
`--kubecost-url`, `KUBECOST_URL`, `KUBECOST_TOKEN`).

### What changed

| Before (`v0.2.0` and earlier) | Now (`v0.5.0`) |
|---|---|
| Name KubeCost Auto-HPA | Tareline: cost-aware rightsizing for Kubernetes |
| Helm chart `kubecost-auto-hpa` (`oci://ghcr.io/santidelacarrera/charts/kubecost-auto-hpa`, `deploy/helm/kubecost-auto-hpa`) | `tareline` (`oci://ghcr.io/santidelacarrera/charts/tareline`, `deploy/helm/tareline`), version `0.5.0` |
| Images `ghcr.io/santidelacarrera/kubecost-auto-hpa-{operator,engine,redis}` | `ghcr.io/santidelacarrera/tareline-{operator,engine,redis}` |
| Namespace `kubecost-auto-hpa-system`; objects `<release>-kubecost-auto-hpa-*`; label `app.kubernetes.io/name: kubecost-auto-hpa` | `tareline-system`; `<release>-tareline-*`; `app.kubernetes.io/name: tareline` |
| API group `autoscaling.kubecost.io` | `autoscaling.tareline.dev` |
| Kind `KubeCostAutoscaler` (`kubecostautoscalers`, short name `kca`) | `CostAutoscaler` (`costautoscalers`, short name `cas`) |
| Kind `KubeCostHPA` (`kubecosthpas`, short name `kchpa`) | `CostHPA` (`costhpas`, short name `chpa`) |
| Kind `WorkloadRecommendation` in `autoscaling.kubecost.io` | `WorkloadRecommendation` in `autoscaling.tareline.dev` (short name `wrec`) |
| Annotations and labels `autoscaling.kubecost.io/*` (`pause`, `exclude`, `safe-to-evict`, `execution-mode`, `emergency-stop`, the applier's markers) | `autoscaling.tareline.dev/*`, same suffixes |
| ClusterRoles `kubecost-auto-hpa-manager`, `kubecost-rightsize-{read,apply,publish,approve}` | `tareline-manager`, `tareline-rightsize-{read,apply,publish,approve}` |
| Signed approval domain `kubecost-rightsize-approval/v1` | `tareline-rightsize-approval/v1` (approvals signed before the rename do not verify: approve again) |
| Metrics `kubecost_autoscaler_*`, `kubecost_hpa_*`, `kubecost_recommendation*`, `kubecost_audit_*`, `kubecost_license_info`, `kubecost_spot_drains_total`, `kubecost_savings_*`, `kubecost_engine_*`, `kubecost_auto_hpa_build_info` | `tareline_` with the same suffix (`tareline_autoscaler_*`, `tareline_hpa_*`, ..., `tareline_build_info`). The `..._kubecost_request_duration_seconds` and `..._kubecost_api_errors_total` suffixes keep naming the cost API |
| Alerts `KubeCostAutoscaler*`, `KubeCostHPA*`, `KubeCostRecommendation*`, `KubeCostEngineUnavailable`; alert label `kubecost_release` | `CostAutoscaler*`, `CostHPA*`, `TarelineRecommendation*`, `TarelineEngineUnavailable`; `tareline_release` |
| Engine header `X-KubeCost-Data-Source`; alert webhook headers `X-Kubecost-Alert-Signature`, `X-Kubecost-Alert-Idempotency-Key` | `X-Tareline-Data-Source`; `X-Tareline-Alert-Signature`, `X-Tareline-Alert-Idempotency-Key` |
| Engine environment `KUBECOST_ENV` | `TARELINE_ENV` (`KUBECOST_ENV` is still read when `TARELINE_ENV` is unset; deprecated) |
| Python CLI: distribution `kubecost-auto-hpa`, package `kubecost_auto_hpa`, command `kubecost-auto-hpa` | distribution `tareline`, package `tareline`, command `tareline` |
| Python engine: distribution `kubecost-engine`, package `kubecost_engine` | distribution `tareline-engine`, package `tareline_engine` |
| Dashboards `kubecost-autoscaler.json` (uid `kubecost-autoscaler`), `kubecost-auto-hpa.json` | `tareline-autoscaler.json` (uid `tareline-autoscaler`), `tareline.json` |
| Unchanged | values `kubecost.url`, `auth.kubecost.*`, `operator.kubecostMaxAttempts`; flags `--kubecost-*`; `KUBECOST_URL`, `KUBECOST_TOKEN`; the Go module path and the repository URL |

### Why this is not an in-place upgrade

Kubernetes treats `autoscaling.tareline.dev` as a different API: the old objects are not visible under the new kinds and
there is no conversion. `helm upgrade` from the old chart to the new one is not supported either (different chart name and
object names). Migrate with the procedure below, in a maintenance window, and try it on a non-production cluster first.
During steps 4 to 7 nothing autoscales: the workloads keep their current replicas and requests.

### Procedure

`OLD` is your old release name and `OLDNS` its namespace (`kch` and `kubecost-auto-hpa-system` in the old
[INSTALL.md](INSTALL.md)); `helm list -A` shows them. You need `kubectl`, `helm` and `jq`.

1. **Stop writes.** Put the old release in observe-only and wait until no `WorkloadRecommendation` is `Applying`:

   ```bash
   helm upgrade "$OLD" oci://ghcr.io/santidelacarrera/charts/kubecost-auto-hpa --version 0.2.0 -n "$OLDNS" \
     --reuse-values --set operator.observeOnly=true
   kubectl get workloadrecommendations.autoscaling.kubecost.io -A
   ```

2. **Export the objects** (keep these files: they are your backup):

   ```bash
   for r in kubecostautoscalers kubecosthpas workloadrecommendations; do
     kubectl get "$r.autoscaling.kubecost.io" -A -o json > "old-$r.json"
   done
   ```

3. **Find annotations and labels with the old prefix** on your own workloads, pods and nodes (for example `exclude`,
   `safe-to-evict`, `execution-mode`). Note them; step 8 sets them again under the new prefix:

   ```bash
   kubectl get deploy,statefulset,daemonset,pod,node -A -o json | jq -r '.items[]
     | select((.metadata.annotations // {}) + (.metadata.labels // {}) | keys | any(startswith("autoscaling.kubecost.io/")))
     | "\(.kind) \(.metadata.namespace // "-")/\(.metadata.name)"'
   ```

4. **Delete the old objects while the old operator still runs**, so that its finalizer restores the original pod
   resources of each `KubeCostHPA` and the fallback HPAs of each `KubeCostAutoscaler` are garbage-collected:

   ```bash
   kubectl delete kubecostautoscalers.autoscaling.kubecost.io,kubecosthpas.autoscaling.kubecost.io,workloadrecommendations.autoscaling.kubecost.io --all -A --wait
   ```

5. **Uninstall the old release and remove the old CRDs** (Helm never deletes CRDs; this deletes any object left under them):

   ```bash
   helm uninstall "$OLD" -n "$OLDNS"
   kubectl delete crd kubecostautoscalers.autoscaling.kubecost.io kubecosthpas.autoscaling.kubecost.io \
     workloadrecommendations.autoscaling.kubecost.io
   kubectl delete clusterrole kubecost-rightsize-read kubecost-rightsize-apply kubecost-rightsize-publish \
     kubecost-rightsize-approve --ignore-not-found   # only if you applied deploy/rbac/rightsize.yaml
   ```

6. **Install Tareline** with your reviewed values (rename `kubecost-auto-hpa` in your values files: image repositories,
   Secret names you chose, dashboards and alert routes that match on old metric or alert names). The chart installs its CRDs:

   ```bash
   helm upgrade --install kch oci://ghcr.io/santidelacarrera/charts/tareline --version 0.5.0 \
     --namespace tareline-system --create-namespace -f reviewed-values.yaml
   kubectl get crd costautoscalers.autoscaling.tareline.dev costhpas.autoscaling.tareline.dev \
     workloadrecommendations.autoscaling.tareline.dev
   ```

   Re-create the Secrets the release reads (`auth.*.secretName`, `tls.engine.*`, the licence) in the new namespace, and
   re-apply `deploy/rbac/rightsize.yaml` and its bindings with the new role names if you use the `rightsize` CLI roles.

7. **Recreate the objects under the new kinds.** This rewrites the group, the kind and the annotation and label prefix, and
   drops the server-set fields and the status:

   ```bash
   for r in kubecostautoscalers kubecosthpas workloadrecommendations; do
     jq '.items |= map(
           del(.status, .metadata.uid, .metadata.resourceVersion, .metadata.creationTimestamp, .metadata.generation,
               .metadata.managedFields, .metadata.finalizers, .metadata.ownerReferences)
           | .apiVersion = "autoscaling.tareline.dev/v1alpha1"
           | .kind |= sub("^KubeCost"; "Cost")
           | .metadata.annotations |= ((. // {}) | with_entries(.key |= sub("^autoscaling\\.kubecost\\.io/"; "autoscaling.tareline.dev/")))
           | .metadata.labels |= ((. // {}) | with_entries(.key |= sub("^autoscaling\\.kubecost\\.io/"; "autoscaling.tareline.dev/"))))' \
       "old-$r.json" > "new-$r.json"
   done
   kubectl apply --dry-run=server -f new-kubecostautoscalers.json -f new-kubecosthpas.json
   kubectl apply -f new-kubecostautoscalers.json -f new-kubecosthpas.json
   ```

   Set `dryRun: true` on the recreated objects first if you want to watch a few decisions before they act. A
   `WorkloadRecommendation` loses its status (phase and approval) when it is recreated, and approvals signed before the rename
   do not verify, so re-publish recommendations with `rightsize plan --publish` and approve them again rather than applying
   `new-workloadrecommendations.json`.

8. **Set the workload annotations and labels again** under `autoscaling.tareline.dev/` (from step 3), for example
   `kubectl annotate deploy api -n shop autoscaling.tareline.dev/exclude=true autoscaling.kubecost.io/exclude-`.

9. **Update what reads the old names:** Grafana dashboards and Prometheus alert rules or routes that use `kubecost_*` metrics,
   `kubecost_release` or the old alert names (the bundled ones are already renamed), clients that read the
   `X-KubeCost-Data-Source` header or verify `X-Kubecost-Alert-*` webhook headers, `KUBECOST_ENV` in your own deployments
   (rename it to `TARELINE_ENV`), scripts that call `kubectl get kca`/`kchpa`, and `pip install` of the Python packages.

10. **Check:** pods ready, `kubectl get costautoscalers,costhpas,wrec -A` lists the recreated objects with healthy conditions,
    `kubectl get crd | grep kubecost.io` prints nothing, and the operator logs show the mode you expect. Then restore your
    previous mode.

Rolling back to `v0.2.0` is the same procedure in reverse (export the new objects, delete them, uninstall, delete the new
CRDs, install the old chart, recreate under the old kinds). Keep the `old-*.json` files until the new install is verified.

## Deprecation policy

A deprecated value, flag or field keeps working for at least one minor version, is marked in the place people read (the
`values.yaml` comment, `--help`, the CRD description) and is listed in the changelog under "Deprecated" with its removal
version.
