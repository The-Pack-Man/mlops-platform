resource "google_compute_network" "demo" {
  name                    = var.name
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"
}

resource "google_compute_subnetwork" "demo" {
  name          = var.name
  region        = var.region
  ip_cidr_range = "10.42.1.0/24"
  network       = google_compute_network.demo.id
}

resource "google_compute_firewall" "demo" {
  name          = "${var.name}-ssh"
  network       = google_compute_network.demo.name
  direction     = "INGRESS"
  source_ranges = [var.admin_cidr]
  target_tags   = [var.name]
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

# The guest needs no cloud data or storage access. This dedicated identity is
# deliberately granted no project IAM roles; never use the project's default SA.
resource "google_service_account" "demo" {
  account_id   = "${var.name}-vm"
  display_name = "Synthetic MLOps demo VM (no IAM role grants)"
}

resource "google_compute_instance" "demo" {
  name         = var.name
  machine_type = var.machine_type
  zone         = var.zone
  tags         = [var.name]
  labels       = { purpose = "synthetic-mlops-demo" }

  boot_disk {
    auto_delete = true
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2204-lts"
      size  = var.disk_size_gb
      type  = "pd-balanced"
    }
  }
  network_interface {
    subnetwork = google_compute_subnetwork.demo.id
    access_config {} # Ephemeral external IPv4 for outbound bootstrap and restricted SSH.
  }
  metadata = {
    "ssh-keys"               = "mlops:${local.ssh_public_key}"
    "block-project-ssh-keys" = "true"
    "enable-oslogin"         = "FALSE"
    "user-data"              = local.bootstrap
  }
  service_account {
    email  = google_service_account.demo.email
    scopes = ["cloud-platform"] # Scope is not an IAM permission; no roles granted.
  }
  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }
  depends_on = [google_compute_firewall.demo]
}

output "public_ip" { value = google_compute_instance.demo.network_interface[0].access_config[0].nat_ip }
output "ssh_user" { value = "mlops" }
output "ssh_tunnel" {
  value = "ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 -L 127.0.0.1:8001:127.0.0.1:8001 -L 127.0.0.1:5000:127.0.0.1:5000 -L 127.0.0.1:3000:127.0.0.1:3000 -L 127.0.0.1:9090:127.0.0.1:9090 mlops@${google_compute_instance.demo.network_interface[0].access_config[0].nat_ip}"
}
