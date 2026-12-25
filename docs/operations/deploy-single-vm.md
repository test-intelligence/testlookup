# Deploy on a single VM

[Documentation home](../README.md) · [Deployment guide](deployment.md) · [Compose guide](deploy-compose.md)

This page runs the published release stack on one Linux VM with Docker Compose. The commands use Google Compute Engine, but any Linux VM with Docker works after the VM exists.

The production path does not clone or build a branch. It authenticates an immutable release with the repository's trusted bootstrap, validates the signed schema-v2 release manifest, and starts this exact merge order:

```text
docker-compose.release.yml
docker-compose.gcp-vm.yml
docker-compose.images.yml  # generated from the authenticated manifest; always last
```

The bootstrap selects only releases carrying the authenticated GCP capability, override, checksums and schema-v2 manifest. The installer then stops before replacing an existing install if provenance is missing, a deployment file fails its signed checksum, the incomplete merge is still runnable, a source build survives, or any service in any profile resolves to an image without `@sha256`.

## What the GCP override changes

| Area | Behavior |
|---|---|
| Images | Resets every inherited image and source-build definition, making the GCP merge invalid until the final `docker-compose.images.yml` supplies every application and infrastructure digest |
| Routing | Keeps the frontend's plain nginx listener on `127.0.0.1:3000`; a same-host TLS proxy owns public ports 80 and 443, while backend, MCP, datastores and object storage remain loopback-only |
| Workers | Keeps `worker`, `worker-children` and `beat` together in the required `async` profile; the installer enables it automatically in GCP mode |
| Optional profiles | Supports release `demo` and `local-llm` profiles; the former GCP name `ai` remains an alias for `local-llm` |
| Persistence | Keeps the release stack's `postgres_data`, `mongo_data`, `redis_data`, `minio_data`, Chroma and Ollama volumes |
| Private application registry | `TESTLOOKUP_IMAGE` can point application images at a private mirror while retaining the authenticated digest; infrastructure images remain at their signed source identities |

Uploads are processed by the Celery workers. Do not remove the `async` profile from later Compose commands.

## Sizing

Use at least the small profile from the [sizing guide](../../user-guide/sizing.md): 4 vCPU, 8 GB RAM and a 100 GB SSD for a year of retention at up to 50k results a day. The local-model profile adds about 4 vCPU and 8 GB RAM; a GPU makes it practical. On Compute Engine, `e2-standard-4` (4 vCPU, 16 GB) covers both.

## Step 1: create the VM

From Cloud Shell or a workstation with `gcloud`:

```bash
gcloud services enable compute.googleapis.com
gcloud compute addresses create testlookup-ip --region=us-central1
gcloud compute instances create testlookup-vm \
  --zone=us-central1-a \
  --machine-type=e2-standard-4 \
  --image-family=debian-12 --image-project=debian-cloud \
  --boot-disk-type=pd-balanced --boot-disk-size=100GB \
  --address=testlookup-ip \
  --tags=testlookup-web
gcloud compute firewall-rules create testlookup-allow-web \
  --allow=tcp:22,tcp:80,tcp:443 \
  --target-tags=testlookup-web
```

The reserved address keeps the external IP stable. Open only 22, 80 and 443: the API (8000), MCP server (8002), object store (9000), PostgreSQL (5433), MongoDB and Valkey stay unreachable from outside. Restrict `--source-ranges` to your network if you can.

## Step 2: install an authenticated release

Connect to the VM:

```bash
gcloud compute ssh testlookup-vm --zone=us-central1-a
```

Install Docker Engine and the Compose plugin 2.24.4 or newer from [Docker's Debian instructions](https://docs.docker.com/engine/install/debian/). Install a current [GitHub CLI](https://cli.github.com/), then authenticate with `gh auth login` or set `GH_TOKEN` with Contents and Attestations read access to `test-intelligence/testlookup`.

Fetch the immutable bootstrap by its computed Git blob ID. In GCP mode it rejects older installers, selects only a release with the signed `testlookup-gcp-vm-v1` capability and GCP artifacts, verifies and stages those assets, then authenticates the installer from `offline-bundle.yml` on `main`. The bootstrap forces `TL_NO_UP=1`; no selected installer can start containers before the complete staged merge passes the installer checks and you configure the public URL.

```bash
(installer="$(gh api --hostname github.com -H 'Accept: application/vnd.github.raw+json' repos/test-intelligence/testlookup/git/blobs/d7bc661d3b22a6628cf1d8b008521cacede88261)" && TL_GCP_VM=1 TL_NO_UP=1 bash -c "$installer") &&
  cd testlookup
```

To install a particular release, export `TL_INSTALLER_VERSION=vX.Y.Z` first. GCP mode rejects `TL_REF=main`, branch names, commits and other untagged inputs even when explicitly selected.

### Private Artifact Registry mirror

If policy requires the application images in Artifact Registry, first copy each published application manifest without changing its bytes, authenticate Docker to the registry, and set the application namespace before invoking the bootstrap:

```bash
gcloud auth configure-docker us-central1-docker.pkg.dev
export TESTLOOKUP_IMAGE=us-central1-docker.pkg.dev/PROJECT/REPOSITORY/testlookup
```

The installer writes that namespace with the signed backend, frontend and MCP digests into `docker-compose.images.yml`. A missing or differently copied digest fails at pull time; the installer never falls back to a tag. Re-export the same namespace for every upgrade. The signed third-party images are not repointed by this option.

## Step 3: configure `.env`

The installer generated `.env` with random production secrets and mode `0600`. Keep those values in your secrets store; losing `APP_SECRET_KEY` makes stored integration credentials unreadable. Edit these deployment values:

```bash
CORS_ORIGINS=https://testlookup.example.com
PUBLIC_BASE_URL=https://testlookup.example.com

# Keep the authenticated files and required workers in every command.
COMPOSE_FILE=docker-compose.release.yml:docker-compose.gcp-vm.yml:docker-compose.images.yml
COMPOSE_PROFILES=async
```

The authenticated GCP override sets `REQUIRE_HTTPS_PUBLIC_URLS=true`, so the backend refuses to start when either public URL contains non-loopback `http://`. The authenticated frontend uses same-origin API requests, so keep `VITE_API_BASE_URL` unset. The override also fixes the unencrypted frontend listener to `127.0.0.1:3000`; do not publish that port on another interface. `TRUSTED_PROXY_IPS` defaults to the pinned Compose bridge range; never set it to `*`.

### Choose how analysis runs

The release default uses configured rules and ML behavior without starting local model containers. For Ollama and ChromaDB on this VM, set:

```bash
LLM_PROVIDER=ollama
LLM_MODEL=qwen2.5:7b-instruct
EMBEDDING_PROVIDER=ollama
EMBEDDING_MODEL=nomic-embed-text:v1.5
AI_OFFLINE_MODE=true
COMPOSE_PROFILES=async,local-llm
```

After the stack starts, pull model data into the persistent Ollama volume:

```bash
docker compose exec ollama ollama pull qwen2.5:7b-instruct
docker compose exec ollama ollama pull nomic-embed-text:v1.5
```

To use a hosted provider, leave `local-llm` out, set `AI_OFFLINE_MODE=false`, choose `LLM_PROVIDER` and `LLM_MODEL`, and add the matching provider key. Test failure details are then sent to that provider.

For demo projects, add `demo` to the comma-separated `COMPOSE_PROFILES`. Multiple optional profiles may be combined, for example `async,demo,local-llm`. Every profile's image is already covered by the generated digest override even when that profile is not started.

## Step 4: provision TLS

Point the DNS A record for `testlookup.example.com` at the reserved VM address, then install [Caddy 2 from its official Debian repository](https://caddyserver.com/docs/install#debian-ubuntu-raspbian). Configure the public listener before TestLookup starts:

```bash
sudo install -d -m 0755 /etc/caddy
sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
testlookup.example.com {
  reverse_proxy 127.0.0.1:3000
}
EOF
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
```

Caddy's Debian package may already have started the service with its packaged configuration. The explicit reload after validation ensures the running service uses this Caddyfile. Caddy obtains and renews the certificate, redirects port 80 to HTTPS, and forwards verified HTTPS requests to the loopback-only application listener. Trigger certificate issuance and inspect the redirect before starting TestLookup:

```bash
curl --silent --show-error --output /dev/null \
  --proto '=https' --tlsv1.2 https://testlookup.example.com/
curl --silent --show-error --head http://testlookup.example.com/
```

The HTTPS request can receive `502 Bad Gateway` until TestLookup starts; without `--fail`, that HTTP response is accepted, while DNS or certificate verification errors still stop `curl`. Do not add `--insecure`. The HTTP response must be a redirect with `Location: https://testlookup.example.com/`, never application content. If your organization supplies another same-host proxy, it must provide the same boundary: a trusted certificate on port 443, an HTTP-to-HTTPS redirect on port 80, and an upstream connection only to `127.0.0.1:3000`.

## Step 5: start and verify the stack

The `.env` settings above make plain Compose commands include all three files and the workers. Keep this block as one shell session: `set -euo pipefail` prevents pull or startup after any artifact, build, or digest check fails.

```bash
set -euo pipefail
test -s docker-compose.gcp-vm.yml
test -s docker-compose.images.yml
rendered="$(docker compose --profile "*" config)"
if grep -q '^[[:space:]]*build:' <<< "$rendered"; then
  echo "A source build survived the authenticated GCP merge" >&2
  exit 1
fi
docker compose --profile "*" config --images | awk '
  NF {
    count += 1
    if (!match($0, /@sha256:[0-9a-f]+$/) || RLENGTH != 72) bad = 1
  }
  END { if (count == 0 || bad) exit 1 }
'
docker compose pull
docker compose up -d --no-build
docker compose ps
docker compose config --images
```

Every line from `docker compose config --images` must end in `@sha256:<64 lowercase hexadecimal characters>`. Omitting `docker-compose.images.yml` now makes the Compose model invalid rather than restoring release tags. If either GCP file is absent, rerun the authenticated bootstrap; do not copy one from a branch or an older source checkout.

Check readiness from the VM:

```bash
curl --fail --silent --show-error http://localhost:8000/health/ready
```

The first start applies migrations and creates the `admin` account on a new database. Its generated password is stored in `.env` as `INITIAL_ADMIN_PASSWORD`; the installer never prints the value. Do not use that credential until the public checks below succeed.

Verify the ready application through trusted HTTPS and recheck that port 80 only redirects:

```bash
curl --fail --silent --show-error \
  --proto '=https' --tlsv1.2 https://testlookup.example.com/
curl --head http://testlookup.example.com/
```

The second response must redirect to `https://testlookup.example.com/`; it must never serve the application over HTTP.

Only after both public checks succeed may credentials cross the public boundary. Sign in at `https://testlookup.example.com`, change the generated administrator password, and remove `INITIAL_ADMIN_PASSWORD` from `.env`.

For the API reference and MCP server, tunnel from your workstation instead of opening their ports:

```bash
gcloud compute ssh testlookup-vm --zone=us-central1-a -- -N -L 8000:127.0.0.1:8000 -L 8002:127.0.0.1:8002
```

Browse [localhost:8000/api-docs](http://localhost:8000/api-docs), and point MCP clients at `http://127.0.0.1:8002/mcp` (or `/sse` for a client that only speaks SSE) with their own `Authorization: Bearer <credential>` header. Client configuration: [`mcp/README.md`](../../mcp/README.md).

## Upgrades

The VM install does not include the backup scripts. Clone the repository at the tag you are running and, from the install directory, run `BACKUP_DIR="$PWD/backups" bash ../testlookup-ops/scripts/ops/backup.sh` (see [On an install without a clone](deploy-compose.md#on-an-install-without-a-clone)). The `COMPOSE_FILE` setting in `.env` already selects the right files, so `TL_COMPOSE` is not needed. Keep a separate copy of `.env`, which is not in the archive.

Back up PostgreSQL, MongoDB and object storage together before an upgrade. For an installation that already uses the loopback-only frontend, rerun the same authenticated bootstrap against the existing directory; the installer reuses `.env`, authenticates the new release files and manifest in a private staging directory, regenerates the complete digest override, and validates the merged Compose configuration before replacing containers. An older installation that still publishes port 80 must use the cutover below: do not point the bootstrap at its live directory until the old stack is stopped, because `TL_NO_UP=1` skips container startup but still installs the selected release files.

### Cut over an existing public-port-80 installation

Older GCP Compose releases published the frontend directly on public port 80, and some external load balancers used that listener as their backend. Treat removal of that cleartext route as a maintenance cutover; never leave it available as a fallback.

1. **Stage the capable release before downtime.** Select a signed `vX.Y.Z` release carrying the authenticated `testlookup-gcp-vm-v1` capability. Keep this shell session open through the cutover. Preflight the immutable bootstrap in a distinct mode-`0700` temporary directory while the old containers continue serving. The mode-`0600` environment copy lets Compose validate the real configuration without changing any file in the live directory. Continue only after provenance, checksums, image digests and the complete loopback-only Compose merge validate. Do not substitute a branch, source build or hand-edited image override.

   ```bash
   set -euo pipefail
   cd ..
   live_dir="$(pwd -P)/testlookup"
   test -f "$live_dir/.env"
   stage_dir="$(mktemp -d "${TMPDIR:-/tmp}/testlookup-upgrade.XXXXXXXX")"
   chmod 0700 "$stage_dir"
   trap 'rm -rf -- "$stage_dir"' EXIT
   install -m 0600 "$live_dir/.env" "$stage_dir/.env"

   export TL_INSTALLER_VERSION=vX.Y.Z
   # Re-export TESTLOOKUP_IMAGE here when using an application-image mirror.
   installer="$(gh api --hostname github.com -H 'Accept: application/vnd.github.raw+json' repos/test-intelligence/testlookup/git/blobs/d7bc661d3b22a6628cf1d8b008521cacede88261)"
   TL_GCP_VM=1 TL_DIR="$stage_dir" TL_NO_UP=1 bash -c "$installer"
   ```

2. **Stop the old stack, then install the pinned release.** Keep the existing install directory and mode-`0600` `.env`, take the coordinated backup, and record the named volumes. During the window, run `down` from the live directory so the old stack's existing Compose files and `testlookup` project identity remove its containers. Never add `--volumes`; this preserves PostgreSQL, MongoDB, Valkey, object-store, Chroma and Ollama data while freeing the old public `:80` binding. Only after `down` succeeds, install the same pinned release into the live directory with `TL_NO_UP=1`, then update the retained `.env` with the Step 3 HTTPS and Compose values.

   ```bash
   (
     cd "$live_dir"
     docker compose --project-name testlookup --profile "*" down
   )
   TL_GCP_VM=1 TL_DIR="$live_dir" TL_NO_UP=1 bash -c "$installer"
   cd "$live_dir"
   ```

3. **Move the traffic boundary.** For the documented same-host path, confirm public port 80 is free, install or update the Step 4 Caddyfile, and validate then start and reload Caddy before starting the new stack. If an external load balancer previously targeted the Compose `:80` listener, coordinate its backend and firewall change during the same window so it reaches only the replacement TLS/proxy path to `127.0.0.1:3000` and cannot fall back to the old cleartext listener.
4. **Verify before credentials.** Set the Step 3 Compose variables, start the authenticated release, and require local readiness, trusted public HTTPS, and the port-80 redirect to pass before any administrator password, token or upload crosses the boundary. If a check fails, keep the service in maintenance rather than reopening public cleartext HTTP.

For an existing source deployment, use the same sequence. Both Compose roots declare project `testlookup` and use the same volume names, so the authenticated release can reuse them after the old project is stopped without `--volumes`.

After staging succeeds and `.env` selects the authenticated merge, complete the maintenance cutover above: free the old listener, confirm the [Step 4](#step-4-provision-tls) proxy is serving a valid certificate and redirect, then use [Step 5](#step-5-start-and-verify-the-stack) to start and verify the release before signing in.

Do not use `git pull`, rebuild an existing checkout, set `IMAGE_TAG`, or edit generated image references during an upgrade. Keep the previous `docker-compose.images.yml` and backup until readiness and one ingest-to-report flow succeed.

## Operating the VM

| Task | Command |
|---|---|
| Logs | `docker compose logs -f backend worker worker-children beat` |
| Migration status | `docker compose exec backend alembic current` |
| Stop / start | `docker compose stop` / `docker compose up -d --no-build` |
| Release identity | `docker compose config --images` and `/health/version` |

Containers use `restart: unless-stopped`, so they return after a VM reboot. Data lives in named Docker volumes; `docker compose down -v` irreversibly deletes it. See the [Compose administration guidance](deploy-compose.md#backups-restore-and-upgrades) for coordinated backups and restores.

## Cloud Run templates

`infra/cloudrun/` contains starting points for running the API, UI and MCP server on Cloud Run with managed data services. They are reference templates and are not exercised in CI.

| File | Purpose |
|---|---|
| `cloudbuild.backend.yaml`, `cloudbuild.frontend.yaml` | Build the production images into Artifact Registry (`${_REGION}-docker.pkg.dev/${_PROJECT_ID}/${_REPO}/<image>:${_TAG}`). Pass the commit as `_TAG`; the frontend also takes `_VITE_API_BASE_URL`. Each file starts with its command |
| `cloudbuild.mcp.yaml` | Builds the MCP image tagged with `$COMMIT_SHA` and `latest` (Cloud Build fills `$COMMIT_SHA` for trigger-based builds) |
| `backend.env.example` | Backend settings: `DATABASE_URL` in Cloud SQL Unix-socket form (`?host=/cloudsql/PROJECT:REGION:INSTANCE`), `MONGO_URI`, broker URLs, S3-compatible endpoint and keys, model provider |
| `frontend.env.example` | Build-time `VITE_API_BASE_URL` and app name/version |
| `mcp.env.example` | `TESTLOOKUP_API_URL`, `TESTLOOKUP_MCP_ALLOWED_HOSTS` (the exact public host) and timeouts; no user credential is stored |

What you provide: Cloud SQL for PostgreSQL, a MongoDB service, a Valkey/Redis service that meets the [durability requirements](deploy-openshift.md#external-valkey-or-redis-requirements), and an S3-compatible object store. Things to know before you start:

- The templates cover the API, UI and MCP only. Celery workers and the beat scheduler are long-running consumers; run them where they stay up (this VM with only the `async` profile pointed at the same datastores, or a Kubernetes cluster). Without workers, uploads are accepted and never processed.
- The backend listens on 8000, the MCP server on 8002 and the frontend on 8080; deploy each Cloud Run service with the matching `--port`.
- `backend.env.example` sets `APP_ENV=production`, so the backend refuses to start until every placeholder, `WEBHOOK_SECRET` included, has a value of its own. The example's AI settings use hosted providers; set `AI_OFFLINE_MODE=true` and a private model endpoint if data must stay in your project.
- The frontend's nginx proxies to `BACKEND_UPSTREAM` (default `backend:8000`), which does not resolve on Cloud Run; set it to a resolvable `host:port`, and set `VITE_API_BASE_URL` to the backend's URL so browsers call the API directly (add the frontend URL to the backend's `CORS_ORIGINS`).
- MCP on Cloud Run: keep IAM enabled. Clients send the Cloud Run identity token in `X-Serverless-Authorization` and their own TestLookup access token in `Authorization`.
