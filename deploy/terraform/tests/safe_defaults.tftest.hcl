mock_provider "helm" {}
mock_provider "kubernetes" {}

run "safe_defaults" {
  command = plan
  variables {
    custom_helm_values = { "operator.observeOnly" = "false" }
  }
  assert {
    condition     = one([for setting in helm_release.kubecost_auto_hpa.set : setting.value if setting.name == "operator.observeOnly"]) == "true"
    error_message = "Observe-only must default to true and custom values must not override the explicit module input."
  }
  assert {
    condition     = one([for setting in helm_release.kubecost_auto_hpa.set : setting.value if setting.name == "engine.replicas"]) == "1"
    error_message = "Default engine replicas must be compatible with a single writer."
  }
  assert {
    condition     = alltrue([for setting in helm_release.kubecost_auto_hpa.set : !contains(["dryRun", "operator.replicaCount", "engine.replicaCount"], setting.name)])
    error_message = "Unsupported Helm keys must never enter the release."
  }
  assert {
    condition     = helm_release.kubecost_auto_hpa.wait && helm_release.kubecost_auto_hpa.atomic
    error_message = "Single-replica installations must wait and roll back on failure."
  }
}

run "explicit_writes_and_postgres_standby" {
  command = plan
  variables {
    dry_run            = false
    operator_replicas  = 3
    engine_replicas    = 2
    custom_helm_values = { "engine.postgres.secretName" = "engine-postgres" }
  }
  assert {
    condition     = one([for setting in helm_release.kubecost_auto_hpa.set : setting.value if setting.name == "operator.observeOnly"]) == "false"
    error_message = "An explicit opt-in must reach the actual observe-only flag."
  }
  assert {
    condition     = !helm_release.kubecost_auto_hpa.wait && !helm_release.kubecost_auto_hpa.atomic
    error_message = "Standbys intentionally remain unready and must not force Helm to wait for every replica."
  }
  assert {
    condition     = one([for setting in helm_release.kubecost_auto_hpa.set : setting.value if setting.name == "operator.replicas"]) == "3"
    error_message = "Replica inputs must use the chart's supported key."
  }
}
