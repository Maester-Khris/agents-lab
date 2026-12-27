# Offline: the Google provider is mocked, so nothing is read from or written to a project.
mock_provider "google" {}

variables {
  project_id         = "test-project"
  model_key_env_name = "MY_MODEL_KEY"
  max_usd            = 0.5
  max_model_calls    = 50
  token_ceiling      = 400000
  max_output_tokens  = 4000
  # `terraform test` also loads terraform.tfvars, so anything it may set is pinned here.
  image          = ""
  model          = ""
  base_url       = ""
  in_usd_per_1m  = ""
  out_usd_per_1m = ""
  sandbox_image  = ""
}

run "no_image_no_job" {
  command = plan

  assert {
    condition     = length(google_cloud_run_v2_job.run) == 0
    error_message = "the job must wait for an image"
  }
}

run "the_job_runs_once_and_only_after_the_self_check" {
  command = plan
  variables {
    image = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
  }

  assert {
    condition = (
      google_cloud_run_v2_job.run[0].template[0].task_count == 1
      && google_cloud_run_v2_job.run[0].template[0].template[0].max_retries == 0
      && google_cloud_run_v2_job.run[0].template[0].template[0].timeout == "3900s"
      && google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].resources[0].limits["cpu"] == "2"
      && google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].resources[0].limits["memory"] == "4Gi"
    )
    error_message = "one task, no retry, a 65 minute limit, 2 CPU and 4 GiB"
  }

  assert {
    condition = startswith(
      google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0],
      "python /app/lab/cloud/selfcheck.py && exec python /app/lab/cloud/run_local.py /app/pack /tmp/work ",
    )
    error_message = "the run must start only if the self-check passes"
  }

  assert {
    condition = alltrue([for part in [
      "--store firestore", "--run-id \"$CLOUD_RUN_EXECUTION\"", "--key-env 'MY_MODEL_KEY'", "--max-usd '0.5'",
      "--max-model-calls '50'", "--token-ceiling '400000'", "--max-output-tokens '4000'",
    ] : strcontains(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0], part)])
    error_message = "the run record must be kept and every cap passed"
  }

  assert {
    condition = alltrue([for flag in ["--model ", "--base-url", "--in-usd-per-1m", "--out-usd-per-1m"] :
    !strcontains(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0], flag)])
    error_message = "unset model settings must leave the default model in place"
  }
}

run "your_own_model_is_passed_on" {
  command = plan
  variables {
    image          = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
    model          = "openai/mine"
    base_url       = "https://gateway.example.com/v1"
    in_usd_per_1m  = 1
    out_usd_per_1m = 2
  }

  assert {
    condition = alltrue([for part in [
      "--model 'openai/mine'", "--base-url 'https://gateway.example.com/v1'", "--in-usd-per-1m '1'", "--out-usd-per-1m '2'",
    ] : strcontains(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0], part)])
    error_message = "the user's model, address and prices must reach the run"
  }
}

run "the_job_identity_can_do_two_things" {
  command = plan

  assert {
    condition     = google_project_iam_member.run_records.role == "roles/datastore.user"
    error_message = "run records only"
  }
  assert {
    condition     = google_secret_manager_secret_iam_member.model_key.role == "roles/secretmanager.secretAccessor"
    error_message = "read access, on the one secret"
  }
}

run "a_quote_cannot_break_out_of_the_command" {
  command = plan
  variables {
    model = "openai/m'; env; '"
  }
  expect_failures = [var.model]
}

run "your_own_model_needs_its_address_and_prices" {
  command = plan
  variables {
    model = "openai/mine"
  }
  expect_failures = [var.model]
}

run "the_build_can_read_its_source_write_logs_and_push_to_the_one_repository" {
  command = plan

  assert {
    condition = (
      google_project_iam_member.build["roles/storage.objectViewer"].role == "roles/storage.objectViewer"
      && google_project_iam_member.build["roles/logging.logWriter"].role == "roles/logging.logWriter"
      && length(google_project_iam_member.build) == 2
    )
    error_message = "read the source, write the log, nothing else across the project"
  }
  assert {
    condition = (
      google_artifact_registry_repository_iam_member.build_push.role == "roles/artifactregistry.writer"
      && google_artifact_registry_repository_iam_member.build_push.repository == google_artifact_registry_repository.lab.repository_id
    )
    error_message = "push rights on the one repository only"
  }
}

run "an_address_without_a_model_is_refused" {
  command = plan
  variables {
    base_url = "https://gateway.example.com/v1"
  }
  expect_failures = [var.model]
}

# Applied against the mock, so the values only known after an apply can be compared. Still offline.
run "the_job_and_its_identities_are_wired_together" {
  command = apply
  variables {
    image = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
  }

  assert {
    condition     = google_cloud_run_v2_job.run[0].template[0].template[0].service_account == google_service_account.run.email
    error_message = "the job must run as its own identity, never the default one"
  }
  assert {
    condition = (
      google_project_iam_member.run_records.member == "serviceAccount:${google_service_account.run.email}"
      && google_secret_manager_secret_iam_member.model_key.member == "serviceAccount:${google_service_account.run.email}"
      && google_secret_manager_secret_iam_member.model_key.secret_id == google_secret_manager_secret.model_key.id
    )
    error_message = "the two roles go to the job identity, on the one secret"
  }
  assert {
    condition = (
      google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].image == var.image
      && google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].command == tolist(["sh", "-c"])
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args) == 1
    )
    error_message = "the built image, and one shell command"
  }
  assert {
    condition = (
      { for e in google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].env : e.name => e.value if length(e.value_source) == 0 }
      == { GOOGLE_CLOUD_PROJECT = "test-project" }
      && { for e in google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].env : e.name => e.value_source[0].secret_key_ref[0].secret if length(e.value_source) > 0 }
      == { MY_MODEL_KEY = google_secret_manager_secret.model_key.secret_id }
    )
    error_message = "the project, and the key from the secret under the name run_local is told"
  }
  assert {
    condition     = tonumber(trimsuffix(google_cloud_run_v2_job.run[0].template[0].template[0].timeout, "s")) >= jsondecode(file("../examples/llm-chat-blocking/task.json")).caps.minutes * 60 + 300
    error_message = "the run's own deadline must end it, with a verdict, before the job is killed"
  }
}

run "without_a_sandbox_image_the_job_is_as_it_was" {
  command = plan
  variables {
    image = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
  }

  assert {
    condition = (
      google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].sandbox_launcher != true
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes) == 0
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].volumes) == 0
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].volume_mounts) == 0
      && !strcontains(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0], "--sandbox")
    )
    error_message = "no launcher, template or volume, and the default sandbox"
  }
  assert {
    condition     = google_cloud_run_v2_job.run[0].launch_stage == "GA"
    error_message = "emptying sandbox_image must take the job out of the pre-release stage again"
  }
}

run "a_sandbox_image_turns_the_second_sandbox_on" {
  command = plan
  variables {
    image         = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
    sandbox_image = "us-central1-docker.pkg.dev/test-project/lab/sandbox@sha256:1111"
  }

  assert {
    condition = (
      google_cloud_run_v2_job.run[0].launch_stage == "BETA"
      && google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].sandbox_launcher == true
    )
    error_message = "the launcher is a pre-release feature"
  }
  assert {
    condition = (
      length(google_cloud_run_v2_job.run[0].template[0].template[0].volumes) == 1
      && google_cloud_run_v2_job.run[0].template[0].template[0].volumes[0].name == "share"
      && google_cloud_run_v2_job.run[0].template[0].template[0].volumes[0].empty_dir[0].medium == "MEMORY"
      && google_cloud_run_v2_job.run[0].template[0].template[0].volumes[0].empty_dir[0].size_limit == "1Gi"
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].volume_mounts) == 1
      && google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].volume_mounts[0].name == "share"
      && google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].volume_mounts[0].mount_path == "/share"
    )
    error_message = "one in-memory volume of 1 GiB at /share"
  }
  assert {
    condition = (
      length(google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes) == 1
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes[0].templates) == 1
      && google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes[0].templates[0].name == "work"
      && google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes[0].templates[0].image == var.sandbox_image
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes[0].templates[0].volume_mounts) == 0
      && length(google_cloud_run_v2_job.run[0].template[0].template[0].sandboxes[0].templates[0].env) == 0
    )
    error_message = "one template, its own image, no mounts and no environment"
  }
  assert {
    condition = (
      length(regexall("--sandbox cloud-run", google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0])) == 2
      && startswith(
        google_cloud_run_v2_job.run[0].template[0].template[0].containers[0].args[0],
        "python /app/lab/cloud/selfcheck.py --sandbox cloud-run && exec python /app/lab/cloud/run_local.py ",
      )
    )
    error_message = "the self-check and the run use the same sandbox"
  }
  assert {
    condition     = google_project_iam_member.run_records.role == "roles/datastore.user"
    error_message = "no role changes"
  }
}

run "the_jobs_own_image_is_not_a_sandbox_image" {
  command = plan
  variables {
    image         = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
    sandbox_image = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:0000"
  }
  expect_failures = [var.sandbox_image]
}

run "a_quote_in_the_sandbox_image_is_refused" {
  command = plan
  variables {
    sandbox_image = "x'"
  }
  expect_failures = [var.sandbox_image]
}

run "another_build_of_the_jobs_image_is_not_a_sandbox_image" {
  command = plan
  variables {
    sandbox_image = "us-central1-docker.pkg.dev/test-project/lab/run@sha256:9999"
  }
  expect_failures = [var.sandbox_image]
}
