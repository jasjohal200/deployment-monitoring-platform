# Infrastructure as code for a LOCAL, free target: the Docker provider.
#
# Honest scope: this builds and runs the app container on your own machine
# through Terraform, the same image Docker Compose runs. It does NOT deploy
# to any cloud, creates no billable resources, and needs no cloud account.
# It demonstrates the Terraform workflow (init / plan / apply / destroy,
# variables, outputs, state) against a target that is safe to practise on.
#
# The same shape (image -> service -> health check -> outputs) is what you
# would adapt to a cloud container service later; only the provider and
# resource types would change.
#
# Usage (requires Terraform and a local Docker daemon):
#   cd infra
#   terraform init
#   terraform plan
#   terraform apply     # starts the container on localhost
#   terraform destroy   # removes it again
#
# Note: this configuration was validated by careful inspection only.
# Terraform was not installed in the environment where this project was
# authored, so `terraform validate` / `plan` were not run. Run
# `terraform init && terraform validate` before first use.

terraform {
  required_version = ">= 1.5.0"

  required_providers {
    docker = {
      source  = "kreuzwerker/docker"
      version = "~> 3.0"
    }
  }
}

provider "docker" {
  # Uses the local Docker daemon socket by default. No credentials needed.
}

# Dedicated network so the app can later sit beside Prometheus/Grafana
# containers managed the same way, mirroring docker-compose.yml.
resource "docker_network" "app_network" {
  name = "${var.app_name}-network"
}

# Build the image from the project Dockerfile (context is the repo root).
resource "docker_image" "app" {
  name = "${var.image_name}:${var.image_tag}"

  build {
    context    = "${path.module}/.."
    dockerfile = "Dockerfile"
  }

  # Rebuild when the app source or Dockerfile changes.
  triggers = {
    dockerfile_sha = filesha256("${path.module}/../Dockerfile")
    server_sha     = filesha256("${path.module}/../app/server.py")
    metrics_sha    = filesha256("${path.module}/../app/metrics.py")
  }
}

resource "docker_container" "app" {
  name  = var.app_name
  image = docker_image.app.image_id

  restart = "unless-stopped"

  env = [
    "APP_VERSION=${var.image_tag}",
    "APP_ENV=${var.environment}",
    "PORT=${var.container_port}",
  ]

  ports {
    internal = var.container_port
    external = var.host_port
  }

  networks_advanced {
    name = docker_network.app_network.name
  }

  # Same health check the Dockerfile and Compose use.
  healthcheck {
    test         = ["CMD", "python3", "scripts/health_check.py", "--url", "http://localhost:${var.container_port}/health", "--retries", "1", "--timeout", "2"]
    interval     = "15s"
    timeout      = "3s"
    start_period = "5s"
    retries      = 3
  }

  labels {
    label = "app"
    value = var.app_name
  }

  labels {
    label = "managed-by"
    value = "terraform-local-example"
  }
}
