# Deploy on Kubernetes

[Documentation home](../README.md) · [Deployment guide](deployment.md)

TestLookup ships a Kustomize base (`k8s/base`) and overlays per environment and platform. This page covers the base, the generic overlays (`dev`, `staging`, `prod`, `self-hosted`), the deploy and migration scripts, monitoring and backups. Platform-specific pages: [managed clouds (EKS, GKE, AKS)](deploy-cloud.md), [OpenShift](deploy-openshift.md), [single-node K3s](deploy-k3s.md). A map of every overlay is in [`k8s/README.md`](../../k8s/README.md).

## What the base deploys

| Resource | Names | Notes |
|---|---|---|
| Namespace | `testlookup` | Overlays may rename it (`testlookup-dev`, `testlookup-staging`) |
| Deployments | `testlookup-backend`, `testlookup-frontend`, `testlookup-mcp`, `testlookup-worker-critical`, `testlookup-worker-ingestion`, `testlookup-worker-ai`, `testlookup-worker-default`, `testlookup-worker-children`, `testlookup-beat`, `testlookup-ollama` | Each worker subscribes to its own queue; the ingestion worker also consumes `ingestion.shard.0` to `ingestion.shard.7`; `worker-children` runs `agent_children` with concurrency 1; exactly one beat |
| Services | `testlookup-backend`, `testlookup-backend-diagnostics`, `testlookup-frontend`, `testlookup-mcp`, `testlookup-ollama`, and `testlookup-postgres`, `testlookup-mongo`, `testlookup-redis`, `testlookup-minio`, `testlookup-chromadb` | The datastore Services select `app: testlookup-<name>` pods, which the base does not create (see below) |
| Ingress | `testlookup-ingress` (UI and API host), `testlookup-mcp-ingress` (MCP host) | NGINX class, cert-manager annotation, hosts `testlookup.example.com` and `testlookup-mcp.example.com` |
| Autoscaling and disruption | HPAs for backend, frontend, the four queue workers and MCP; PodDisruptionBudgets | Overlays set the ranges |
| Network policies | `default-deny-all` plus explicit allows per component | See [network policies](#network-policies) |
| Config | ConfigMap `testlookup-config`, Secret template `testlookup-secrets`, RBAC | See below |
| Storage | PVC `ollama-models-pvc` (50Gi) for model weights | The Ollama container has a 32Gi memory limit |

### Datastores

The base does **not** run PostgreSQL, MongoDB, Valkey/Redis, the S3-compatible store or ChromaDB. You either:

- point the configuration at managed or existing services (recommended for production): set `DATABASE_URL` and `MONGO_URI` in the Secret, and `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `MINIO_ENDPOINT`, `MINIO_USE_SSL`, `CHROMA_HOST` and `CHROMA_PORT` in a ConfigMap patch; or
- run them in the cluster with pods labelled `app: testlookup-postgres`, `app: testlookup-mongo`, `app: testlookup-redis`, `app: testlookup-minio` and `app: testlookup-chromadb`, so the base Services find them. The `k3s` and `openshift-artifactory` overlays contain complete `infra-*.yaml` examples you can copy into your own overlay. Apply the datastores and wait until they are ready before the first deploy: the migration Job runs before the application is applied and needs PostgreSQL.

Whatever you use for the broker must persist data and must not evict keys without a TTL; the requirements are spelled out under [external Valkey or Redis](deploy-openshift.md#external-valkey-or-redis-requirements). External PostgreSQL must report at least `PG_FLEET_MAX_CONNECTIONS` (400 by default) from `SHOW max_connections`; see [database connection budget](database-connection-budget.md).

## Configuration

### Secret `testlookup-secrets`

`k8s/base/secrets.yaml` is a template with placeholder values, and kustomize does not apply it. Create the real Secret before the first `kubectl apply -k`, out of band (External Secrets Operator, Vault, your cloud's secret manager, or `kubectl create secret`) and do not commit it. The production startup check refuses placeholder values.

| Key | Required | Value |
|---|---|---|
| `APP_SECRET_KEY` | yes | `openssl rand -hex 32`; encrypts stored integration credentials. Keep a copy: losing it makes those credentials unreadable |
| `JWT_SECRET_KEY` | yes | `openssl rand -hex 32`; signs access tokens |
| `WEBHOOK_SECRET` | yes | `openssl rand -hex 32`; authenticates inbound live-event and object-store webhooks |
| `DATABASE_URL` | yes | `postgresql+asyncpg://<user>:<password>@<host>:5432/testlookup` |
| `POSTGRES_PASSWORD` | yes | The database password (also used by the backup component) |
| `MONGO_URI` | yes | `mongodb://<user>:<password>@<host>:27017/testlookup_logs?authSource=admin` |
| `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | yes | Credentials for the S3-compatible endpoint |
| `OPENAI_API_KEY`, `JIRA_API_TOKEN`, `SPLUNK_API_TOKEN`, `OCP_SA_TOKEN`, `SLACK_BOT_TOKEN` | no | Only for hosted model providers or integrations you enable |

```bash
kubectl create namespace testlookup
kubectl -n testlookup create secret generic testlookup-secrets \
  --from-literal=APP_SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=JWT_SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=WEBHOOK_SECRET="$(openssl rand -hex 32)" \
  --from-literal=DATABASE_URL='postgresql+asyncpg://testlookup_user:<db-password>@db.internal:5432/testlookup' \
  --from-literal=POSTGRES_PASSWORD='<db-password>' \
  --from-literal=MONGO_URI='mongodb://testlookup:<mongo-password>@mongo.internal:27017/testlookup_logs?authSource=admin' \
  --from-literal=MINIO_ACCESS_KEY='<access-key>' \
  --from-literal=MINIO_SECRET_KEY='<secret-key>'
```

### ConfigMap `testlookup-config`

Override these with a patch in your overlay (the generic overlays show the pattern):

| Key | Base value | Change it when |
|---|---|---|
| `CORS_ORIGINS`, `PUBLIC_BASE_URL` | `https://testlookup.example.com` | Always: the URL users open. Links in Jira, Slack and email use `PUBLIC_BASE_URL` |
| `TRUSTED_PROXY_IPS` | All three RFC 1918 private ranges | The base suits clusters whose users arrive from public addresses. On-premise clusters must narrow it to the pod CIDR (the `self-hosted` and `openshift` overlays do); never use `*` |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | `redis://testlookup-redis:6379/0` and `/1` | External or authenticated Valkey/Redis (`rediss://` for TLS) |
| `MINIO_ENDPOINT`, `MINIO_BUCKET_NAME`, `MINIO_USE_SSL` | `testlookup-minio:9000`, `test-telemetry`, `false` | External S3-compatible storage |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `MONGO_HOST`, `MONGO_PORT`, `MONGO_DB` | In-namespace service names | External databases (also read by the backup component) |
| `LLM_PROVIDER`, `LLM_MODEL`, `AI_OFFLINE_MODE` | `ollama`, the default local model, `true` | Choosing another model or a hosted provider. `AI_OFFLINE_MODE=true` blocks hosted providers |
| `OLLAMA_BASE_URL`, `CHROMA_HOST`, `CHROMA_PORT` | In-namespace services | Models or vectors served elsewhere |
| `LIVE_INGEST_SHARD_COUNT` | `8` | Only together with the worker subscriptions; follow [shard count change](ingestion-shard-count-change.md) |
| `PG_FLEET_*` | Fleet budget for the base replica counts | When you change replicas or pools |
| `OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT` | Tracing off | Set both to enable tracing; CI fails an overlay that enables tracing without an endpoint |
| `OFFLINE_NOTIFICATION_ALLOWED_HOSTS`, `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` | empty | Allowing Slack/Teams webhooks or an SMTP relay while offline |

Every setting the backend reads, with its default, is in the generated [configuration reference](../reference/configuration.md).

## Generic overlays

| Overlay | Namespace | Images | What it changes |
|---|---|---|---|
| `dev` | `testlookup-dev` | `ghcr.io/test-intelligence/testlookup/*:v0.2.0`, `imagePullPolicy: Always` | One replica each, beat scaled to 0, HPAs pinned to 1, `LOG_LEVEL=DEBUG`, `APP_ENV=production` in every process, Ingresses on the class `nginx-internal` (see below) |
| `staging` | `testlookup-staging` | `ghcr.io/test-intelligence/testlookup/*:v0.2.0`, `imagePullPolicy: Always` | Two API and UI replicas, one per worker, HPA ceilings of 2, `APP_ENV=staging`, `AI_OFFLINE_MODE=false` (hosted providers allowed) |
| `prod` | `testlookup` | `ghcr.io/test-intelligence/testlookup/*:v0.2.0` | `APP_ENV=production`, `AI_OFFLINE_MODE=true`, TLS on the ingress, worker replica floors and wider HPA ranges |
| `self-hosted` | `testlookup` | `ghcr.io/test-intelligence/testlookup/*:v0.2.0` | Builds on `prod` for kubeadm, K3s, RKE2, Rancher, OpenStack/VMware clusters and kind/minikube: NGINX ingress class, `TRUSTED_PROXY_IPS` set to common on-premise pod CIDRs, optional StorageClass patch. The Ollama volume asks for a StorageClass named `standard`; use that patch if your cluster has none |

The `dev` overlay is a small install on a shared cluster, not the application's development mode: the API, the workers and beat all run with `APP_ENV=production`, so the production secret check runs and the debug routes stay off. Its two Ingresses use the class `nginx-internal` so that the internet-facing controller (class `nginx`) does not serve an install that runs unreleased builds with debug logging. To publish it inside your network, run an ingress controller with that class behind an internal load balancer. Without one, nothing serves the Ingresses and you reach the UI through the API server:

```bash
kubectl -n testlookup-dev port-forward svc/testlookup-frontend 3000:80   # then open http://localhost:3000
```

Before applying any overlay, replace the example host names (`testlookup.example.com` and `testlookup-mcp.example.com`; `testlookup-dev`, `testlookup-staging` and their MCP names in those overlays) with yours. The UI host appears in the Ingress rule, the certificate host, `CORS_ORIGINS` and `PUBLIC_BASE_URL`; the MCP host in its Ingress and `TESTLOOKUP_MCP_ALLOWED_HOSTS`. All must agree. `deploy-k8s.sh` lists the example values it still finds and refuses to deploy them. Then check the images. The base pulls the published images, `ghcr.io/test-intelligence/testlookup/{backend,frontend,mcp}`, and `dev`, `staging`, `prod` and `self-hosted` pin the release tag `v0.2.0`. CI publishes `latest` and the full commit SHA for every build of `main`; a release adds `vX.Y.Z` to the digests CI verified. To deploy a build between releases, pass its full commit SHA with `make k8s-deploy-dev IMAGE_TAG=<sha>` or `scripts/deploy-k8s.sh --image-tag=<sha>`. The overlays key their `images:` entries by the base name `ghcr.io/test-intelligence/testlookup/<image>`, so a `kustomize edit set image` must use that name too. To run your own builds, push them (`make build-push REGISTRY=<registry> VERSION=<tag>`) and let `scripts/deploy-k8s.sh` re-point the overlay (`--registry`, `--image-tag`, `--release-manifest`).

### Deploy with Make (dev, staging, prod, OpenShift)

```bash
make k8s-deploy-dev ARGS=--dry-run      # print what would be applied; no cluster needed
make k8s-deploy-dev                     # or k8s-deploy-staging / k8s-deploy-prod
make k8s-deploy-dev IMAGE_TAG=<sha>     # a build of main instead of the pinned release
make k8s-status-async K8S_NAMESPACE=testlookup-dev
```

Each target runs `scripts/deploy-k8s.sh` for its overlay, with the checks described in the next section; `ARGS` passes further flags. The Secret `testlookup-secrets` must exist in the overlay's namespace first (`testlookup-dev`, `testlookup-staging` or `testlookup`).

`make k8s-migrate IMAGE=<backend image>` (or `K8S_OVERLAY=<dir>`) runs only the migration step; `make k8s-scale-worker QUEUE=ai REPLICAS=3` scales one queue worker.

### Deploy with `scripts/deploy-k8s.sh`

The script deploys every overlay except `k3s` and `openshift-artifactory`, which have their own scripts:

```bash
scripts/deploy-k8s.sh --cloud=self-hosted --registry=registry.example.com --image-tag=v0.2.0
```

| Flag | Meaning |
|---|---|
| `--cloud=<target>` | Required: `aws`, `gcp`, `azure`, `self-hosted`, `dev`, `staging`, `prod` or `openshift`. Selects `k8s/overlays/aws-eks`, `gcp-gke`, `azure-aks` or the overlay of the same name (aliases: `aws-eks`; `gcp-gke`, `gke`; `azure-aks`, `aks`; `on-prem`, `k3s`, `generic`) |
| `--image-tag=<tag>` | Image tag for all three images (default: the overlay's `v0.2.0`) |
| `--registry=<url>` | Registry prefix, producing `<url>/testlookup/<image>` |
| `--release-manifest=<path>` | Deploy exactly the digests in a materialized release manifest ([deploy from CI](deploy-cloud.md#deploy-from-ci)) |
| `--alb-subnet-cidrs=<cidrs>` | Required for `aws` and `aws-eks`: comma-separated actual ALB subnet CIDRs in explicit notation. AWS IPv4 subnets must be /16 through /28; IPv6 subnets must be /44 through /64 in /4 increments. Missing, malformed, duplicate and unrestricted values are rejected before cluster mutation |
| `--namespace=<ns>` | Deploy into another namespace. Default: the overlay's own (`testlookup-dev`, `testlookup-staging`, otherwise `testlookup`) |
| `--dry-run` | Print the rendered manifests and exit. Needs no cluster |
| `--allow-placeholders` | Deploy although example hosts, accounts or certificates remain. For a throwaway cluster only |
| `--skip-secrets-check` | Do not stop when `testlookup-secrets` is missing (not recommended) |

What it does, in order. A failed step stops the deploy.

1. For AWS, validates the required ALB subnet CIDRs and adds them to only the frontend, backend and MCP policy ports in a temporary overlay. Other targets do not use this option.
2. Rewrites images and namespace in a temporary copy of `k8s/` when you pass `--registry`, `--image-tag`, `--release-manifest` or another `--namespace`. This needs the standalone `kustomize` binary. CI renders and deploys with Kustomize 5.7.1; the overlays give the same output on 5.4.2, 5.5.0 and 5.6.0, which some older `kubectl` and `oc` releases have built in (`kubectl version --client` shows yours).
3. Renders the overlay and lists the example values left in it. It refuses to continue while any remain, except that `dev` and `staging` may keep their example hosts.
4. Creates the namespace if needed, and stops when `testlookup-secrets` is missing (it prints a `kubectl create secret` template).
5. Installs any missing migration policies on an older deployment and runs the migration Job with the new backend image. A failed migration leaves the application on its running release.
6. Runs `scripts/prepare-live-fanout-cutover.sh`, a one-time live-protocol cutover that does nothing once complete, and applies the overlay.
7. Waits for every application Deployment: API, UI, MCP, the five workers and beat. With a release manifest it also checks each one's image against it.
8. On a first install, creates the admin user.

A generated admin password is not printed. It is stored in the Secret `testlookup-initial-admin`, and the script prints the command that reads it; change it at first sign-in and delete the Secret. Set `ADMIN_USERNAME`, `ADMIN_EMAIL` or `ADMIN_PASSWORD` in the environment to choose your own.

### Migrations: `scripts/run-k8s-migrations.sh`

```bash
scripts/run-k8s-migrations.sh <namespace> <backend-image> [release-id]
```

Runs `alembic upgrade head` as one Kubernetes Job (`backoffLimit: 0`, kept for 7 days after it finishes) using the target backend image with `testlookup-secrets`, and waits for it. Environment: `KCLI` (default `kubectl`; set `oc` on OpenShift), `MIGRATION_TIMEOUT_SECONDS` (default 600), `MIGRATION_POLL_SECONDS` (default 2), `MIGRATION_ATTEMPT_ID`, `MIGRATION_RUN_AS_USER` (default 1000; `none` lets the cluster assign the UID, which OpenShift's `restricted-v2` SCC requires). Always migrate with the image you are about to roll out, before the new pods start serving.

The Job uses `app=testlookup-migrate`, separate from the API Service, autoscaler and disruption budget. On upgrade the runner checks the namespace's NetworkPolicies. If default deny is active, the runner creates any missing [migration policies](../../k8s/base/migration-networkpolicy.yaml) before starting the Job. It preserves any existing grants. On every run it tries to relabel completed and failed migration pods that still carry the API label. This preserves their logs. If the deployer cannot patch pods, the autoscaler can still count them until their Jobs expire (up to seven days).

The policies allow PostgreSQL on TCP 5432, including external databases. For a different database port, apply the adjusted migration policies to the namespace before migrating and keep that port in your overlay. A separate namespace-wide rule permits DNS.

To try the migrations on a copy first, run `scripts/rehearse-k8s-upgrade.sh <namespace> <new-backend-image> <archive>` with an archive of the [backup component](#backups). It restores the archive into a second database on the same server, upgrades it there in a Job of its own and says whether the upgrade is safe. [Upgrade test management from 0.1.1](upgrade-test-management.md) has the options, also for managed databases.

## Network policies

**NetworkPolicy must be enforced by the cluster.** Kubernetes stores every NetworkPolicy object whether or not anything acts on it. On a cluster whose network plugin does not enforce policies, everything in this section is silently a no-op: any pod in the cluster can reach the ChromaDB and Ollama services, which have no authentication, and the cloud metadata address. K3s (kube-router) and OpenShift (OVN-Kubernetes) enforce policies out of the box. On managed Kubernetes it is a switch you must turn on:

| Platform | Switch |
|---|---|
| AWS EKS | The VPC CNI addon setting `enableNetworkPolicy: "true"` (VPC CNI v1.14 or later). The Terraform in `infra/aws/` defaults `enable_network_policy` to `true` and rejects `false` for production; prepare existing clusters as described in [AWS EKS](deploy-cloud.md#aws-eks). On a cluster you built another way: `aws eks update-addon --cluster-name <name> --addon-name vpc-cni --configuration-values '{"enableNetworkPolicy":"true"}'` |
| Azure AKS | Create the cluster with a network policy engine: `az aks create ... --network-policy azure` (or `calico`, or `cilium` with `--network-dataplane cilium`) |
| Google GKE | Dataplane V2 (`gcloud container clusters create ... --enable-dataplane-v2`; Autopilot clusters always have it), or on a Standard cluster without it `--enable-network-policy` |

The bundled EKS Terraform leaves VPC CNI startup in its default `standard` mode: a new pod initially has allow-all networking until the policy agent installs its rules. VPC CNI `strict` mode instead starts a new pod default-deny and requires policies for every startup dependency, including CoreDNS. Enabling NetworkPolicy here does not implicitly enable strict mode; prepare and validate those dependency rules before selecting it separately.

Any cluster can instead run Calico or Cilium as the policy engine. To check a running cluster, start a throwaway pod in another namespace and try a connection the policies must refuse, for example `kubectl -n default run np-check --rm -it --restart=Never --image=busybox:1.36 -- wget -T 5 -qO- http://testlookup-chromadb.testlookup:8001/api/v2/heartbeat`: it must time out. `scripts/deploy-k8s.sh` does not run this check for you.

Turning enforcement on for a cluster that already runs TestLookup starts applying `default-deny-all` at once. Traffic the policies do not name is then blocked: a load balancer that sends straight to pod IPs and a monitoring namespace without the label below are the usual cases, and both are covered at the end of this section.

`default-deny-all` blocks all traffic, then explicit policies open what each component needs: DNS egress for every pod (`kube-system` on port 53, and `openshift-dns` on 5353, the port OpenShift's DNS pods listen on); the frontend (pod port 8080; its Service stays on 80), the backend (port 8000) and MCP (port 8002) accept traffic from the `ingress-nginx` namespace and from OpenShift's router, matched by the `openshift-ingress` namespace name and by the `policy-group.network.openshift.io/ingress` namespace label (which also covers a router on the host network); the backend also accepts port 8000 from the frontend, workers and MCP; workers and the backend accept metrics scrapes from the `monitoring`, `openshift-monitoring` and `openshift-user-workload-monitoring` namespaces, or any namespace labelled `testlookup.io/metrics-scraper: "true"`. Backend and worker egress reaches every pod in the cluster, because datastores may live in another namespace, and every address outside it except the cloud metadata service (`169.254.169.254`, and `fd00:ec2::254` on AWS), which hands out the node's cloud credentials.

If the backend or the workers get cloud credentials from the metadata service on purpose (an EC2 instance role, GKE Workload Identity, an Azure IMDS managed identity), patch `allow-backend` and `allow-workers` in your overlay with an egress rule for the metadata endpoint your platform documents. IRSA, EKS Pod Identity and Azure Workload Identity do not use it.

The base assumes the datastores run outside the namespace. An overlay that runs PostgreSQL, MongoDB, Redis or the object store inside it, as `k3s` and `openshift-artifactory` do, includes the [`colocated-data-stores` component](../../k8s/components/colocated-data-stores/networkpolicy.yaml):

```yaml
components:
  - ../../components/colocated-data-stores
```

Its `allow-data-stores` policy admits the backend and the workers to each store on that store's port (5432, 27017, 6379, 9000), and beat to Redis only. The migration Job has a separate allow to PostgreSQL. Without the component, `default-deny-all` leaves the stores unreachable to the application. An in-namespace ChromaDB is covered by the base `allow-chromadb`, which admits only the backend and the workers on port 8000.

If your ingress controller runs in a namespace with another name (Traefik in `kube-system`, for example) or sends traffic straight to pod IPs (AWS ALB `target-type: ip`, GKE container-native load balancing), add a matching `from` rule to `allow-frontend` and `allow-backend` in your overlay. For AWS, use `deploy-k8s.sh --alb-subnet-cidrs=...`; it adds the validated sources to frontend, backend and MCP without widening model or datastore policies. The GKE overlay already carries Google's ranges for the frontend, backend and MCP.

## Monitoring: PodMonitor and PrometheusRule

`k8s/monitoring` is opt-in because it needs the Prometheus Operator CRDs (`monitoring.coreos.com`); applying it to a cluster without them fails. Apply it after the application overlay:

```bash
kubectl apply -k k8s/monitoring
```

| File | Contents |
|---|---|
| `podmonitors.yaml` | `PodMonitor` `testlookup-backend` (port `http`, `/metrics` on 8000) and `testlookup-worker` (port `metrics`, 9100), each setting the `job` label the rules select on |
| `prometheusrule.yaml` | `PrometheusRule` `testlookup-alerts`, generated from `infra/monitoring/prometheus-rules/testlookup-alerts.yml` by `scripts/render_prometheusrule.py`. It covers application errors and availability, infrastructure pressure, key API route latency and backups. |

The backup alerts read kube-state-metrics, and the disk and OOM alerts read node-exporter. If your Prometheus selects rules and monitors by label (kube-prometheus-stack uses `release: <name>`), add that label in your site monitoring overlay. Confirm that the Prometheus resource selects rules and PodMonitors in the application namespace.

Include the telemetry inventory Rule along with the shared alert Rule. The monitoring guides cover role labels, namespace scope and queue progress. Use the cluster's Alertmanager and check delivery against your site configuration. [Telemetry contract](telemetry-contract.md), [Celery queue monitoring](celery-queue-monitoring.md), [alert delivery and watchdog routing](alert-routing.md).

The optional `k8s/monitoring-objectives` overlay records availability, latency and coverage for a named installation. [API objectives](api-objectives.md).

### Authenticate the API scrape

Provision a Secret named `testlookup-metrics-auth` with key `token` in the application namespace through your secret manager. Include the `k8s/components/metrics-auth` component in your application overlay. It mounts the token read-only in the backend container. Select `k8s/monitoring-authenticated` as the monitoring resource in your site overlay. It uses `PodMonitor` bearer authorization with the same Secret key. The Operator needs permission to read that Secret in the PodMonitor namespace. [Prometheus Operator API](https://prometheus-operator.dev/docs/api-reference/api/).

In the selected Prometheus, confirm discovery for each API and worker pod and verify `up{job="testlookup-backend"} == 1`. A direct API scrape from the private network should return 401 with missing or mismatched credentials and return samples with the mounted token. Worker port 9100 relies on the monitoring namespace NetworkPolicy. On platforms with an external scraper, supply a site-specific policy and TLS before crossing a trust boundary.

The [durable telemetry adapters](durable-telemetry.md#kubernetes-and-managed-gateways) add client-authenticated OTLP export for API, workers and MCP to a site-operated gateway.

Rotate the Secret, wait for the Operator to reconcile its scrape configuration, and roll the backend deployment so each API process loads the new token. A rolling transition can produce temporary 401s from pods using different token generations. Verify every API target returns samples after the rollout and the old credential receives 401. Keep token values out of rendered manifests, commands and verification records.

## Backups

Add the [backup component](../../k8s/components/backup/README.md) to an overlay whose datastores you run in the cluster:

```yaml
components:
  - ../../components/backup
```

It creates a daily CronJob (`testlookup-backup`, 02:17) that writes `pg_dump`, `mongodump` and the object-store contents with a checksummed manifest to the `testlookup-backups` PVC, keeps the newest `BACKUP_KEEP` archives (14), and a restore CronJob template that runs only after you set `RESTORE_CONFIRM=yes` on `testlookup-restore-request`. Valkey, ChromaDB and Ollama are excluded. Copy archives off the cluster on a schedule. For managed datastores, use the provider's snapshots instead and add egress rules if you still run the component against external stores.

## Verify the rollout

Use the [release assurance verifier](release-assurance.md#verify-a-kubernetes-rollout) to record every application role's verified image identity against the release manifest.

```bash
make k8s-rollout-async K8S_NAMESPACE=testlookup
kubectl -n testlookup get pods,svc,ingress
kubectl -n testlookup exec deploy/testlookup-backend -- python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health/ready').read())"
```

Then open the UI, upload one report and confirm it reaches a finished run. The [startup and upgrade order](deployment.md#startup-and-upgrade-order) lists the full checks.
