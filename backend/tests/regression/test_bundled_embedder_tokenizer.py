"""ChromaDB's bundled embedder works with the ``tokenizers`` release the lock installs (issue 1009).

chromadb 1.5.9 accepts any ``tokenizers>=0.13.2``, but calls ``Tokenizer.enable_truncation`` and
``enable_padding``, which tokenizers 1.0 removed. The image then failed every embedding, and semantic
search, agent memory and the pipeline's retrieval all answered "nothing found". The model weights are
a 79 MB download, so these tests run the half that broke: chromadb's own tokenizer set-up, on a small
vocabulary, with no network.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def bundled(tmp_path, monkeypatch):
    folder = tmp_path / ONNXMiniLM_L6_V2.EXTRACTED_FOLDER_NAME
    folder.mkdir()
    small = Tokenizer(WordLevel({"[PAD]": 0, "[UNK]": 1, "expected": 2, "503": 3}, unk_token="[UNK]"))
    small.pre_tokenizer = Whitespace()
    small.save(str(folder / "tokenizer.json"))
    monkeypatch.setattr(ONNXMiniLM_L6_V2, "DOWNLOAD_PATH", tmp_path)
    return ONNXMiniLM_L6_V2()


def test_a_short_text_is_padded_to_the_length_the_model_takes(bundled):
    [encoded] = bundled.tokenizer.encode_batch(["expected 503"])
    assert encoded.ids[:3] == [2, 3, 0] and len(encoded.ids) == 256
    assert sum(encoded.attention_mask) == 2


def test_a_long_text_is_cut_to_the_length_the_model_takes(bundled):
    [encoded] = bundled.tokenizer.encode_batch(["expected " * 400])
    assert encoded.ids == [2] * 256


def test_an_update_to_the_next_tokenizers_major_waits_for_chromadb():
    """The lock says which release is installed; Dependabot raised it to 1.0 on its own once."""
    requirements = (REPO / "backend/requirements.txt").read_text(encoding="utf-8")
    [pin] = [line for line in requirements.splitlines() if line.startswith("tokenizers==")]
    for lock in ("requirements-lock.txt", "requirements-ragas-lock.txt"):
        assert f"{pin} \\" in (REPO / "backend" / lock).read_text(encoding="utf-8"), lock
    rules = (REPO / ".github/dependabot.yml").read_text(encoding="utf-8")
    assert '- dependency-name: "tokenizers"\n        update-types: ["version-update:semver-major"]' in rules
