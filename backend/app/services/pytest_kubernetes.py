"""Kubernetes control plane for the dedicated gVisor namespace.

kubectl runs only in the trusted dispatcher. The pod has no API token, no
credentials, no host mount and no reason to contact the dispatcher.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from app.services.pytest_sandbox import (
    LAUNCHER,
    MAX_OUTPUT,
    TIMEOUT,
    Outcome,
    SandboxInput,
    UnsafeWorkspace,
    image_digest,
    result,
)

NAMESPACE = "testlookup-pytest-sandbox"
DENY = "deny-all"
RUNTIME = "gvisor"
# Never send test output to Kubernetes logs. Bound both the payload and output.
_WRAPPER = """import os, subprocess, sys
os.environ.clear()
p = subprocess.Popen([sys.executable, "-I", "-B", "-c", sys.argv[1], "file"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
if len(p.stdout.read(int(sys.argv[2])+1))>int(sys.argv[2]):
    p.kill()
    sys.exit(80)
sys.exit(p.wait())
"""


def job_spec(name: str, image: str) -> dict[str, Any]:
    image_digest(image)
    if "@sha256:" not in image:
        raise UnsafeWorkspace("Kubernetes needs a repository and pinned image digest.")
    pod = {
        "runtimeClassName": RUNTIME,
        "automountServiceAccountToken": False,
        "serviceAccountName": "pytest-runner",
        "enableServiceLinks": False,
        "restartPolicy": "Never",
        "terminationGracePeriodSeconds": 1,
        "dnsPolicy": "None",
        "dnsConfig": {"nameservers": ["127.0.0.1"]},
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": 1000,
            "runAsGroup": 1000,
            "fsGroup": 1000,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [
            {
                "name": "check",
                "image": image,
                "imagePullPolicy": "Never",
                "workingDir": "/work",
                "command": [
                    "python",
                    "-I",
                    "-B",
                    "-c",
                    _WRAPPER,
                    LAUNCHER,
                    str(MAX_OUTPUT),
                ],
                "securityContext": {
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "capabilities": {"drop": ["ALL"]},
                },
                "resources": {
                    "requests": {"cpu": "100m", "memory": "96Mi"},
                    "limits": {
                        "cpu": "1",
                        "memory": "512Mi",
                        "ephemeral-storage": "64Mi",
                    },
                },
                "volumeMounts": [
                    {"name": "work", "mountPath": "/work"},
                    {"name": "input", "mountPath": "/input", "readOnly": True},
                ],
            }
        ],
        "volumes": [
            {"name": "work", "emptyDir": {"medium": "Memory", "sizeLimit": "64Mi"}},
            {"name": "input", "configMap": {"name": name, "defaultMode": 0o440}},
        ],
    }
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "spec": {
            "activeDeadlineSeconds": TIMEOUT + 30,
            "backoffLimit": 0,
            "ttlSecondsAfterFinished": 90,
            "template": {
                "metadata": {"labels": {"app": "testlookup-pytest"}},
                "spec": pod,
            },
        },
    }


def denied(response: dict[str, Any]) -> bool:
    """Allow no additive policies, including policies on other selectors."""
    items = response.get("items", [])
    if len(items) != 1 or response.get("metadata", {}).get("continue"):
        return False
    rule = items[0]
    spec = rule["spec"]
    return (
        rule["metadata"]["name"] == DENY
        and rule["metadata"]["namespace"] == NAMESPACE
        and spec.get("podSelector") == {}
        and not spec.get("ingress")
        and not spec.get("egress")
        and set(spec.get("policyTypes", [])) == {"Ingress", "Egress"}
    )


async def _kubectl(*args: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    proc = await asyncio.create_subprocess_exec(
        "kubectl",
        "--namespace",
        NAMESPACE,
        "--request-timeout=10s",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        assert proc.stdin and proc.stdout
        if data is not None:
            proc.stdin.write(json.dumps(data, ensure_ascii=False).encode())
            await proc.stdin.drain()
        proc.stdin.close()
        body = await proc.stdout.read(1_048_577)
        while len(body) <= 1_048_576:
            part = await proc.stdout.read(65536)
            if not part:
                break
            body += part
        if len(body) > 1_048_576 or await proc.wait() != 0:
            raise UnsafeWorkspace("The isolated Job could not be managed.")
        if args[-1] == "name":
            return {}
        value = json.loads(body) if body else {}
        if not isinstance(value, dict):
            raise UnsafeWorkspace("Unexpected Kubernetes response.")
        return value
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.communicate()


async def _policy() -> None:
    if not denied(await _kubectl("get", "networkpolicy", "-o", "json")):
        raise UnsafeWorkspace("The sandbox requires a dedicated deny-all namespace.")


def _check_pod(spec: dict[str, Any], expected: dict[str, Any]) -> None:
    """Recheck the admitted template and Pod before releasing the input."""
    forbidden = (
        "initContainers",
        "ephemeralContainers",
        "hostNetwork",
        "hostPID",
        "hostIPC",
        "shareProcessNamespace",
        "imagePullSecrets",
    )
    keys = (
        "runtimeClassName",
        "serviceAccountName",
        "automountServiceAccountToken",
        "enableServiceLinks",
        "securityContext",
        "volumes",
        "dnsPolicy",
        "dnsConfig",
        "restartPolicy",
    )
    if (
        any(spec.get(k) for k in forbidden)
        or any(spec.get(k) != expected[k] for k in keys)
        or len(spec["containers"]) != 1
    ):
        raise UnsafeWorkspace("Sandbox admission changed the isolation policy.")
    container = spec["containers"][0]
    if any(
        container.get(k)
        for k in (
            "args",
            "env",
            "envFrom",
            "volumeDevices",
            "lifecycle",
            "ports",
            "startupProbe",
            "livenessProbe",
            "readinessProbe",
            "tty",
            "stdin",
        )
    ) or any(container.get(k) != v for k, v in expected["containers"][0].items()):
        raise UnsafeWorkspace("Unexpected sandbox container.")


async def _pod(name: str, uid: str, expected: dict[str, Any]) -> dict[str, Any]:
    while True:
        pods = await _kubectl(
            "get", "pods", "-l", "batch.kubernetes.io/job-name=" + name, "-o", "json"
        )
        if len(pods["items"]) > 1:
            raise UnsafeWorkspace("Unexpected pod count.")
        for pod in pods["items"]:
            if not any(
                ref.get("uid") == uid and ref.get("controller")
                for ref in pod["metadata"]["ownerReferences"]
            ):
                raise UnsafeWorkspace("Unexpected pod owner.")
            _check_pod(pod["spec"], expected)
            return dict(pod)
        await asyncio.sleep(1)


async def _observe(
    name: str, uid: str, expected: dict[str, Any], pod_uid: str
) -> Outcome:
    while True:
        pod = await _pod(name, uid, expected)
        if pod["metadata"]["uid"] != pod_uid:
            return "not_checked"
        status = pod.get("status", {})
        if status.get("phase") in ("Failed", "Succeeded"):
            await _policy()
            states = status.get("containerStatuses", [])
            if len(states) != 1 or states[0]["name"] != "check":
                return "not_checked"
            code = states[0]["state"]["terminated"]["exitCode"]
            if type(code) is not int or (code == 0) != (status["phase"] == "Succeeded"):
                return "not_checked"
            return result(code)
        await asyncio.sleep(1)


@dataclass(frozen=True, slots=True)
class KubernetesRunner:
    image: str

    async def run(
        self,
        job: SandboxInput,
        *,
        existing_only: bool = False,
        collect: bool = False,
        seed: int = 0,
    ) -> Outcome:
        packet = job.packet(existing_only=existing_only, collect=collect, seed=seed)
        name = "tl-check-" + uuid4().hex
        spec = job_spec(name, self.image)
        created = False
        try:
            async with asyncio.timeout(TIMEOUT + 45):
                await _policy()
                # A required, initially absent volume prevents startup before admission.
                response = await _kubectl("create", "-f", "-", "-o", "json", data=spec)
                uid = response["metadata"]["uid"]
                created = True
                expected = spec["spec"]["template"]["spec"]
                _check_pod(response["spec"]["template"]["spec"], expected)
                pending = await _pod(name, uid, expected)
                if pending.get("status", {}).get("phase") != "Pending":
                    return "not_checked"
                pod_uid = pending["metadata"]["uid"]
                await _policy()
                await _kubectl(
                    "create",
                    "-f",
                    "-",
                    "-o",
                    "name",
                    data={
                        "apiVersion": "v1",
                        "kind": "ConfigMap",
                        "immutable": True,
                        "metadata": {
                            "name": name,
                            "namespace": NAMESPACE,
                            "ownerReferences": [
                                {
                                    "apiVersion": "batch/v1",
                                    "kind": "Job",
                                    "name": name,
                                    "uid": uid,
                                }
                            ],
                        },
                        "data": {"source": packet.decode()},
                    },
                )
                return await _observe(name, uid, expected, pod_uid)
        except (
            OSError,
            TimeoutError,
            KeyError,
            AttributeError,
            TypeError,
            ValueError,
            RecursionError,
        ):
            return "not_checked"
        finally:
            if created:
                with suppress(OSError, TimeoutError, ValueError):
                    async with asyncio.timeout(12):
                        await _kubectl(
                            "delete",
                            "job",
                            name,
                            "--ignore-not-found",
                            "--wait=false",
                            "-o",
                            "json",
                        )
