# Handy endpoints after `terraform apply`.

output "app_url" {
  description = "App root URL on localhost."
  value       = "http://localhost:${var.host_port}/"
}

output "health_url" {
  description = "Health endpoint (poll with scripts/health_check.py)."
  value       = "http://localhost:${var.host_port}/health"
}

output "metrics_url" {
  description = "Prometheus metrics endpoint."
  value       = "http://localhost:${var.host_port}/metrics"
}

output "container_name" {
  description = "Name of the running container (docker logs <name>)."
  value       = docker_container.app.name
}

output "image" {
  description = "Image reference that was built and deployed."
  value       = docker_image.app.name
}
