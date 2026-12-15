# Enterprise Terraform Module for Tareline

This module installs **Tareline** on standard Kubernetes, GKE or AKS. AWS/EKS is outside the supported scope. It defaults to observe-only, one engine replica and no required Prometheus Operator CRDs. Without a local chart path, it uses the published OCI chart:
`oci://ghcr.io/santidelacarrera/charts/tareline:0.5.0` (the first release under the name Tareline; earlier releases were published as `charts/kubecost-auto-hpa`, see docs/UPGRADE.md)

---

## Usage Example

```hcl
module "tareline" {
  source = "./deploy/terraform"

  namespace           = "tareline-system"
  create_namespace    = true
  chart_version       = "0.5.0"
  # Use the checkout for new features; omit chart_path to select the published version.
  chart_path          = abspath("${path.root}/deploy/helm/tareline")
  dry_run             = true # Maps to operator.observeOnly
  operator_replicas   = 2
  engine_replicas     = 1
  redis_enabled       = true
  service_monitor_enabled = false # Enable only when Prometheus Operator CRDs exist

  custom_helm_values = {
    "engine.resources.limits.cpu" = "1000m"
    "engine.resources.limits.memory" = "512Mi"
  }
}
```

---

## Inputs

| Name | Type | Default | Description |
|---|---|:---:|---|
| `namespace` | string | `"tareline-system"` | Target Kubernetes namespace. |
| `create_namespace` | bool | `true` | Create namespace with restricted Pod Security Standards. |
| `chart_version` | string | `"0.5.0"` | OCI chart version. |
| `chart_path` | string | empty | Optional local chart; takes precedence over the OCI chart/version. |
| `dry_run` | bool | `true` | Observe-only; false explicitly permits policy-gated workload changes. |
| `operator_replicas` | number | `2` | Number of operator controller replicas. |
| `engine_replicas` | number | `1` | More than one requires a shared PostgreSQL Secret in Helm values. |
| `redis_enabled` | bool | `true` | Deploy internal telemetry cache. |
| `service_monitor_enabled` | bool | `false` | Scrape metrics with Prometheus Operator when its CRDs exist. |
| `custom_helm_values` | map(string) | `{}` | Optional Helm key-value overrides. |

---

## Outputs

| Name | Description |
|---|---|
| `namespace` | Deployed namespace. |
| `release_name` | Name of the Helm release. |
| `chart_version` | Version of the installed OCI chart. |
| `status` | Helm release deployment status. |

Named inputs take precedence over matching `custom_helm_values` entries, so custom
settings cannot silently disable observe-only. Secrets must be referenced by name;
do not put tokens, passwords or private keys into Terraform values/state.

The current production profile requires `engine.environment=production`, durable
storage, `auth.engine.secretName`, `auth.engine.tenantId` and Redis. Bundled Redis
must use `redis.maxmemoryPolicy=noeviction`. Configure TLS Secret references as
described in [INSTALL.md](../../docs/INSTALL.md). These new settings require the
current local chart or a later published version containing them.

Single-engine installations use Helm wait and atomic rollback. Multiple-engine
PostgreSQL installations disable wait/atomic because standbys intentionally stay
unready until they own the writer lock. Verify one ready Service endpoint explicitly;
this does not provide PostgreSQL server HA. See [OPERATIONS.md](../../docs/OPERATIONS.md).

The block-form configuration is bounded to the [Helm provider 2.x contract](https://registry.terraform.io/providers/hashicorp/helm/2.17.0/docs/resources/release).
Provider selections belong in the caller's `.terraform.lock.hcl`.

Validation uses Terraform 1.14.0; mock plan tests require Terraform 1.7 or later and
create no cloud resources. Run `terraform fmt -check -recursive`,
`terraform init -backend=false`, `terraform validate` and `terraform test`.
Static validation and mock plans do not establish a successful production apply;
CI does not run `terraform apply`.
