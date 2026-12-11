"""A word that ends in "sk" is not the start of a provider key.

The provider shape ``sk-`` + 20 name characters has no boundary in the vocabulary, so the server's token
pass matched it in the middle of "ask-", "task-", "risk-", "disk-" whenever a kebab-case name went on for
twenty characters. The branch ``fix/ask-ai-follow-up-references`` was stored as ``fix/a[REDACTED]``, and a
file name in a stack trace lost its name on the way to stored history and to a model. The shape now has to
START a token. A key is still removed in every place one can start, including behind an escape sequence.

Every name here is under 40 characters, so the separate 40+ rule is never what decides. Keys are built at
run time from parts, so no key-shaped literal sits in this file.
"""
from __future__ import annotations

import random
import re
import string

import pytest

from app.services.ingestion_sanitization import display_names, scrub_label_text, scrub_run_label
from app.services.project_export_scrub import scrub_text
from app.services.redaction_service import REDACTED
from app.services.run_context_vocab import TOKEN_SHAPES
from app.services.token_shape_pass import token_pass
from app.services.untrusted_input import scrub

_RNG = random.Random(20261210)
_ALNUM = string.ascii_letters + string.digits
PREFIX = "sk" + "-"
BACKSLASH = chr(92)
ESC = chr(27)
#: The vocabulary's shape exactly as the SDK contract writes it (no boundary).
(_SK_SHAPE,) = (shape for shape in TOKEN_SHAPES if shape.startswith(PREFIX))
_AS_WRITTEN = re.compile(_SK_SHAPE)


def _pick(count: int, alphabet: str = _ALNUM) -> str:
    return "".join(_RNG.choice(alphabet) for _ in range(count))


def _mixed(count: int) -> str:
    """Random letters and digits that hold an upper-case letter, a lower-case letter and a digit."""
    while True:
        value = _pick(count)
        if all(any(ch in group for ch in value) for group in (string.ascii_uppercase, string.ascii_lowercase,
                                                               string.digits)):
            return value


KEYS = {
    "the shortest the shape reads": PREFIX + _mixed(20),
    "32 hex characters": PREFIX + _pick(32, "0123456789abcdef"),
    "48 letters and digits": PREFIX + _mixed(48),
    "a project key": PREFIX + "proj" + "-" + _mixed(24) + "_" + _mixed(24) + "-" + _mixed(24),
    "a provider-named key": PREFIX + "ant" + "-" + "api03" + "-" + _mixed(30) + "-" + _mixed(30),
    "words a person chose": PREFIX + "-".join(("team", "gateway", "master", "key", "2026")),
}

ORDINARY_LABELS = [
    "fix/ask-ai-follow-up-references",                  # the branch that was stored as "fix/a[REDACTED]"
    "task-runner-retries-on-timeout",
    "risk-score-is-recomputed-nightly",
    "disk-usage-report-for-all-volumes",
    "desk-booking-calendar-sync-job",
    "mask-card-numbers-in-receipts",
    "feature/subtask-ordering-in-the-board",
    "nightly/flask-app-smoke-tests-eu-west",
    "Ask-the-user-before-deleting-runs",
    "kiosk-mode-idle-timeout-is-configurable",
    "nightly_task-queue-autoscaler-v2-eu",              # ``_`` in front of the word, a version in the tail
]

ORDINARY_TEXT = [
    "TimeoutError: task-runner-retries-on-timeout did not finish in 30 s",
    "at render (src/app/risk-assessment-summary-card.tsx:41:17)",
    'Error: Cannot find module "./disk-usage-report-for-all-volumes"',
    "job mask-card-numbers-in-receipts exited with code 1",
    "C:" + BACKSLASH + "builds" + BACKSLASH + "ask-ai-follow-up-references" + BACKSLASH + "main.py",
    "C:" + BACKSLASH + "repo" + BACKSLASH + "task-runner-retries-on-timeout" + BACKSLASH + "run.py",
    "D:" + BACKSLASH + "ci" + BACKSLASH + "risk-score-is-recomputed-nightly.log",
]

# What can stand directly in front of a key. Each is followed by the key with nothing in between.
KEY_POSITIONS = {
    "the start of the text": "",
    "a space": "provider said: ",
    "a real line break": "stdout:\n",
    "a real tab": "value\t",
    "an equals sign": "OPENAI_API_KEY=",
    "a colon": "api_key:",
    "a double quote": '{"api_key": "',
    "a single quote": "key='",
    "a round bracket": "call(",
    "a pytest id bracket": "test_login[",
    "a pytest id joined with a dash": "test_login[prod-",
    "an underscore": "KEY_",
    "a curly bracket": "{",
    "an angle bracket": "<",
    "a comma": "a,",
    "a semicolon": "a;",
    "a pipe": "a|",
    "a backtick": "`",
    "a hash": "#",
    "a dot": "v1.",
    "a slash": "https://host/v1/keys/",
    "a URL password": "https://user:",
    "a query value": "https://host/v1?key=",
    "a second query value": "https://host/v1?a=1&",
    "a Windows path separator": "C:" + BACKSLASH + "keys" + BACKSLASH,
    "a non-ASCII letter (no space is written before it)": chr(0x5BC6) + chr(0x94A5),
    "an accented letter": "cl" + chr(0xE9),
    "a percent-encoded equals sign": "api_key%3D",
    "a percent-encoded space": "Bearer%20",
    "a percent-encoded quote, lower-case hex": "%7b%22key%22%3a%22",
    "a line break written as text": "stdout: ok" + BACKSLASH + "n",
    "a carriage return written as text": "ok" + BACKSLASH + "r",
    "a tab written as text": "value" + BACKSLASH + "t",
    "a quote written as a backslash-u escape": "{" + BACKSLASH + "u0022key" + BACKSLASH + "u0022:" + BACKSLASH + "u0022",
    "a backslash-x escape": "b'" + BACKSLASH + "x00",
    "a colour code": ESC + "[33m",
    "a colour code with two values": ESC + "[1;31m",
    "a colour code written as text": BACKSLASH + "x1b[0m",
}

# The start rules of the fix, each with the one position that needs it (a mutation of one rule fails here).
_NEEDS_ITS_OWN_RULE = (
    "a percent-encoded equals sign", "a line break written as text", "a quote written as a backslash-u escape",
    "a backslash-x escape", "a colour code",
)


def _is_gone(key: str, text: str) -> bool:
    """No 12-character piece of the key's secret part is left in ``text``."""
    secret = key[len(PREFIX):]
    return all(secret[start:start + 12] not in text for start in range(len(secret) - 11))


# ── ordinary names are stored as uploaded ────────────────────────────────────────────────────────────────────

def test_the_samples_are_what_the_vocabularys_shape_reads() -> None:
    """Each ordinary sample is matched by the shape as the vocabulary writes it and is under 40 characters,
    so these tests are about the missing boundary and nothing else."""
    for label in ORDINARY_LABELS:
        assert _AS_WRITTEN.search(label) and len(label) < 40, label
    for text in ORDINARY_TEXT:
        assert _AS_WRITTEN.search(text), text
    for name, key in KEYS.items():
        assert _AS_WRITTEN.fullmatch(key), name
    for name in _NEEDS_ITS_OWN_RULE:
        assert KEY_POSITIONS[name][-1].isascii() and KEY_POSITIONS[name][-1].isalnum(), name


def test_the_reported_branch_is_stored_as_uploaded() -> None:
    branch = "fix/ask-ai-follow-up-references"
    assert scrub_run_label(branch) == branch
    assert scrub_label_text(branch, emails=False) == branch


@pytest.mark.parametrize("label", ORDINARY_LABELS)
def test_a_name_with_a_word_ending_in_sk_is_stored_as_uploaded(label: str) -> None:
    assert token_pass(label) == label
    assert scrub_label_text(label, emails=False) == label
    assert scrub_run_label(label) == label
    name = f"test_upload[{label}]"
    assert display_names({"test_name": name})["test_name"] == name


@pytest.mark.parametrize("text", ORDINARY_TEXT)
def test_failure_text_keeps_a_name_with_a_word_ending_in_sk(text: str) -> None:
    assert token_pass(text) == text                              # stored history
    name = _AS_WRITTEN.search(text)
    assert name is not None
    word = re.search(r"[A-Za-z]+" + re.escape(name.group(0)), text)
    assert word is not None
    assert word.group(0) in scrub(text)                          # what a model is given
    assert word.group(0) in (scrub_text(text) or "")             # what a project export carries


# ── a key is still removed wherever one can start ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("position", sorted(KEY_POSITIONS))
@pytest.mark.parametrize("kind", sorted(KEYS))
def test_a_key_is_removed_wherever_it_starts(kind: str, position: str) -> None:
    key, before = KEYS[kind], KEY_POSITIONS[position]
    for after in ("", " was rejected", '"}', "@host/path", "&next=1", "\n"):
        text = before + key + after
        assert token_pass(text) == before + REDACTED + after, (position, after)
        assert _is_gone(key, scrub_label_text(text, emails=False)), (position, after)
        assert _is_gone(key, scrub(text)), (position, after)
        assert _is_gone(key, scrub_text(text) or ""), (position, after)


@pytest.mark.parametrize("word", ["task", "risk", "disk", "ask", "fix/ask-ai-follow-up-references"])
@pytest.mark.parametrize("kind", sorted(KEYS))
def test_a_key_after_a_word_ending_in_sk_is_removed_and_the_word_is_kept(kind: str, word: str) -> None:
    key = KEYS[kind]
    for joiner in ("-", " ", "=", "/", "_"):
        assert token_pass(word + joiner + key) == word + joiner + REDACTED, joiner
        assert scrub_label_text(f"test_api[{word}{joiner}{key}]", emails=False) == f"test_api[{word}{joiner}{REDACTED}]"


def test_a_key_of_40_characters_glued_to_a_word_is_still_replaced_by_the_40_rule() -> None:
    """Directly behind a letter of ordinary text a key cannot be told from the rest of a name, so the
    provider shape does not read it there. A key that makes the run 40 characters long is still replaced
    whole by the generic rule; the current OpenAI, Anthropic and OpenRouter keys are all longer than that."""
    for kind in ("48 letters and digits", "a project key", "a provider-named key"):
        key = KEYS[kind]
        for before in ("Bearer", "token", "x9"):
            out = token_pass(f"sent {before}{key} to the provider")
            assert out == f"sent {REDACTED} to the provider", (kind, before)


def test_one_pass_is_enough() -> None:
    """Idempotent, also when another token stands directly in front of the key: the access key id is
    replaced first, and the key behind it is then at the start of a token in the same pass."""
    access_key_id = "AKIA" + _pick(16, string.ascii_uppercase + string.digits)
    for key in KEYS.values():
        assert token_pass(access_key_id + key) == REDACTED + REDACTED
    samples = ORDINARY_LABELS + ORDINARY_TEXT + [
        before + key + " x" for before in KEY_POSITIONS.values() for key in KEYS.values()
    ]
    for sample in samples:
        once = token_pass(sample)
        assert token_pass(once) == once, sample
        label = scrub_label_text(sample, emails=False)
        assert scrub_label_text(label, emails=False) == label, sample
