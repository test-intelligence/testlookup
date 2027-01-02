"""What the rendered Kubernetes profiles do on an install that is idle (issues 1004, 1005, 1007, 1019, 1095)."""
from __future__ import annotations

import functools
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml

from k8s_network_policy_contract import admits, migration_job_pod_labels, selects

pytestmark = pytest.mark.regression
ROOT = Path(__file__).resolve().parents[3]
K8S = ROOT / "k8s"
PROFILES = ("base", *(p.parent.relative_to(K8S).as_posix() for p in sorted(K8S.glob("overlays/*/kustomization.yaml"))))
# Read on the reference install: one gunicorn worker right after start (issue 1005).
IDLE_API_WORKER_MIB = 390


@functools.lru_cache(maxsize=None)
def _rendered(profile: str) -> tuple[dict, ...]:
    kustomize, kubectl = shutil.which("kustomize"), shutil.which("kubectl")
    if not kustomize and not kubectl:
        pytest.skip("neither kustomize nor kubectl is installed (rendering only)")
    command = [kustomize, "build"] if kustomize else [kubectl, "kustomize"]
    result = subprocess.run([*command, str(K8S / profile)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if result.returncode and 'unknown command "kustomize"' in result.stderr:
        pytest.skip("this kubectl has no kustomize command")
    assert result.returncode == 0, result.stderr
    return tuple(document for document in yaml.safe_load_all(result.stdout) if document)


def _named(profile: str, kind: str) -> dict[str, dict]:
    return {d["metadata"]["name"]: d for d in _rendered(profile) if d["kind"] == kind}


def _allowed(value: int | str, replicas: int, *, up: bool) -> int:
    if isinstance(value, int):
        return value
    share = replicas * int(value.rstrip("%"))
    return -(-share // 100) if up else share // 100


@pytest.mark.parametrize("profile", PROFILES)
def test_a_node_can_be_drained_at_the_lowest_replica_count(profile):
    deployments = _named(profile, "Deployment")
    lowest = {d["spec"]["scaleTargetRef"]["name"]: d["spec"]["minReplicas"]
              for d in _named(profile, "HorizontalPodAutoscaler").values()}
    budgets = _named(profile, "PodDisruptionBudget")
    assert len(budgets) >= 5
    for name, budget in budgets.items():
        wanted = budget["spec"]["selector"]["matchLabels"]
        [workload] = [d for d in deployments.values()
                      if wanted.items() <= d["spec"]["template"]["metadata"]["labels"].items()]
        replicas = lowest.get(workload["metadata"]["name"], workload["spec"].get("replicas", 1))
        if "maxUnavailable" in budget["spec"]:
            evictions = _allowed(budget["spec"]["maxUnavailable"], replicas, up=True)
        else:
            evictions = replicas - _allowed(budget["spec"]["minAvailable"], replicas, up=True)
        assert evictions >= 1, f"{profile}: {name} allows no eviction at {replicas} replica(s)"


@pytest.mark.parametrize("profile", PROFILES)
def test_no_deployment_or_budget_counts_migration_or_cronjob_pods(profile):
    """HPAs use their target Deployment's selector. A Job has no scale subresource for a PDB."""
    jobs = {"migration": migration_job_pod_labels()}
    for name, cron in _named(profile, "CronJob").items():
        jobs[name] = cron["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]
    # A manual rollout or a deployer without patch access can leave old
    # migration pods around for up to seven days. Keep the PDB usable.
    legacy = {**jobs["migration"], "app": "testlookup-backend"}
    budget = _named(profile, "PodDisruptionBudget")["testlookup-backend-pdb"]
    assert not selects(budget["spec"]["selector"], legacy), profile
    deployments = _named(profile, "Deployment")
    for scaler in _named(profile, "HorizontalPodAutoscaler").values():
        target = scaler["spec"]["scaleTargetRef"]
        assert target["kind"] == "Deployment" and target["name"] in deployments
    for kind in ("Deployment", "PodDisruptionBudget"):
        for name, workload in _named(profile, kind).items():
            for job, labels in jobs.items():
                assert not selects(workload["spec"]["selector"], labels), (profile, name, job)


@pytest.mark.parametrize("profile", PROFILES)
def test_migrations_can_reach_postgres(profile):
    migration = migration_job_pod_labels()
    policies = list(_named(profile, "NetworkPolicy").values())
    peers = [peer for policy in policies if selects(policy["spec"]["podSelector"], migration)
             for rule in policy["spec"].get("egress", [])
             if {"protocol": "TCP", "port": 5432} in rule.get("ports", [])
             for peer in rule["to"]]
    assert {"namespaceSelector": {}} in peers, profile
    assert any(peer.get("ipBlock", {}).get("cidr") == "0.0.0.0/0" for peer in peers), profile
    postgres = _named(profile, "Deployment").get("testlookup-postgres")
    if postgres:
        assert admits(policies, postgres["spec"]["template"]["metadata"]["labels"], migration, 5432), profile


def _mib(quantity: str) -> float:
    number, unit = re.fullmatch(r"([\d.]+)(Mi|Gi)", quantity).groups()  # type: ignore[union-attr]
    return float(number) * (1024 if unit == "Gi" else 1)


@pytest.mark.parametrize("profile", PROFILES)
def test_an_idle_api_fits_its_memory_request_and_does_not_scale_on_memory(profile):
    workers = int(re.search(r"(?m)^workers = (\d+)", (ROOT / "backend/gunicorn_conf.py").read_text(encoding="utf-8"))[1])
    [api] = [c for c in _named(profile, "Deployment")["testlookup-backend"]["spec"]["template"]["spec"]["containers"]
             if "resources" in c]
    request, limit = (_mib(api["resources"][kind]["memory"]) for kind in ("requests", "limits"))
    assert request >= workers * IDLE_API_WORKER_MIB
    assert limit >= request * 1.5, "no room for a large upload or export"
    for name, scaler in _named(profile, "HorizontalPodAutoscaler").items():
        assert [m["resource"]["name"] for m in scaler["spec"]["metrics"]] == ["cpu"], name


def _root_level_reads() -> set[str]:
    """Paths outside /api/ that the web application asks the API for."""
    found: set[str] = set()
    for path in (ROOT / "frontend/src").rglob("*.ts*"):
        if ".test." not in path.name:
            found |= set(re.findall(r"""(?:\.get|getData)(?:<[^(]*>)?\(\s*['"`](/health/[a-z-]+)""",
                                    path.read_text(encoding="utf-8")))
    return found


def test_the_root_level_reads_are_found():
    assert _root_level_reads() == {"/health/details", "/health/ingestion"}


@pytest.mark.parametrize("profile", [p for p in PROFILES if p != "base"])
def test_every_root_level_read_of_the_web_ui_reaches_the_api(profile):
    routes: list[tuple[str, bool, str]] = []
    for ingress in _named(profile, "Ingress").values():
        for rule in ingress["spec"].get("rules", []):
            routes += [(p["path"], p["pathType"] == "Exact", p["backend"]["service"]["name"]) for p in rule["http"]["paths"]]
    for route in _named(profile, "Route").values():
        if "path" in route["spec"]:
            routes.append((route["spec"]["path"], False, route["spec"]["to"]["name"]))
    for read in _root_level_reads():
        served = [service for path, exact, service in routes
                  if path != "/" and (read == path if exact else read.startswith(path))]
        assert served and all(service.startswith("testlookup-backend") for service in served), f"{profile}: {read}"


def test_finished_jobs_of_every_cronjob_go_away():
    cronjobs = [d for path in K8S.rglob("*.yaml") for d in yaml.safe_load_all(path.read_text(encoding="utf-8"))
                if isinstance(d, dict) and d.get("kind") == "CronJob" and "schedule" in d.get("spec", {})]
    assert len(cronjobs) == 2
    for cronjob in cronjobs:
        kept = cronjob["spec"]["jobTemplate"]["spec"]["ttlSecondsAfterFinished"]
        assert 86400 <= kept <= 7 * 86400, cronjob["metadata"]["name"]
