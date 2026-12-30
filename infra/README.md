# Portable single-VM deployment infrastructure (AWS, Azure, GCP)

**Source-only design. No cloud account, credential, plan, deployment, spend or provisioned resource is needed to validate this code. No cloud deployment has been performed.** The target is a teaching environment for synthetic data, not a production credit decision system. The default repository quick start still runs locally using Docker Compose; this directory is an optional future deployment path.

**Security deployment hold:** The [temporary local-demo baseline](../docs/security-scanning.md#temporary-local-demo-baseline) records known unresolved vulnerabilities, including a critical PostgreSQL image helper finding. It does not authorize a cloud deployment, even with SSH-only application access. Keep this infrastructure source-only until remediation and review supersede the baseline.

## Architecture and tradeoffs

All three independently selectable Terraform root modules reuse the same application:

| Target | Infrastructure | Illustrative VM size (not free tier) |
|---|---|---|
| [`aws/`](aws/) | EC2, Canonical Ubuntu 22.04, dedicated VPC/subnet, internet gateway, security group, encrypted gp3 boot disk | m6i.xlarge, 4 vCPU / 16 GiB |
| [`azure/`](azure/) | Azure Linux VM (Ubuntu 22.04), resource group, VNet/subnet, NIC, NSG, Standard SSD boot disk | Standard_D4s_v5, 4 vCPU / 16 GiB |
| [`gcp/`](gcp/) | Compute Engine Ubuntu 22.04, separate custom VPC/subnet, targeted firewall, pd-balanced boot disk, no-role service account | e2-standard-4, 4 vCPU / 16 GiB |

Each uses an 80 GB boot disk by default and a **public IPv4 address only for outbound package/image downloads and SSH from a required operator IPv4 /32**. There is no public application port, load balancer, NAT gateway, Kubernetes cluster or managed database. Explicit ingress allows only port 22 from the supplied single address. The VM's shared bootstrap is [`common/bootstrap.sh.tftpl`](common/bootstrap.sh.tftpl), and [`compose.cloud.yml`](compose.cloud.yml) is a credentials overlay on the existing Compose stack. Postgres and Redis remain on the application's private Docker bridge; MLflow, the serving and retraining APIs, Prometheus and Grafana are bound to `127.0.0.1` on the guest. The effective Compose configuration is checked, not just the overlay YAML.

The same code, simulator, models, trainer, monitoring and guarded challenger policy run on each provider. The bootstrap installs Docker Engine, BuildKit and Compose from Docker's signed apt repository, checks out the **specific full repository commit** you supply, and starts the stack through a systemd unit. It generates independent database and Grafana secrets on the VM (`/opt/mlops/demo.env`, root-only 0600); these are never Terraform variables, state data or metadata. The overlay replaces the base development credentials in every Postgres consumer, including the MLflow backend URI, and Grafana. It does not open any ports. Bootstrap installation/fetch and systemd startup have time limits; a different existing checkout fails rather than silently overwriting data or rotating credentials.

Named Compose volumes store the database, Redis, MLflow filesystem artifacts, drift reports, Prometheus and Grafana on the boot disk. No S3, Azure Blob, GCS or provider-managed database integration is implied. Managed PostgreSQL (RDS, Azure Database for PostgreSQL, Cloud SQL), managed Redis, object-storage-specific artifact adapters, private networks/bastions, backups/HA, workload identity, TLS/API auth, secret stores, hardening, resource isolation and cost controls are future production engineering, not features of this demo. The single-VM architecture deliberately makes the providers comparable, avoids unnecessary services and supports the actual local app without pretending their native storage APIs are interchangeable.

## Validate now (no cloud API calls)

Terraform **1.10.5** (exact CI version) and Docker Compose v2.17+ are required; the provider versions and package checksums are pinned in each module. On a machine that permits Terraform provider subprocess IPC:

```bash
terraform fmt -check -recursive infra
for cloud in aws azure gcp; do
  terraform -chdir="infra/$cloud" init -backend=false -input=false -lockfile=readonly
  terraform -chdir="infra/$cloud" validate -no-color
done
python3 infra/check_config.py
```

The only downloads are public provider plugins and tooling. `terraform validate` checks provider schemas/configuration without an authenticated account; it is **not** a plan or deployment. The script renders the actual Terraform bootstrap template in a temporary provider-free module, checks Bash syntax without executing it, and runs `docker compose config` with dummy fixture secrets to verify exactly five loopback port bindings and consistent credentials. The separate read-only CI workflow repeats these checks on GitHub-hosted runners. CI has no cloud credentials and never runs `plan`, `apply`, or `destroy`. Cloud image eligibility, project quota/policy, real SSH boot and app behavior on a VM remain unverified; the existing separate local Compose smoke is the application runtime evidence. The app commit is pin-able but OS images, Docker packages and several container tags are rolling; this is not byte-reproducible VM infrastructure.

## Future authorized deployment only

This section describes what **you could do later** in an approved project/subscription/account; it is not part of validation. A real apply costs money and is not requested here. Choose exactly one provider, verify the current pricing calculator, quotas, image availability, disk/CPU requirements and organization policy, and set a spend limit/budget alarm before proceeding. No credentials are in the repo, example variables or CI. Retain your state securely (never commit `*.tfstate*`, `*.tfvars` or saved plans). Establish provider authentication outside Terraform using approved short-lived identity/CLI or ADC, not static keys copied into files. For a personal demo with one VM, local state is simple; a team environment should use an explicitly authorized secure remote backend/locking.

- **AWS:** authenticated AWS CLI/SSO or equivalent scoped provider identity; the caller needs EC2/VPC permissions for the resources in the module. No IAM instance profile is attached, and IMDSv2 is required.
- **Azure:** an authorized active subscription; authenticate using Azure CLI or another workload identity. `Microsoft.Compute` and `Microsoft.Network` must already be registered. AzureRM automatic provider registration is disabled to minimize side effects. The caller needs scoped permissions to create the dedicated resource group and resources; the VM has no managed identity. Never reuse a resource group containing unrelated assets.
- **GCP:** explicit approved project, billing and Compute Engine API enabled; use ADC or approved workload identity, not service-account key files. The caller needs scoped Compute/network and service-account creation/act-as permissions; the VM is assigned a dedicated account with **no IAM role grants** from this module. Confirm the account does not inherit unwanted access. The cloud-platform OAuth scope is not an authorization grant. The sample uses an instance SSH key; if organization policy requires OS Login, do not weaken it, adapt the module to the approved identity/bastion method instead. The zone must match the region.

```bash
# EXAMPLE, do not run apply without explicit authorization and cost review.
CLOUD=aws  # or azure or gcp
cp "infra/$CLOUD/terraform.tfvars.example" "infra/$CLOUD/terraform.tfvars"
# Edit terraform.tfvars: provide your current public IPv4/32 and existing public SSH
# key path; use the exact full SHA of a reviewed public commit containing this infra.
# At a freshly reviewed, detached checkout: git rev-parse HEAD
# Also set subscription_id (Azure) or project_id (GCP) and the approved size/region.
terraform -chdir="infra/$CLOUD" init
terraform -chdir="infra/$CLOUD" plan -out=demo.tfplan   # real provider APIs; only after approval
# Inspect the plan and estimate charges before separately deciding whether to apply.
# terraform -chdir="infra/$CLOUD" apply demo.tfplan
```

The example public IP and Git hash are deliberately rejected by validation and must be replaced. Use a **public** `.pub` key only; its matching private key stays with you. Do not widen `admin_cidr` if your IP changes; update the authorized /32. The full reviewed commit must exist in the public repository; the Git checkout verifies that SHA and refuses to overwrite an existing checkout of a different revision. The VM has no cloud API/data credentials in its startup metadata.

### Access and observe after a future successful deployment

Obtain `public_ip` and `ssh_user` via `terraform output`; use the matching private key with SSH, verify host identity, and keep the local tunnel bound to localhost. After first boot, allow time for packages, image builds, data seed and initial model training. Diagnose from a secure SSH session:

```bash
sudo cloud-init status --long
sudo systemctl status mlops-demo.service
sudo journalctl -u mlops-demo.service -n 100 --no-pager
sudo docker compose --env-file /opt/mlops/demo.env -f /opt/mlops/platform/docker-compose.yml -f /opt/mlops/platform/infra/compose.cloud.yml ps
```

Use `terraform -chdir="infra/$CLOUD" output -raw ssh_tunnel` for the exact SSH command forwarding local ports 8000, 8001, 5000, 3000 and 9090 (add `-i` if your key is not the default). Then test `curl -fsS http://127.0.0.1:8000/health` and use the existing local walkthrough. Grafana user is `admin`; retrieve the generated value only in your private SSH session via `sudo grep '^MLOPS_GRAFANA_PASSWORD=' /opt/mlops/demo.env`. Secrets may be visible to privileged Docker/host administrators through container config/process arguments; do not share output of `docker compose config`, `docker inspect`, the environment file or logs publicly. The app has no production authentication/TLS configuration; do not route public traffic to this demo. A stopped container still occupies disk, and the simulator continuously grows local records and artifacts.

### Cost and cleanup

None of the illustrative VM sizes are guaranteed free. Ongoing spend can include compute, boot disk, public IPv4, network egress, CPU mode, region-specific charges and retained disks/snapshots; stopped VMs can still incur disk/IP costs. Check live calculators before any deployment: [AWS](https://calculator.aws/), [Azure](https://azure.microsoft.com/pricing/calculator/), [GCP](https://cloud.google.com/products/calculator). Run for a short approved interval, monitor spend/disk, and destroy when finished.

For a future deployed demo only, save any allowed synthetic results first, retain local Terraform state, review a `terraform plan -destroy` and then explicitly authorize `terraform destroy` in the **same** module/account/region. Destroy removes the VM and its boot disk, including Compose volumes, model history, logs and secrets; this is intentionally disposable. Azure's dedicated resource-group guard refuses deletion if unrelated resources are present, rather than sweeping them. Verify in the cloud console that the VM, disks/IP addresses and associated demo network resources are gone and billing has stopped. Do not remove state before cleanup; if state is lost, use approved import/inventory procedures rather than repeatedly applying.

## References

- [Docker Engine Ubuntu installation and signed apt repository](https://docs.docker.com/engine/install/ubuntu/)
- [AWS EC2 Terraform resource](https://registry.terraform.io/providers/hashicorp/aws/5.83.0/docs/resources/instance)
- [Azure Linux VM resource](https://registry.terraform.io/providers/hashicorp/azurerm/4.14.0/docs/resources/linux_virtual_machine)
- [GCP Compute instance resource](https://registry.terraform.io/providers/hashicorp/google/6.16.0/docs/resources/compute_instance)
- [Cloud-init GCE datasource](https://cloudinit.readthedocs.io/en/latest/reference/datasources/gce.html)
