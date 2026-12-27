# Isolated pytest worker

This optional component is separate from the application namespace. It supports the internal generated-file check service. Installing it alone does not enable a generation or delivery workflow.

## Prepare the dependency image

Use a trusted checkout and a host with Python 3.14, uv and Docker. Run `bash scripts/build_pytest_sandbox.sh` at the repository root. The script uses the hashes for pytest and its four runtime dependencies from the backend lock. It downloads wheels before building the image without network access. It does not install packages from a pull request. For a project with additional dependencies, build and review a separate image from a trusted dependency lock before accepting untrusted work. Include Python, pytest and GNU timeout. Do not embed keys, credentials or configuration files.

Test the container on the Docker host.

```sh
export TESTLOOKUP_PYTEST_SANDBOX_IMAGE="$(docker image inspect testlookup-pytest-offline:review --format '{{.Id}}')"
cd backend
python -m pytest -q tests/integration/test_pytest_sandbox_docker.py
```

Use the local immutable image ID with `DockerRunner`. No repository is bind-mounted. The Docker client must be on a dedicated trusted worker. It controls the container runtime and should never be available to the web application or test code.

## Prepare Kubernetes

1. Have a cluster operator verify a gVisor runtime class called `gvisor`, a CNI that enforces both ingress and egress policies, and node-level pod process limits. Preload the reviewed image on eligible nodes using a repository reference with its registry digest. The Job uses `imagePullPolicy: Never`.
2. Apply `isolation.yaml` only to a new dedicated namespace. It adds a restricted namespace, a service account with no bound permissions, a resource quota, a dispatcher Role and a single deny-all policy. Leave this namespace empty of secrets and other workloads. Disable automatic sidecars and credential injection. Restrict admission to approved images and the isolated runtime. Network policy objects alone cannot prove enforcement by the cluster.
3. Create a RoleBinding in `testlookup-pytest-sandbox` for the dedicated control worker's service account in the worker namespace. The shipped `pytest-dispatch` Role has no binding. Never bind it to the sandbox, application or default account. The worker lists pods in the sandbox to verify the admitted pod and its owner before releasing source, then to read its exit status. It cannot read pod logs, events or secrets. Configure kubectl for the worker identity and verify its permissions before enabling Job submission.
4. Construct `KubernetesRunner` with the preloaded registry digest. The dispatcher checks the network policy, admitted Job and pending Pod before providing a bounded, immutable source ConfigMap. The Job owns the ConfigMap. Deletion and the Job TTL handle cleanup. Restrict access to source-bearing ConfigMaps and exclude their bodies from audit exports.
5. Before enabling real work, run the same synthetic pass, assertion failure, invalid file, skipped test and excessive output cases on the cluster. Confirm no API token or project credentials, blocked DNS and network connections, a read-only root and cleanup after cancellation. Record the runtime, CNI, namespace, image digest and results. A mock API check cannot provide this operational evidence.

## Start the dedicated worker

The feature is off by default. After the isolation trial, set `PYTEST_SANDBOX_RUNTIME` to `kubernetes` and `PYTEST_SANDBOX_IMAGE` to the preloaded repository reference with its sha256 digest on the API and the dedicated control worker. For a Docker installation use `docker` and the immutable image ID. Keep runtime access and kubectl credentials on the control worker only. A mutable tag disables dispatch.

Run `python -m app.worker.pytest_jobs` from the backend directory in the normal application environment under a service supervisor. This trusted coordinator needs application database access, the configured model and the project’s read integration. The sandbox receives only the bounded Python workspace. Neither a Git write token nor a model credential belongs in the test image. The worker claims one request at a time. Run one worker to bound simultaneous workloads. Use the same approved configuration on both processes. A changed image or runtime invalidates a pending request. Remove the two settings and stop the worker to disable dispatch. Monitor queued and expired requests, and check provider usage before resubmitting interrupted work.

## Limits and outcomes

The workspace includes only Python source from an exact host commit. Skip unsupported or oversized projects. GitHub is limited to 80 Python blobs. GitLab archives are limited to 8 MiB compressed and 32 MiB decompressed. The runner packet is limited to 512 KiB. Test targets must be plain `tests/**/test_*.py` paths. A generated file cannot replace a pre-existing test implicitly. Forks require a human project QA lead or administrator to initiate checks. Git credentials stay with the source reader.

Raw output is discarded and capped at 64 KiB. Missing infrastructure, skipped tests, timeouts and unsupported inputs cannot produce passing evidence. The runner reports an execution outcome. Acceptance also requires separate stability, mutation and additional-coverage checks.
