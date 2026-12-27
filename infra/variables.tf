variable "project_id" {
  type        = string
  description = "The Google Cloud project to deploy into."
}

variable "image" {
  type        = string
  default     = ""
  description = "The built image, with its digest. While empty there is no job."
}

variable "sandbox_image" {
  type        = string
  default     = ""
  description = "The sandbox's image, with its digest. While empty, candidate code runs in bwrap only."
  validation {
    condition     = !strcontains(var.sandbox_image, "'")
    error_message = "No single quotes."
  }
  validation {
    condition     = var.sandbox_image == "" || can(regex("/sandbox@sha256:", var.sandbox_image))
    error_message = "The image named sandbox, by digest. The job's own image holds the example's hidden check."
  }
}

variable "model_key_env_name" {
  type        = string
  description = "Name of the variable the job reads the model key from."
  validation {
    condition     = can(regex("^[A-Z_][A-Z0-9_]*$", var.model_key_env_name))
    error_message = "Give a variable name in capitals, not a key."
  }
}

# Every run is bounded by all four. No defaults: each one decides what a run can cost.
variable "max_usd" {
  type = number
}

variable "max_model_calls" {
  type = number
}

variable "token_ceiling" {
  type = number
}

variable "max_output_tokens" {
  type = number
}

# Leave the four below empty for the default researcher model (lab/cloud/models.py).
variable "model" {
  type        = string
  default     = ""
  description = "LiteLLM model name; openai/<name> for your own OpenAI-compatible link."
  validation {
    condition     = !strcontains(var.model, "'")
    error_message = "No single quotes: the value goes into a shell command."
  }
  validation {
    condition     = var.model == "" || (var.base_url != "" && var.in_usd_per_1m != "" && var.out_usd_per_1m != "")
    error_message = "Your own model also needs base_url, in_usd_per_1m and out_usd_per_1m."
  }
  validation {
    condition     = var.model != "" || var.base_url == ""
    error_message = "base_url needs model: the default model's key belongs to its own address."
  }
}

variable "base_url" {
  type    = string
  default = ""
  validation {
    condition     = !strcontains(var.base_url, "'")
    error_message = "No single quotes: the value goes into a shell command."
  }
}

variable "in_usd_per_1m" {
  type        = string
  default     = ""
  description = "The most a call may cost, per 1M input tokens."
  validation {
    condition     = var.in_usd_per_1m == "" || can(tonumber(var.in_usd_per_1m))
    error_message = "A number."
  }
}

variable "out_usd_per_1m" {
  type        = string
  default     = ""
  description = "The same for output tokens."
  validation {
    condition     = var.out_usd_per_1m == "" || can(tonumber(var.out_usd_per_1m))
    error_message = "A number."
  }
}
