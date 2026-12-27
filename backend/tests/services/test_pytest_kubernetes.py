"""Exercise the Kubernetes Job lifecycle without a kubeconfig or a cluster."""

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from app.services import pytest_kubernetes as kube, pytest_sandbox as box

IMAGE = "registry.invalid/team/tests@sha256:" + "a" * 64
JOB = box.SandboxInput(
    {"x.py": "x=1"}, "tests/test_file.py", "def test_ok():\n    assert 1\n"
)


def manifests():
    location = (
        Path(__file__).resolve().parents[3]
        / "k8s/components/pytest-sandbox/isolation.yaml"
    )
    return {doc["kind"]: doc for doc in yaml.safe_load_all(location.read_text())}


def test_namespace_policy_quota_and_unprivileged_account():
    docs = manifests()
    policy = docs["NetworkPolicy"]
    assert kube.denied({"items": [policy]})
    assert not kube.denied({"items": [policy, policy]})
    assert not kube.denied({"items": []})
    policy["spec"]["egress"] = [{}]
    assert not kube.denied({"items": [policy]})
    assert not docs["ServiceAccount"]["automountServiceAccountToken"]
    assert docs["Role"]["metadata"]["namespace"] == kube.NAMESPACE
    assert docs["Role"]["rules"] == [
        {"apiGroups": ["batch"], "resources": ["jobs"], "verbs": ["create", "delete"]},
        {"apiGroups": [""], "resources": ["configmaps"], "verbs": ["create"]},
        {"apiGroups": [""], "resources": ["pods"], "verbs": ["list"]},
        {
            "apiGroups": ["networking.k8s.io"],
            "resources": ["networkpolicies"],
            "verbs": ["list"],
        },
    ]
    assert {"RoleBinding", "ClusterRoleBinding"}.isdisjoint(docs)
    assert docs["ResourceQuota"]["spec"]["hard"]["pods"] == "8"


def test_job_has_no_network_credentials_host_storage_or_registry_fetch():
    with pytest.raises(box.UnsafeWorkspace):
        kube.job_spec("job", "sha256:" + "e" * 64)
    job = kube.job_spec("job", IMAGE)
    pod = job["spec"]["template"]["spec"]
    assert pod["runtimeClassName"] == "gvisor"
    assert not pod["automountServiceAccountToken"] and not pod["enableServiceLinks"]
    assert pod["volumes"][0]["emptyDir"]["medium"] == "Memory"
    c = pod["containers"][0]
    assert c["imagePullPolicy"] == "Never" and "env" not in c
    assert c["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert c["securityContext"]["readOnlyRootFilesystem"]
    assert pod["securityContext"]["runAsNonRoot"]
    assert job["spec"]["backoffLimit"] == 0
    assert JOB.content not in str(job)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario,expected",
    [
        ("pass", "passed"),
        ("assertion", "failed"),
        ("setup", "not_checked"),
        ("network", "not_checked"),
        ("late-policy", "not_checked"),
        ("timeout", "not_checked"),
        ("sidecar", "not_checked"),
        ("wrong-owner", "not_checked"),
        ("secret", "not_checked"),
        ("mutated", "not_checked"),
        ("replaced", "not_checked"),
        ("cancel", "cancelled"),
    ],
)
async def test_admit_only_one_matching_job_and_clean_up(
    monkeypatch, scenario, expected
):
    submitted = []
    cleanup = []
    objects = []
    policy = manifests()["NetworkPolicy"]

    async def call(*args, data=None):
        if args[:2] == ("get", "networkpolicy"):
            if scenario == "network" or (scenario == "late-policy" and objects):
                return {"items": []}
            return {"items": [policy]}
        if args[0] == "delete":
            cleanup.append(args[2])
            return {}
        if args[0] == "create":
            if data["kind"] == "Job":
                job = deepcopy(data)
                job["metadata"]["uid"] = "job"
                if scenario == "mutated":
                    job["spec"]["template"]["spec"]["runtimeClassName"] = "default"
                submitted.append(job)
                return job
            assert data["kind"] == "ConfigMap" and data["immutable"]
            assert data["metadata"]["ownerReferences"][0]["uid"] == "job"
            assert data["data"]["source"].encode() == JOB.packet()
            objects.append(data)
            return {}
        assert args[:2] == ("get", "pods")
        if scenario == "timeout":
            raise TimeoutError
        if scenario == "cancel":
            raise asyncio.CancelledError
        pod = deepcopy(submitted[0]["spec"]["template"]["spec"])
        if scenario == "sidecar":
            pod["containers"].append({})
        if scenario == "secret":
            pod["containers"][0]["envFrom"] = [{"secretRef": {"name": "other"}}]
        owner = {
            "controller": True,
            "uid": "other" if scenario == "wrong-owner" else "job",
        }
        status = {"phase": "Pending"}
        if objects:
            code = {"assertion": 1, "setup": 80}.get(scenario, 0)
            status = {
                "phase": "Failed" if code else "Succeeded",
                "containerStatuses": [
                    {"name": "check", "state": {"terminated": {"exitCode": code}}}
                ],
            }
        return {
            "items": [
                {
                    "spec": pod,
                    "metadata": {
                        "uid": "changed"
                        if scenario == "replaced" and objects
                        else "pod",
                        "ownerReferences": [owner],
                    },
                    "status": status,
                }
            ]
        }

    monkeypatch.setattr(kube, "_kubectl", call)
    runner = kube.KubernetesRunner(IMAGE)
    if expected == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await runner.run(JOB)
    else:
        assert await runner.run(JOB) == expected
    assert cleanup == [item["metadata"]["name"] for item in submitted]
    if scenario in {
        "network",
        "secret",
        "mutated",
        "sidecar",
        "timeout",
        "wrong-owner",
        "cancel",
    }:
        assert not objects
