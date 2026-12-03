# Operations guide

## Before you enable it

1. **Kubernetes ≥ 1.33** (in-place resize through `pods/resize`). Check: `kubectl api-resources | grep resize` is not enough; patch a test pod's CPU with `kubectl patch pod X --subresource resize ...`.
2. Target containers need a **CPU request** (and a memory request if `spec.memory` is used) and
   `resizePolicy: [{resourceName: cpu, restartPolicy: NotRequired}]`. The operator refuses `RestartContainer`.
3. Prometheus must expose RPS, p99 latency and per-pod CPU. If your metrics are not named `http_requests_total` /
   `http_request_duration_seconds`, set `spec.metrics.*Query` (templates may use `{{.Namespace}}` and `{{.PodRegex}}`):

   ```yaml
   spec:
     metrics:
       rpsQuery: 'sum(rate(nginx_ingress_controller_requests{namespace="{{.Namespace}}",service="{{.PodRegex}}"}[2m]))'
       p99Query: 'histogram_quantile(0.99, sum by (le)(rate(my_latency_bucket{namespace="{{.Namespace}}"}[2m]))) * 1000'
   ```
   Units: RPS = total req/s of all pods, p99 in **ms**, CPU in **millicores per pod**, memory in **MiB per pod**.
4. Do **not** put a second HPA on a Deployment that uses `spec.replicas`.

## Rolling out safely

1. Create the `KubeCostHPA` with `dryRun: true`. Read `kubectl get kchpa -o wide` and the `LastReason` in `status`: it
   states what the operator *would* do.
2. When decisions look right, set `dryRun: false`. Start with a low-risk workload and a generous `slo.p99LatencyMs`.
3. Pods that already exist are resized in place; new pods start from the Deployment template and are converged on the next
   reconcile. Deleting the `KubeCostHPA` returns the pods to the template resources (finalizer) — replica changes are not reverted.

## Recommended alerts

Enable `prometheusRule.enabled` in the Helm chart, or copy these:

| Alert | Expression | Why |
|---|---|---|
| Budget frozen | `kubecost_hpa_budget_frozen == 1` for 10m | Growth is blocked: SLO risk. |
| Spot drain failing | `increase(kubecost_spot_drains_total{result="failed"}[15m]) > 0` | Workloads may be interrupted ungracefully. |
| Operator down | `absent(up{job=~".*kubecost-auto-hpa.*"} == 1)` | Nothing is being evaluated. |
| Resize churn | `sum(increase(kubecost_hpa_resizes_total[1h])) by (namespace,name) > 12` | Flapping: widen `cooldown` or the SLO band. |

Useful panels (Grafana dashboard in `deploy/compose/grafana/dashboards`): cost per request, estimated hourly savings,
accumulated savings (`kubecost_hpa_savings_usd_total`), desired CPU, resizes by action.

## Failure behaviour

| Failure | Behaviour |
|---|---|
| Prometheus down | Last reading (≤ 15 min old) is used; otherwise **no action**, `Ready=False/NoMetrics`. |
| Engine down | No action, `Ready=False/EngineError`. |
| KubeCost down | `budget.onSpendUnavailable`: `Ignore` (default) or `FreezeGrowth`. |
| Redis down | Metrics are fetched directly and the cooldown falls back to `status.lastResizeTime`; scaling continues. |
| Operator restarts | State lives in the CR `status`; pods converge to `status.desired*` on the next reconcile. |
| Resize in flight / infeasible | The pod is skipped and retried on the next reconcile. |
| Spot node drain blocked by a PDB | Evictions are retried until `--drain-timeout`, then the node is left cordoned and retried. |

## Securing the data path

- Engine: `auth.engine.secretName` (bearer token) and `tls.engine.*` (TLS, mTLS) in the Helm chart.
- Prometheus / KubeCost: `operator.extraArgs` with `--prometheus-ca-file`, `--prometheus-bearer-token-file`, `--kubecost-*` (mount the secret with `operator.extraVolumes`).
- Redis: `--redis-tls --redis-ca-file=... [--redis-client-cert/--redis-client-key]` and `REDIS_PASSWORD`; enable `networkPolicy.enabled`.

## Upgrading Kubernetes / dependencies

`k8s.io/*` and `controller-runtime` move together and by hand (Dependabot only proposes patch updates):
bump all of them, run `make -C operator manifests`, then `make test`, `make envtest` and the `e2e-kind` CI job.

## Troubleshooting

- `Ready=False, reason=NoMetrics` → run the query printed in the message in Prometheus; check `spec.metrics`.
- `ResizeRefused` event → the container's `resizePolicy` is `RestartContainer`.
- Nothing happens and `LastReason` says *within band* → p99 is between 50 % and 90 % of the SLO: working as intended.
- Pods keep their old size after a rollout → expected until the next reconcile (≤ `interval`).


## Observe-only (global switch)

The chart installs the operator with `--observe-only=true` (`operator.observeOnly`). In this mode every resource is evaluated and
its decisions are reported (status, events, metrics) but **nothing is written**: no replica change, no in-place resize, no fallback
HPA, no Spot cordon/drain (that controller is not started). `spec.dryRun` per resource still works and is additive. To let the
operator act, review the reported decisions first, then `helm upgrade --set operator.observeOnly=false`.
Check it: `kubectl get kca -o jsonpath='{.items[*].status.conditions[?(@.type=="ScalingActive")].reason}'` should print `ObserveOnly`.
Not implemented here: per-namespace allow/deny lists, maintenance windows, approvals, canary, rollback on SLO degradation (see the report).
## Engine readiness and PostgreSQL failover

`/healthz` checks that the HTTP server is alive. `/readyz` queries the state store and
pings Redis when configured, returning 503 if either dependency fails. The mTLS chart
uses an exec probe against a separate listener bound to pod loopback.

For process failover, configure `engine.postgres.secretName` and `engine.replicas=2`.
Use a shared, durable PostgreSQL database, a verified TLS connection for remote
databases, and a direct or session-pooled connection. One engine holds the PostgreSQL
session lock. Standbys wait for it, then reload committed state before serving.
One ready pod is expected. For this configuration, check the engine Service's
ready endpoints after applying Helm changes. Helm `--wait` expects every replica
to become ready and is unsuitable for the standby Deployment. Session loss and
chart upgrades can interrupt requests while the replacement starts. This
configuration does not provide PostgreSQL failover itself or guarantee
zero-downtime upgrades. Keep backups and test recovery.

On SIGTERM the active engine stops accepting new requests, waits for requests
already in progress and then releases its database session for the standby.

Local Docker validation on 2026-11-19 also exercised SIGKILL and termination of
the active PostgreSQL session. The standby recovered persisted registration
state and accepted new writes in all three cases. Run
`KCA_FAILOVER_SMOKE=1 python -m pytest validation/test_failover_runtime.py -q -s`
to reproduce against disposable containers. The same smoke suite also
disconnects the active engine from its Docker network while PostgreSQL and the
standby stay connected. In standby mode the PostgreSQL session uses TCP keepalives
at both ends so a disconnected owner eventually releases its advisory lock.

### Losing the PostgreSQL primary

For a database service with a writer endpoint, use that endpoint in the engine
Secret. With two direct PostgreSQL hosts, libpq can select a writable server
each time an engine starts. Both names need to match their TLS certificates.
A password-free example of the DSN shape follows.

```text
postgresql://engine@pg-a.example:5432,pg-b.example:5432/control?target_session_attrs=read-write&sslmode=verify-full
```

The engine acquires a session advisory lock on the selected server. If two
independent servers accept writes, each can grant its own lock. Fence the old
primary before promoting a standby. The database operator or managed service
owns that decision. Confirm the replication mode and the last acknowledged
writes before returning traffic. [PostgreSQL failover](https://www.postgresql.org/docs/17/warm-standby-failover.html)
and [libpq connection parameters](https://www.postgresql.org/docs/17/libpq-connect.html).

In the disposable PostgreSQL 17 drill, two engines connect with the read-only
host first. The test waits for synchronous streaming on separate volumes,
removes the primary and its data, then explicitly promotes the standby. It
checks the writer lock, tenant registrations, a valid credential, a revoked
credential and a new registration over HTTP. It then provisions a fresh
physical standby and reads a subsequent revocation directly from that server.
The promoted server accepts writes while the second copy is being rebuilt.
An installation that requires two durable copies for every write must hold
traffic until synchronous replication has resumed.

```sh
KCA_FAILOVER_SMOKE=1 python -m pytest validation/test_failover_runtime.py -k database-replica-promotion --junitxml=promotion.xml
```

The JUnit suite records elapsed seconds from the primary kill to verified
service and to verified redundancy. Measure those intervals with the target
database size, storage, failure detection and traffic to set recovery objectives.
Two tenant-bound clients each submit one uniquely identified telemetry event
every half second plus request latency. Both must complete at least a minute
of writes before the primary is killed. They keep trying through the outage
and switch to the recovered endpoint when the drill finds its ready writer.
The drill compares both client ledgers with tenant-scoped HTTP reads **before**
retrying events that lacked a response. It reuses their event IDs, checks the
final timestamps and values, and checks that the rebuilt standby contains
exactly the expected tenant/event pairs. The JUnit properties distinguish
acknowledged writes from uncertain outcomes and their reconciliation. They
also report per-tenant p50, p95, p99 and maximum latency for acknowledged
requests. Those latency figures exclude failed attempts during the outage.
For an artifact acceptance run, set `KCA_FAILOVER_ENGINE_IMAGE` to an existing
local image ID or reference when invoking pytest directly. The test resolves
the image ID before starting either engine and records it in the JUnit output.
CI builds the engine from the checkout by default.

With bundled Redis the chart derives its DNS name from the release. With external
Redis, set `telemetry.redisUrl` explicitly if the engine should use it.

For authenticated external Redis, prefer `telemetry.redisUrlSecret.name` and
`key` so the URL comes from a Secret. The production profile sets
`RATE_LIMIT_REQUIRE_REDIS=true`: losing Redis makes `/readyz` and authenticated
requests return 503; `/healthz` still reports the live process. It never falls
back to local counters in that profile. `redis.maxmemoryPolicy=noeviction` keeps
memory pressure from deleting quota counters. The production profile requires
bundled Redis to use a retained PVC, AOF and `appendFsync=always`. Its Deployment
uses `Recreate` so two Redis writers do not mount the same volume during rollout.
Development defaults remain ephemeral. Enabling persistence for an existing
ephemeral instance starts new counters; it does not migrate its in-memory quota
windows. Schedule that transition explicitly or migrate to durable external Redis.

The disposable crash test (`KCA_REDIS_DURABILITY=1 python -m pytest
validation/test_redis_durability.py -q`) fills a daily quota, verifies noeviction
under memory pressure, sends SIGKILL and checks the counter, TTL and rejection
after restart. AOF is not replication or protection against volume loss. Back up
the volume according to the required recovery window and monitor disk capacity,
memory, AOF errors and startup time. Keep memory headroom above `maxmemory` for AOF
buffers and rewrites; the production profile requests 192Mi and limits 512Mi for
the default 128mb dataset. Retained PVCs require explicit storage lifecycle and
cost management after uninstall. External Redis needs equivalent durability and
eviction settings managed by its owner.

### Recover the bundled Redis after loss of its PVC

The bundled Redis 7 stores a manifest, base and incremental AOF files together.
Use a read-only mount of a **stopped** Redis volume or a consistent frozen
snapshot. Copying files from a running writer can mix different rewrites.
[Redis persistence documentation](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/)

1. Run the following inside the deployed Redis image with the repository script
   mounted at `/tools/redis_aof_copy.sh`. Run as UID/GID 999, mount the source at
   `/source` read-only, and mount an empty, writable backup directory on
   independent storage at `/backup`. Keep the files and their contents private.

   ```sh
   sh /tools/redis_aof_copy.sh backup /source /backup
   ```

2. After a successful exit, record the printed SHA-256 and the source snapshot
   time in a protected inventory separate from the backup. Use a new directory
   for each backup. Choose the interval according to how many acknowledged
   requests you can reconstruct between copies.
3. For recovery, keep Redis and engine traffic stopped. Mount the backup
   read-only at `/backup` and a fresh writable volume at `/data`. Supply the
   digest from the inventory.

   ```sh
   sh /tools/redis_aof_copy.sh restore /backup /data "$EXPECTED_SHA256"
   ```

4. Start the same Redis version with the production AOF settings. Check
   `redis-cli INFO persistence`, the expected quota counters and their absolute
   expirations. A backup only contains consumption through its snapshot time.
   Reconcile subsequent usage or keep affected traffic closed until its quota
   window expires. Then check engine readiness and reopen traffic.

The helper validates the staged manifest with `redis-check-aof`, flushes the
copy to disk and publishes it by renaming a directory on the destination
filesystem. An occupied destination is refused. If a killed helper leaves
`.kca-redis-copy`, inspect that volume and retry on a fresh empty mount. The
Docker drill in `validation/test_redis_durability.py` removes the original volume
before opening the restored copy and checks the original quota expiry.

The 2026-11-27 failover suite also kills and restarts the PostgreSQL server. With
engine restart-on-failure it verifies one active writer, persisted registration,
usable valid credentials and continued rejection of revoked credentials. This
tests crash recovery against the same database volume, not a replicated database
failover or an availability SLO. Production orchestration must restart failed
engine processes; PostgreSQL backup/restore and HA remain separate controls.

In production, a configured service-token tenant with an empty `ENGINE_TOKEN`
makes readiness return 503 (`engine_credential`) while health remains 200. Restore
the credential in its Secret and roll out the engine; probe health alone is not
sufficient to confirm that the service can authenticate its operator.

The verified webhook shortcut holds at most 4096 events per process. Persistent
Stripe event IDs in SQLite/PostgreSQL enforce deduplication after cache eviction
and process restart; in-memory-only deployments do not provide that guarantee.

## User credential rotation

Schedule a check with the credential supplied by your secret store as the `KCA_CREDENTIAL` environment variable.

```sh
python scripts/check_credential_expiry.py --url https://engine.example.com --warn-days 14
```

The command prints a JSON status object. Use the exit code to route alerts in CI or a scheduled job.

| Exit code | Meaning |
|---|---|
| `0` | Expiry is beyond the warning threshold |
| `1` | Expiry is at or within the warning threshold |
| `2` | Expiry is unknown for a valid engine or admin environment token |
| `3` | The check failed, including authentication failures for expired or revoked keys |

Use the HTTPS engine origin. Plain HTTP is available for local testing with a loopback IP literal. The checker rejects redirects.

Send an authenticated `POST /v1/users/me/rotate` with an empty JSON object to replace the user key that signed the request. Store the replacement from the response in the caller's secret store. It retains the previous expiry and is limited to the user's current role and the old key's scopes. Previously issued keys keep working until rotated, revoked or expired. The database commits revocation, replacement and account binding together. If a client loses the response after commit, a user manager can issue a fresh credential through `/v1/users/credentials` and revoke the undelivered key by its ID.

To extend the lifetime, have a manager issue a fresh user-bound key through `/v1/users/credentials` or a machine key through `/v1/auth/keys`. Switch the caller to the new key before revoking the old one.

Account managers can submit just the changed fields to `POST /v1/users/update` with the account ID and current integer version. Read the current account before retrying a conflicting update.

### Reapply revocations after recovery

An old backup can contain a key that was valid when the backup was taken. Export the latest revocation inventory from the authoritative database after rotations and revocations, and keep it in protected storage independent of the backup. Each entry contains the tenant, key ID and creation time. Use a new destination file for each export.

For SQLite, keep the `sha256` returned by the backup command in that protected
inventory. Set `EXPECTED_SHA256` to the digest recorded for the selected backup.
Verified restore accepts a standalone backup file, checks a private copy before
replaying decisions and requires a new destination free of SQLite journal files.
The published database has its own digest after revocations are applied.

```sh
python hack/control_plane_backup.py export-revocations --source live.db --destination revoked.json
python hack/control_plane_backup.py restore --source old.db --destination recovered.db --expected-sha256 "$EXPECTED_SHA256" --revocations revoked.json
```

For PostgreSQL use `hack/restored_profiles.py --database NAME export-revocations --output revoked.json` with a read-only connection to the authoritative database in `KCA_RESTORED_POSTGRES_DSN`. Then point that variable at the isolated restored database and run `hack/restored_profiles.py --database NAME replay --revocations revoked.json` before starting the engine. Replay also accepts `--decisions` for account corrections. Revocations recorded after the latest export need a fresh inventory or manual review.

## Assisted node consolidation

The executor refreshes the candidate before each node patch and retries at most
three times when the CLI reports failure. Heartbeat timestamps and resource
versions may advance, but the UID, reservation, labels, spec, readiness/pressure
conditions and capacity must match the preflight state. Each patch still tests
UID and the latest resource version atomically. A matching committed reservation
can confirm an ambiguous response; changed safety state requires investigation.

Register the target under its `kube-system` namespace UID as the cluster ID. Label
eligible nodes `autoscaling.kubecost.io/consolidation-enabled=true`. At least one
ready, schedulable node must remain outside that pool. Create an assisted plan and
approve it using a second principal. Start a claim within the plan's five-minute window
using an API key with `enterprise:read` and `consolidation:execute`.

```sh
python hack/consolidate_node.py --api https://engine.example.com --tenant my-org \
  --plan PLAN_ID --node NODE --context CONTEXT --cluster-uid KUBE_SYSTEM_UID
```

Supply the key through `KCA_CONSOLIDATION_TOKEN`. The executor needs read access to
nodes, pods and the `kube-system` namespace, and permission to patch nodes. It checks
the cluster identity, current inventory and server-side dry run before claiming a
plan. The default `empty-only` strategy cordons one empty candidate and records
the result. Rerun with the same credential to reconcile an interrupted empty-node
claim.

To approve eviction, set `execution_strategy: stateless-eviction` when creating
the assisted plan. The approval covers up to five pods of healthy Deployments
with two or more replicas and the Deployment label
`autoscaling.kubecost.io/eviction-enabled=true`. Each Deployment needs a
same-named PDB whose `matchLabels` selector matches the Deployment. It must allow
one eviction and protect at least all but one replica. The executor needs access
to read Deployments, ReplicaSets and PDBs and create `pods/eviction`.
It asks the API server to dry-run each eviction, submits one at a time and waits
for a new Ready pod on another node before proceeding. It stops on budget denial,
owner or inventory changes, or a scheduling timeout and attempts to uncordon.
After an interrupted eviction, stop the original executor and rerun its command
with the same credential and `--recover`. The API verifies claim ownership
before the executor releases the plan's cordon. Recovery can be retried after
another interruption. Pods already relocated stay at their destinations.
If the node is cordoned by another actor, inspect its reservation before proceeding.
An operator can review the plan annotation and undo the cordon with
`kubectl --context CONTEXT uncordon NODE`. After inspecting the node, clear the
plan marker with `kubectl --context CONTEXT annotate node NODE autoscaling.kubecost.io/consolidation-plan-`.
The cluster autoscaler decides when to release the node. Uncordoning restores
scheduling capacity. It cannot restore a pod that was already evicted.
