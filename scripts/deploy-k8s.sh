#!/usr/bin/env bash
# ============================================================================
# TestLookup — Multi-cloud Kubernetes deployment helper
#
# Usage:
#   scripts/deploy-k8s.sh --cloud=<aws|gcp|azure|self-hosted> [options]
#
# Options:
#   --cloud=<name>         Required. Selects the kustomize overlay.
#   --image-tag=<tag>      Override image tag (default: the overlay's, v0.1.0)
#   --registry=<url>       Override container registry prefix (e.g.
#                          123.dkr.ecr.us-east-1.amazonaws.com).
#   --release-manifest=<path> Deploy only the validated digest manifest.
#   --alb-subnet-cidrs=<cidrs> Required for AWS. Comma-separated CIDRs of the
#                          actual ALB subnets (Terraform public_subnet_cidrs).
#   --namespace=<ns>       Override target namespace (default: testlookup).
#   --dry-run              Print rendered manifests without applying.
#   --skip-secrets-check   Don't fail if testlookup-secrets is missing.
#
# Prerequisites (per cloud — see docs/operations/deploy-cloud.md for full setup):
#   - kubectl + cluster context already configured
#   - testlookup-secrets Secret created in the target namespace, with keys:
#         APP_SECRET_KEY JWT_SECRET_KEY DATABASE_URL POSTGRES_PASSWORD
#         MINIO_ACCESS_KEY MINIO_SECRET_KEY MONGO_URI WEBHOOK_SECRET
#   - Container images pushed to the registry referenced by the overlay
# ============================================================================

set -euo pipefail

CLOUD=""
IMAGE_TAG=""
REGISTRY=""
RELEASE_MANIFEST=""
ALB_SUBNET_CIDRS=""
VALIDATED_ALB_SUBNET_CIDRS=""
AWS_EKS=0
NAMESPACE="testlookup"
DRY_RUN=0
SKIP_SECRETS_CHECK=0
LEGACY_MCP_USER=""
BACKEND_IMAGE=""
RELEASE_ID=""
TMP_ROOT=""
TMP_OVERLAY=""

print_usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
  case "$arg" in
    --cloud=*)              CLOUD="${arg#*=}" ;;
    --image-tag=*)          IMAGE_TAG="${arg#*=}" ;;
    --registry=*)           REGISTRY="${arg#*=}" ;;
    --release-manifest=*)   RELEASE_MANIFEST="${arg#*=}" ;;
    --alb-subnet-cidrs=*)   ALB_SUBNET_CIDRS="${arg#*=}" ;;
    --namespace=*)          NAMESPACE="${arg#*=}" ;;
    --dry-run)              DRY_RUN=1 ;;
    --skip-secrets-check)   SKIP_SECRETS_CHECK=1 ;;
    -h|--help)              print_usage; exit 0 ;;
    *) echo "Unknown arg: $arg" >&2; print_usage; exit 1 ;;
  esac
done

# A materialized release manifest is a deployment authorization, not merely a
# convenient source of image names. Validate its complete schema-v2 identity
# before selecting/copying an overlay or contacting a cluster. Schema v1 stays
# readable by release_manifest.py for legacy inspection, but it contains only
# the application images and therefore cannot authorize a deployment.
if [[ -n "$RELEASE_MANIFEST" ]]; then
  [[ -f "$RELEASE_MANIFEST" ]] || { echo "ERROR: release manifest not found: $RELEASE_MANIFEST" >&2; exit 1; }
  command -v python3 >/dev/null 2>&1 \
    || { echo "ERROR: python3 is required to validate a release manifest" >&2; exit 1; }
  python3 scripts/release/release_manifest.py validate-materialized \
    --manifest "$RELEASE_MANIFEST" --require-schema-version 2 >/dev/null \
    || { echo "ERROR: release manifest is not a complete schema-v2 deployment manifest" >&2; exit 1; }
fi

case "$CLOUD" in
  aws|aws-eks)        OVERLAY="k8s/overlays/aws-eks"; AWS_EKS=1 ;;
  gcp|gcp-gke|gke)    OVERLAY="k8s/overlays/gcp-gke" ;;
  azure|azure-aks|aks) OVERLAY="k8s/overlays/azure-aks" ;;
  self-hosted|on-prem|k3s|generic) OVERLAY="k8s/overlays/self-hosted" ;;
  "")
    echo "ERROR: --cloud is required" >&2
    print_usage
    exit 1
    ;;
  *)
    echo "ERROR: unknown cloud '$CLOUD'. Valid: aws, gcp, azure, self-hosted" >&2
    exit 1
    ;;
esac

if [[ ! -d "$OVERLAY" ]]; then
  echo "ERROR: overlay directory not found: $OVERLAY" >&2
  echo "       Run this script from the repo root." >&2
  exit 1
fi

cleanup_temp_overlay() {
  [[ -n "$TMP_ROOT" ]] || return 0
  case "${TMP_ROOT##*/}" in
    testlookup-kustomize.*) rm -rf -- "$TMP_ROOT" ;;
    *) echo "WARN: refusing to remove unexpected temporary path: $TMP_ROOT" >&2 ;;
  esac
}

prepare_temp_overlay() {
  [[ -z "$TMP_OVERLAY" ]] || return 0
  TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/testlookup-kustomize.XXXXXXXX")"
  # Preserve the complete kustomize resource tree. Every cloud overlay refers
  # to ../prod, which in turn refers to ../../base; copying only the leaf
  # overlay makes those resources disappear under the temporary directory.
  cp -r k8s "$TMP_ROOT/k8s"
  TMP_OVERLAY="$TMP_ROOT/$OVERLAY"
}

trap cleanup_temp_overlay EXIT

# The ALB uses target-type ip, so it reaches frontend, backend and MCP pod IPs
# directly.  Require the actual subnet sources before even reading cluster
# state; a missing or unsafe value must never fail after namespace creation or
# any later mutation.  The helper also rejects alternate representations of an
# unrestricted source, such as the two IPv4 /1 networks.
if [[ $AWS_EKS -eq 1 ]]; then
  [[ -n "$ALB_SUBNET_CIDRS" ]] || {
    echo "ERROR: --alb-subnet-cidrs is required for --cloud=$CLOUD" >&2
    echo "       Use the Terraform public_subnet_cidrs output or the actual ALB subnet CIDRs." >&2
    exit 1
  }
  command -v python3 >/dev/null 2>&1 \
    || { echo "ERROR: python3 is required to validate ALB subnet CIDRs" >&2; exit 1; }
  if ! VALIDATED_ALB_SUBNET_CIDRS="$(
    python3 scripts/configure-aws-alb-network-policy.py --cidrs "$ALB_SUBNET_CIDRS"
  )"; then
    exit 1
  fi

  # Configure the pristine copy before any kustomize edit command reformats
  # its kustomization. Image overrides and signed releases reuse this copy.
  prepare_temp_overlay
  python3 scripts/configure-aws-alb-network-policy.py \
    --cidrs "$VALIDATED_ALB_SUBNET_CIDRS" \
    --kustomization "$TMP_OVERLAY/kustomization.yaml"
  OVERLAY="$TMP_OVERLAY"
elif [[ -n "$ALB_SUBNET_CIDRS" ]]; then
  echo "ERROR: --alb-subnet-cidrs is valid only with --cloud=aws or --cloud=aws-eks" >&2
  exit 1
fi

# ── Pre-flight checks ────────────────────────────────────────────────────────
command -v kubectl >/dev/null || { echo "ERROR: kubectl not found in PATH"; exit 1; }
command -v kustomize >/dev/null 2>&1 || true   # kubectl has a built-in fallback

CTX="$(kubectl config current-context 2>/dev/null || echo "")"
if [[ -z "$CTX" ]]; then
  echo "ERROR: no current kubectl context. Run 'kubectl config use-context <name>' first." >&2
  exit 1
fi
echo "==> Target cluster: $CTX"
echo "==> Overlay:        $OVERLAY"
echo "==> Namespace:      $NAMESPACE"

# Ensure namespace exists (idempotent)
if ! kubectl get namespace "$NAMESPACE" >/dev/null 2>&1; then
  if [[ $DRY_RUN -eq 1 ]]; then
    echo "==> [dry-run] Would create namespace: $NAMESPACE"
  else
    echo "==> Creating namespace: $NAMESPACE"
    kubectl create namespace "$NAMESPACE"
  fi
fi

# Secret check — testlookup-secrets must exist; the deploy will fail at pod
# startup otherwise. See docs/operations/deploy-cloud.md for the kubectl-create
# command tailored to each cloud's secret manager integration.
if [[ $SKIP_SECRETS_CHECK -eq 0 && $DRY_RUN -eq 0 ]]; then
  if ! kubectl -n "$NAMESPACE" get secret testlookup-secrets >/dev/null 2>&1; then
    cat >&2 <<EOF
ERROR: Secret testlookup-secrets is missing in namespace '$NAMESPACE'.

       Create it before deploying. Quick template (replace the placeholders):

         kubectl -n $NAMESPACE create secret generic testlookup-secrets \\
           --from-literal=APP_SECRET_KEY=\$(openssl rand -hex 32) \\
           --from-literal=JWT_SECRET_KEY=\$(openssl rand -hex 32) \\
           --from-literal=DATABASE_URL='postgresql+asyncpg://user:pass@host:5432/testlookup' \\
           --from-literal=POSTGRES_PASSWORD='REPLACE' \\
           --from-literal=MINIO_ACCESS_KEY='REPLACE' \\
           --from-literal=MINIO_SECRET_KEY='REPLACE' \\
           --from-literal=MONGO_URI='mongodb://user:pass@host:27017/testlookup_logs?authSource=admin' \\
           --from-literal=WEBHOOK_SECRET=\$(openssl rand -hex 32)

       For cloud-native secret stores (AWS Secrets Manager, GCP Secret Manager,
       Azure Key Vault), see docs/operations/deploy-cloud.md.

       Pass --skip-secrets-check to bypass this check (NOT recommended).
EOF
    exit 1
  fi
fi
if [[ $DRY_RUN -eq 0 ]]; then
  LEGACY_MCP_USER=$(kubectl -n "$NAMESPACE" get secret testlookup-secrets \
    -o jsonpath='{.data.MCP_USERNAME}' 2>/dev/null | base64 -d 2>/dev/null || echo "")
fi

# ── Optional: override image registry on the fly ─────────────────────────────
# The image name every manifest under k8s/base uses (the published release
# images); overlays key their `images:` entries by it.
BASE_IMAGE_PREFIX="ghcr.io/test-intelligence/testlookup"

if [[ -n "$RELEASE_MANIFEST" ]]; then
  BACKEND_IMAGE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["destination_refs"]["backend"])' "$RELEASE_MANIFEST")"
  RELEASE_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["source_sha"])' "$RELEASE_MANIFEST")"
  prepare_temp_overlay
  pushd "$TMP_OVERLAY" >/dev/null
  for img in backend frontend mcp postgres valkey mongo versitygw busybox ollama chroma; do
    source_ref="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["images"][sys.argv[2]]["source_ref"])' "$OLDPWD/$RELEASE_MANIFEST" "$img")"
    source_name="${source_ref%@*}"
    case "$img" in
      backend|frontend|mcp) ;;
      *) source_name="${source_name%:*}" ;;
    esac
    ref="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["destination_refs"][sys.argv[2]])' "$OLDPWD/$RELEASE_MANIFEST" "$img")"
    kubectl kustomize edit set image "$source_name=$ref" 2>/dev/null || kustomize edit set image "$source_name=$ref"
  done
  popd >/dev/null
  OVERLAY="$TMP_OVERLAY"
elif [[ -n "$REGISTRY" || -n "$IMAGE_TAG" ]]; then
  prepare_temp_overlay
  pushd "$TMP_OVERLAY" >/dev/null
  for component in backend frontend mcp; do
    # The overlay entry is keyed by the base image name; the new name keeps the
    # <registry>/testlookup/<component> layout the published images use.
    img="${BASE_IMAGE_PREFIX}/${component}"
    if [[ -n "$REGISTRY" && -n "$IMAGE_TAG" ]]; then
      kubectl kustomize edit set image "${img}=${REGISTRY%/}/testlookup/${component}:${IMAGE_TAG}" 2>/dev/null \
        || kustomize edit set image "${img}=${REGISTRY%/}/testlookup/${component}:${IMAGE_TAG}"
    elif [[ -n "$REGISTRY" ]]; then
      kustomize edit set image "${img}=${REGISTRY%/}/testlookup/${component}"
    elif [[ -n "$IMAGE_TAG" ]]; then
      kustomize edit set image "${img}:${IMAGE_TAG}"
    fi
  done
  popd >/dev/null
  OVERLAY="$TMP_OVERLAY"
fi

# ── Apply ────────────────────────────────────────────────────────────────────
if [[ $DRY_RUN -eq 1 ]]; then
  echo "==> [dry-run] Rendered manifests:"
  kubectl kustomize "$OVERLAY"
  exit 0
fi

if [[ -z "$BACKEND_IMAGE" ]]; then
  BACKEND_IMAGE="$(kubectl apply -k "$OVERLAY" --dry-run=client --validate=false -o json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(x["spec"]["template"]["spec"]["containers"][0]["image"] for x in d["items"] if x["kind"]=="Deployment" and x["metadata"]["name"]=="testlookup-backend"))')"
fi
[[ -n "$BACKEND_IMAGE" ]] || { echo "ERROR: rendered backend image is empty" >&2; exit 1; }

echo "==> Applying database migrations before application rollout..."
bash "$(dirname "$0")/run-k8s-migrations.sh" "$NAMESPACE" "$BACKEND_IMAGE" "$RELEASE_ID"

echo "==> Applying overlay..."
bash "$(dirname "$0")/prepare-live-fanout-cutover.sh" "$NAMESPACE"
kubectl apply -k "$OVERLAY"

echo "==> Waiting for backend rollout..."
kubectl -n "$NAMESPACE" rollout status deployment/testlookup-backend --timeout=300s

echo "==> Waiting for MCP rollout..."
kubectl -n "$NAMESPACE" rollout status deployment/testlookup-mcp --timeout=300s

if [[ -n "$LEGACY_MCP_USER" ]]; then
  if [[ "${KEEP_LEGACY_MCP_SERVICE_ACCOUNT:-false}" == "true" ]]; then
    echo "WARN: keeping legacy MCP account '$LEGACY_MCP_USER' by operator request." >&2
  else
    LEGACY_BACKEND_POD=$(kubectl -n "$NAMESPACE" get pod \
      -l app=testlookup-backend --field-selector=status.phase=Running \
      -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || echo "")
    [[ -n "$LEGACY_BACKEND_POD" ]] || {
      echo "ERROR: no backend pod available to retire legacy MCP account" >&2
      exit 1
    }
    kubectl -n "$NAMESPACE" exec -i "$LEGACY_BACKEND_POD" -- \
      env LEGACY_MCP_USERNAME="$LEGACY_MCP_USER" \
      python < scripts/retireLegacyMcpServiceAccount.py
    kubectl -n "$NAMESPACE" patch secret testlookup-secrets --type=merge \
      -p='{"data":{"MCP_USERNAME":null,"MCP_PASSWORD":null}}'
    echo "==> Legacy MCP account retired and Secret credentials removed."
  fi
fi

# Every Deployment that runs a released image, by its REAL manifest name.
#
# This list was previously five invented "testlookup-celery-*" names that exist
# in no manifest. Under "set -e" the first rollout status against a missing
# Deployment aborted the script — AFTER kubectl apply -k had already rolled the
# release out — so every verified deploy reported failure on a successful apply,
# and the digest check below never ran against the workers at all.
# tests/regression/test_release_deployment_names.py cross-checks this list
# against k8s/base, so a rename cannot silently reintroduce the drift.
RELEASE_DEPLOYMENTS=(
  testlookup-backend
  testlookup-frontend
  testlookup-mcp
  testlookup-worker-critical
  testlookup-worker-ingestion
  testlookup-worker-ai
  testlookup-worker-default
  testlookup-worker-children
  testlookup-beat
)

if [[ -n "$RELEASE_MANIFEST" && $DRY_RUN -eq 0 ]]; then
  for deployment in "${RELEASE_DEPLOYMENTS[@]}"; do
    kubectl -n "$NAMESPACE" rollout status "deployment/$deployment" --timeout=300s
    image="$(kubectl -n "$NAMESPACE" get deployment "$deployment" -o jsonpath='{.spec.template.spec.containers[0].image}')"
    case "$deployment" in
      testlookup-frontend) expected="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["destination_refs"]["frontend"])' "$RELEASE_MANIFEST")" ;;
      testlookup-mcp) expected="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["destination_refs"]["mcp"])' "$RELEASE_MANIFEST")" ;;
      *) expected="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["destination_refs"]["backend"])' "$RELEASE_MANIFEST")" ;;
    esac
    [[ "$image" == "$expected" ]] || { echo "deployment/$deployment image $image does not match verified manifest $expected" >&2; exit 1; }
  done
fi

echo "==> Waiting for frontend rollout..."
kubectl -n "$NAMESPACE" rollout status deployment/testlookup-frontend --timeout=180s

# ── Create initial admin user ────────────────────────────────────────────────
# Created ONCE, on a fresh install. There is no default password: ADMIN_PASSWORD
# when you set one, otherwise a random one generated here. A generated password
# is stored in the Secret testlookup-initial-admin (never printed, on a
# terminal or into a CI log) and must be changed at first sign-in. An existing
# admin is never modified.
# Override with env vars: ADMIN_USERNAME, ADMIN_PASSWORD, ADMIN_EMAIL.
ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@example.com}"
ADMIN_FULL_NAME="${ADMIN_FULL_NAME:-TestLookup Admin}"
ADMIN_PASSWORD_GENERATED=false
if [[ -z "${ADMIN_PASSWORD:-}" ]]; then
  ADMIN_PASSWORD="$(openssl rand -base64 24 | tr -d '=/+' | head -c 20)"
  ADMIN_PASSWORD_GENERATED=true
fi

echo "==> Creating initial admin user (idempotent)..."
BACKEND_POD=$(kubectl -n "$NAMESPACE" get pod -l app=testlookup-backend,app.kubernetes.io/component=api \
  -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || echo "")
ADMIN_RAN=0
ADMIN_OUTPUT=""
if [[ -n "$BACKEND_POD" ]]; then
  # The password is piped to the pod and read there from stdin. As an `env`
  # argument it would be on kubectl's command line, which every local user
  # can read while it runs (security review 2026-11-20, TL-08).
  ADMIN_OUTPUT=$(printf '%s\n' "$ADMIN_PASSWORD" | kubectl -n "$NAMESPACE" exec -i "$BACKEND_POD" -- \
    env \
      ADMIN_USERNAME="$ADMIN_USERNAME" \
      ADMIN_EMAIL="$ADMIN_EMAIL" \
      ADMIN_FULL_NAME="$ADMIN_FULL_NAME" \
      ADMIN_PASSWORD_GENERATED="$ADMIN_PASSWORD_GENERATED" \
      sh -c 'IFS= read -r ADMIN_PASSWORD && export ADMIN_PASSWORD && exec "$@"' read-admin-password \
      sh -c "python /app/scripts/create_admin.py" 2>&1) && ADMIN_RAN=1 || true
  echo "$ADMIN_OUTPUT"
  if [[ $ADMIN_RAN -ne 1 ]]; then
    echo "WARN: create_admin.py failed. Run it manually once the backend is ready" >&2
    echo "      (in a terminal it generates a password when ADMIN_PASSWORD is unset and shows it once):" >&2
    echo "      kubectl -n $NAMESPACE exec -it deployment/testlookup-backend -- sh -c 'python /app/scripts/create_admin.py'" >&2
  fi
else
  echo "WARN: backend pod not found — skipping admin user creation." >&2
fi

if [[ $ADMIN_RAN -eq 1 ]] && grep -q "^admin user created" <<<"$ADMIN_OUTPUT"; then
  if [[ "$ADMIN_PASSWORD_GENERATED" == true ]]; then
    # A manifest on stdin: --from-literal would put the password on kubectl's
    # command line. Replaced, not applied: `apply` would also copy the value
    # into the last-applied-configuration annotation.
    kubectl -n "$NAMESPACE" delete secret testlookup-initial-admin --ignore-not-found >/dev/null
    {
      printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: testlookup-initial-admin\ntype: Opaque\ndata:\n'
      printf '  username: %s\n' "$(printf '%s' "$ADMIN_USERNAME" | base64 | tr -d '\r\n')"
      printf '  password: %s\n' "$(printf '%s' "$ADMIN_PASSWORD" | base64 | tr -d '\r\n')"
    } | kubectl -n "$NAMESPACE" create -f - >/dev/null
  fi
  cat <<BANNER

╔══════════════════════════════════════════════════════╗
║  ADMIN LOGIN — TestLookup ($CLOUD)
╠══════════════════════════════════════════════════════╣
  Username: $ADMIN_USERNAME
  Email:    $ADMIN_EMAIL
╚══════════════════════════════════════════════════════╝
BANNER
  if [[ "$ADMIN_PASSWORD_GENERATED" == true ]]; then
    echo "  The generated password is not printed. It is stored in the Secret testlookup-initial-admin:"
    echo "    kubectl -n $NAMESPACE get secret testlookup-initial-admin -o jsonpath='{.data.password}' | base64 -d"
    echo "  You must change it at first sign-in; then delete that Secret."
  else
    echo "  Password: the ADMIN_PASSWORD you supplied."
  fi
  echo ""
elif grep -q "already exists" <<<"$ADMIN_OUTPUT"; then
  echo "==> An admin account already exists — left unchanged. To reset its password:"
  echo "    kubectl -n $NAMESPACE exec -i deployment/testlookup-backend -- \\"
  echo "      env ADMIN_PASSWORD='<new>' python < scripts/getUser.py"
fi

echo ""
echo "==> Deploy complete."
echo "    Pods:      kubectl -n $NAMESPACE get pods"
echo "    Ingress:   kubectl -n $NAMESPACE get ingress"
echo "    Logs:      kubectl -n $NAMESPACE logs -l app=testlookup-backend --tail=50"
