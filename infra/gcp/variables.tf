variable "name" {
  description = "Name prefix for the dedicated synthetic demo resources."
  type        = string
  default     = "mlops-demo"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,19}$", var.name)) && !endswith(var.name, "-")
    error_message = "Use 3–20 lowercase letters/digits/hyphens, starting with a letter and ending with a letter or digit."
  }
}

variable "admin_cidr" {
  description = "Operator's public IPv4 address in /32 CIDR notation. Only SSH from this exact IP is allowed."
  type        = string
  validation {
    condition     = can(cidrnetmask(var.admin_cidr)) && endswith(var.admin_cidr, "/32") && var.admin_cidr != "192.0.2.10/32"
    error_message = "admin_cidr must be a real single IPv4 address with /32, not the documentation example."
  }
}

variable "ssh_public_key_path" {
  description = "Path to an existing SSH PUBLIC key on the Terraform client. No private key is read."
  type        = string
  validation {
    condition     = can(regex("^ssh-(ed25519|rsa) ", trimspace(file(pathexpand(var.ssh_public_key_path)))))
    error_message = "Provide a readable OpenSSH ed25519 or RSA public key file."
  }
}

variable "repo_commit" {
  description = "Full reviewed public mlops-platform commit SHA containing infra/compose.cloud.yml."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.repo_commit)) && var.repo_commit != "0000000000000000000000000000000000000000"
    error_message = "Use a full lowercase 40-character reviewed Git commit SHA, not a moving branch name."
  }
}

variable "disk_size_gb" {
  description = "Boot disk size for images, local database, logs, model artifacts and volumes."
  type        = number
  default     = 80
  validation {
    condition     = var.disk_size_gb >= 60 && floor(var.disk_size_gb) == var.disk_size_gb
    error_message = "Provide an integer disk size of at least 60 GB."
  }
}

locals {
  ssh_public_key = trimspace(file(pathexpand(var.ssh_public_key_path)))
  bootstrap      = templatefile("${path.module}/../common/bootstrap.sh.tftpl", { repo_commit = var.repo_commit })
}

variable "project_id" {
  type        = string
  description = "Existing approved GCP project ID with Compute Engine API enabled."
}
variable "region" {
  type        = string
  description = "GCP region. Verify project quotas and instance availability."
  default     = "us-central1"
}
variable "zone" {
  type        = string
  description = "GCP zone within the chosen region."
  default     = "us-central1-a"
  validation {
    condition     = startswith(var.zone, "${var.region}-")
    error_message = "zone must be in the selected region."
  }
}
variable "machine_type" {
  type        = string
  description = "Example 4 vCPU/16 GiB general-purpose size."
  default     = "e2-standard-4"
}
