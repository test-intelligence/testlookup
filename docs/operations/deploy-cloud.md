# Deploy on managed Kubernetes (EKS, GKE, AKS)

[Documentation home](../README.md) · [Deployment guide](deployment.md) · [Kubernetes guide](deploy-kubernetes.md)

Each managed cloud has an overlay that builds on `k8s/overlays/prod` and swaps in the platform's ingress, storage class and registry. All three are deployed with `scripts/deploy-k8s.sh --cloud=<aws|gcp|azure>`. The base [Secret and ConfigMap keys](deploy-kubernetes.md#configuration), [migrations](deploy-kubernetes.md#migrations-scriptsrun-k8s-migrationssh) and [network policies](deploy-kubernetes.md#network-policies) apply unchanged.

| Cloud | Overlay | Ingress and TLS | Storage class | Images | Infrastructure as code |
|---|---|---|---|---|---|
| AWS | `k8s/overlays/aws-eks` | AWS Load Balancer Controller (ALB), ACM certificate | `gp3` (EBS CSI, created by the overlay) | Amazon ECR | `infra/aws/` (Terraform) |
| Google Cloud | `k8s/overlays/gcp-gke` | GCE Ingress, Google-managed certificate, global static IP | `standard-rwo` | Artifact Registry | none |
| Azure | `k8s/overlays/azure-aks` | NGINX Ingress with cert-manager (AGIC alternative commented in the overlay) | `managed-csi` | Azure Container Registry | none |

None of the overlays deploys the datastores. Use the cloud's managed services, or run them in the cluster with the labels described under [datastores](deploy-kubernetes.md#datastores). Whatever serves as the broker must meet the [Valkey/Redis durability requirements](deploy-openshift.md#external-valkey-or-redis-requirements).

## Run the deploy

Run the script from the repository root, with your kubectl context pointing at the cluster:

```bash
scripts/deploy-k8s.sh --cloud=<aws|gcp|azure> --registry=<registry> --image-tag=<tag>
```

For AWS, add the required `--alb-subnet-cidrs` option shown in the [EKS steps](#wire-the-application). The script stops while the overlay still holds example hosts, accounts or certificates, or if the namespace has no `testlookup-secrets` Secret. It then runs the migration Job with the new backend image, applies the overlay and waits for every application rollout. Add `--dry-run` to see the manifests and any example values first; it needs no cluster. The other flags are in the [Kubernetes guide](deploy-kubernetes.md#deploy-with-scriptsdeploy-k8ssh).

## Deploy from CI

The repository has no workflow that deploys to EKS, GKE or AKS. The `deploy-dev` job in `ci.yml` deploys `k8s/overlays/dev` by digest after a push to `main`, but only when the repository has its kubeconfig secret. To build a cloud workflow, follow the pattern in `release.yml`:

1. Call the reusable workflow `require-verified-sha.yml` with the full commit SHA. It passes only if exactly one successful `ci.yml` run on a push to `main` exists for that commit. It returns the run ID and the name of that run's `verified-images-<sha>` artifact, the digest manifest CI wrote when it published the images. The artifact expires after 14 days.
2. In a job that `needs` the verifier, download the artifact with `gh run download` and check it with `python3 scripts/release/release_manifest.py validate --expected-source-sha <sha>`.
3. Run `release_manifest.py materialize --destination-prefix <registry>` to write the digest references the cluster will pull. If that registry is not the one CI pushed to, copy each image there by digest first (for example with `crane copy`).
4. Run `scripts/deploy-k8s.sh --cloud=<cloud> --release-manifest=<materialized file>`. For AWS, also pass the required `--alb-subnet-cidrs` value described below. With a manifest, the script deploys only those digests and afterwards checks every Deployment's image against it.

Sign in to the cloud with OpenID Connect (`id-token: write`) instead of long-lived keys. To require an approval before each deploy, run the deploy job in a GitHub environment with required reviewers.

## Before you deploy: NetworkPolicy must be enforced

The manifests isolate the components with NetworkPolicy objects (`default-deny-all`, then one policy per component). **NetworkPolicy must be enforced by the cluster.** Managed platforms require an explicit network-plugin setting; the bundled AWS Terraform enables it by default. Without enforcement the API server accepts the policies and nothing applies them, so any pod in the cluster can reach the ChromaDB and Ollama services, which have no authentication, and the cloud metadata address.

| Platform | Switch |
|---|---|
| AWS EKS | VPC CNI addon setting `enableNetworkPolicy: "true"` (VPC CNI v1.14 or later). The Terraform in `infra/aws/` defaults `enable_network_policy` to `true` and rejects `false` for production; on a cluster built another way use `aws eks update-addon --cluster-name <name> --addon-name vpc-cni --configuration-values '{"enableNetworkPolicy":"true"}'` |
| Azure AKS | `az aks create ... --network-policy azure` (or `calico`, or `cilium` with `--network-dataplane cilium`) |
| Google GKE | Dataplane V2 (`--enable-dataplane-v2`; always on in Autopilot), or `--enable-network-policy` on a Standard cluster without it |

The bundled Terraform enables the VPC CNI's NetworkPolicy feature but does not change its startup mode. In the default `standard` mode, a new pod starts with allow-all networking until the policy agent installs its rules. In `strict` mode, a new pod starts default-deny; before opting into it, provide policies for every startup dependency, including CoreDNS, and validate controller and node bootstrap traffic. This fix does not implicitly enable strict mode.

How to check a running cluster, and what starts being blocked when you turn enforcement on for an existing install, is in [network policies](deploy-kubernetes.md#network-policies). With enforcement on, a load balancer that sends straight to pod IPs (ALB `target-type: ip`, GKE container-native load balancing) must be allowed in `allow-frontend` and `allow-backend`; the EKS deploy script and the GKE overlay add those ranges.

## AWS EKS

### Provision the infrastructure

`infra/aws/` is a Terraform root with four modules and per-environment variables (`environments/dev.tfvars`, `staging.tfvars`, `prod.tfvars`):

| Module | Creates |
|---|---|
| `network` | VPC, subnets across availability zones, NAT |
| `ecr` | ECR repositories for the backend, frontend and MCP images |
| `eks` | EKS cluster, managed node group, the core addons and an IAM role for the EBS CSI driver, without which `gp3` volumes stay Pending. Node metadata hardening is mandatory; NetworkPolicy enforcement defaults on and is mandatory in production |
| `data` | RDS for PostgreSQL 16 (current minor), Amazon DocumentDB, ElastiCache (Redis OSS 7.1, TLS and auth token), two encrypted S3 buckets, and a Secrets Manager secret with the generated credentials |

```bash
./infra/aws/scripts/validate.sh                 # offline gate: fmt, validate, tflint, tfsec, kustomize render, hadolint, shellcheck
./infra/aws/scripts/bootstrap-state.sh          # once: S3 state bucket + DynamoDB lock table
export TF_STATE_BUCKET=<state bucket> TF_LOCK_TABLE=<lock table>
./infra/aws/scripts/plan.sh dev                 # read-only review
./infra/aws/scripts/deploy.sh dev --confirm     # plans again and applies that plan; prod shows it and asks you to type "prod"
aws eks update-kubeconfig --region <region> --name <cluster name>
```

`validate.sh` needs no AWS account. No CI workflow runs it, so run it yourself after you change `infra/aws/` or the `aws-eks` overlay.

`cluster_version` (1.36) must be a version Amazon EKS still offers. AWS refuses a new cluster on a version past extended support and upgrades an old one by itself, so check the [release calendar](https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html) before each new environment. EKS upgrades one minor version at a time: for an existing cluster, set the version it runs now, then raise it in steps.

The design and cost reasoning are in [`infra/aws/STRATEGY.md`](../../infra/aws/STRATEGY.md); the commands are in [`infra/aws/README.md`](../../infra/aws/README.md).

The `eks` module always requires IMDSv2 with a metadata hop limit of 1. The `require_imdsv2` compatibility input defaults to `true` and cannot be set to `false`. NetworkPolicy enforcement also defaults to `true`, every shipped `.tfvars` file keeps it explicit, and a production plan fails if it is false. Review the plan before applying either change to an existing cluster because enabling enforcement starts applying every existing policy immediately.

| Variable | Behavior | What must be in place first |
|---|---|---|
| `enable_network_policy` | Sets `enableNetworkPolicy` on the VPC CNI addon, so the cluster enforces NetworkPolicy. While it is `false`, every policy in the manifests is stored and none is applied | `default-deny-all` starts applying at once. With ALB `target-type: ip` the load balancer reaches the frontend, backend and MCP pods directly. The checked-in `aws-eks` overlay admits no address range; `deploy-k8s.sh` requires `--alb-subnet-cidrs` and adds only those validated ranges to ports 8080, 8000 and 8002 in a temporary render. Use Terraform output `public_subnet_cidrs`, or the actual ALB subnet CIDRs for an independently provisioned cluster. Label any monitoring namespace as described in [network policies](deploy-kubernetes.md#network-policies). Needs VPC CNI v1.14 or later |
| `require_imdsv2` | Must remain `true`. Every node starts from a launch template that requires IMDSv2 and sets the metadata hop limit to 1, so a pod off the host network cannot read the node role's credentials | On an existing cluster without the launch template, the plan replaces the managed node group because AWS does not let a node group adopt a launch template in place: every node is recreated and the pods restart. A controller running in a pod can no longer read the region or the VPC id from the instance metadata service: give the AWS Load Balancer Controller its own IAM role (IRSA or EKS Pod Identity) and install it with `--set region=<region> --set vpcId=<vpc id>`; do the same for any other controller that used the node role |

Prepare metadata-dependent controllers before applying this Terraform to an existing cluster, because the mandatory launch template replaces a node group that did not already use it. Prepare the ingress and monitoring rules before accepting the default `enable_network_policy = true`; a non-production upgrade may temporarily override it to `false`, but production cannot.

### Wire the application

1. Copy the Secrets Manager secret into `testlookup-secrets` (External Secrets Operator or a one-off `kubectl create secret`). The Terraform secret carries `DATABASE_URL`, `MONGO_URI`, `REDIS_URL`, `APP_SECRET_KEY`, `JWT_SECRET_KEY` and `WEBHOOK_SECRET`. You still need `POSTGRES_PASSWORD`, `MINIO_ACCESS_KEY` and `MINIO_SECRET_KEY`, and a ConfigMap patch that sets `REDIS_URL`, `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` to the ElastiCache `rediss://` endpoint (the base ConfigMap points them at the in-cluster service).
2. Object storage: the application reads `MINIO_ENDPOINT`, `MINIO_USE_SSL`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_BUCKET_NAME` and `KNOWLEDGE_DOCS_BUCKET`, and also writes to fixed bucket names (`pipeline-artifacts`, `compliance-packs`, `training-data` by default). Amazon S3 bucket names are global, so those names may be unavailable in your account; the S3 keys in the Terraform secret (`S3_TELEMETRY_BUCKET`, `S3_KNOWLEDGE_BUCKET`) are not read by the application. Until bucket names are fully configurable, the simplest working setup is an S3-compatible store in the cluster (the `minio` Service pattern from the `k3s` overlay), with the Terraform buckets reserved for backups. The Terraform buckets refuse any request that does not use TLS, so a client that writes to them needs an `https://` endpoint (`MINIO_USE_SSL=true` for the application).
3. DocumentDB implements a subset of the MongoDB API. Test your workload against it, or use MongoDB Atlas or a self-managed MongoDB instead.
4. In `k8s/overlays/aws-eks/kustomization.yaml`, replace the ACM certificate ARN (`arn:aws:acm:REGION:ACCOUNT:certificate/REPLACE-ME`, on both Ingresses), the ECR image names (`ACCOUNT.dkr.ecr.REGION.amazonaws.com/...`) and the hosts.
5. Read the ALB subnet CIDRs from this Terraform root and deploy through the guarded entry point:

   ```bash
   ALB_SUBNET_CIDRS="$(terraform -chdir=infra/aws/terraform output -json public_subnet_cidrs | python3 -c 'import json,sys; print(",".join(json.load(sys.stdin)))')"
   scripts/deploy-k8s.sh --cloud=aws --alb-subnet-cidrs="$ALB_SUBNET_CIDRS" --registry=<account>.dkr.ecr.<region>.amazonaws.com --image-tag=<tag>
   ```

   For a cluster provisioned independently, pass the CIDR of each actual subnet selected for the ALB (for example, the subnets named by `alb.ingress.kubernetes.io/subnets` or tagged `kubernetes.io/role/elb`) instead of a security-group or client range. Use explicit AWS subnet notation: IPv4 prefixes may be /16 through /28, and IPv6 prefixes may be /44 through /64 in four-bit increments. Public BYOIP subnet ranges remain supported. The script rejects a missing value, bare address, malformed or duplicate network, unsuitable subnet size and unrestricted IPv4 or IPv6 source before any cluster mutation.

The overlay installs a `gp3` StorageClass marked as the cluster default, uses ALB `target-type: ip` with `/health/live` health checks, redirects port 80 to 443, publishes the health endpoints by name (`/health/live`, `/health/ready`, `/health/version`, `/health/details` and `/health/ingestion`, not the whole `/health/` prefix), and keeps MCP on the same ALB group with a one-hour idle timeout. The deploy script adds the validated ALB subnet sources to `allow-frontend`, `allow-backend` and `allow-mcp` on their existing application ports; the model and datastore boundaries remain unchanged ([network policies](deploy-kubernetes.md#network-policies)).

## Google GKE

1. Reserve the global static IP and point DNS at it before the certificate can provision: `gcloud compute addresses create testlookup-ip --global`.
2. Replace the domains in `k8s/overlays/gcp-gke/managed-cert.yaml` (`testlookup.example.com`, `testlookup-mcp.example.com`) and the same hosts in the overlay and in `k8s/overlays/prod/kustomization.yaml`, which it builds on.
3. Provide the datastores (for example Cloud SQL for PostgreSQL, MongoDB Atlas, Memorystore, and an S3-compatible store) and create `testlookup-secrets`.
4. Replace `REGION-docker.pkg.dev/PROJECT/...` in the overlay's `images:` block, or pass `--registry` to `deploy-k8s.sh`.
5. Deploy with `scripts/deploy-k8s.sh --cloud=gcp ...`.

The overlay switches to the GCE Ingress class with the `testlookup-cert` ManagedCertificate and the `testlookup-ip` address, redirects plain HTTP to HTTPS with a `FrontendConfig` (`redirectToHttps`), serves the MCP host from the same Ingress (and deletes the separate MCP Ingress), publishes the health endpoints by name (`/health/live`, `/health/ready`, `/health/version`, `/health/details` and `/health/ingestion`), enables container-native load balancing (`cloud.google.com/neg`) on the backend, frontend and MCP Services, adds a `BackendConfig` with a one-hour timeout and `/health/live` health check for MCP, and sets `TRUSTED_PROXY_IPS` to Google's front-end and health-check ranges, `35.191.0.0/16` and `130.211.0.0/22`. The load balancer reaches the pods directly, so the overlay also admits those two ranges in `allow-frontend`, `allow-backend` and `allow-mcp`.

## Azure AKS

1. Install the NGINX Ingress Controller and cert-manager with a `letsencrypt-prod` ClusterIssuer (or switch to Application Gateway Ingress Controller with the commented patch in the overlay).
2. Provide the datastores (for example Azure Database for PostgreSQL Flexible Server, a MongoDB-compatible service, Azure Cache for Redis, and an S3-compatible store) and create `testlookup-secrets`.
3. Replace `REGISTRY.azurecr.io` in the overlay's `images:` block and the hosts.
4. Deploy with `scripts/deploy-k8s.sh --cloud=azure ...`.

The overlay keeps the NGINX annotations from the base (120-second proxy timeouts, 100 MB request bodies, TLS redirect), publishes the health endpoints by name (`/health/live`, `/health/ready`, `/health/version`, `/health/details` and `/health/ingestion`) and pins PVCs to `managed-csi`. Azure Blob Storage is not S3-compatible on its own; use an S3-compatible gateway or store.

## Related

- [Kubernetes guide](deploy-kubernetes.md) for the base, secrets, monitoring and backups
- [Durable telemetry](durable-telemetry.md#kubernetes-and-managed-gateways) for private or managed OTLP collection
- [Sizing](../../user-guide/sizing.md)
- [Startup and upgrade order](deployment.md#startup-and-upgrade-order)
