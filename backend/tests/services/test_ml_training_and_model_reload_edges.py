"""Which model answers after a retrain, what a training run does when it cannot finish, and what may be downloaded.

A retrain must reach a running process, and a model that is broken, out of date or no better than chance must never
replace a working one. The training runs here are real (scikit-learn on a small separable set).
"""
from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from freezegun import freeze_time

from app.core.config import settings
from app.services import local_embedder_guard as guard
from app.services.ml import classifier, flaky_confidence, trainer
from app.services.ml.classifier import CATEGORY_LABELS, MLClassifier
from app.services.ml.feature_extractor import FEATURE_NAMES, extract_features
from app.services.training import exporter

ONNX_MODULE = "chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2"


@pytest.fixture
def model_dir(tmp_path, monkeypatch):
    """An empty model directory, and no model remembered from another test."""
    monkeypatch.setattr(settings, "ML_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ML_MODEL_SYNC_ENABLED", False)
    monkeypatch.setattr(settings, "ML_MIN_TRAINING_SAMPLES", 20)
    for name, empty in (("_model", None), ("_model_version", None), ("_model_path", None), ("_last_version_check", 0.0)):
        monkeypatch.setattr(classifier, name, empty)
    return tmp_path


# ── a running process and a newer model ──────────────────────────────────────


def _publish(directory, version, category, *, features=len(FEATURE_NAMES)):
    """A fitted model that always answers ``category``."""
    joblib, dummy = pytest.importorskip("joblib"), pytest.importorskip("sklearn.dummy")
    rows = [[0.0] * features for _ in CATEGORY_LABELS]
    model = dummy.DummyClassifier(strategy="constant", constant=CATEGORY_LABELS.index(category))
    joblib.dump(model.fit(rows, range(len(CATEGORY_LABELS))), directory / f"classifier_v{version}.joblib")


def test_a_retrained_model_takes_over_after_a_minute_and_a_bad_one_never_does(model_dir, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(classifier, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def answer():
        result = MLClassifier.classify({}, confidence_threshold=80)
        return result["failure_category"], result["llm_model"]

    with pytest.raises(RuntimeError, match="No trained ML model"):
        MLClassifier.classify({})
    _publish(model_dir, "20260101_000000", "INFRASTRUCTURE")
    first = ("INFRASTRUCTURE", "ml_classifier_v20260101_000000")
    assert answer() == first

    _publish(model_dir, "20260201_000000", "FLAKY")
    clock[0] += classifier._VERSION_CHECK_INTERVAL - 1
    assert answer() == first
    clock[0] += 1
    second = ("FLAKY", "ml_classifier_v20260201_000000")
    assert answer() == second

    (model_dir / "classifier_v20260301_000000.joblib").write_bytes(b"half a file")
    clock[0] += classifier._VERSION_CHECK_INTERVAL
    assert answer() == second
    _publish(model_dir, "20260401_000000", "TEST_DATA", features=len(FEATURE_NAMES) - 1)  # trained by an older release
    clock[0] += classifier._VERSION_CHECK_INTERVAL
    assert answer() == second

    _publish(model_dir, "20260501_000000", "PRODUCT_BUG")
    assert answer() == second  # the disk is looked at once a minute, also after a refused file
    clock[0] += classifier._VERSION_CHECK_INTERVAL
    assert answer() == ("PRODUCT_BUG", "ml_classifier_v20260501_000000")


# ── training runs that cannot finish, or should not count ────────────────────


@pytest.mark.parametrize("train", [trainer.train_classifier, flaky_confidence.train_flaky_confidence_model])
async def test_an_install_without_the_ml_libraries_reports_it(train, monkeypatch):
    monkeypatch.setitem(sys.modules, "joblib", None)
    result = await train()
    assert result["status"] == "error"
    assert "ML dependencies not installed" in result["message"] and "joblib" in result["message"]


async def test_a_label_outside_the_known_categories_is_learned_as_unknown(model_dir, monkeypatch):
    pytest.importorskip("sklearn")
    monkeypatch.setattr(settings, "ML_ACCURACY_THRESHOLD", 0.5)
    signals = {"INFRASTRUCTURE": "has_timeout_keyword", "PRODUCT_BUG": "has_assertion_keyword", "NETWORK": "has_oom_keyword"}

    def sample(label, i=0):
        return {**dict.fromkeys(FEATURE_NAMES, 0.0), signals[label]: 1.0, "error_msg_length": float(i % 7)}

    labels = [label for label in signals for _ in range(20)]
    monkeypatch.setattr(trainer, "_gather_training_data", AsyncMock(return_value=(
        [sample(label, i) for i, label in enumerate(labels)], labels, ["human_direct"] * len(labels),
    )))

    result = await trainer.train_classifier()

    assert result["status"] == "trained", result
    known = MLClassifier.classify(sample("INFRASTRUCTURE"), confidence_threshold=80)["failure_category"]
    unknown = MLClassifier.classify(sample("NETWORK"), confidence_threshold=80)["failure_category"]
    assert (known, unknown) == ("INFRASTRUCTURE", "UNKNOWN")
    # The record keeps the label people really used, so the drift can be seen.
    record = json.loads((model_dir / "training_metadata.json").read_text())
    assert record["class_distribution"] == {"INFRASTRUCTURE": 20, "PRODUCT_BUG": 20, "NETWORK": 20}


@pytest.mark.parametrize(
    ("threshold", "can_be_scored", "status", "auc"),
    [(0.5, True, "trained", 0.5), (0.51, True, "below_threshold", 0.5), (0.5, False, "below_threshold", 0.0)],
)
async def test_a_flaky_model_no_better_than_required_is_not_put_to_work(
    model_dir, monkeypatch, threshold, can_be_scored, status, auc,
):
    metrics = pytest.importorskip("sklearn.metrics")
    monkeypatch.setattr(settings, "ML_ACCURACY_THRESHOLD", threshold)
    if not can_be_scored:
        monkeypatch.setattr(metrics, "roc_auc_score", lambda *_a: (_ for _ in ()).throw(ValueError("not finite")))
    # Every decision looks the same, so the model can only guess: an area under the curve of exactly 0.5.
    monkeypatch.setattr(flaky_confidence, "_gather_flaky_training_data", AsyncMock(return_value=([{}] * 40, [0, 1] * 20)))
    (model_dir / "flaky_confidence_v20260101_000000.joblib").write_bytes(b"the model in use")

    result = await flaky_confidence.train_flaky_confidence_model()

    assert (result["status"], result["auc"], result["sample_count"]) == (status, auc, 40)
    latest = flaky_confidence._find_latest_model().name
    if status == "trained":
        assert latest == f"flaky_confidence_v{result['version']}.joblib"
    else:
        assert latest == "flaky_confidence_v20260101_000000.joblib"
        assert result["threshold"] == threshold


# ── what the model is told about a test's past ───────────────────────────────


@freeze_time("2026-05-04 12:00:00")
@pytest.mark.parametrize(
    ("history", "days_since_last_pass", "volatility"),
    [
        ({}, -1.0, -1.0),
        ({"last_pass_at": "2026-05-03", "status_sequence": ["PASSED", "FAILED"]}, -1.0, -1.0),
        ({"last_pass_at": datetime.fromisoformat("2026-05-03T00:00:00+00:00"),
          "status_sequence": ["PASSED", "BROKEN"] * 2}, 1.5, 0.5),
        # Only the last twenty results count: this test has been failing steadily.
        ({"status_sequence": ["PASSED"] * 5 + ["FAILED"] * 20}, -1.0, 0.0),
    ],
)
def test_history_is_days_and_steadiness_or_minus_one_when_not_known(history, days_since_last_pass, volatility):
    features = extract_features({"error_message": "x"}, history)
    assert (features["days_since_last_pass"], features["status_volatility"]) == (days_since_last_pass, volatility)
    assert set(features) == set(FEATURE_NAMES)


# ── reasoning traces that may be used for training ───────────────────────────


async def test_only_solved_failures_with_a_known_cause_become_training_examples(monkeypatch):
    solved, open_case, uploads = uuid.uuid4(), uuid.uuid4(), {}
    answered = [(solved,)]

    class Database:
        """Answers "which failures were solved": the real query cannot run yet (a reported bug, xfail elsewhere)."""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def execute(self, _query):
            return SimpleNamespace(all=lambda: list(answered))

    async def traces():
        for case, category in ((solved, "PRODUCT_BUG"), (open_case, "FLAKY"), (solved, "UNKNOWN"), (solved, None)):
            yield {"test_case_id": str(case), "prompt": f"why {category}", "intermediate_steps": ["read the log", " "],
                   "analysis": {"failure_category": category, "confidence_score": 90}}

    cursor = SimpleNamespace(limit=lambda _n: traces())
    monkeypatch.setattr(exporter, "get_mongo_db", lambda: {
        exporter.Collections.AI_ANALYSIS_PAYLOADS: SimpleNamespace(find=lambda *_a: cursor)})
    monkeypatch.setattr(exporter, "AsyncSessionLocal", Database)

    async def put_object(*, key, content, **_kw):
        uploads[key.split("-")[0]] = [json.loads(line) for line in content.decode().splitlines()]

    monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: SimpleNamespace(put_object=put_object))

    await exporter.TrainingDataExporter()._export_reasoning()

    [example] = [row for rows in uploads.values() for row in rows]
    _system, question, step, verdict = example["messages"]
    assert (question["content"], step["content"]) == ("why PRODUCT_BUG", "read the log")
    assert json.loads(verdict["content"])["failure_category"] == "PRODUCT_BUG"

    # Nothing is solved: no empty file is uploaded for the next training run to pick up.
    answered.clear()
    uploads.clear()
    assert (await exporter.TrainingDataExporter()._export_reasoning(), uploads) == (0, {})


# ── the embedding model's weights ────────────────────────────────────────────


@pytest.fixture
def embedder(monkeypatch, tmp_path):
    """ChromaDB's own embedder behind the real guard; ``downloads`` counts what got through to the download."""
    onnx = pytest.importorskip(ONNX_MODULE).ONNXMiniLM_L6_V2
    downloads = []
    monkeypatch.setattr(onnx, "DOWNLOAD_PATH", onnx.DOWNLOAD_PATH)
    monkeypatch.setattr(onnx, "_download_model_if_not_exists", lambda self: downloads.append(self))
    monkeypatch.setattr(settings, "CHROMA_ONNX_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(guard, "_installed", False)
    assert guard.install_offline_embedder_guard() is True
    return SimpleNamespace(model=onnx.__new__(onnx), downloads=downloads, directory=tmp_path)


def test_offline_the_real_embedder_fetches_nothing_and_names_the_way_out(embedder, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    with pytest.raises(guard.OfflineModelUnavailable, match="CHROMA_ONNX_MODEL_DIR"):
        embedder.model(["a failing test"])
    assert embedder.downloads == []


@pytest.mark.parametrize(("offline", "side_loaded"), [(True, True), (False, False)])
def test_a_side_loaded_model_or_an_online_install_reaches_chromadbs_own_check(embedder, monkeypatch, offline, side_loaded):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", offline)
    if side_loaded:
        (embedder.directory / "onnx").mkdir()
        (embedder.directory / "onnx" / "model.onnx").write_bytes(b"weights")
    embedder.model._download_model_if_not_exists()
    assert embedder.downloads == [embedder.model]


def test_an_install_without_chromadb_has_no_guard_and_says_so(monkeypatch):
    monkeypatch.setattr(guard, "_installed", False)
    monkeypatch.setitem(sys.modules, ONNX_MODULE, None)
    assert guard.install_offline_embedder_guard() is False
    assert guard.guard_installed() is False
