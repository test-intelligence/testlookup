# Kubernetes manifests

Kustomize base, overlays, an opt-in monitoring bundle and reusable components for TestLookup. Start with the [deployment guide](../docs/operations/deployment.md) to choose a mode.

| Path | What it is | Deploy with | Guide |
|---|---|---|---|
| `base/` | Backend, frontend, MCP, queue workers, beat, Ollama, Services, Ingress, HPAs, PDBs, network policies, ConfigMap and a Secret template. No datastores | Through an overlay | [Kubernetes: what the base deploys](../docs/operations/deploy-kubernetes.md#what-the-base-deploys) |
| `overlays/dev` | Namespace `testlookup-dev`, single replicas, beat off, internal ingress class | `make k8s-deploy-dev` | [Generic overlays](../docs/operations/deploy-kubernetes.md#generic-overlays) |
| `overlays/staging` | Namespace `testlookup-staging`, small HPA ceilings | `make k8s-deploy-staging` | [Generic overlays](../docs/operations/deploy-kubernetes.md#generic-overlays) |
| `overlays/prod` | Namespace `testlookup`, TLS, production replica floors and HPA ranges | `make k8s-deploy-prod` | [Generic overlays](../docs/operations/deploy-kubernetes.md#generic-overlays) |
| `overlays/self-hosted` | `prod` plus NGINX ingress and on-premise trusted-proxy ranges | `scripts/deploy-k8s.sh --cloud=self-hosted` | [Deploy with deploy-k8s.sh](../docs/operations/deploy-kubernetes.md#deploy-with-scriptsdeploy-k8ssh) |
| `overlays/aws-eks` | `prod` plus ALB ingress, gp3 StorageClass, ECR image names | `scripts/deploy-k8s.sh --cloud=aws` | [AWS EKS](../docs/operations/deploy-cloud.md#aws-eks) |
| `overlays/gcp-gke` | `prod` plus GCE ingress, managed certificate, Artifact Registry image names | `scripts/deploy-k8s.sh --cloud=gcp` | [Google GKE](../docs/operations/deploy-cloud.md#google-gke) |
| `overlays/azure-aks` | `prod` plus NGINX ingress, `managed-csi` StorageClass, ACR image names | `scripts/deploy-k8s.sh --cloud=azure` | [Azure AKS](../docs/operations/deploy-cloud.md#azure-aks) |
| `overlays/openshift` | Routes instead of Ingress, restricted SCC; expects external datastores | `make k8s-deploy-openshift` | [Standard OpenShift](../docs/operations/deploy-openshift.md#standard-openshift-overlay) |
| `overlays/openshift-artifactory` | Complete stack with in-cluster datastores; every image from one Artifactory | `make k8s-deploy-openshift-artifactory` | [Air-gapped OpenShift](../docs/operations/deploy-openshift.md#air-gapped-openshift-with-one-artifactory) |
| `overlays/k3s` | Single-node K3s: in-cluster datastores, Traefik on HTTP, local-path storage | `k3ssetup/deploy-k3s.sh` | [Single-node K3s](../docs/operations/deploy-k3s.md) |
| `overlays/prod-telemetry`, `overlays/openshift-telemetry`, `overlays/k3s-telemetry` | The overlay of that name plus authenticated trace export | See the guide | [Durable telemetry](../docs/operations/durable-telemetry.md#kubernetes-and-managed-gateways) |
| `monitoring/` | `PodMonitor`s and a `PrometheusRule` for the Prometheus Operator (opt-in) | `kubectl apply -k k8s/monitoring` | [Monitoring](../docs/operations/deploy-kubernetes.md#monitoring-podmonitor-and-prometheusrule) |
| `monitoring-authenticated/` | `monitoring/` with a bearer token on the API scrape; needs `components/metrics-auth/` in the application overlay | `kubectl apply -k k8s/monitoring-authenticated` | [Authenticate the API scrape](../docs/operations/deploy-kubernetes.md#authenticate-the-api-scrape) |
| `monitoring-objectives/` | Availability, latency and coverage recording for a named installation | See the guide | [API objectives](../docs/operations/api-objectives.md) |
| `components/metrics-auth/`, `components/telemetry-client/` | Mount the scrape token, and the client certificate for trace export | Add to an overlay's `components:` | [Monitoring](../docs/operations/deploy-kubernetes.md#authenticate-the-api-scrape), [durable telemetry](../docs/operations/durable-telemetry.md#kubernetes-and-managed-gateways) |
| `components/backup/` | Daily backup CronJob, retention and an on-demand restore | Add to an overlay's `components:` | [Backup component](components/backup/README.md) |
| `components/colocated-data-stores/` | Network policy that admits the backend, workers and beat to PostgreSQL, MongoDB, Redis and the object store when an overlay runs them in the namespace (`k3s`, `openshift-artifactory`) | Add to an overlay's `components:` | [Network policies](../docs/operations/deploy-kubernetes.md#network-policies) |

Rules that apply to every overlay:

- Create the `testlookup-secrets` Secret yourself before the first deploy; `base/secrets.yaml` holds placeholders only and is not applied ([keys](../docs/operations/deploy-kubernetes.md#secret-testlookup-secrets)).
- Run database migrations with the new backend image before the new pods serve traffic: the Make targets and `scripts/deploy-k8s.sh` call `scripts/run-k8s-migrations.sh` for you.
- `:latest` tags are rejected by CI; pin a release tag, commit SHA or digest.
- Every image and tag is listed in `deploy/images.manifest.txt`; `make images-check` fails on drift.
