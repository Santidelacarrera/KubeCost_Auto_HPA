output "namespace" {
  value       = var.namespace
  description = "Namespace where Tareline is deployed."
}

output "release_name" {
  value       = helm_release.tareline.name
  description = "Helm release name of the deployment."
}

output "chart_version" {
  value       = helm_release.tareline.version
  description = "Version of the deployed Helm chart."
}

output "status" {
  value       = helm_release.tareline.status
  description = "Status of the Helm release."
}
