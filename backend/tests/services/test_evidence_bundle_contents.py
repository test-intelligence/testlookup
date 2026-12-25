"""The evidence bundle: the ZIP an auditor is handed for a run. A bundle for the wrong run, or an empty one, must not be
made; a report that cannot be drawn must not cost the evidence."""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from types import SimpleNamespace

import pytest

from app.models.postgres import RunIntelligenceSnapshot
from app.services import evidence_bundle_service as service
from app.services.intelligence_snapshot_service import CURRENT_SCHEMA_VERSION
from tests.integration_world_fakes import add_project, add_run, open_world


@pytest.fixture
async def world(monkeypatch):
    """A run with 21 failure clusters, the third of them without an id. The PDF is its layout and build number."""
    monkeypatch.setattr(service, "render_report_pdf",
                        lambda report: f"{report.layout} report of build {report.build_number}".encode())
    clusters = [{"cluster_id": f"group-{n}", "label": f"cluster {n}"} for n in range(21)]
    del clusters[2]["cluster_id"]
    payload = {"run": {"build_number": "b-7"}, "release_decision": {"recommendation": "NO_GO", "risk_score": 71},
               "provenance": {"evidence_count": 4}, "failure_clusters": clusters}
    async with open_world() as maker:
        ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
        run_id = await add_run(maker, ours, {}, build_number="b-7")
        async with maker() as db:
            db.add(RunIntelligenceSnapshot(run_id=run_id, payload=payload, schema_version=CURRENT_SCHEMA_VERSION))
            await db.commit()

        async def bundle(project_id=ours, run=run_id, **how) -> dict[str, bytes]:
            async with maker() as db:
                packed = await service.build_evidence_bundle(db, project_id, run, **how)
            with zipfile.ZipFile(io.BytesIO(packed)) as archive:
                return {name: archive.read(name) for name in archive.namelist()}

        yield SimpleNamespace(ours=ours, theirs=theirs, run_id=run_id, bundle=bundle, maker=maker)


async def test_the_bundle_holds_the_decision_its_provenance_the_clusters_and_the_report(world):
    files = await world.bundle()

    assert json.loads(files["release-decision.json"]) == {"recommendation": "NO_GO", "risk_score": 71}
    assert json.loads(files["provenance.json"]) == {"evidence_count": 4}
    assert files["intelligence-report.pdf"] == b"engineering report of build b-7"
    assert json.loads(files["clusters/group-1.json"])["label"] == "cluster 1"
    assert json.loads(files["clusters/cl_002.json"])["label"] == "cluster 2", "a cluster without an id got lost"
    packed = [json.loads(text)["label"] for name, text in files.items() if name.startswith("clusters/")]
    snapshot = json.loads(files["intelligence-snapshot.json"])
    assert packed == [cluster["label"] for cluster in snapshot["failure_clusters"]] and len(packed) == 20


async def test_a_run_of_another_project_and_an_unknown_run_are_refused(world):
    with pytest.raises(ValueError, match="does not belong"):
        await world.bundle(project_id=world.theirs)
    with pytest.raises(ValueError, match="does not belong"):
        await world.bundle(run=uuid.uuid4())


async def test_a_run_without_intelligence_is_refused_rather_than_packed_empty(world, monkeypatch):
    async def nothing(db, run_id):
        return {}

    monkeypatch.setattr("app.services.intelligence_snapshot_service.get_or_compute", nothing)
    with pytest.raises(ValueError, match="No intelligence snapshot"):
        await world.bundle()


async def test_a_report_that_cannot_be_drawn_leaves_the_evidence_and_says_so(world, monkeypatch):
    def broken(report):
        raise RuntimeError("no fonts")

    monkeypatch.setattr(service, "render_report_pdf", broken)
    files = await world.bundle()

    assert "intelligence-report.pdf" not in files
    assert files["intelligence-report-error.txt"] == b"PDF generation failed: no fonts"
    assert json.loads(files["release-decision.json"])["recommendation"] == "NO_GO"


async def test_the_report_can_be_left_out(world):
    assert not [name for name in await world.bundle(include_pdf=False) if name.startswith("intelligence-report")]
