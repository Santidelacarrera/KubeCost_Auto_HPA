terraform {
  required_version = ">= 1.3.0"
  required_providers {
    helm = {
      source  = "hashicorp/helm"
      version = ">= 2.17.0, < 3.0.0"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = ">= 2.20.0, < 3.0.0"
    }
  }
}

locals {
  # Named inputs take precedence; a second set block for the same name would
  # otherwise let custom values silently disable observe-only.
  helm_values = merge(var.custom_helm_values, {
    "operator.observeOnly"   = tostring(var.dry_run)
    "operator.replicas"      = tostring(var.operator_replicas)
    "engine.replicas"        = tostring(var.engine_replicas)
    "redis.enabled"          = tostring(var.redis_enabled)
    "serviceMonitor.enabled" = tostring(var.service_monitor_enabled)
  })
}

resource "kubernetes_namespace" "kubecost_auto_hpa" {
  count = var.create_namespace ? 1 : 0

  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/name"             = "kubecost-auto-hpa"
      "app.kubernetes.io/managed-by"       = "terraform"
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "helm_release" "kubecost_auto_hpa" {
  name       = var.release_name
  repository = var.chart_path == "" ? "oci://ghcr.io/santidelacarrera/charts" : null
  chart      = var.chart_path == "" ? "kubecost-auto-hpa" : var.chart_path
  version    = var.chart_path == "" ? var.chart_version : null
  namespace  = var.namespace

  create_namespace = false
  # PostgreSQL standbys intentionally stay unready until they own the session
  # lock. Waiting for every replica would time out a healthy single-writer setup.
  wait            = var.engine_replicas == 1
  atomic          = var.engine_replicas == 1
  cleanup_on_fail = true
  timeout         = 600

  dynamic "set" {
    for_each = local.helm_values
    content {
      name  = set.key
      value = set.value
    }
  }

  depends_on = [
    kubernetes_namespace.kubecost_auto_hpa
  ]
}
