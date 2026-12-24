output "image_repository" {
  value       = "${local.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.lab.repository_id}"
  description = "Push the image here: <this>/run."
}

output "model_key_secret" {
  value       = google_secret_manager_secret.model_key.secret_id
  description = "Add the model key as a version of this secret, by hand."
}

output "job" {
  value = one(google_cloud_run_v2_job.run[*].name)
}
