terraform {
  required_version = ">= 1.9"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = local.region
}

locals {
  region = "us-central1"

  apis = toset([
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudresourcemanager.googleapis.com", # project role grants
    "compute.googleapis.com",              # the default compute identity, which Cloud Build runs as
    "firestore.googleapis.com",
    "iam.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ])

  # Only what was set: an unset model setting leaves the default in run_local.py.
  flags = { for flag, value in {
    "--model"             = var.model
    "--base-url"          = var.base_url
    "--in-usd-per-1m"     = var.in_usd_per_1m
    "--out-usd-per-1m"    = var.out_usd_per_1m
    "--key-env"           = var.model_key_env_name
    "--max-usd"           = tostring(var.max_usd)
    "--max-model-calls"   = tostring(var.max_model_calls)
    "--token-ceiling"     = tostring(var.token_ceiling)
    "--max-output-tokens" = tostring(var.max_output_tokens)
  } : flag => value if value != "" }

  # The run starts only if the self-check says the sandbox holds here. Single quotes are safe: no value may hold one.
  command = join(" ", concat(
    ["python /app/lab/cloud/selfcheck.py && exec python /app/lab/cloud/run_local.py /app/pack /tmp/work"],
    ["--store firestore --run-id \"$CLOUD_RUN_EXECUTION\""],
    [for flag, value in local.flags : "${flag} '${value}'"],
  ))
}

resource "google_project_service" "needed" {
  for_each           = local.apis
  service            = each.value
  disable_on_destroy = false # other things in the project may use them
}

# Run records. `terraform destroy` leaves the database and its data in place (the provider's default).
resource "google_firestore_database" "runs" {
  name        = "(default)"
  location_id = local.region
  type        = "FIRESTORE_NATIVE"
  depends_on  = [google_project_service.needed]
}

resource "google_artifact_registry_repository" "lab" {
  repository_id = "lab"
  location      = local.region
  format        = "DOCKER"
  depends_on    = [google_project_service.needed]
}

# Who the job runs as: it may keep run records and read the model key, nothing else.
resource "google_service_account" "run" {
  account_id = "lab-run"
  depends_on = [google_project_service.needed]
}

resource "google_project_iam_member" "run_records" {
  project    = var.project_id
  role       = "roles/datastore.user"
  member     = "serviceAccount:${google_service_account.run.email}"
  depends_on = [google_project_service.needed]
}

# The secret only: its value is added by hand, so it is never in the repository or the Terraform state.
resource "google_secret_manager_secret" "model_key" {
  secret_id = "lab-model-key"
  replication {
    auto {}
  }
  depends_on = [google_project_service.needed]
}

resource "google_secret_manager_secret_iam_member" "model_key" {
  secret_id = google_secret_manager_secret.model_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.run.email}"
}

# Cloud Build runs as the default compute identity. A project may give it no roles (ours), or Editor already.
data "google_compute_default_service_account" "build" {
  depends_on = [google_project_service.needed]
}

resource "google_project_iam_member" "build" {
  for_each   = toset(["roles/logging.logWriter", "roles/storage.objectViewer"])
  project    = var.project_id
  role       = each.value
  member     = "serviceAccount:${data.google_compute_default_service_account.build.email}"
  depends_on = [google_project_service.needed]
}

resource "google_artifact_registry_repository_iam_member" "build_push" {
  location   = local.region
  repository = google_artifact_registry_repository.lab.repository_id
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${data.google_compute_default_service_account.build.email}"
}

resource "google_cloud_run_v2_job" "run" {
  count               = var.image == "" ? 0 : 1
  name                = "lab-run"
  location            = local.region
  deletion_protection = false

  template {
    task_count = 1
    template {
      service_account = google_service_account.run.email
      max_retries     = 0       # a retry would spend the money again
      timeout         = "3900s" # past the pack's 60 minute deadline, so a long run ends with a verdict
      containers {
        image   = var.image
        command = ["sh", "-c"]
        args    = [local.command]
        resources {
          limits = { cpu = "2", memory = "4Gi" }
        }
        env {
          name  = "GOOGLE_CLOUD_PROJECT"
          value = var.project_id
        }
        env {
          name = var.model_key_env_name
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.model_key.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_firestore_database.runs,
    google_project_iam_member.run_records,
    google_secret_manager_secret_iam_member.model_key,
  ]
}
