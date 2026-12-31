#!/usr/bin/env bash
# ============================================================
# deploy-k3s.sh — Deploy TestLookup to a K3s cluster (single node or more)
# ============================================================
# The public "single-node K3s" path: build the three TestLookup images, push
# them to an in-cluster registry, and apply k8s/overlays/k3s. Works on one
# K3s node (the default) and on a multi-node K3s cluster. Guide:
# docs/operations/deploy-k3s.md.
#
# Prerequisites:
#   - A K3s cluster with the built-in local-path StorageClass and Traefik
#     (k3ssetup/bootstrap-k3s.sh can create one over SSH)
#   - kubectl configured and pointing at the cluster
#   - Docker or Podman on the build machine, trusting the registry below as an
#     insecure (plain-HTTP) registry
#
# Site configuration (NOT part of the repository):
#   Every site-specific value — the host name, the registry address, extra
#   kustomize patches — comes from a local env file. Point
#   TESTLOOKUP_K3S_ENV at it, or keep it at
#   ${XDG_CONFIG_HOME:-$HOME/.config}/testlookup/k3s.env. Variables already
#   set in the environment win over the file. k3ssetup/k3s.env.example
#   lists every variable; with no file at all the defaults below apply
#   (host testlookup.localhost, registry registry.local:30500).
#
# Usage:
#   ./k3ssetup/deploy-k3s.sh [--skip-registry] [--skip-build] [--skip-models]
#
# Flags:
#   --skip-registry  Skip registry deployment (already running)
#   --skip-build     Skip Docker image builds and deploy the newest build all
#                    three images have. Needs the record its build wrote, or
#                    trusted digests (see the switches below)
#   --skip-models    Skip Ollama model pull (already downloaded)
#   --skip-dns       Skip DNS/hosts file reminder
#   --skip-mirror-check  Deploy even when a node has no registries.yaml mirror
#                    for the registry (its pods will usually not pull)
#   --skip-registry-prune  Keep every old TestLookup image in the registry
#   --keep-builds=N  After a successful deploy, keep the newest N builds of each
#                    TestLookup image in the registry (default 3); older ones
#                    are pruned by k3ssetup/prune-registry.sh
#   --teardown       Delete the application. Keeps the namespace, every
#                    PersistentVolumeClaim, the Secrets and the registry
#   --teardown-all   Delete namespace + all data (DESTRUCTIVE)
#
# First install: the script generates every secret (database, object store,
# signing keys) and a random password for the initial admin account, and saves
# them to the owner-only credentials file (K3S_CREDENTIALS_FILE). It prints
# where they are, never the values.
# Re-runs never regenerate a secret that exists and never change an existing
# admin's password.
#
# Redis and MongoDB require a password (Step 4c). An install from before that
# step is upgraded in place by its next deploy: the script adds the passwords
# to the existing Secret and the credentials file, creates the MongoDB root
# user in the running database, and only then applies the manifests that turn
# authentication on. The TestLookup images are deployed by sha256 digest.
#
# Environment switches:
#   SKIP_TRAEFIK_LABEL_CHECK=true  do not check that the Traefik pods carry the
#                                  label the NetworkPolicy admits (preflight)
#   ALLOW_HOST_CHANGE=true         move an existing install to another K3S_HOST
#   K3S_BUILD_RECORD_DIR=<dir>     where builds record the digests they pushed
#                                  (default: .k3s-build-records beside the
#                                  credentials file); --skip-build reads it
#   K3S_BACKEND_DIGEST, K3S_FRONTEND_DIGEST, K3S_MCP_DIGEST
#                                  with --skip-build: deploy exactly these
#                                  sha256 digests (from a build you trust)
#   K3S_TRUST_REGISTRY_DIGESTS=true  with --skip-build and no build record:
#                                  deploy what the registry says the tag is
#   KUBECTL_INSECURE_SKIP_TLS_VERIFY=true  do not verify the Kubernetes API
#                                  certificate, in this script and the ones it
#                                  calls (a cluster with a private CA only)
# ============================================================

set -euo pipefail

# ── Configuration ───────────────────────────────────────────
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SITE_CONFIG_FILE=""
# shellcheck source=k3ssetup/lib-site-config.sh
. "$REPO_ROOT/k3ssetup/lib-site-config.sh"
load_site_config
# The public host the ingress answers on (plain HTTP). *.localhost resolves to
# the loopback address on most systems; any other name needs a DNS or hosts
# entry pointing at the Traefik LoadBalancer IP (Step 9 prints it).
K3S_HOST="${K3S_HOST:-testlookup.localhost}"
# How people reach that host: http (the default; what the bundled ingress
# serves) or https, for a site that terminates TLS itself, with a certificate
# on Traefik added by a site patch or a TLS proxy in front of it. With https
# the application's public URL and CORS origin are https://, so the links,
# callbacks and cookies it generates never point people at the plain port,
# and a deploy leaves the site's TLS resources alone. This script does not
# create a certificate.
K3S_PUBLIC_SCHEME="${K3S_PUBLIC_SCHEME:-http}"
case "$K3S_PUBLIC_SCHEME" in
  http|https) ;;
  *) echo "K3S_PUBLIC_SCHEME must be http or https, got '${K3S_PUBLIC_SCHEME}'." >&2; exit 1 ;;
esac
# The registry the cluster pulls TestLookup images from. Must match the
# containerd mirror in /etc/rancher/k3s/registries.yaml on every node.
REGISTRY="${K3S_REGISTRY:-registry.local:30500}"
# Optional second address for the same registry (e.g. <node-ip>:30500), tried
# when the registry host name does not resolve on the build machine.
REGISTRY_FALLBACK="${K3S_REGISTRY_FALLBACK:-}"
# Fixed: k8s/overlays/k3s places every resource in this namespace.
NAMESPACE="testlookup"
# A directory of extra kustomize patches (*.yaml, applied in name order) for
# site-specific settings: an AI provider, resource limits, pinned images. Each
# file is a strategic-merge patch that names the kind, metadata.name and
# metadata.namespace (testlookup) of the resource it changes.
K3S_PATCHES_DIR="${K3S_PATCHES_DIR:-}"
CREDS_FILE="${K3S_CREDENTIALS_FILE:-$REPO_ROOT/k3ssetup/.k3s-credentials}"
# An install from before the K3s rename keeps its file at the old path (git
# leaves the ignored file there). Use it rather than writing a second file
# with a freshly generated admin password the existing admin never got.
LEGACY_CREDS_FILE="$REPO_ROOT/homelabsetup/.homelab-credentials"
if [ -z "${K3S_CREDENTIALS_FILE:-}" ] && [ ! -f "$CREDS_FILE" ] && [ -f "$LEGACY_CREDS_FILE" ]; then
  CREDS_FILE="$LEGACY_CREDS_FILE"
fi
# Where each build records the digests it pushed (write_build_record), beside
# the credentials file so a --skip-build from another checkout finds it when
# K3S_CREDENTIALS_FILE points both at one place. Nothing in it is secret.
BUILD_RECORD_DIR="${K3S_BUILD_RECORD_DIR:-$(dirname "$CREDS_FILE")/.k3s-build-records}"
# The per-deploy overlay rendered from the site configuration (gitignored).
RENDER_DIR="$REPO_ROOT/k3ssetup/.render"
# Image names the tracked overlay rewrites the app images to; the rendered
# overlay maps them onto ${REGISTRY} and this run's build tag.
OVERLAY_IMAGE_PREFIX="registry.local:30500/testlookup"
LLM_PULL_MODEL="${K3S_LLM_MODEL:-qwen2.5:7b-instruct}"
EMBED_PULL_MODEL="${K3S_EMBEDDING_MODEL:-nomic-embed-text:v1.5}"
BACKEND_POD_SELECTOR="app=testlookup-backend,app.kubernetes.io/component=api"
MINIO_ACCESS="${K3S_S3_ACCESS_KEY:-testlookup_minio}"
# Step 5b re-checks the image authority this long before failing the deploy.
IMAGE_AUTHORITY_TIMEOUT_SECONDS="${IMAGE_AUTHORITY_TIMEOUT_SECONDS:-120}"
IMAGE_AUTHORITY_POLL_SECONDS="${IMAGE_AUTHORITY_POLL_SECONDS:-5}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

# ── Parse flags ─────────────────────────────────────────────
SKIP_REGISTRY=false
SKIP_BUILD=false
SKIP_MODELS=false
SKIP_DNS=false
CONTAINER_ENGINE="${CONTAINER_ENGINE:-docker}"
KUBECTL_INSECURE_SKIP_TLS_VERIFY="${KUBECTL_INSECURE_SKIP_TLS_VERIFY:-false}"
# Bypass the pre-apply K3s containerd mirror check (incident 2026-05-17).
# Default off — the check catches the "every locally-built image
# ImagePullBackOffs because /etc/rancher/k3s/registries.yaml is missing"
# failure mode that hit us 4 times in a row. Set to true to opt out
# (e.g. when running against a non-K3s cluster).
SKIP_MIRROR_CHECK=false
# Registry pruning after a successful deploy (2026-10-18: ~570 builds per image,
# 48.8 GB, had piled up because nothing ever removed an old build).
SKIP_REGISTRY_PRUNE=false
KEEP_BUILDS=3
TEARDOWN=false
TEARDOWN_ALL=false

for arg in "$@"; do
  case $arg in
    --skip-registry)     SKIP_REGISTRY=true ;;
    --skip-build)        SKIP_BUILD=true ;;
    --skip-models)       SKIP_MODELS=true ;;
    --skip-dns)          SKIP_DNS=true ;;
    --skip-mirror-check) SKIP_MIRROR_CHECK=true ;;
    --skip-registry-prune) SKIP_REGISTRY_PRUNE=true ;;
    --keep-builds=*)     KEEP_BUILDS="${arg#*=}" ;;
    --teardown)          TEARDOWN=true ;;
    --teardown-all)      TEARDOWN_ALL=true ;;
    *)                   echo -e "${RED}Unknown flag: $arg${NC}"; exit 1 ;;
  esac
done

# ── Helper functions ────────────────────────────────────────
log()     { echo -e "${GREEN}[+]${NC} $1"; }
warn()    { echo -e "${YELLOW}[!]${NC} $1"; }
error()   { echo -e "${RED}[x]${NC} $1"; exit 1; }
header()  { echo -e "\n${CYAN}══════════════════════════════════════════════════${NC}"; echo -e "${CYAN}  $1${NC}"; echo -e "${CYAN}══════════════════════════════════════════════════${NC}\n"; }

check_command() {
  command -v "$1" >/dev/null 2>&1 || error "$1 is required but not installed."
}

# Run one command on a node through `kubectl debug node/<node>` (a privileged
# pod with the node's filesystem at /host) and return THAT command's exit code;
# 125 when the check itself could not run. Then delete the debug pod by name.
#
# Without -i, `kubectl debug` returns as soon as the pod is CREATED, with exit 0,
# whatever the command does: the registry-mirror precheck passed on every node
# for that reason alone, and its cleanup (`-l created-by=kubectl-debug`, a label
# these pods do not carry) never matched — 735 dead node-debugger pods had piled
# up by 2026-10-18. So: find the pod this call created, wait for it to finish,
# read the container's exit code, delete exactly that pod.
node_debug_run() {
  local node=$1; shift
  local before after pod phase code
  before="$(kubectl -n default get pods -o name 2>/dev/null | sort)"
  kubectl debug node/"$node" --image=busybox:1.36 --quiet --profile=sysadmin \
    -- "$@" >/dev/null 2>&1 || return 125
  after="$(kubectl -n default get pods -o name 2>/dev/null | sort)"
  pod="$(comm -13 <(printf '%s\n' "$before") <(printf '%s\n' "$after") \
    | grep "^pod/node-debugger-${node}-" | head -1)"
  [ -n "$pod" ] || return 125
  phase=""
  for _ in $(seq 1 60); do
    phase="$(kubectl -n default get "$pod" -o jsonpath='{.status.phase}' 2>/dev/null)"
    case "$phase" in Succeeded|Failed) break ;; esac
    sleep 2
  done
  code="$(kubectl -n default get "$pod" \
    -o jsonpath='{.status.containerStatuses[0].state.terminated.exitCode}' 2>/dev/null)"
  kubectl -n default delete "$pod" --ignore-not-found=true --wait=false >/dev/null 2>&1 || true
  case "$code" in
    ''|*[!0-9]*) return 125 ;;
  esac
  return "$code"
}

cleanup_generated_build_inputs() {
  local repo_root=$1
  rm -rf -- "$repo_root/backend/__client_sdks_staged"
  rm -f -- \
    "$repo_root/backend/certs/mitm-ca.crt" \
    "$repo_root/frontend/certs/mitm-ca.crt" \
    "$repo_root/mcp/certs/mitm-ca.crt"
}

require_clean_build_inputs() {
  local repo_root=$1 extra_inputs
  git -C "$repo_root" diff --quiet --ignore-submodules -- \
    || { echo "Tracked working-tree changes exist." >&2; return 1; }
  git -C "$repo_root" diff --cached --quiet --ignore-submodules -- \
    || { echo "Staged changes exist." >&2; return 1; }
  extra_inputs="$(git -C "$repo_root" status --porcelain \
    --untracked-files=all --ignored=matching -- \
    backend frontend mcp client)"
  [ -z "$extra_inputs" ] \
    || { echo "Untracked or ignored application build inputs exist." >&2; return 1; }
}

registry_manifest_digest() {
  local registry=$1 image=$2 tag=$3 headers media_type digest
  headers=$(curl -fsSI \
    -H 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "http://${registry}/v2/testlookup/${image}/manifests/${tag}" 2>/dev/null) \
    || return 1
  headers=$(printf '%s' "$headers" | tr -d '\r')
  media_type=$(printf '%s\n' "$headers" \
    | awk 'tolower($1) == "content-type:" { print tolower($2); exit }' \
    | cut -d';' -f1)
  case "$media_type" in
    application/vnd.oci.image.manifest.v1+json|application/vnd.docker.distribution.manifest.v2+json) ;;
    *) return 1 ;;
  esac
  digest=$(printf '%s\n' "$headers" \
    | awk 'tolower($1) == "docker-content-digest:" { print $2; exit }')
  printf '%s\n' "$digest" | grep -Eq '^sha256:[0-9a-f]{64}$' || return 1
  printf '%s\n' "$digest"
}

# ── Which image is "the build": the builder says, the registry only stores ──
#
# Security review 2026-11-20, TL-02. The bundled registry speaks plain HTTP
# with no authentication, and this script used to ASK IT which digest a tag
# has, then deploy and migrate with whatever it answered. Anyone who can write
# to the registry, or stand between it and this host, could name the image
# that receives the database and every secret.
#
# The cluster is still given digests, and containerd checks the bytes it
# pulls against the digest. What changes is where the digest comes from:
#
#   * a build takes it from the container engine that built and pushed the
#     image (push_image), and the registry's answer must agree;
#   * --skip-build takes it from the record a build on this machine wrote
#     (write_build_record), or from K3S_BACKEND_DIGEST / K3S_FRONTEND_DIGEST /
#     K3S_MCP_DIGEST when you supply digests from a build you trust;
#   * the old behaviour, trusting the registry's answer, needs
#     K3S_TRUST_REGISTRY_DIGESTS=true and says so in the output.

# push_image REF: push REF and print the manifest digest(s) the ENGINE reports
# for what it pushed, one per line. Podman writes the pushed digest to a file.
# Docker has no such flag; it records the pushed digest among the image's
# RepoDigests, which can hold older pushes of the same image too.
push_image() {
  local ref=$1 repo file digests
  repo="${ref%:*}"
  if "$CONTAINER_ENGINE" --version 2>/dev/null | grep -qi podman; then
    file=$(mktemp) || return 1
    "$CONTAINER_ENGINE" push --digestfile "$file" "$ref" >&2 || { rm -f "$file"; return 1; }
    digests=$(tr -d '\r' < "$file")
    rm -f "$file"
  else
    "$CONTAINER_ENGINE" push "$ref" >&2 || return 1
    digests=$("$CONTAINER_ENGINE" image inspect \
        --format '{{range .RepoDigests}}{{println .}}{{end}}' "$ref" 2>/dev/null \
      | tr -d '\r' | grep -F "${repo}@" | sed 's/^.*@//') || true
  fi
  digests=$(printf '%s\n' "$digests" | grep -E '^sha256:[0-9a-f]{64}$' | sort -u) || return 1
  [ -n "$digests" ] || return 1
  printf '%s\n' "$digests"
}

# confirm_pushed_digest REGISTRY IMAGE TAG ENGINE_DIGESTS: print the digest the
# registry serves for the tag, but only when the engine reported that digest.
# A registry that answers with anything else is not believed.
confirm_pushed_digest() {
  local registry=$1 image=$2 tag=$3 engine_digests=$4 served
  served=$(registry_manifest_digest "$registry" "$image" "$tag") || return 1
  printf '%s\n' "$engine_digests" | grep -Fxq "$served" || return 1
  printf '%s\n' "$served"
}

# write_build_record DIR TAG BACKEND FRONTEND MCP REVISION: what a later
# --skip-build of TAG deploys. Written whole, then renamed.
write_build_record() {
  local dir=$1 tag=$2 tmp
  mkdir -p "$dir" || return 1
  tmp="$dir/.${tag}.digests.tmp"
  printf 'backend=%s\nfrontend=%s\nmcp=%s\nrevision=%s\n' "$3" "$4" "$5" "$6" > "$tmp" || return 1
  mv "$tmp" "$dir/${tag}.digests"
}

# recorded_revision DIR TAG: the commit a build record names ("" when unknown).
recorded_revision() {
  [ -f "$1/${2}.digests" ] || return 0
  sed -n 's/^revision=//p' "$1/${2}.digests" | sed -n '1p' | tr -d '\r'
}

# reused_image_digest DIR TAG IMAGE OPERATOR_DIGEST REGISTRY: the digest a
# --skip-build deploys for IMAGE (backend|frontend|mcp). Fails, with the
# reason on stderr, rather than fall back to the registry's word.
reused_image_digest() {
  local dir=$1 tag=$2 image=$3 expected=$4 registry=$5 served source
  source="the K3S_$(printf '%s' "$image" | tr '[:lower:]' '[:upper:]')_DIGEST you supplied"
  if [ -z "$expected" ] && [ -f "$dir/${tag}.digests" ]; then
    expected=$(sed -n "s/^${image}=//p" "$dir/${tag}.digests" | sed -n '1p' | tr -d '\r')
    source="the build record $dir/${tag}.digests"
  fi
  served=$(registry_manifest_digest "$registry" "$image" "$tag") || {
    echo "The registry has no single-platform ${image} manifest for ${tag}." >&2
    return 1
  }
  if [ -n "$expected" ]; then
    printf '%s\n' "$expected" | grep -Eq '^sha256:[0-9a-f]{64}$' || {
      echo "${source} is not a sha256 digest for ${image}." >&2
      return 1
    }
    [ "$served" = "$expected" ] || {
      echo "The registry serves ${served} as ${image}:${tag}, but ${source} says ${expected}." >&2
      echo "The image under that tag is not the one that was built. Nothing was deployed." >&2
      return 1
    }
    printf '%s\n' "$expected"
    return 0
  fi
  if [ "${K3S_TRUST_REGISTRY_DIGESTS:-false}" = "true" ]; then
    echo "WARNING: no build record for ${tag}; deploying ${image} as the registry describes it (K3S_TRUST_REGISTRY_DIGESTS=true)." >&2
    printf '%s\n' "$served"
    return 0
  fi
  cat >&2 <<EOF
There is no build record for ${tag} in ${dir}, so nothing on this machine says
which ${image} image that tag should be, and the registry's own answer is not
proof (it is unauthenticated). Nothing was deployed. Do one of:
  * build here:            run without --skip-build
  * supply trusted digests: K3S_BACKEND_DIGEST, K3S_FRONTEND_DIGEST, K3S_MCP_DIGEST
  * accept the registry's answer for this run: K3S_TRUST_REGISTRY_DIGESTS=true
EOF
  return 1
}

# Every LIVE pod carrying the Deployment's labels must be Ready on the exact
# pushed digest. Two kinds of pod are skipped because they serve nothing:
#   - terminating pods (deletionTimestamp set): the old ReplicaSet going away;
#   - finished pods (phase Succeeded or Failed): a completed Job pod built from
#     the backend image, or an evicted / node-shutdown pod. These stay listed,
#     READY=false, until garbage-collected and are never Service endpoints.
# Anything else, whatever owns it, receives traffic through the Service
# selector, so it must match. On failure IMAGE_AUTHORITY_FAILURE names the pod.
verify_deployment_image() {
  local deployment=$1 expected_image=$2 expected_digest=$3 component pod_rows
  local name phase image ready image_id deleting extra actual_digest active_pods=0
  IMAGE_AUTHORITY_FAILURE="cannot read the app.kubernetes.io/component label of deployment ${deployment}"
  component=$(kubectl -n "$NAMESPACE" get deployment "$deployment" \
    -o jsonpath='{.spec.template.metadata.labels.app\.kubernetes\.io/component}' \
    2>/dev/null) || return 1
  [ -n "$component" ] || return 1
  IMAGE_AUTHORITY_FAILURE="no live pod matches app=${deployment},app.kubernetes.io/component=${component}"
  pod_rows=$(kubectl -n "$NAMESPACE" get pod \
    -l "app=${deployment},app.kubernetes.io/component=${component}" \
    -o custom-columns='NAME:.metadata.name,PHASE:.status.phase,IMAGE:.spec.containers[0].image,READY:.status.containerStatuses[0].ready,IMAGE_ID:.status.containerStatuses[0].imageID,DELETING:.metadata.deletionTimestamp' \
    --no-headers 2>/dev/null) || return 1
  [ -n "$pod_rows" ] || return 1
  while read -r name phase image ready image_id deleting extra; do
    IMAGE_AUTHORITY_FAILURE="unparseable pod row for ${name:-<empty>}"
    [ -z "${extra:-}" ] || return 1
    [ "$deleting" = "<none>" ] || continue
    case "$phase" in Succeeded|Failed) continue ;; esac
    active_pods=$((active_pods + 1))
    IMAGE_AUTHORITY_FAILURE="pod ${name} phase=${phase} ready=${ready} image=${image} imageID=${image_id}"
    [ "$image" = "$expected_image" ] || return 1
    [ "$ready" = "true" ] || return 1
    actual_digest="${image_id##*@}"
    [ "$actual_digest" = "$expected_digest" ] || return 1
  done <<< "$pod_rows"
  IMAGE_AUTHORITY_FAILURE="no live pod matches app=${deployment},app.kubernetes.io/component=${component}"
  [ "$active_pods" -gt 0 ]
}

# Re-run verify_deployment_image for a bounded window. Right after the nine
# rollouts a correct pod can still be briefly un-Ready: the HPA (re-created by
# the apply) adds a replica, or a readiness probe flaps while every Deployment
# restarts at once. A pod that stays wrong still fails once the window closes.
wait_for_deployment_image() {
  local deadline=$((SECONDS + IMAGE_AUTHORITY_TIMEOUT_SECONDS))
  until verify_deployment_image "$@"; do
    [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep "$IMAGE_AUTHORITY_POLL_SECONDS"
  done
}

# ingress_json INGRESS_IP HOST PATH: the JSON object the site answers with.
# Anything else fails: a site that redirects HTTP answers 308 with a text body,
# which `curl -f` accepts. With K3S_PUBLIC_SCHEME=https, HTTPS on Traefik is
# asked first, then HTTP, for a site whose TLS proxy stands in front of Traefik.
# -k: this asks which build answers at an address read from the cluster. The
# certificate may come from a private CA, and nothing secret is sent.
ingress_json() {
  local ip=$1 host=$2 path=$3 body
  if [ "${K3S_PUBLIC_SCHEME:-http}" = "https" ]; then
    body=$(curl -kfsS --max-time 10 --resolve "${host}:443:${ip}" "https://${host}${path}" 2>/dev/null) || body=""
    case "$body" in '{'*) printf '%s\n' "$body"; return 0 ;; esac
  fi
  body=$(curl -fsS --max-time 10 -H "Host: ${host}" "http://${ip}${path}") || return 1
  case "$body" in '{'*) printf '%s\n' "$body" ;; *) return 1 ;; esac
}

verify_serving_revision() {
  local ingress_ip=$1 expected_revision=$2 host=${3:-${K3S_HOST:-testlookup.localhost}}
  local payload revision
  payload=$(ingress_json "$ingress_ip" "$host" /health/version) || return 1
  revision=$(printf '%s\n' "$payload" \
    | sed -n 's/.*"revision"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
  [ "$revision" = "$expected_revision" ]
}

wait_for_pods() {
  local label=$1
  local timeout=${2:-120}
  log "Waiting for pods with label $label (timeout: ${timeout}s)..."
  kubectl -n "$NAMESPACE" wait --for=condition=ready pod -l "$label" --timeout="${timeout}s" 2>/dev/null || {
    warn "Pods with label $label not ready within ${timeout}s. Checking status..."
    kubectl -n "$NAMESPACE" get pods -l "$label"
    return 1
  }
}

# The K3s overlay admits ingress traffic only from pods in kube-system that
# carry this label (k8s/overlays/k3s/netpol-k3s.yaml). It is the label of the
# Traefik Helm chart, which is how K3s ships Traefik. If the Traefik pods of
# this cluster are labelled differently, applying the overlay would cut the
# site off, so stop BEFORE anything is built or applied.
# SKIP_TRAEFIK_LABEL_CHECK=true skips the check (for a cluster whose site patch
# changes the policy's selector).
TRAEFIK_POD_SELECTOR="app.kubernetes.io/name=traefik"
check_traefik_pod_label() {
  local pods
  [ "${SKIP_TRAEFIK_LABEL_CHECK:-false}" != true ] || return 0
  pods=$(kubectl -n kube-system get pods -l "$TRAEFIK_POD_SELECTOR" -o name 2>/dev/null) || {
    echo "[x] Cannot list the Traefik pods in namespace kube-system." >&2
    return 1
  }
  [ -z "$pods" ] || return 0
  echo "[x] No pod in kube-system carries the label ${TRAEFIK_POD_SELECTOR}." >&2
  echo "    The NetworkPolicy allow-traefik-ingress admits only such pods to the" >&2
  echo "    frontend and the backend, so this deploy would cut the site off." >&2
  echo "    Look at the labels of your ingress controller:" >&2
  echo "      kubectl -n kube-system get pods --show-labels" >&2
  echo "    Then change the policy's podSelector with a site patch (K3S_PATCHES_DIR)" >&2
  echo "    and run again with SKIP_TRAEFIK_LABEL_CHECK=true." >&2
  return 1
}

# An existing install keeps serving the host it was installed with. If the
# site configuration did not load (or names another host), stop BEFORE anything
# is built or applied rather than silently moving the ingress to a new name.
# Set ALLOW_HOST_CHANGE=true to move it on purpose.
check_existing_host() {
  local wanted=$1 existing
  existing=$(kubectl -n "$NAMESPACE" get ingress testlookup-traefik-ingress \
    -o jsonpath='{.spec.rules[0].host}' 2>/dev/null || true)
  if [ -n "$existing" ] && [ "$existing" != "$wanted" ] \
     && [ "${ALLOW_HOST_CHANGE:-false}" != true ]; then
    echo "[x] This cluster already serves TestLookup on host '${existing}', but this run" >&2
    echo "    would move it to '${wanted}'. Load your site configuration" >&2
    echo "    (TESTLOOKUP_K3S_ENV=<file> with K3S_HOST=${existing}), or set" >&2
    echo "    ALLOW_HOST_CHANGE=true to move the ingress deliberately." >&2
    return 1
  fi
}

# Write the per-deploy overlay: the tracked k8s/overlays/k3s plus this
# run's images, the site host, and any site patches. Nothing tracked is edited.
#
# The three TestLookup images are named by DIGEST, not by tag (security audit
# 2026-11-18). The in-cluster registry is plain HTTP with no login, and a stock
# registry lets a push replace an existing tag: a Deployment that named
# "backend:build-..." ran whatever that tag pointed at when a pod next
# restarted. A digest names one exact image, so a later push cannot change
# what the cluster runs. The build tag stays in the header comment only.
render_overlay() {
  local render_dir=$1 build_tag=$2 backend_digest=${3:-} frontend_digest=${4:-} mcp_digest=${5:-}
  local patch name patches_yaml="" digest
  for digest in "$backend_digest" "$frontend_digest" "$mcp_digest"; do
    printf '%s\n' "$digest" | grep -Eq '^sha256:[0-9a-f]{64}$' || {
      echo "[x] Cannot render the deploy overlay: '${digest}' is not an image digest" >&2
      echo "    (sha256: and 64 hex digits). The deploy pins every TestLookup image by" >&2
      echo "    the digest the registry reports for build ${build_tag}; check that the" >&2
      echo "    registry is reachable and holds that build." >&2
      return 1
    }
  done
  rm -rf -- "$render_dir"
  mkdir -p "$render_dir"
  cat > "$render_dir/site-ingress-host.yaml" <<EOF
- op: replace
  path: /spec/rules/0/host
  value: ${K3S_HOST}
EOF
  cat > "$render_dir/site-config-host.yaml" <<EOF
apiVersion: v1
kind: ConfigMap
metadata:
  name: testlookup-config
  namespace: ${NAMESPACE}
data:
  CORS_ORIGINS: "${K3S_PUBLIC_SCHEME:-http}://${K3S_HOST}"
  PUBLIC_BASE_URL: "${K3S_PUBLIC_SCHEME:-http}://${K3S_HOST}"
EOF
  if [ -n "$K3S_PATCHES_DIR" ]; then
    local patches_dir="$K3S_PATCHES_DIR"
    # A Windows path (C:\... or C:/...) from the site file, under Git Bash.
    if command -v cygpath >/dev/null 2>&1; then
      patches_dir="$(cygpath -u "$patches_dir")"
    fi
    [ -d "$patches_dir" ] || { echo "[x] K3S_PATCHES_DIR '$K3S_PATCHES_DIR' is not a directory." >&2; return 1; }
    for patch in "$patches_dir"/*.yaml; do
      [ -f "$patch" ] || continue
      name="site-patch-$(basename "$patch")"
      cp -f -- "$patch" "$render_dir/$name"
      patches_yaml="${patches_yaml}  - path: ${name}
"
    done
  fi
  cat > "$render_dir/kustomization.yaml" <<EOF
# Generated by k3ssetup/deploy-k3s.sh for one deploy. Do not edit:
# change the site configuration (TESTLOOKUP_K3S_ENV) instead.
# Build ${build_tag}, pinned by the digests the registry reported for it.
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../../k8s/overlays/k3s
images:
  - name: ${OVERLAY_IMAGE_PREFIX}/backend
    newName: ${REGISTRY}/testlookup/backend
    digest: ${backend_digest}
  - name: ${OVERLAY_IMAGE_PREFIX}/frontend
    newName: ${REGISTRY}/testlookup/frontend
    digest: ${frontend_digest}
  - name: ${OVERLAY_IMAGE_PREFIX}/mcp
    newName: ${REGISTRY}/testlookup/mcp
    digest: ${mcp_digest}
patches:
  - path: site-ingress-host.yaml
    target:
      kind: Ingress
      name: testlookup-traefik-ingress
  - path: site-config-host.yaml
${patches_yaml}
EOF
}

# Read rendered manifests on stdin and print every TestLookup image reference
# that is NOT pinned by a full sha256 digest (a bare name, a tag, a short
# digest). Prints nothing when all are pinned. The deploy refuses to apply a
# render for which this prints anything.
unpinned_app_images() {
  grep -E '^[[:space:]-]*image:[[:space:]]' \
    | sed -E 's/^[[:space:]-]*image:[[:space:]]*//; s/[[:space:]]+$//; s/^"//; s/"$//' \
    | grep -E '/testlookup/(backend|frontend|mcp)([:@]|$)' \
    | grep -Ev '@sha256:[0-9a-f]{64}$' || true
}

# ── Data-store passwords (Redis, MongoDB) ──────────────────
# Security audit 2026-11-18: the in-cluster Redis and MongoDB accepted any
# client that could reach their port. Both now require a password that lives
# in the app Secret (testlookup-secrets), generated here the way the
# PostgreSQL and object-store passwords are: once, never regenerated while the
# Secret holds a value, and saved to the owner-only credentials file.
#
# Everything below has to upgrade an install that is already running with
# data, so each step is safe to repeat and safe to stop after:
#   - The Redis URLs name the user "default". Redis and Valkey accept
#     `AUTH default <anything>` while no password is configured, so a pod that
#     restarts between "Secret updated" and "Redis restarted with a password"
#     still connects. The same URLs keep working if the overlay is rolled back.
#   - The MongoDB root user is created in the RUNNING mongod before the
#     Deployment is switched to authenticated mode (the image creates it by
#     itself only on an empty data directory, yet turns authentication on
#     whenever the two variables are set). A mongod without access control
#     still accepts the new credentials, so MONGO_URI can change first.
MONGO_ROOT_USER_DEFAULT="testlookup_root"
MONGO_IN_CLUSTER_URI="mongodb://testlookup-mongo:27017"
# mongosh scripts. The user name and password reach them through the
# environment of the mongosh process (never a command line), and neither
# script contains a slash, so Git Bash does not rewrite the argument.
MONGO_AUTH_PING_JS='const adminDb = db.getSiblingDB("admin"); adminDb.auth(process.env.TL_MONGO_USER, process.env.TL_MONGO_PW); if (adminDb.runCommand({ ping: 1 }).ok !== 1) { quit(1); }'
MONGO_ENSURE_USER_JS='const adminDb = db.getSiblingDB("admin"); const tlUser = process.env.TL_MONGO_USER; const tlPwd = process.env.TL_MONGO_PW; const tlRoles = [{ role: "root", db: "admin" }]; let tlExisting = null; try { tlExisting = adminDb.getUser(tlUser); } catch (e) { tlExisting = null; } if (tlExisting) { adminDb.updateUser(tlUser, { pwd: tlPwd, roles: tlRoles }); } else { adminDb.createUser({ user: tlUser, pwd: tlPwd, roles: tlRoles }); }'
MONGO_ANONYMOUS_READ_JS='db.getSiblingDB("admin").runCommand({ listDatabases: 1 });'

# One line per key of the app Secret: KEY=<base64 value>. Fails when the Secret
# cannot be read, so "the key is absent" is never confused with "the API did
# not answer": a password is generated only for an absent key, and one
# generated because of a blip would not match the data store.
read_app_secret() {
  kubectl -n "$NAMESPACE" get secret testlookup-secrets \
    -o go-template='{{range $k, $v := .data}}{{$k}}={{$v}}{{"\n"}}{{end}}'
}

# The decoded value of one key in read_app_secret's output ("" when absent).
app_secret_value() {
  local dump=$1 key=$2 encoded
  encoded=$(printf '%s\n' "$dump" | sed -n "s/^${key}=//p" | sed -n '1p')
  [ -n "$encoded" ] || return 0
  printf '%s' "$encoded" | base64 -d
}

# 32 letters and digits: safe inside a URL, a JSON string and a shell word.
new_datastore_password() {
  local value
  value=$(openssl rand -base64 48 | tr -d '=/+\n' | cut -c1-32)
  [ "${#value}" -eq 32 ] || return 1
  printf '%s' "$value"
}

# Merge keys into the app Secret. Arguments are KEY=value pairs whose values
# are letters, digits and URL punctuation only (checked by the callers).
#
# The values travel in an owner-only temporary file, never in an argument:
# every local user can read a running process's command line (security review
# 2026-11-20, TL-08).
patch_app_secret() {
  local pair json="" sep="" patch status=0
  for pair in "$@"; do
    json="${json}${sep}\"${pair%%=*}\":\"${pair#*=}\""
    sep=","
  done
  patch="$(umask 077; mktemp)" || return 1
  printf '{"stringData":{%s}}\n' "$json" > "$patch"
  kubectl -n "$NAMESPACE" patch secret testlookup-secrets --type=merge \
    --patch-file "$patch" >/dev/null || status=$?
  rm -f "$patch"
  return "$status"
}

# create_app_secret KEY=value [KEY=value ...]: create testlookup-secrets from a
# manifest on stdin. `kubectl create secret --from-literal=KEY=value` would put
# every value on kubectl's command line.
create_app_secret() {
  local pair
  {
    printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: testlookup-secrets\ntype: Opaque\ndata:\n'
    for pair in "$@"; do
      printf '  "%s": %s\n' "${pair%%=*}" "$(printf '%s' "${pair#*=}" | base64 | tr -d '\r\n')"
    done
  } | kubectl -n "$NAMESPACE" create -f - >/dev/null
}

# Make sure the app Secret holds a Redis password, the three Redis URLs that
# carry it, and a MongoDB root user. Existing values are kept; a second run
# changes nothing. Sets REDIS_PW, MONGO_ROOT_USER and MONGO_ROOT_PW for the
# steps below. MONGO_URI is NOT touched here (see prepare_mongo_authentication).
ensure_datastore_credentials() {
  local dump redis_host pair key wanted changes=()
  dump=$(read_app_secret) || {
    echo "[x] Cannot read Secret testlookup-secrets in namespace ${NAMESPACE}." >&2
    return 1
  }
  REDIS_PW=$(app_secret_value "$dump" REDIS_PASSWORD)
  MONGO_ROOT_USER=$(app_secret_value "$dump" MONGO_ROOT_USERNAME)
  MONGO_ROOT_PW=$(app_secret_value "$dump" MONGO_ROOT_PASSWORD)
  DATASTORE_PASSWORDS_GENERATED=false
  if [ -z "$REDIS_PW" ]; then
    REDIS_PW=$(new_datastore_password) || { echo "[x] openssl could not generate a Redis password." >&2; return 1; }
    DATASTORE_PASSWORDS_GENERATED=true
  fi
  [ -n "$MONGO_ROOT_USER" ] || MONGO_ROOT_USER="$MONGO_ROOT_USER_DEFAULT"
  if [ -z "$MONGO_ROOT_PW" ]; then
    MONGO_ROOT_PW=$(new_datastore_password) || { echo "[x] openssl could not generate a MongoDB password." >&2; return 1; }
    DATASTORE_PASSWORDS_GENERATED=true
  fi
  case "${REDIS_PW}${MONGO_ROOT_USER}${MONGO_ROOT_PW}" in
    *[!A-Za-z0-9_]*)
      echo "[x] REDIS_PASSWORD, MONGO_ROOT_USERNAME and MONGO_ROOT_PASSWORD in Secret" >&2
      echo "    testlookup-secrets may hold letters, digits and _ only: they are placed" >&2
      echo "    in connection URLs as they are. Replace the value and run again." >&2
      return 1 ;;
  esac
  # The database numbers are the ones in k8s/base/configmap.yaml.
  redis_host="default:${REDIS_PW}@testlookup-redis:6379"
  for pair in \
    "REDIS_PASSWORD=${REDIS_PW}" \
    "REDIS_URL=redis://${redis_host}/0" \
    "CELERY_BROKER_URL=redis://${redis_host}/0" \
    "CELERY_RESULT_BACKEND=redis://${redis_host}/1" \
    "MONGO_ROOT_USERNAME=${MONGO_ROOT_USER}" \
    "MONGO_ROOT_PASSWORD=${MONGO_ROOT_PW}"; do
    key=${pair%%=*}
    wanted=${pair#*=}
    [ "$(app_secret_value "$dump" "$key")" = "$wanted" ] || changes+=("$pair")
  done
  if [ "${#changes[@]}" -gt 0 ]; then
    patch_app_secret "${changes[@]}" || {
      echo "[x] Could not add the data-store passwords to Secret testlookup-secrets." >&2
      return 1
    }
  fi
}

# Keep the owner-only credentials file in step with the Secret (the Secret is
# the source of truth). Lines that already hold the current value are left.
record_datastore_credentials() {
  local pair key
  mkdir -p "$(dirname "$CREDS_FILE")"
  ( umask 077; touch "$CREDS_FILE" )
  for pair in \
    "REDIS_PASSWORD=${REDIS_PW}" \
    "MONGO_ROOT_USERNAME=${MONGO_ROOT_USER}" \
    "MONGO_ROOT_PASSWORD=${MONGO_ROOT_PW}"; do
    key=${pair%%=*}
    grep -qxF -- "$pair" "$CREDS_FILE" && continue
    if ! grep -Eq '^(REDIS_PASSWORD|MONGO_ROOT_USERNAME|MONGO_ROOT_PASSWORD)=' "$CREDS_FILE"; then
      printf '\n# Redis and MongoDB passwords (also in Secret testlookup-secrets).\n' >> "$CREDS_FILE"
    fi
    sed -i "/^${key}=/d" "$CREDS_FILE"
    printf '%s\n' "$pair" >> "$CREDS_FILE"
  done
}

# The name of one pod with this label that is running and not being deleted.
live_pod() {
  kubectl -n "$NAMESPACE" get pod -l "$1" --field-selector=status.phase=Running \
    -o custom-columns='NAME:.metadata.name,DELETING:.metadata.deletionTimestamp' \
    --no-headers 2>/dev/null | awk '$2 == "<none>" && !found { print $1; found = 1 }' || true
}

# Run one of the mongosh scripts above in the MongoDB pod, with the root user
# name and password of the Secret in the environment of mongosh. The password
# is piped to the pod and read there from stdin: an `env` argument would show it
# in this host's process list.
mongo_run_js() {
  printf '%s\n' "$MONGO_ROOT_PW" | kubectl -n "$NAMESPACE" exec -i "$1" -c mongo -- \
    env TL_MONGO_USER="$MONGO_ROOT_USER" \
    sh -c 'IFS= read -r TL_MONGO_PW && export TL_MONGO_PW && exec "$@"' read-mongo-password \
    mongosh --quiet --norc --eval "$2"
}

# Make the root user of the Secret usable in the mongod of this pod.
# Prints "present" when the credentials already work, "written" when the user
# was created or its password set. That is possible while mongod runs without
# access control (every install from before this change) and, with access
# control on, while it has no user at all (the localhost exception). It fails
# when mongod enforces authentication with other credentials.
ensure_mongo_root_user() {
  local pod=$1
  if mongo_run_js "$pod" "$MONGO_AUTH_PING_JS" >/dev/null 2>&1; then
    echo present
    return 0
  fi
  mongo_run_js "$pod" "$MONGO_ENSURE_USER_JS" >/dev/null 2>&1 || return 1
  mongo_run_js "$pod" "$MONGO_AUTH_PING_JS" >/dev/null 2>&1 || return 1
  echo written
}

# Before the overlay that turns MongoDB authentication on is applied: create
# the root user in the running database, check that it can sign in, and only
# then put the credentials into MONGO_URI. On any failure nothing further is
# changed and the install keeps running as it was.
prepare_mongo_authentication() {
  local found pod outcome dump current wanted
  found=$(kubectl -n "$NAMESPACE" get deployment testlookup-mongo --ignore-not-found -o name) || {
    echo "[x] Cannot ask the cluster whether MongoDB is deployed." >&2
    return 1
  }
  if [ -n "$found" ]; then
    pod=$(live_pod app=testlookup-mongo)
    if [ -z "$pod" ]; then
      echo "[x] MongoDB is deployed but has no running pod, so its root user cannot be" >&2
      echo "    created. Get the pod running first:" >&2
      echo "      kubectl -n ${NAMESPACE} get pods -l app=testlookup-mongo" >&2
      return 1
    fi
    outcome=$(ensure_mongo_root_user "$pod") || {
      echo "[x] Could not create or verify the MongoDB root user '${MONGO_ROOT_USER}' in ${pod}." >&2
      echo "    The database log says why:" >&2
      echo "      kubectl -n ${NAMESPACE} logs ${pod} --tail=20" >&2
      echo "    If MongoDB already enforces authentication with a different password" >&2
      echo "    (the Secret was deleted and regenerated), start it once without" >&2
      echo "    authentication and run this script again. The script then sets the" >&2
      echo "    password of the Secret and turns authentication back on:" >&2
      echo "      kubectl -n ${NAMESPACE} set env deployment/testlookup-mongo MONGO_INITDB_ROOT_USERNAME- MONGO_INITDB_ROOT_PASSWORD-" >&2
      return 1
    }
    case "$outcome" in
      present) log "MongoDB root user '${MONGO_ROOT_USER}' already signs in." ;;
      *)       log "MongoDB root user '${MONGO_ROOT_USER}' written to the running database." ;;
    esac
  else
    log "MongoDB is not deployed yet: a fresh volume gets the root user when it is initialised."
  fi
  dump=$(read_app_secret) || { echo "[x] Cannot read Secret testlookup-secrets." >&2; return 1; }
  current=$(app_secret_value "$dump" MONGO_URI)
  wanted="mongodb://${MONGO_ROOT_USER}:${MONGO_ROOT_PW}@${MONGO_IN_CLUSTER_URI#mongodb://}/?authSource=admin"
  case "$current" in
    "$wanted") ;;
    ""|"$MONGO_IN_CLUSTER_URI"|"$MONGO_IN_CLUSTER_URI/"|mongodb://*@"${MONGO_IN_CLUSTER_URI#mongodb://}"/*)
      patch_app_secret "MONGO_URI=${wanted}" || {
        echo "[x] Could not write MONGO_URI to Secret testlookup-secrets." >&2
        return 1
      }
      log "MONGO_URI in the Secret now carries the root user." ;;
    *)
      warn "MONGO_URI in the Secret does not point at the in-cluster MongoDB; left unchanged." ;;
  esac
}

# ── Converge the Postgres role password to the secret ──────
# Step 4 regenerates every credential whenever testlookup-secrets is absent,
# but Postgres keeps a persistent PVC and the role password it was FIRST
# initialised with. POSTGRES_PASSWORD in the secret then describes a password
# the database does not have, and every new backend/worker pod dies with
#   asyncpg.exceptions.InvalidPasswordError: password authentication failed
# while the previous ReplicaSet keeps serving — so the deploy looks fine.
# Observed on 2026-08-15: backend CrashLoopBackOff x7, 30 worker failures.
#
# The secret is the source of truth, so make the database agree with it. This
# is idempotent: ALTER USER to the value it already has is a no-op.
#
# NB: pg_hba in this image is `trust` for local/127.0.0.1 and scram-sha-256
# only for remote hosts, so a psql check from inside the pod accepts ANY
# password and proves nothing. Do not "verify" the credential that way.
#
# It runs BEFORE the migration Job, which signs in with the Secret's password.
converge_postgres_password() {
  local pod dump password role
  pod=$(live_pod app=testlookup-postgres)
  if [ -z "$pod" ]; then
    warn "No running Postgres pod: its role password was not compared with the Secret."
    return 0
  fi
  dump=$(read_app_secret) || { warn "Cannot read Secret testlookup-secrets."; return 1; }
  password=$(app_secret_value "$dump" POSTGRES_PASSWORD)
  role=$(app_secret_value "$dump" DATABASE_URL | sed -E 's|.*://([^:]+):.*|\1|')
  [ -n "$password" ] && [ -n "$role" ] || return 0
  case "$password" in
    *[!A-Za-z0-9]*)
      warn "POSTGRES_PASSWORD contains characters needing SQL quoting — skipping"
      warn "role convergence. If the migration or backend pods report"
      warn "InvalidPasswordError, run ALTER USER by hand."
      return 0 ;;
  esac
  log "Converging Postgres role '$role' password to the secret..."
  # The password is piped, as in mongo_run_js, and psql reads the statement from
  # its input too: an argument would show it to every process in the pod.
  if printf '%s\n' "$password" | kubectl -n "$NAMESPACE" exec -i "$pod" -- \
       env ROLE="$role" sh -c \
       'IFS= read -r NEWPW && printf "ALTER USER \"%s\" WITH PASSWORD '"'"'%s'"'"';\n" "$ROLE" "$NEWPW" | psql -v ON_ERROR_STOP=1 -U "$ROLE" -d "${POSTGRES_DB:-testlookup}"' \
       >/dev/null 2>&1; then
    log "Postgres role password matches the secret."
  else
    warn "Could not converge the Postgres role password. The migration or new backend"
    warn "pods may fail with InvalidPasswordError."
    return 1
  fi
}

# After the rollout: both stores must refuse a client without the password and
# accept the one in the Secret. Returns non-zero (the deploy ends DEGRADED)
# when either does not.
verify_datastore_authentication() {
  local pod reply failed=0
  kubectl -n "$NAMESPACE" rollout status deployment/testlookup-redis --timeout=180s >/dev/null 2>&1 || true
  pod=$(live_pod app=testlookup-redis)
  if [ -z "$pod" ]; then
    warn "No running Redis pod: its password could not be checked."
    failed=1
  else
    reply=$(kubectl -n "$NAMESPACE" exec "$pod" -c redis -- \
      sh -c 'env -u REDISCLI_AUTH redis-cli ping 2>&1' 2>/dev/null || true)
    case "$reply" in
      *NOAUTH*) log "Redis refuses a client that sends no password." ;;
      *PONG*)   warn "Redis answered a client that sent NO password. Is a site patch replacing its command?"; failed=1 ;;
      *)        warn "Could not check that Redis refuses a client without a password (reply: ${reply:-none})."; failed=1 ;;
    esac
    reply=$(kubectl -n "$NAMESPACE" exec "$pod" -c redis -- \
      sh -c 'redis-cli -a "$REDIS_PASSWORD" --no-auth-warning ping 2>&1' 2>/dev/null || true)
    case "$reply" in
      *PONG*) log "Redis accepts the password in the Secret." ;;
      *)      warn "Redis did not accept the password in the Secret (reply: ${reply:-none})."; failed=1 ;;
    esac
  fi
  kubectl -n "$NAMESPACE" rollout status deployment/testlookup-mongo --timeout=180s >/dev/null 2>&1 || true
  pod=$(live_pod app=testlookup-mongo)
  if [ -z "$pod" ]; then
    warn "No running MongoDB pod: its password could not be checked."
    failed=1
  else
    if ensure_mongo_root_user "$pod" >/dev/null; then
      log "MongoDB accepts the root user in the Secret."
    else
      warn "MongoDB does not accept the root user in the Secret. Run this script again:"
      warn "its Step 4c repairs this where it can and says what to do where it cannot."
      failed=1
    fi
    if kubectl -n "$NAMESPACE" exec "$pod" -c mongo -- \
         mongosh --quiet --norc --eval "$MONGO_ANONYMOUS_READ_JS" >/dev/null 2>&1; then
      warn "MongoDB let a client without credentials list its databases: authentication is not enforced."
      failed=1
    else
      log "MongoDB refuses a client that does not sign in."
    fi
  fi
  return "$failed"
}

# ── Teardown helpers ────────────────────────────────────────
# Rendered manifests on stdin, without the objects a teardown keeps: deleting
# the Namespace or a PersistentVolumeClaim deletes the data.
without_kept_objects() {
  awk '
    function flush() {
      if (doc != "" && kind != "Namespace" && kind != "PersistentVolumeClaim") printf "---\n%s", doc
      doc = ""; kind = ""
    }
    /^---[[:space:]]*$/ { flush(); next }
    /^kind:/ { kind = $2 }
    { doc = doc $0 "\n" }
    END { flush() }'
}

# delete_application OVERLAY_DIR: delete what the overlay renders, except the above.
delete_application() {
  local rendered doomed
  rendered="$(kubectl kustomize "$1")" || return 1
  doomed="$(printf '%s\n' "$rendered" | without_kept_objects)" || return 1
  [ -n "$doomed" ] || return 1
  printf '%s\n' "$doomed" | kubectl delete --ignore-not-found -f -
}

# ── TLS-interception CA staging ─────────────────────────────
# An HTTPS-inspecting middlebox on the build host (a corporate proxy or an
# endpoint-security product's TLS scanning) re-signs traffic with a private root CA. The
# host trusts it, but the build containers (python:3.14-slim, node:26-alpine)
# do not, so in-container pip/npm die with:
#   "unable to get local issuer certificate".
# We export that root CA from the host trust store into each build context's
# certs/ dir and flip INSTALL_EXTRA_CA=1 so the Dockerfiles merge it. When no
# interception is detected we leave INSTALL_EXTRA_CA at its 0 default and the
# build uses the public roots unchanged (CI behaviour).
#
# Sources, in order:
#   1. EXTRA_CA_CERT=/path/to/root.crt  — explicit override (any OS).
#   2. Windows host  — auto-detect by probing pypi.org's cert issuer via
#      PowerShell; if it's a private (non-public) CA, export it from the
#      Windows cert store.
CA_BUILD_ARG=()
stage_tls_ca() {
  local staged=""

  if [ -n "${EXTRA_CA_CERT:-}" ] && [ -f "${EXTRA_CA_CERT}" ]; then
    staged="${EXTRA_CA_CERT}"
    log "Using TLS CA from \$EXTRA_CA_CERT: ${EXTRA_CA_CERT}"
  elif command -v powershell.exe >/dev/null 2>&1; then
    # Probe the cert pypi.org presents; if a private middlebox re-signed it,
    # export that issuer's root from the Windows store to ./.tls-mitm-ca.crt.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command '
      $ErrorActionPreference = "SilentlyContinue"
      try {
        $tcp = [Net.Sockets.TcpClient]::new("pypi.org", 443)
        $ssl = [Net.Security.SslStream]::new($tcp.GetStream(), $false, ({ $true }))
        $ssl.AuthenticateAsClient("pypi.org")
        $leaf = [Security.Cryptography.X509Certificates.X509Certificate2]$ssl.RemoteCertificate
        $issuer = $leaf.Issuer
        $ssl.Dispose(); $tcp.Close()
      } catch { exit 0 }
      if (-not $issuer) { exit 0 }
      # Public CAs => no interception; nothing to export.
      if ($issuer -match "Let.s Encrypt|DigiCert|Google Trust|Amazon|Sectigo|GlobalSign|ISRG|Microsoft|USERTrust|Baltimore") { exit 0 }
      $ca = Get-ChildItem Cert:\LocalMachine\Root, Cert:\CurrentUser\Root, Cert:\LocalMachine\CA, Cert:\CurrentUser\CA |
            Where-Object { $_.Subject -eq $issuer } | Select-Object -First 1
      if (-not $ca) { exit 0 }
      $pem = "-----BEGIN CERTIFICATE-----`n" + [Convert]::ToBase64String($ca.RawData, "InsertLineBreaks") + "`n-----END CERTIFICATE-----`n"
      Set-Content -Path ".tls-mitm-ca.crt" -Value $pem -Encoding ascii -NoNewline
    ' >/dev/null 2>&1 || true
    if [ -s "$REPO_ROOT/.tls-mitm-ca.crt" ]; then
      staged="$REPO_ROOT/.tls-mitm-ca.crt"
    fi
  fi

  if [ -z "$staged" ]; then
    log "No TLS-interception CA detected — building against public roots."
    return 0
  fi

  warn "TLS-interception detected — staging host root CA so in-container pip/npm trust it."
  local d
  for d in backend frontend mcp; do
    mkdir -p "$REPO_ROOT/$d/certs"
    cp -f "$staged" "$REPO_ROOT/$d/certs/mitm-ca.crt"
  done
  rm -f "$REPO_ROOT/.tls-mitm-ca.crt"
  CA_BUILD_ARG=(--build-arg INSTALL_EXTRA_CA=1)
  log "Staged interception CA into backend/ frontend/ mcp/ certs/ (INSTALL_EXTRA_CA=1)."
}

# ── Teardown mode ───────────────────────────────────────────
check_command kubectl

# Small K3s installs commonly use a private/self-signed Kubernetes API certificate.
# Keep the bypass explicit and process-local; never rewrite the user's
# kubeconfig or copy its credentials into the repository. Define this before
# teardown handling so every kubectl path honors the same explicit setting.
if [ "$KUBECTL_INSECURE_SKIP_TLS_VERIFY" = true ]; then
  KUBECTL_EXECUTABLE="$(command -v kubectl)"
  kubectl() {
    "$KUBECTL_EXECUTABLE" --insecure-skip-tls-verify=true "$@"
  }
  # The migration, cutover and registry-prune scripts run in their own bash.
  export KUBECTL_EXECUTABLE
  export -f kubectl
fi

if [ "$TEARDOWN_ALL" = true ]; then
  header "TEARDOWN (DESTRUCTIVE) — Deleting namespace + all data"
  warn "This will delete ALL data including databases!"
  read -p "Type 'yes' to confirm: " confirm
  [ "$confirm" = "yes" ] || { echo "Aborted."; exit 0; }
  kubectl delete namespace "$NAMESPACE" --ignore-not-found
  log "Namespace $NAMESPACE deleted."
  exit 0
fi

if [ "$TEARDOWN" = true ]; then
  header "TEARDOWN — Deleting application (namespace, PVCs and Secrets kept)"
  delete_application "$REPO_ROOT/k8s/overlays/k3s" \
    || error "Teardown did not complete: see the message above. The namespace and the PVCs were not touched; run it again once the cause is fixed."
  log "Application deleted. Kept: namespace ${NAMESPACE}, every PersistentVolumeClaim, the Secrets and the image registry."
  exit 0
fi

# ── Preflight checks ───────────────────────────────────────
header "Step 0 — Preflight Checks"

check_command "$CONTAINER_ENGINE"

log "Checking kubectl cluster access..."
kubectl get nodes >/dev/null 2>&1 || error "Cannot reach K3s cluster. Check your kubeconfig."

NODE_COUNT=$(kubectl get nodes --no-headers 2>/dev/null | wc -l)
log "Cluster has $NODE_COUNT node(s)"

log "Checking container engine (${CONTAINER_ENGINE})..."
"$CONTAINER_ENGINE" info >/dev/null 2>&1 || error "$CONTAINER_ENGINE is not running. Start the container engine first."

log "Checking local-path StorageClass..."
kubectl get storageclass local-path >/dev/null 2>&1 || error "local-path StorageClass not found. Is this a K3s cluster?"

if [ -n "$SITE_CONFIG_FILE" ]; then
  log "Site configuration: ${SITE_CONFIG_FILE}"
else
  log "No site configuration file — using the defaults (host ${K3S_HOST}, registry ${REGISTRY})."
fi
check_existing_host "$K3S_HOST" || error "Refusing to change the host of an existing install."
check_traefik_pod_label \
  || error "Refusing to deploy: the ingress controller would be locked out. Nothing was built or applied."

log "All preflight checks passed."

# ── Helper: check registry reachability ─────────────────────
check_registry() {
  # Try the registry name first, then the optional fallback address.
  if curl -sf --max-time 5 "http://${REGISTRY}/v2/_catalog" >/dev/null 2>&1; then
    return 0
  elif [ -n "$REGISTRY_FALLBACK" ] \
       && curl -sf --max-time 5 "http://${REGISTRY_FALLBACK}/v2/_catalog" >/dev/null 2>&1; then
    warn "'${REGISTRY%%:*}' does not resolve here, but the registry answers at ${REGISTRY_FALLBACK}"
    warn "Add a hosts-file entry mapping ${REGISTRY%%:*} to that address."
    return 0
  fi
  return 1
}

# ── Step 1: Registry ───────────────────────────────────────
if [ "$SKIP_REGISTRY" = false ]; then
  header "Step 1 — Deploy Local Container Registry"

  # Check if registry already running
  if kubectl -n registry get deployment registry >/dev/null 2>&1; then
    log "Registry already deployed. Checking health..."
    if check_registry; then
      log "Registry is healthy. Skipping deployment."
    else
      warn "Registry pod exists but is not reachable from this machine."
      log "Checking registry pod status..."
      kubectl -n registry get pods -l app=registry -o wide 2>/dev/null || true
      echo ""
      warn "Possible causes:"
      echo "  1. Registry pod is not Running (check output above)"
      echo "  2. '${REGISTRY%%:*}' does not resolve on this machine"
      echo "     Fix: add a hosts-file entry mapping it to a node's IP address"
      echo "  3. The container engine does not trust '${REGISTRY}' as an insecure registry"
      echo "     Fix: add it to insecure-registries (Docker) or registries.conf (Podman)"
      echo "  4. A firewall blocks the registry NodePort on the nodes"
      echo ""
      if [ -n "$REGISTRY_FALLBACK" ]; then
        log "Trying the fallback address (${REGISTRY_FALLBACK})..."
        if curl -sf --max-time 5 "http://${REGISTRY_FALLBACK}/v2/_catalog" 2>/dev/null; then
          echo ""
          log "Registry IS reachable via ${REGISTRY_FALLBACK}. The issue is name resolution only."
          warn "Docker push will fail without it. Fix it before continuing."
        else
          warn "Registry is NOT reachable via ${REGISTRY_FALLBACK} either. Check firewall / pod status."
        fi
      fi
      echo ""
      read -p "Press Enter after fixing the issue, or Ctrl+C to abort..."
    fi
  else
    # The registry's data lives on one node (hostPath, created on demand).
    REGISTRY_NODE="${K3S_REGISTRY_NODE:-$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true)}"
    [ -n "$REGISTRY_NODE" ] || error "Cannot pick a node for the registry; set K3S_REGISTRY_NODE."
    log "Deploying registry to K3s (data on node ${REGISTRY_NODE})..."
    cat <<EOF | kubectl apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: registry
---
apiVersion: v1
kind: PersistentVolume
metadata:
  name: registry-pv
spec:
  capacity:
    storage: 20Gi
  accessModes: [ReadWriteOnce]
  hostPath:
    path: /opt/registry
    type: DirectoryOrCreate
  nodeAffinity:
    required:
      nodeSelectorTerms:
        - matchExpressions:
            - key: kubernetes.io/hostname
              operator: In
              values: ["${REGISTRY_NODE}"]
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: registry-data
  namespace: registry
spec:
  accessModes: [ReadWriteOnce]
  storageClassName: ""
  volumeName: registry-pv
  resources:
    requests:
      storage: 20Gi
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: registry
  namespace: registry
spec:
  replicas: 1
  selector:
    matchLabels:
      app: registry
  template:
    metadata:
      labels:
        app: registry
    spec:
      nodeSelector:
        kubernetes.io/hostname: ${REGISTRY_NODE}
      containers:
        - name: registry
          image: registry:2
          env:
            # Without it the registry refuses the deletes of Step 12 (prune).
            - name: REGISTRY_STORAGE_DELETE_ENABLED
              value: "true"
          ports:
            - containerPort: 5000
          volumeMounts:
            - name: data
              mountPath: /var/lib/registry
      volumes:
        - name: data
          persistentVolumeClaim:
            claimName: registry-data
---
apiVersion: v1
kind: Service
metadata:
  name: registry
  namespace: registry
spec:
  type: NodePort
  selector:
    app: registry
  ports:
    - port: 5000
      targetPort: 5000
      nodePort: 30500
EOF

    log "Waiting for registry pod..."
    kubectl -n registry wait --for=condition=ready pod -l app=registry --timeout=60s

    log "Configuring K3s nodes to trust the registry..."
    warn "You must configure registries.yaml on EACH node if not already done:"
    echo "  On each node run:"
    echo "    sudo mkdir -p /etc/rancher/k3s"
    echo "    sudo tee /etc/rancher/k3s/registries.yaml <<'YAML'"
    echo "    mirrors:"
    # The NodePort (30500), NOT 5000 (pod-internal): containerd must use the
    # same address the overlay's image references use.
    echo "      \"${REGISTRY}\":"
    echo "        endpoint:"
    echo "          - \"http://<a-node-ip>:${REGISTRY##*:}\""
    echo "    YAML"
    echo "    sudo systemctl restart k3s  # or k3s-agent on agent nodes"
    echo ""
    read -p "Press Enter when registry mirrors are configured on all nodes (or skip if already done)..."
  fi

  # Verify registry is reachable
  if check_registry; then
    log "Registry verified: $(curl -s "http://${REGISTRY}/v2/_catalog" 2>/dev/null || { [ -n "$REGISTRY_FALLBACK" ] && curl -s "http://${REGISTRY_FALLBACK}/v2/_catalog" 2>/dev/null; } || true)"
  else
    warn "Cannot reach the registry at ${REGISTRY}${REGISTRY_FALLBACK:+ or ${REGISTRY_FALLBACK}}."
    warn "Make '${REGISTRY%%:*}' resolve on this machine and trust '${REGISTRY}' as an insecure registry."
    read -p "Press Enter to continue anyway, or Ctrl+C to abort..."
  fi
else
  log "Skipping registry deployment (--skip-registry)"
fi

# ── Step 2: Build and Push Images ──────────────────────────
# One immutable build tag covers all three testlookup images so a single
# deploy is auditable as a single unit. The tag is later substituted into
# kustomization.yaml in place of the BUILD_TAG_PLACEHOLDER literal so
# nothing in the cluster ever runs a :latest tag.
#
# Two modes:
#   * Normal (build path) — generate a fresh ``build-YYYYMMDD-HHMMSS`` tag
#     so this deploy is auditable as a single unit.
#   * ``--skip-build`` — DO NOT invent a fresh tag. The image at that tag
#     wouldn't exist in the registry (we skipped pushing), and every pod
#     would land in ImagePullBackOff (incident 2026-05-17). Instead,
#     resolve the most recent build-* tag that exists for ALL THREE
#     images and reuse it.
if [ "$SKIP_BUILD" = false ]; then
  BUILD_TAG="build-$(date -u +%Y%m%d-%H%M%S)"
  header "Step 2 — Build and Push Container Images"
  log "Build tag for this run: ${BUILD_TAG}"

  cd "$REPO_ROOT"

  # The runtime /health/version response is the authority for which source
  # commit is serving.  A commit label would be misleading if tracked files
  # differ from that commit, so refuse such a build before staging any files.
  # Untracked files under an application build input could also change the
  # image, even though Git has no object for them. Allow unrelated local
  # evidence, but refuse untracked backend/frontend/MCP/client inputs.
  cleanup_generated_build_inputs "$REPO_ROOT"
  require_clean_build_inputs "$REPO_ROOT" \
    || error "Build inputs do not match HEAD. Use a clean worktree before deployment."
  BUILD_REVISION="$(git rev-parse HEAD)"
  BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  log "Embedding build provenance: revision=${BUILD_REVISION}, built_at=${BUILD_DATE}"

  # Stage a TLS-interception root CA into the build contexts when the host
  # runs an HTTPS-inspecting middlebox (a corporate or endpoint-security proxy), so
  # in-container pip/npm don't fail with "unable to get local issuer
  # certificate". No-op (and INSTALL_EXTRA_CA stays 0) on clean networks.
  stage_tls_ca

  # Determine which registry address works for docker push
  if curl -sf --max-time 3 "http://${REGISTRY}/v2/_catalog" >/dev/null 2>&1; then
    PUSH_REGISTRY="$REGISTRY"
  elif [ -n "$REGISTRY_FALLBACK" ] \
       && curl -sf --max-time 3 "http://${REGISTRY_FALLBACK}/v2/_catalog" >/dev/null 2>&1; then
    PUSH_REGISTRY="$REGISTRY_FALLBACK"
    warn "Using the fallback registry address: ${PUSH_REGISTRY} (make '${REGISTRY%%:*}' resolve for consistency)"
  else
    PUSH_REGISTRY="$REGISTRY"
    warn "Registry not reachable — builds will proceed but push may fail."
  fi

  # Stage client/ into backend/__client_sdks_staged/ so the production
  # Dockerfile can bake it into the image at /app/client_sdks. The SDK
  # download endpoint at /api/v1/sdk/{lang} reads from there. We use a
  # trap so the staging dir is cleaned up even on Ctrl+C / build failure.
  #
  # Plain `cp -r` chokes when pytest/venv cache dirs in client/examples/* have
  # restricted permissions (often left behind by a prior test run inside a
  # container). Use rsync when available, tar-pipe otherwise — both honour
  # the exclude list and never try to read the excluded files. Caches and
  # venvs don't belong in the SDK build context regardless.
  STAGED_SDK="$REPO_ROOT/backend/__client_sdks_staged"
  log "Staging client SDKs into backend build context..."
  rm -rf "$STAGED_SDK"
  mkdir -p "$STAGED_SDK"
  trap 'cleanup_generated_build_inputs "$REPO_ROOT"' EXIT INT TERM

  SDK_EXCLUDES=(
    '.pytest_cache' '__pycache__' '*.pyc' '.venv' 'venv'
    'node_modules' '.tox' '.mypy_cache' '.ruff_cache' 'target' 'build'
    '*.egg-info' '.coverage' 'htmlcov' '.DS_Store'
  )
  if command -v rsync >/dev/null 2>&1; then
    RSYNC_EXCLUDES=()
    for e in "${SDK_EXCLUDES[@]}"; do RSYNC_EXCLUDES+=("--exclude=$e"); done
    rsync -a "${RSYNC_EXCLUDES[@]}" "$REPO_ROOT/client/" "$STAGED_SDK/"
  else
    TAR_EXCLUDES=()
    for e in "${SDK_EXCLUDES[@]}"; do TAR_EXCLUDES+=("--exclude=$e"); done
    ( cd "$REPO_ROOT/client" && tar "${TAR_EXCLUDES[@]}" -cf - . ) \
      | ( cd "$STAGED_SDK" && tar -xf - )
  fi

  # W17 DEV-02: the `testlookup` CLI as a wheel, served at /api/v1/sdk/cli/<wheel>
  # so onboarding can say `pip install <this deployment>/...whl`. Built on the
  # HOST (in-container pip breaks under TLS interception); a failure only warns:
  # the guide then shows the from-a-clone install.
  #
  # The build backend (hatchling) comes from the hashed build lock, installed
  # into a throwaway virtual environment, and --no-build-isolation makes pip
  # build with exactly that: the same three steps CI uses for this wheel
  # (.github/workflows/ci.yml). Without them pip downloaded the newest backend
  # from the index for every deploy and ran it on the build machine.
  CLI_PY="$(command -v python3 || command -v python || true)"
  WHEEL_VENV="$(mktemp -d "${TMPDIR:-/tmp}/testlookup-wheel-build.XXXXXX" 2>/dev/null || true)"
  WHEEL_PY=""
  if [ -n "$CLI_PY" ] && [ -n "$WHEEL_VENV" ] && "$CLI_PY" -m venv "$WHEEL_VENV" >/dev/null 2>&1; then
    if [ -x "$WHEEL_VENV/bin/python" ]; then
      WHEEL_PY="$WHEEL_VENV/bin/python"
    elif [ -x "$WHEEL_VENV/Scripts/python.exe" ]; then
      WHEEL_PY="$WHEEL_VENV/Scripts/python.exe"    # a Windows Python under Git Bash
    fi
  fi
  if [ -n "$WHEEL_PY" ] \
     && "$WHEEL_PY" -m pip install --quiet --require-hashes -r "$REPO_ROOT/scripts/requirements-build.txt" \
     && "$WHEEL_PY" -m pip wheel --no-build-isolation --no-deps --quiet --wheel-dir "$STAGED_SDK/cli" "$REPO_ROOT/cli"; then
    log "Staged the CLI wheel: $(ls "$STAGED_SDK/cli" 2>/dev/null | tr '\n' ' ')"
  else
    warn "Could not build the CLI wheel; onboarding will show 'pip install -e cli/'."
  fi
  if [ -n "$WHEEL_VENV" ]; then
    rm -rf -- "$WHEEL_VENV"
  fi

  # One plain manifest per image: that is what registry_manifest_digest reads.
  # With the containerd image store (the default of a new Docker Engine 29
  # install) Buildx adds a provenance attestation, and the push is an index.
  export BUILDX_NO_DEFAULT_ATTESTATIONS=1

  log "Building backend image (${BUILD_TAG})..."
  "$CONTAINER_ENGINE" build -t "${PUSH_REGISTRY}/testlookup/backend:${BUILD_TAG}" \
    ${CA_BUILD_ARG[@]+"${CA_BUILD_ARG[@]}"} \
    --build-arg BUILD_REVISION="$BUILD_REVISION" \
    --build-arg BUILD_DATE="$BUILD_DATE" \
    --target production -f backend/Dockerfile backend/

  log "Building frontend image (${BUILD_TAG}, same-origin relative API URLs)..."
  # --pull guarantees the base node:26-alpine and nginx:alpine layers are
  # refreshed. We intentionally do NOT pass --no-cache so the npm install
  # layer (slow) stays cached when only frontend/src changes — Docker
  # invalidates downstream layers automatically when source files change.
  "$CONTAINER_ENGINE" build --pull -t "${PUSH_REGISTRY}/testlookup/frontend:${BUILD_TAG}" \
    ${CA_BUILD_ARG[@]+"${CA_BUILD_ARG[@]}"} \
    --target production -f frontend/Dockerfile frontend/

  log "Building MCP server image (${BUILD_TAG})..."
  "$CONTAINER_ENGINE" build -t "${PUSH_REGISTRY}/testlookup/mcp:${BUILD_TAG}" \
    ${CA_BUILD_ARG[@]+"${CA_BUILD_ARG[@]}"} \
    --build-arg BUILD_REVISION="$BUILD_REVISION" \
    -f mcp/Dockerfile mcp/

  cleanup_generated_build_inputs "$REPO_ROOT"
  trap - EXIT INT TERM

  log "Pushing images to registry..."
  # The digest of each image comes from the engine that pushed it. The
  # registry is then asked what it serves under the tag, and must agree: a
  # registry that answers with another image stops the deploy here, before
  # the migration or any workload uses it.
  BACKEND_PUSHED=$(push_image "${PUSH_REGISTRY}/testlookup/backend:${BUILD_TAG}") \
    || error "Could not push the backend image, or ${CONTAINER_ENGINE} did not report its digest."
  FRONTEND_PUSHED=$(push_image "${PUSH_REGISTRY}/testlookup/frontend:${BUILD_TAG}") \
    || error "Could not push the frontend image, or ${CONTAINER_ENGINE} did not report its digest."
  MCP_PUSHED=$(push_image "${PUSH_REGISTRY}/testlookup/mcp:${BUILD_TAG}") \
    || error "Could not push the MCP image, or ${CONTAINER_ENGINE} did not report its digest."

  BACKEND_DIGEST=$(confirm_pushed_digest "$PUSH_REGISTRY" backend "$BUILD_TAG" "$BACKEND_PUSHED") \
    || error "The registry does not serve the backend image that was just pushed (expected one of: $(echo $BACKEND_PUSHED)). Nothing was deployed."
  FRONTEND_DIGEST=$(confirm_pushed_digest "$PUSH_REGISTRY" frontend "$BUILD_TAG" "$FRONTEND_PUSHED") \
    || error "The registry does not serve the frontend image that was just pushed (expected one of: $(echo $FRONTEND_PUSHED)). Nothing was deployed."
  MCP_DIGEST=$(confirm_pushed_digest "$PUSH_REGISTRY" mcp "$BUILD_TAG" "$MCP_PUSHED") \
    || error "The registry does not serve the MCP image that was just pushed (expected one of: $(echo $MCP_PUSHED)). Nothing was deployed."
  log "Pushed manifest digests: backend=${BACKEND_DIGEST}, frontend=${FRONTEND_DIGEST}, mcp=${MCP_DIGEST}"

  # What a later --skip-build of this tag deploys.
  write_build_record "$BUILD_RECORD_DIR" "$BUILD_TAG" "$BACKEND_DIGEST" "$FRONTEND_DIGEST" "$MCP_DIGEST" \
      "$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)" \
    || warn "Could not write the build record in ${BUILD_RECORD_DIR}; --skip-build will not be able to reuse ${BUILD_TAG}."

  log "Images pushed. Registry catalog:"
  curl -s "http://${PUSH_REGISTRY}/v2/_catalog" 2>/dev/null || warn "Could not query registry catalog"
else
  log "Skipping image builds (--skip-build) — resolving an existing tag from the registry"
  # Resolve to a tag that ACTUALLY exists in the registry. Without this
  # the deploy would substitute a fresh BUILD_TAG into kustomization.yaml
  # that has no corresponding images, putting every pod in ImagePullBackOff.
  #
  # Strategy:
  #   1. Pick the registry endpoint the same way the build path does.
  #   2. Fetch the tag list for each of the three images.
  #   3. Take the newest tag that appears in ALL THREE catalogs and that
  #      matches the build-YYYYMMDD-HHMMSS shape (skip floating tags).
  #   4. Hard-fail with a helpful message if no common tag exists — the
  #      caller probably wanted a fresh build, or the registry got wiped.
  if curl -sf --max-time 3 "http://${REGISTRY}/v2/_catalog" >/dev/null 2>&1; then
    LOOKUP_REGISTRY="$REGISTRY"
  elif [ -n "$REGISTRY_FALLBACK" ] \
       && curl -sf --max-time 3 "http://${REGISTRY_FALLBACK}/v2/_catalog" >/dev/null 2>&1; then
    LOOKUP_REGISTRY="$REGISTRY_FALLBACK"
  else
    error "Registry not reachable at ${REGISTRY}${REGISTRY_FALLBACK:+ or ${REGISTRY_FALLBACK}}. Cannot resolve a tag for --skip-build. Re-run without --skip-build to push fresh images."
  fi

  # Pure selection step, kept separate from the fetching so it can be
  # exercised without a registry (see
  # backend/tests/regression/test_deploy_tag_resolution.py).
  #
  # ``comm`` requires ASCENDING input. Feeding it ``sort -ru`` made it print
  # "input is not in sorted order" on stderr and **exit 1** — while still
  # emitting the correct answer on stdout. Under this script's
  # ``set -euo pipefail`` that non-zero status killed the command
  # substitution below, so --skip-build aborted every time and the caller's
  # "no common tag" diagnostic was unreachable. Sort ascending for comm,
  # then reverse to pick the newest.
  #
  # ``sed -n '1p'`` rather than ``head -n 1``: head exits after one line and
  # SIGPIPEs sort, which pipefail would also treat as a failure.
  _newest_common_tag() {
    local backend="$1" frontend="$2" mcp="$3" common
    common=$(comm -12 \
      <(printf '%s\n' "$backend"  | sort -u) \
      <(comm -12 \
        <(printf '%s\n' "$frontend" | sort -u) \
        <(printf '%s\n' "$mcp"      | sort -u)))
    [ -n "$common" ] || return 0
    # Tags sort lexicographically === chronologically because the format is
    # fixed-width ``build-YYYYMMDD-HHMMSS``.
    printf '%s\n' "$common" | sort -r | sed -n '1p'
  }

  _fetch_tags() {
    curl -sf --max-time 10 "http://${LOOKUP_REGISTRY}/v2/testlookup/$1/tags/list" 2>/dev/null \
      | sed -e 's/.*"tags":\[//' -e 's/\].*//' -e 's/"//g' -e 's/,/\n/g' \
      | grep -E '^build-[0-9]{8}-[0-9]{6}$' || true
  }

  _existing_common_tag() {
    _newest_common_tag "$(_fetch_tags backend)" "$(_fetch_tags frontend)" "$(_fetch_tags mcp)"
  }

  BUILD_TAG=$(_existing_common_tag)
  if [ -z "$BUILD_TAG" ]; then
    cat >&2 <<EOF
[!] --skip-build asked us to reuse an existing image tag, but no
    build-YYYYMMDD-HHMMSS tag exists for ALL THREE images
    (backend / frontend / mcp) at http://${LOOKUP_REGISTRY}.

    Likely causes:
      * The registry pod's PVC was wiped (cleanup --all, or a
        re-deploy without persistence).
      * The first deploy never completed a build/push round.
      * Tags exist for some images but not others — a partial build.

    Fix: re-run WITHOUT --skip-build so the script builds + pushes fresh
    images:

        ./k3ssetup/deploy-k3s.sh --skip-registry --skip-models
EOF
    exit 1
  fi
  log "Resolved BUILD_TAG=${BUILD_TAG} (newest tag present in all three image catalogs)"

  # The cluster is given digests, never the tag (see render_overlay). Which
  # digest each image has comes from the record its build wrote here, or from
  # the digests you supply; the registry must serve exactly that. Its own
  # answer is used only with K3S_TRUST_REGISTRY_DIGESTS=true.
  BACKEND_DIGEST=$(reused_image_digest "$BUILD_RECORD_DIR" "$BUILD_TAG" backend "${K3S_BACKEND_DIGEST:-}" "$LOOKUP_REGISTRY") \
    || error "Could not establish which backend image ${BUILD_TAG} is."
  FRONTEND_DIGEST=$(reused_image_digest "$BUILD_RECORD_DIR" "$BUILD_TAG" frontend "${K3S_FRONTEND_DIGEST:-}" "$LOOKUP_REGISTRY") \
    || error "Could not establish which frontend image ${BUILD_TAG} is."
  MCP_DIGEST=$(reused_image_digest "$BUILD_RECORD_DIR" "$BUILD_TAG" mcp "${K3S_MCP_DIGEST:-}" "$LOOKUP_REGISTRY") \
    || error "Could not establish which MCP image ${BUILD_TAG} is."
  # The commit to expect at /health/version. The record names it; a backend
  # digest you supplied yourself need not be that build.
  BUILD_REVISION=""
  [ -n "${K3S_BACKEND_DIGEST:-}" ] || BUILD_REVISION=$(recorded_revision "$BUILD_RECORD_DIR" "$BUILD_TAG")
  log "Digests of ${BUILD_TAG}: backend=${BACKEND_DIGEST}, frontend=${FRONTEND_DIGEST}, mcp=${MCP_DIGEST}"
fi

# ── Step 3: Create Namespace ───────────────────────────────
header "Step 3 — Create Namespace"

_ensure_namespace() {
  # Idempotent namespace creation.
  #
  # The previous form was:
  #
  #     if kubectl get namespace "$NS" >/dev/null 2>&1; then
  #       log "already exists"
  #     else
  #       kubectl create namespace "$NS"
  #     fi
  #
  # which conflates "the namespace does not exist" with "I could not reach
  # the API server" — both make `get` exit non-zero. A transient control-plane
  # blip therefore sent us down the else branch, `create` failed with
  # AlreadyExists, and `set -e` aborted the entire deploy after the images had
  # already been built and pushed. Observed twice on this cluster.
  #
  # `apply` is idempotent, so a transient `get` failure is harmless. A genuine
  # API outage still fails loudly, because `apply` itself errors — the fix
  # removes the false negative without introducing a false positive.
  local ns="$1"
  kubectl create namespace "$ns" --dry-run=client -o yaml | kubectl apply -f -
}

_ensure_namespace "$NAMESPACE"
log "Namespace $NAMESPACE ready."

# ── Step 4: Generate and Apply Secrets ─────────────────────
header "Step 4 — Generate and Apply Secrets"

# Capture the deployment-owned legacy principal before any cleanup. Operators
# that intentionally repurposed it can set KEEP_LEGACY_MCP_SERVICE_ACCOUNT=true.
LEGACY_MCP_USER=$(kubectl -n "$NAMESPACE" get secret testlookup-secrets \
  -o jsonpath='{.data.MCP_USERNAME}' 2>/dev/null | base64 -d 2>/dev/null || echo "")

if kubectl -n "$NAMESPACE" get secret testlookup-secrets >/dev/null 2>&1; then
  log "Secret testlookup-secrets already exists. Skipping generation."
  warn "To regenerate: kubectl -n $NAMESPACE delete secret testlookup-secrets"
else
  log "Generating random credentials..."

  APP_SECRET=$(openssl rand -hex 32)
  JWT_SECRET=$(openssl rand -hex 32)
  PG_PASSWORD=$(openssl rand -base64 16 | tr -d '=/+' | head -c 24)
  MINIO_SECRET=$(openssl rand -base64 16 | tr -d '=/+' | head -c 24)
  WEBHOOK_SECRET=$(openssl rand -hex 32)

  DATABASE_URL="postgresql+asyncpg://testlookup_user:${PG_PASSWORD}@testlookup-postgres:5432/testlookup"
  MONGO_URI="mongodb://testlookup-mongo:27017"

  create_app_secret \
    "APP_SECRET_KEY=${APP_SECRET}" \
    "JWT_SECRET_KEY=${JWT_SECRET}" \
    "DATABASE_URL=${DATABASE_URL}" \
    "POSTGRES_PASSWORD=${PG_PASSWORD}" \
    "MINIO_ACCESS_KEY=${MINIO_ACCESS}" \
    "MINIO_SECRET_KEY=${MINIO_SECRET}" \
    "MONGO_URI=${MONGO_URI}" \
    "WEBHOOK_SECRET=${WEBHOOK_SECRET}" \
    || error "Could not create Secret testlookup-secrets."

  # The values are not printed: this output is often kept (a CI log, a shared
  # terminal, a ticket). They are in the Secret and in the owner-only file
  # written below.
  log "Secrets created. The values are in Secret testlookup-secrets and, readable by you only, in ${CREDS_FILE}."

  # Save credentials to a local file (gitignored by default location)
  mkdir -p "$(dirname "$CREDS_FILE")"
  ( umask 077; : > "$CREDS_FILE" )
  cat > "$CREDS_FILE" <<CREDS
# TestLookup K3s credentials — generated $(date -u +"%Y-%m-%dT%H:%M:%SZ")
# DO NOT COMMIT THIS FILE
POSTGRES_PASSWORD=${PG_PASSWORD}
MINIO_ACCESS_KEY=${MINIO_ACCESS}
MINIO_SECRET_KEY=${MINIO_SECRET}
DATABASE_URL=${DATABASE_URL}
CREDS
  log "Credentials saved to ${CREDS_FILE} (do NOT commit this file)"
fi

# ── Step 4b: TLS Certificate (skipped — the K3s ingress is HTTP-only) ───
header "Step 4b — TLS Certificate (skipped)"

# The ingress is plain HTTP to avoid self-signed-certificate friction on every
# client (browsers, Java SDK, curl). Terminate TLS in front of Traefik, or add
# a certificate with a site patch, if the cluster is reachable beyond a
# trusted network. The overlay does not reference testlookup-tls-cert.
#
# A site that does serve TLS sets K3S_PUBLIC_SCHEME=https: the application
# then uses https:// in its public URL and CORS origin, and Step 5 leaves the
# site's certificate and redirect resources alone. With the default (http),
# Step 5 removes the redirect Ingress and Middleware an older HTTPS deploy
# left behind; a TLS Secret is never deleted.
if [ "$K3S_PUBLIC_SCHEME" = "https" ]; then
  log "K3S_PUBLIC_SCHEME=https: TLS is served by the site's own certificate (none is generated here)."
else
  log "Skipping TLS cert generation (ingress is HTTP-only)."
  warn "Plain HTTP: passwords, session tokens and API keys cross the network unencrypted."
  warn "Keep this host on a trusted network, or serve TLS and set K3S_PUBLIC_SCHEME=https."
fi

# ── Step 4c: Data-store passwords (Redis, MongoDB) ─────────
header "Step 4c — Data-store Passwords (Redis, MongoDB)"

# Runs on every deploy and changes nothing once the values exist. On an
# install from before this step it adds the passwords to the existing Secret
# and creates the MongoDB root user in the running database; the overlay
# applied in Step 5 then restarts Redis and MongoDB with authentication on.
# If any part fails the script stops here, before anything is applied.
ensure_datastore_credentials \
  || error "Could not set up the Redis and MongoDB passwords. Nothing was deployed; the running install is unchanged."
record_datastore_credentials
if [ "$DATASTORE_PASSWORDS_GENERATED" = true ]; then
  log "Generated Redis and MongoDB passwords: in Secret testlookup-secrets and in ${CREDS_FILE}."
else
  log "Redis and MongoDB passwords already exist in the Secret. Kept."
fi
prepare_mongo_authentication \
  || error "MongoDB is not ready for authentication. Nothing was deployed; the running install is unchanged and still works without a MongoDB password."

# ── Step 5: Deploy with Kustomize ──────────────────────────
header "Step 5 — Deploy with Kustomize"

# Render the per-deploy overlay: the tracked k8s/overlays/k3s (whose
# image tags stay BUILD_TAG_PLACEHOLDER at rest), the digests of this run's
# build on ${REGISTRY}, the site host and the site patches. The cluster pulls
# an exact image by digest, never a tag, and no tracked file is edited.
log "Rendering the overlay for ${K3S_HOST} with the digests of build ${BUILD_TAG}..."
render_overlay "$RENDER_DIR" "$BUILD_TAG" "$BACKEND_DIGEST" "$FRONTEND_DIGEST" "$MCP_DIGEST" \
  || error "Could not render the deploy overlay."
cleanup_render_dir() { rm -rf -- "$RENDER_DIR"; }
trap cleanup_render_dir EXIT INT TERM

# Hard-fail BEFORE anything is applied if the rendered manifests still carry
# the placeholder, or name any TestLookup image by something other than a
# digest (an older kustomize, or a site patch that sets an image by tag).
RENDERED_MANIFESTS="$(kubectl kustomize "$RENDER_DIR")" \
  || error "kubectl kustomize could not build the rendered overlay. Nothing was applied."
if printf '%s\n' "$RENDERED_MANIFESTS" | grep -q "BUILD_TAG_PLACEHOLDER"; then
  warn "BUILD_TAG_PLACEHOLDER survived the render. Aborting."
  exit 1
fi
UNPINNED_IMAGES="$(printf '%s\n' "$RENDERED_MANIFESTS" | unpinned_app_images)"
if [ -n "$UNPINNED_IMAGES" ]; then
  warn "These TestLookup images are not pinned by digest in the rendered overlay:"
  printf '%s\n' "$UNPINNED_IMAGES" | sed 's/^/    /'
  error "Refusing to deploy an image by tag. Nothing was applied. Remove any site patch (K3S_PATCHES_DIR) that sets a TestLookup image, and check that 'kubectl version --client' is recent."
fi
unset RENDERED_MANIFESTS

# Pre-apply K3s mirror precheck. Without /etc/rancher/k3s/registries.yaml
# on every node, containerd treats ${REGISTRY} as an unknown
# registry, falls back to HTTPS, and ImagePullBackOff hits every pod —
# the only one the bootstrap script handles, the deploy script silently
# assumes. Verify the file exists on each Ready node before applying so
# we surface the actionable fix BEFORE the cluster spends 5+ minutes
# stuck in pull retries. Detects the file via a single ``kubectl debug
# node`` exec per node (no SSH required from the build host).
log "Pre-checking K3s containerd mirror config on every node..."
mirror_missing_nodes=()
mirror_check_skipped=false
node_names="$(kubectl get nodes -o name 2>/dev/null | sed 's|^node/||')"
if [ -z "$node_names" ]; then
  warn "Could not list nodes via kubectl; skipping mirror precheck."
  mirror_check_skipped=true
else
  for node in $node_names; do
    # The grep returns 0 only when the registries.yaml contains a mirror
    # entry for ${REGISTRY} — so we catch both "file missing" and "file
    # present but wrong port" in one check. node_debug_run returns the
    # grep's own exit code (125 = the check itself could not run).
    #
    # The command is ONE `sh -c` string, never separate `/host` / `/etc/...`
    # arguments: Git Bash on Windows rewrites an argument that starts with `/`
    # into a Windows path before the native kubectl sees it ("C:/Program
    # Files/Git/host"), so chroot failed on every node and the check reported
    # all three "missing" (2026-10-19). An argument that does not start with
    # `/` is passed through unchanged, on Linux and Windows alike.
    mirror_rc=0
    node_debug_run "$node" sh -c \
      "chroot /host grep -qF '$REGISTRY' /etc/rancher/k3s/registries.yaml" || mirror_rc=$?
    case "$mirror_rc" in
      0)   ;;
      125) warn "Could not run the mirror check on $node; skipping it for that node." ;;
      *)   mirror_missing_nodes+=("$node") ;;
    esac
  done
fi

if [ "$mirror_check_skipped" = false ] && [ ${#mirror_missing_nodes[@]} -gt 0 ]; then
  cat >&2 <<EOF

══════════════════════════════════════════════════════════════════════
[!] K3s containerd mirror config is missing on:
$(printf "       - %s\n" "${mirror_missing_nodes[@]}")

    Without this, every locally-built TestLookup image
    (${REGISTRY}/testlookup/*) will ImagePullBackOff because
    containerd treats the registry as unknown and tries HTTPS.

    Fix — on every node, write /etc/rancher/k3s/registries.yaml:

        mirrors:
          "${REGISTRY}":
            endpoint:
              - "http://<a-node-ip>:${REGISTRY##*:}"

    then restart k3s (server) or k3s-agent (agents). Or re-run
    ./k3ssetup/bootstrap-k3s.sh (idempotent), which automates it.

    Pass --skip-mirror-check to bypass this guard (NOT recommended).
══════════════════════════════════════════════════════════════════════
EOF
  if [ "${SKIP_MIRROR_CHECK:-false}" = true ]; then
    warn "Continuing anyway because --skip-mirror-check was passed."
  else
    exit 1
  fi
fi

MIGRATION_IMAGE="${REGISTRY}/testlookup/backend@${BACKEND_DIGEST}"
HAD_BACKEND=0
if kubectl -n "$NAMESPACE" get deployment testlookup-backend >/dev/null 2>&1; then
  HAD_BACKEND=1
  converge_postgres_password || true  # the migration proves the result
  log "Migrating with the candidate image before the application rollout..."
  bash "$REPO_ROOT/scripts/run-k8s-migrations.sh" "$NAMESPACE" "$MIGRATION_IMAGE"
fi

# Every Deployment that runs an image of this build.
APP_DEPLOYMENTS=(
  testlookup-backend
  testlookup-frontend
  testlookup-mcp
  testlookup-worker-critical
  testlookup-worker-ingestion
  testlookup-worker-ai
  testlookup-worker-children
  testlookup-worker-default
  testlookup-beat
)

# The pod template of a Deployment, or nothing when it does not exist.
pod_template() {
  kubectl -n "$NAMESPACE" get deployment "$1" -o 'jsonpath={.spec.template}' 2>/dev/null || true
}

# Read before the apply: Step 5b restarts only what the apply does not roll out.
# One variable each, because the bash of macOS has no associative arrays.
for dep in "${APP_DEPLOYMENTS[@]}"; do
  printf -v "TEMPLATE_BEFORE_${dep//-/_}" '%s' "$(pod_template "$dep")"
done

log "Applying Kustomize overlay..."
bash "$REPO_ROOT/scripts/prepare-live-fanout-cutover.sh" "$NAMESPACE"
kubectl apply -k "$RENDER_DIR"
if [ "$HAD_BACKEND" -eq 0 ]; then
  log "Fresh install detected; running the migration after datastore creation..."
  # "Fresh" can still mean an old volume: a teardown keeps the PVCs.
  kubectl -n "$NAMESPACE" rollout status deployment/testlookup-postgres --timeout=180s \
    || warn "Postgres is not ready yet; the migration waits for it."
  converge_postgres_password || true  # the migration proves the result
  bash "$REPO_ROOT/scripts/run-k8s-migrations.sh" "$NAMESPACE" "$MIGRATION_IMAGE"
fi
log "All resources applied and database migrations completed."

# The rendered overlay is per deploy; remove it now (the trap covers the
# failure paths).
cleanup_render_dir
trap - EXIT INT TERM

# ``kubectl apply -k`` only creates/updates resources — it does not delete
# resources that were removed from the manifest. Explicitly remove orphans
# left over from previous HTTPS-enabled deploys, otherwise the old redirect
# Ingress keeps 308'ing http://<host>/ to https://. Idempotent.
#
# Only for a site that serves plain HTTP. With K3S_PUBLIC_SCHEME=https the
# operator serves TLS (a certificate and redirect of their own, added with a
# site patch or in front of Traefik), and a deploy must not delete it: every
# re-deploy used to remove these three names, which put a site that had added
# TLS back on plain HTTP (security review 2026-11-20, TL-03). The TLS Secret
# is never deleted now: it holds a private key the operator may still need,
# and leaving it changes nothing.
if [ "$K3S_PUBLIC_SCHEME" = "https" ]; then
  log "K3S_PUBLIC_SCHEME=https: leaving the site's TLS and redirect resources in place."
else
  log "Pruning HTTPS-era redirect orphans (if present)..."
  kubectl -n "$NAMESPACE" delete ingress testlookup-traefik-redirect \
    --ignore-not-found=true >/dev/null
  kubectl -n "$NAMESPACE" delete middleware redirect-https \
    --ignore-not-found=true >/dev/null
  log "Orphan prune complete."
fi

# ── Step 5b: Force rollout for app deployments ─────────────
# Each deploy names its images by digest, so kubectl apply -k creates a new
# ReplicaSet on its own whenever an image changed. A Deployment is restarted only
# when the apply left its pod template as it was (a rebuild with the same
# digests), so its pods still read a changed ConfigMap or Secret. Restarting the
# others as well made a second ReplicaSet and stopped pods that were just
# starting (issue 1006).
#
# Only the restart belongs to a build. --skip-build also applies manifests and
# may move the pods to another digest, so it gets the same checks.
header "Step 5b — Roll Out and Verify the Application Pods"

if [ "$SKIP_BUILD" = false ]; then
  log "Restarting the app deployments that the apply did not change (${BUILD_TAG})..."
  for dep in "${APP_DEPLOYMENTS[@]}"; do
    template_now="$(pod_template "$dep")"
    template_before="TEMPLATE_BEFORE_${dep//-/_}"
    if [ -z "$template_now" ]; then
      warn "Deployment $dep not found yet — will start fresh on first reconcile."
    elif [ "$template_now" = "${!template_before}" ]; then
      kubectl -n "$NAMESPACE" rollout restart deployment/"$dep" >/dev/null
    fi
  done
else
  log "Skipping rollout-restart (--skip-build)."
fi

log "Waiting for rollouts to complete (timeout 240s each)..."
for dep in "${APP_DEPLOYMENTS[@]}"; do
  if kubectl -n "$NAMESPACE" get deployment "$dep" >/dev/null 2>&1; then
    if ! kubectl -n "$NAMESPACE" rollout status deployment/"$dep" --timeout=240s; then
      warn "$dep did not become ready in time — check 'kubectl -n $NAMESPACE describe deployment $dep'"
      # Remembered so the run cannot end with an unqualified success banner.
      # A stalled rollout means the PREVIOUS ReplicaSet is still serving, and
      # the ingress health check below will happily pass against it.
      DEPLOY_DEGRADED=true
    fi
  fi
done
log "App deployments rolled to image ${BUILD_TAG}."

# ── Authority check: every Ready application pod must be on the digest
# reference this deploy rendered and must report that exact registry manifest
# as its running image. Workers and beat use the backend image and therefore
# must match its digest too.
APP_IMAGE_AUTHORITIES=(
  "testlookup-backend|backend|${BACKEND_DIGEST}"
  "testlookup-frontend|frontend|${FRONTEND_DIGEST}"
  "testlookup-mcp|mcp|${MCP_DIGEST}"
  "testlookup-worker-critical|backend|${BACKEND_DIGEST}"
  "testlookup-worker-ingestion|backend|${BACKEND_DIGEST}"
  "testlookup-worker-ai|backend|${BACKEND_DIGEST}"
  "testlookup-worker-children|backend|${BACKEND_DIGEST}"
  "testlookup-worker-default|backend|${BACKEND_DIGEST}"
  "testlookup-beat|backend|${BACKEND_DIGEST}"
)
for authority in "${APP_IMAGE_AUTHORITIES[@]}"; do
  IFS='|' read -r deployment image digest <<< "$authority"
  expected_image="${REGISTRY}/testlookup/${image}@${digest}"
  wait_for_deployment_image "$deployment" "$expected_image" "$digest" \
    || error "Image authority mismatch for ${deployment}: expected ${expected_image}; ${IMAGE_AUTHORITY_FAILURE} (after ${IMAGE_AUTHORITY_TIMEOUT_SECONDS}s)."
done

if [ -n "$BUILD_REVISION" ]; then
  TRAEFIK_IP=$(kubectl -n kube-system get svc traefik \
    -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || echo "")
  [ -n "$TRAEFIK_IP" ] \
    || error "Cannot verify serving revision: Traefik has no external IP."
  verify_serving_revision "$TRAEFIK_IP" "$BUILD_REVISION" \
    || error "Could not confirm that ${K3S_HOST} serves revision ${BUILD_REVISION}: /health/version did not answer, redirected, or named another one."
  log "Every application pod digest and the serving backend revision match this build."
else
  log "Every application pod runs the digest of ${BUILD_TAG}."
  warn "No build record names the commit of ${BUILD_TAG}, so /health/version was not compared."
fi

# ── Step 6: Wait for Infrastructure ────────────────────────
header "Step 6 — Wait for Infrastructure Pods"

log "Waiting for infrastructure pods to become ready..."

INFRA_LABELS=(
  "app=testlookup-postgres"
  "app=testlookup-mongo"
  "app=testlookup-redis"
  "app=testlookup-minio"
  "app=testlookup-chromadb"
)

INFRA_OK=true
for label in "${INFRA_LABELS[@]}"; do
  wait_for_pods "$label" 120 || INFRA_OK=false
done

if [ "$INFRA_OK" = true ]; then
  log "All infrastructure pods are ready."
else
  warn "Some infrastructure pods are not ready. Continuing — they may still be starting; Step 11 checks them again."
fi

# ── Redis and MongoDB must now require the password ────────────────────────
verify_datastore_authentication || DEPLOY_DEGRADED=true

# Wait a bit more for the backend after the explicit migration Job completed.
log "Waiting for backend (may take a minute)..."
# The Deployment decides, not wait_for_pods: that also waits for a pod of the
# old ReplicaSet that is going away.
kubectl -n "$NAMESPACE" rollout status deployment/testlookup-backend --timeout=180s \
  || { DEPLOY_DEGRADED=true; warn "Backend not ready yet. Check: kubectl -n testlookup logs deployment/testlookup-backend"; }

# ── Step 7: Create object-store buckets ────────────────────
header "Step 7 — Create object-store buckets"

# The bucket setup runs INSIDE the backend pod with the app's own settings
# (MINIO_ENDPOINT / MINIO_ACCESS_KEY / MINIO_SECRET_KEY / bucket names), so
# the build machine needs no S3 client and no port-forward. Idempotent: an
# existing bucket is left as it is.
#
# The command is ONE `sh -c` string, as in the registry-mirror check: Git Bash
# on Windows rewrites an argument that starts with / into a Windows path, so
# `-- python /app/scripts/s3_setup.py` reached the pod as
# "C:/Program Files/Git/app/scripts/s3_setup.py" and this step failed on every
# Windows deploy. Not MSYS_NO_PATHCONV=1: it also stops Git Bash converting a
# /c/... KUBECONFIG, and kubectl then falls back to localhost:8080 (2026-11-13).
S3_SETUP_POD=$(kubectl -n "$NAMESPACE" get pod -l "$BACKEND_POD_SELECTOR" \
  --field-selector=status.phase=Running \
  -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || echo "")
if [ -z "$S3_SETUP_POD" ]; then
  DEPLOY_DEGRADED=true
  warn "No running backend pod yet — skipping bucket creation. Run later:"
  warn "  kubectl -n $NAMESPACE exec deploy/testlookup-backend -c backend -- sh -c 'python /app/scripts/s3_setup.py'"
elif kubectl -n "$NAMESPACE" exec "$S3_SETUP_POD" -c backend -- \
     sh -c "python /app/scripts/s3_setup.py"; then
  log "Object-store buckets are in place."
else
  DEPLOY_DEGRADED=true
  warn "Bucket setup did not complete. Re-run it once the object store is up:"
  warn "  kubectl -n $NAMESPACE exec deploy/testlookup-backend -c backend -- sh -c 'python /app/scripts/s3_setup.py'"
fi

# ── Step 8: Pull Ollama Models ─────────────────────────────
if [ "$SKIP_MODELS" = false ]; then
  header "Step 8 — Pull Ollama Models"

  log "Waiting for Ollama pod..."
  wait_for_pods "app=testlookup-ollama" 120 || { warn "Ollama pod not ready. Skipping model pull."; SKIP_MODELS=true; }

  if [ "$SKIP_MODELS" = false ]; then
    OLLAMA_POD=$(kubectl -n "$NAMESPACE" get pod -l app=testlookup-ollama -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || echo "")

    if [ -n "$OLLAMA_POD" ]; then
      # Check if models already exist
      EXISTING_MODELS=$(kubectl -n "$NAMESPACE" exec "$OLLAMA_POD" -- ollama list 2>/dev/null || echo "")

      for model in "$LLM_PULL_MODEL" "$EMBED_PULL_MODEL"; do
        if echo "$EXISTING_MODELS" | awk '{print $1}' | grep -qxF "$model"; then
          log "${model} already present. Skipping pull."
        else
          log "Pulling ${model} (this may take several minutes)..."
          kubectl -n "$NAMESPACE" exec "$OLLAMA_POD" -- ollama pull "$model"
        fi
      done

      log "Installed models:"
      kubectl -n "$NAMESPACE" exec "$OLLAMA_POD" -- ollama list
    else
      warn "Could not find Ollama pod. Pull models manually later."
    fi
  fi
else
  log "Skipping Ollama model pull (--skip-models)"
fi

# ── Step 9: DNS Configuration ──────────────────────────────
if [ "$SKIP_DNS" = false ]; then
  header "Step 9 — DNS Configuration"

  TRAEFIK_IP=$(kubectl -n kube-system get svc traefik -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || echo "")

  if [ -n "$TRAEFIK_IP" ]; then
    log "Traefik external IP: $TRAEFIK_IP"

    # Check hosts file (Windows and Linux paths)
    HOSTS_FILE="/etc/hosts"
    [ -f "/c/Windows/System32/drivers/etc/hosts" ] && HOSTS_FILE="/c/Windows/System32/drivers/etc/hosts"

    # Verify the IP in the hosts file matches the CURRENT Traefik IP. When
    # a LoadBalancer pool is recreated the assigned IP can change, and a
    # browser keeps hitting the old one because the hosts file was never
    # updated. This catches that drift and prints the exact fix.
    case "$K3S_HOST" in
      localhost|*.localhost)
        log "${K3S_HOST} resolves to the loopback address; open it on a cluster node, or map it to ${TRAEFIK_IP} elsewhere." ;;
      *)
        HOST_RE="$(printf '%s' "$K3S_HOST" | sed 's/[.]/\\./g')"
        HOSTS_LINE="$(grep -E "^[^#]*[[:space:]]${HOST_RE}([[:space:]]|\$)" "$HOSTS_FILE" 2>/dev/null \
                       | head -1 || true)"
        HOSTS_IP="$(echo "$HOSTS_LINE" | awk '{print $1}')"
        if [ -z "$HOSTS_LINE" ]; then
          echo ""
          warn "${K3S_HOST} is NOT in your hosts file (and may not be in DNS). Add:"
          echo "    ${TRAEFIK_IP} ${K3S_HOST}"
          echo "  to /etc/hosts (Linux/macOS) or %SystemRoot%\\System32\\drivers\\etc\\hosts (Windows)."
          warn "Some browsers upgrade unknown names to HTTPS. Use http:// explicitly."
          echo ""
        elif [ "$HOSTS_IP" != "$TRAEFIK_IP" ]; then
          echo ""
          warn "Hosts file points ${K3S_HOST} at ${HOSTS_IP}, but Traefik is now on ${TRAEFIK_IP}."
          warn "Update that line to: ${TRAEFIK_IP} ${K3S_HOST}"
          echo ""
        else
          log "Hosts file already maps ${K3S_HOST} to ${TRAEFIK_IP} ✓"
        fi ;;
    esac
  else
    warn "Could not determine Traefik IP. Check: kubectl -n kube-system get svc traefik"
  fi
fi

# ── Step 10: Create Initial Admin User ─────────────────────
header "Step 10 — Create Initial Admin User"

# The initial admin account is created ONCE, on a fresh install. Its password
# is ADMIN_PASSWORD when you export one (or set it in the site configuration);
# otherwise a random one is generated here and appended to the owner-only
# credentials file; it is never printed. An admin that already exists is never modified: its
# password is not changed and not shown (reset it with scripts/getUser.py).
if [ -f "$CREDS_FILE" ] && grep -q "^ADMIN_PASSWORD=" "$CREDS_FILE"; then
  : "${ADMIN_USERNAME:=$(grep -E '^ADMIN_USERNAME=' "$CREDS_FILE" | cut -d= -f2- | head -n1)}"
  : "${ADMIN_PASSWORD:=$(grep -E '^ADMIN_PASSWORD=' "$CREDS_FILE" | cut -d= -f2- | head -n1)}"
  : "${ADMIN_EMAIL:=$(grep -E '^ADMIN_EMAIL=' "$CREDS_FILE" | cut -d= -f2- | head -n1)}"
fi

ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@example.com}"
ADMIN_FULL_NAME="${ADMIN_FULL_NAME:-TestLookup Admin}"
ADMIN_PASSWORD_GENERATED=false
if [ -z "${ADMIN_PASSWORD:-}" ]; then
  ADMIN_PASSWORD="$(openssl rand -base64 24 | tr -d '=/+' | head -c 20)"
  ADMIN_PASSWORD_GENERATED=true
fi

log "Waiting for backend to be ready..."
ADMIN_OUTPUT=""
ADMIN_CREATED=false
if kubectl -n "$NAMESPACE" rollout status deployment/testlookup-backend --timeout=120s; then
  BACKEND_POD=$(live_pod "$BACKEND_POD_SELECTOR")

  if [ -n "$BACKEND_POD" ]; then
    log "Running /app/scripts/create_admin.py in the backend pod (idempotent)..."
    # The image ships the script. `env ...` sets the per-invocation values
    # without changing the pod's environment, and `sh -c` keeps Git Bash from
    # rewriting the in-pod path. The password is piped to the pod and read
    # there from stdin: as an `env` argument it would be on kubectl's command
    # line, which every local user can read. Neither script prints it.
    if ADMIN_OUTPUT=$(printf '%s\n' "$ADMIN_PASSWORD" | kubectl -n "$NAMESPACE" exec -i "$BACKEND_POD" -- \
        env \
          ADMIN_USERNAME="$ADMIN_USERNAME" \
          ADMIN_EMAIL="$ADMIN_EMAIL" \
          ADMIN_FULL_NAME="$ADMIN_FULL_NAME" \
          ADMIN_PASSWORD_GENERATED="$ADMIN_PASSWORD_GENERATED" \
          sh -c 'IFS= read -r ADMIN_PASSWORD && export ADMIN_PASSWORD && exec "$@"' read-admin-password \
          sh -c "python /app/scripts/create_admin.py" 2>&1); then
      echo "$ADMIN_OUTPUT"
      if echo "$ADMIN_OUTPUT" | grep -q "^admin user created"; then
        ADMIN_CREATED=true
      fi
    else
      DEPLOY_DEGRADED=true
      warn "create_admin.py failed inside the backend pod. Output:"
      echo "$ADMIN_OUTPUT"
      warn "Run it manually once the backend is healthy (it generates a password when"
      warn "ADMIN_PASSWORD is unset and shows it once, in a terminal only):"
      warn "  kubectl -n $NAMESPACE exec -it deployment/testlookup-backend -- sh -c 'python /app/scripts/create_admin.py'"
    fi
  else
    DEPLOY_DEGRADED=true
    warn "Could not find backend pod. Create admin user manually later."
  fi
else
  DEPLOY_DEGRADED=true
  warn "Backend not ready. Create admin user manually after backend starts:"
  echo "  kubectl -n $NAMESPACE exec -it deployment/testlookup-backend -- sh -c 'python /app/scripts/create_admin.py'"
fi

if [ "$ADMIN_CREATED" = true ]; then
  # Persist the new admin's credentials beside the other generated secrets.
  if [ ! -f "$CREDS_FILE" ] || ! grep -q "^ADMIN_USERNAME=" "$CREDS_FILE"; then
    mkdir -p "$(dirname "$CREDS_FILE")"
    ( umask 077; touch "$CREDS_FILE" )
    cat >> "$CREDS_FILE" <<CREDS

# Initial admin user (created $(date -u +"%Y-%m-%dT%H:%M:%SZ")).
# Change the password after the first sign-in; this file is not updated then.
ADMIN_USERNAME=${ADMIN_USERNAME}
ADMIN_PASSWORD=${ADMIN_PASSWORD}
ADMIN_EMAIL=${ADMIN_EMAIL}
CREDS
    log "Admin credentials saved to ${CREDS_FILE}"
  fi

  echo ""
  echo -e "${YELLOW}╔══════════════════════════════════════════════════════╗${NC}"
  echo -e "${YELLOW}║  ADMIN LOGIN                                         ║${NC}"
  echo -e "${YELLOW}╠══════════════════════════════════════════════════════╣${NC}"
  echo -e "${YELLOW}║${NC}  URL:      ${K3S_PUBLIC_SCHEME}://${K3S_HOST}"
  echo -e "${YELLOW}║${NC}  Username: ${ADMIN_USERNAME}"
  # Where the password is, never the value: this output is often kept.
  if [ "$ADMIN_PASSWORD_GENERATED" = true ]; then
    echo -e "${YELLOW}║${NC}  Password: generated; read it from ${CREDS_FILE}"
    echo -e "${YELLOW}║${NC}            (grep '^ADMIN_PASSWORD=' on that file). You must change it"
    echo -e "${YELLOW}║${NC}            at the first sign-in; then delete that line."
  else
    echo -e "${YELLOW}║${NC}  Password: the ADMIN_PASSWORD you supplied."
  fi
  echo -e "${YELLOW}║${NC}  Email:    ${ADMIN_EMAIL}"
  echo -e "${YELLOW}╚══════════════════════════════════════════════════════╝${NC}"
  echo ""
elif echo "$ADMIN_OUTPUT" | grep -q "already exists"; then
  log "An admin account already exists — left unchanged (password not shown)."
  log "To reset it: kubectl -n $NAMESPACE exec -i deployment/testlookup-backend -- \\"
  log "  env ADMIN_PASSWORD='<new password>' python < scripts/getUser.py"
fi

# ── Retire the legacy process-wide MCP principal on upgrade ────────────────
if [ -n "$LEGACY_MCP_USER" ]; then
  if [ "${KEEP_LEGACY_MCP_SERVICE_ACCOUNT:-false}" = "true" ]; then
    warn "Keeping legacy MCP account '$LEGACY_MCP_USER' by operator request."
  else
    if ! kubectl -n "$NAMESPACE" rollout status deployment/testlookup-mcp --timeout=240s; then
      DEPLOY_DEGRADED=true
      warn "MCP replacement not ready; legacy credentials were retained."
      LEGACY_MCP_USER=""
    fi
  fi
fi

if [ -n "$LEGACY_MCP_USER" ] && [ "${KEEP_LEGACY_MCP_SERVICE_ACCOUNT:-false}" != "true" ]; then
    LEGACY_BACKEND_POD=$(kubectl -n "$NAMESPACE" get pod -l "$BACKEND_POD_SELECTOR" \
      --field-selector=status.phase=Running \
      -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || echo "")
    if [ -z "$LEGACY_BACKEND_POD" ]; then
      DEPLOY_DEGRADED=true
      warn "Cannot retire legacy MCP account: no running backend pod."
    elif kubectl -n "$NAMESPACE" exec -i "$LEGACY_BACKEND_POD" -- \
        env LEGACY_MCP_USERNAME="$LEGACY_MCP_USER" \
        python < "$REPO_ROOT/scripts/retireLegacyMcpServiceAccount.py"; then
      kubectl -n "$NAMESPACE" patch secret testlookup-secrets --type=merge \
        -p='{"data":{"MCP_USERNAME":null,"MCP_PASSWORD":null}}'
      if [ -f "$CREDS_FILE" ]; then
        sed -i '/^MCP_USERNAME=/d;/^MCP_PASSWORD=/d' "$CREDS_FILE"
      fi
      log "Legacy MCP account retired and stored credentials removed."
    else
      DEPLOY_DEGRADED=true
      warn "Legacy MCP account retirement failed; credentials were retained for retry."
    fi
fi

# ── Step 11: Final Verification ────────────────────────────
header "Step 11 — Verification"

log "Pod status:"
echo ""
kubectl -n "$NAMESPACE" get pods -o wide 2>/dev/null || true
echo ""

log "Services:"
echo ""
kubectl -n "$NAMESPACE" get svc 2>/dev/null || true
echo ""

log "Ingress:"
echo ""
kubectl -n "$NAMESPACE" get ingress 2>/dev/null || true
echo ""

log "PVCs (local-path storage):"
echo ""
kubectl -n "$NAMESPACE" get pvc 2>/dev/null || true
echo ""

# ── Pod-level check FIRST ──────────────────────────────────────────────────
# The ingress health check below is answered by whichever backend pod is
# Ready — including one from the ReplicaSet this deploy was replacing. On
# 2026-08-15 the new image crash-looped on a bad DB credential for its whole
# life and the deploy still printed "Health check passed" and exited 0.
# So ask the cluster which pods are actually broken before trusting HTTP.
# Terminating is not broken: it is a pod of the ReplicaSet being REPLACED,
# shutting down gracefully (a Celery worker finishing its task can take
# minutes). On 2026-10-07 an old worker-ai pod still Terminating 80 s after a
# clean rollout marked the deploy DEGRADED; a crash-looping NEW pod is
# CrashLoopBackOff / Error / Pending, which this still catches.
NOT_READY=$(kubectl -n "$NAMESPACE" get pods --no-headers 2>/dev/null \
  | awk '$3 != "Running" && $3 != "Completed" && $3 != "Terminating" { print "  " $1 "  " $3 "  restarts=" $4 }' || echo "")
if [ -n "$NOT_READY" ]; then
  DEPLOY_DEGRADED=true
  warn "Pods not in a healthy state:"
  echo "$NOT_READY"
  warn "A CrashLoopBackOff here usually means the NEW image failed to start while"
  warn "the previous ReplicaSet keeps serving traffic. Check the exact new pod:"
  warn "  kubectl -n $NAMESPACE logs <pod-name> --tail=40"
fi

# The list above misses a pod that runs but never becomes ready, and a
# Deployment that gets no pod at all. A store that a site patch removed is
# skipped; an answer the cluster does not give is not taken as "removed".
for label in "${INFRA_LABELS[@]}" "app=testlookup-ollama"; do
  dep="${label#app=}"
  if found=$(kubectl -n "$NAMESPACE" get deployment "$dep" --ignore-not-found -o name 2>/dev/null) \
     && [ -z "$found" ]; then
    continue
  fi
  kubectl -n "$NAMESPACE" rollout status "deployment/$dep" --timeout=60s >/dev/null \
    || { DEPLOY_DEGRADED=true; warn "$dep is not ready. Check: kubectl -n $NAMESPACE describe deployment/$dep"; }
done

# Health check
TRAEFIK_IP=$(kubectl -n kube-system get svc traefik -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || echo "")
if [ -n "$TRAEFIK_IP" ]; then
  log "Testing health endpoint via Traefik IP (${K3S_PUBLIC_SCHEME})..."
  HEALTH=$(ingress_json "$TRAEFIK_IP" "$K3S_HOST" /health/live 2>/dev/null || echo "")
  if [ -n "$HEALTH" ]; then
    if [ "${DEPLOY_DEGRADED:-false}" = true ]; then
      warn "Ingress answered ($HEALTH) — but see the unhealthy pods above. This"
      warn "response may be coming from the ReplicaSet being replaced."
    else
      log "Health check passed: $HEALTH"
    fi
  else
    DEPLOY_DEGRADED=true
    warn "Health check did not answer with the health JSON (no answer, or a redirect:"
    warn "a site that redirects to HTTPS needs K3S_PUBLIC_SCHEME=https)."
    warn "Check with: kubectl -n testlookup logs deployment/testlookup-backend --tail=30"
  fi
fi

# ── Summary ─────────────────────────────────────────────────
if [ "${DEPLOY_DEGRADED:-false}" = true ]; then
  header "Deployment DEGRADED"
  echo -e "${RED}The deploy finished but the cluster is NOT in the expected state.${NC}"
  echo -e "${RED}See the [!] warnings above. Traffic may still be served by the previous ReplicaSet.${NC}"
  echo ""
  echo "  kubectl -n $NAMESPACE get pods"
  echo "  kubectl -n $NAMESPACE logs <failing-pod> --tail=40"
  echo ""
  # Exit non-zero: a caller (or a human skimming the tail) must not read this
  # run as a success. Reporting 0 while the new image never started is how a
  # broken deploy went unnoticed on 2026-08-15.
  exit 1
fi

# ── Step 12: Prune old TestLookup images from the registry ─────────────────
# Only after a deploy that reached this point healthy, and only when this run
# pushed a build (a --skip-build re-run pushed nothing). Keeps the newest
# KEEP_BUILDS builds (the one just deployed among them) so a rollback to the
# previous builds stays possible; other apps' repositories are never touched.
# A failure here only warns: pruning never turns a good deploy into a failure.
if [ "$SKIP_BUILD" = false ] && [ "$SKIP_REGISTRY_PRUNE" = false ]; then
  header "Step 12 — Prune old TestLookup images (keep ${KEEP_BUILDS} builds)"
  prune_rc=0
  bash "$REPO_ROOT/k3ssetup/prune-registry.sh" \
    --registry="$REGISTRY" --keep="$KEEP_BUILDS" || prune_rc=$?
  case "$prune_rc" in
    0) log "Registry pruned." ;;
    3) warn "The registry refuses deletes; old images were kept. Enable them with:"
       warn "  kubectl -n registry set env deploy/registry REGISTRY_STORAGE_DELETE_ENABLED=true" ;;
    *) warn "Registry prune did not complete (exit ${prune_rc}); the deploy itself is fine." ;;
  esac
fi

header "Deployment Complete"

echo -e "${GREEN}TestLookup has been deployed to your K3s cluster.${NC}"
echo ""
echo "  Dashboard:      ${K3S_PUBLIC_SCHEME}://${K3S_HOST}"
echo "  User Docs:      ${K3S_PUBLIC_SCHEME}://${K3S_HOST}/docs"
echo "  API Reference:  ${K3S_PUBLIC_SCHEME}://${K3S_HOST}/api-docs"
echo "  Health Check:   ${K3S_PUBLIC_SCHEME}://${K3S_HOST}/health/live"
echo ""
if [ "$K3S_PUBLIC_SCHEME" = "http" ]; then
  echo "  Note: the ingress is HTTP-only. If a browser keeps redirecting"
  echo "        to https://, clear the site's HSTS cache (chrome://net-internals/#hsts)."
  echo ""
fi
echo "Useful commands:"
echo "  kubectl -n testlookup get pods           # Check pod status"
echo "  kubectl -n testlookup logs -f deploy/testlookup-backend  # Stream backend logs"
echo "  kubectl -n testlookup top pods            # Resource usage"
echo ""
echo "To update after code changes:"
echo "  $0 --skip-registry --skip-models"
echo ""
