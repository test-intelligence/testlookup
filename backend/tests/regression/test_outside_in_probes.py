"""The probe overlay: what it runs, what it requests, and that it cannot be reached from outside.

The exporter requests any URL it is given from inside the compose network, so
an image that is not the reviewed one, or a published port, is a real exposure
and not a style matter. A probe of a route that does not exist would also fail
for ever and be read as an outage.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]
BLACKBOX = REPO_ROOT / "infra" / "monitoring" / "blackbox"
OVERLAY = REPO_ROOT / "docker-compose.probes.yml"

if not OVERLAY.exists():  # backend-only checkout
    pytest.skip("infra/ not present", allow_module_level=True)


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _exporter() -> dict:
    return _yaml(OVERLAY)["services"]["blackbox-exporter"]


def _jobs() -> dict[str, dict]:
    return {job["job_name"]: job for job in _yaml(BLACKBOX / "probe-scrape.yml")["scrape_configs"]}


def test_the_overlay_runs_exactly_the_locked_image_by_digest() -> None:
    lock = json.loads((BLACKBOX / "image-lock.json").read_text(encoding="utf-8"))

    assert _exporter()["image"] == lock["image"]
    tag, _, digest = lock["image"].rpartition("@")
    assert digest.startswith("sha256:") and len(digest) == 71
    assert tag.rsplit(":", 1)[1] in lock["upstream_release"] and tag.rsplit(":", 1)[1] in lock["digest_source"]


def test_the_exporter_is_not_reachable_from_the_host_and_runs_confined() -> None:
    exporter = _exporter()

    assert "ports" not in exporter and "network_mode" not in exporter
    assert exporter["networks"] == ["testlookup_net"]
    assert exporter["read_only"] is True and exporter["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in exporter["security_opt"]
    assert all(str(volume).endswith(":ro") for volume in exporter["volumes"])


def test_prometheus_finds_the_scrape_file_through_its_existing_include() -> None:
    mounts = _yaml(OVERLAY)["services"]["prometheus"]["volumes"]
    included = _yaml(REPO_ROOT / "infra" / "monitoring" / "prometheus.yml")["scrape_config_files"]

    target = next(m.split(":")[1] for m in mounts if "probe-scrape.yml" in m)
    name = target.rsplit("/", 1)[1]
    assert target.startswith("/etc/prometheus/") and any(Path(name).match(pattern) for pattern in included)
    assert (REPO_ROOT / next(m.split(":")[0] for m in mounts if "probe-scrape.yml" in m)).exists()


def test_every_job_asks_the_exporter_for_a_module_that_exists() -> None:
    modules = _yaml(BLACKBOX / "blackbox.yml")["modules"]

    for name, job in _jobs().items():
        assert name.startswith("testlookup-probe"), "the alert rules match on this prefix"
        assert job["metrics_path"] == "/probe"
        assert set(job["params"]["module"]) <= set(modules), name
        relabel = job["relabel_configs"]
        assert relabel[-1] == {"target_label": "__address__", "replacement": "blackbox-exporter:9115"}
        assert {"source_labels": ["__address__"], "target_label": "__param_target"} in relabel
        seconds = lambda value: int(value.removesuffix("s"))  # noqa: E731
        assert seconds(job["scrape_timeout"]) > seconds(modules[job["params"]["module"][0]]["timeout"]), (
            "the scrape must outlast the probe, or a slow probe is recorded as an exporter failure"
        )


def test_built_in_probes_request_routes_and_services_that_exist() -> None:
    from app.main import app

    routes = {route.path for route in app.routes}
    services = _yaml(REPO_ROOT / "docker-compose.yml")["services"]
    targets = [(t, group["labels"]["probe"]) for group in _jobs()["testlookup-probe"]["static_configs"] for t in group["targets"]]

    assert len({probe for _, probe in targets}) == len(targets) >= 3
    for url, probe in targets:
        host, _, path = url.removeprefix("http://").partition("/")
        service, port = host.split(":")
        assert service in services, url
        assert any(str(p).endswith(f":{port}") or str(p) == port for p in services[service]["ports"]), url
        if service == "backend":
            assert "/" + path in routes, f"{probe} requests a route the API does not serve"


def test_public_addresses_must_be_https_and_site_files_are_never_committed() -> None:
    public = _yaml(BLACKBOX / "blackbox.yml")["modules"]["http_public_200"]["http"]
    internal = _yaml(BLACKBOX / "blackbox.yml")["modules"]["http_internal_200"]["http"]

    assert public["fail_if_not_ssl"] is True and public["valid_status_codes"] == [200]
    assert internal["follow_redirects"] is False and internal["valid_status_codes"] == [200]
    assert "insecure_skip_verify" not in json.dumps(_yaml(BLACKBOX / "blackbox.yml"))
    assert "*.yml" in (BLACKBOX / "site-targets" / ".gitignore").read_text(encoding="utf-8").split()
    example = yaml.safe_load((BLACKBOX / "site-targets" / "public.yml.example").read_text(encoding="utf-8"))
    assert all(t.startswith("https://") and ".example." in t for group in example for t in group["targets"])


def test_the_probe_alerts_cover_failure_slowness_expiry_and_a_dead_exporter() -> None:
    groups = _yaml(REPO_ROOT / "infra" / "monitoring" / "prometheus-rules" / "testlookup-alerts.yml")["groups"]
    rules = {r["alert"]: r for g in groups if g["name"] == "testlookup.probes" for r in g["rules"]}

    assert set(rules) == {
        "TestLookupProbeFailing", "TestLookupProbeSlow", "TestLookupProbeCertificateExpiring", "TestLookupProbeExporterDown",
    }
    assert rules["TestLookupProbeFailing"]["labels"]["severity"] == "critical"
    assert all('job=~"testlookup-probe.*"' in rule["expr"] for rule in rules.values())
    assert "up{" in rules["TestLookupProbeExporterDown"]["expr"], "probe_success is absent, not 0, when the exporter is down"
