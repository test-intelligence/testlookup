"""A long ordinary label is stored as uploaded; a credential inside one is still removed.

Labels (a build number, a branch, a job, a test name, a step name) went through the token pass
that failure text gets. Its last rule reads any unbroken run of 40 or more letters, digits,
``-`` or ``_`` as a key, and a kebab-case or snake_case name of that length is one such run. So
``jenkins-payments-service-integration-tests-1234`` and
``test_that_the_checkout_page_renders_the_discount_banner`` were stored as ``[REDACTED]``, two
different builds could be stored under one label, and 18 release journeys failed on the
disposable stack because the run they had just uploaded came back under another build label.

Token samples are drawn at run time from a seeded alphabet, so no secret-shaped literal sits in
this file.
"""
from __future__ import annotations

import random
import string
import uuid
from types import SimpleNamespace

import pytest

from app.services import ingestion, ingestion_pipeline
from app.services.ingestion_sanitization import display_names, scrub_label_text, scrub_run_label
from app.services.redaction_service import REDACTED
from app.services.stored_name_scrub import CANONICAL_NAME_FIELDS, _scrub_row
from app.services.token_shape_pass import label_token_pass, token_pass

_RNG = random.Random(20261211)
_HEX = "0123456789abcdef"
_ALNUM = string.ascii_letters + string.digits


def _pick(count: int, alphabet: str) -> str:
    return "".join(_RNG.choice(alphabet) for _ in range(count))


def _untagged(label: str) -> str:
    """``label`` without the `` #<8 hex>`` tag a changed label ends in."""
    body, tag = label.rsplit(" #", 1)
    assert len(tag) == 8 and set(tag) <= set(_HEX), label
    return body


def _ids(count: int = 25) -> list[uuid.UUID]:
    """Random ids as the release harness makes them (``uuid4().hex`` and ``str(uuid4())``)."""
    return [uuid.UUID(int=_RNG.getrandbits(128), version=4) for _ in range(count)]


# ── the labels of the journeys that failed ───────────────────────────────────

#: Journey -> the build label it uploads. Each is 40 to 45 characters long.
JOURNEY_LABELS = {
    "TL-SPINE-001": "e2e-{hex}-baseline",
    "TL-GATE-001": "e2e-{hex}-late",
    "TL-FLAKY-001": "e2e-{hex}-held",
    "TL-GATE-003 and TL-GATE-004": "e2e-{hex}-jenkins",
    "TL-GATE-005": "e2e-{hex}-build",
    "TL-GATE-005, uploaded again": "e2e-{hex}-rerun",
    "TL-GATE-005, another commit": "e2e-{hex}-other",
    "TL-GATE-006": "e2e-{hex}-clients",
    "TL-INGEST-001": "e2e-{uuid}",
    "TL-DEPLOY-001": "e2e-upgrade-{hex}",
}


@pytest.mark.parametrize("shape", list(JOURNEY_LABELS.values()), ids=list(JOURNEY_LABELS))
def test_the_build_label_of_a_release_journey_is_stored_as_uploaded(shape):
    for ident in _ids():
        label = shape.format(hex=ident.hex, uuid=str(ident))
        assert len(label) >= 40
        assert scrub_run_label(label) == label


# ── ordinary long labels ─────────────────────────────────────────────────────

ORDINARY = [
    "jenkins-payments-service-integration-tests-1234",              # a Jenkins BUILD_TAG
    "payments-service-integration-tests-nightly-regression",        # a job name
    "feature/JIRA-1234-add-the-new-payment-provider-integration",   # a branch with a ticket id
    "bugfix/checkout-total-rounds-half-up-for-eur-orders",
    "staging-eu-west-1-blue-payments-canary-cluster-02",            # an environment
    "example-organisation/payments-service-integration-tests",      # a repository
    "test_that_the_checkout_page_renders_the_discount_banner",
    "shouldReturnTheDiscountedPriceWhenTheCouponIsValidAndNotExpired",   # a JUnit method name
    "com.example.billing.AbstractTransactionalInvoiceServiceIntegrationTests",
    # Test names of this repository.
    "test_the_api_path_scrubs_the_labels_before_the_run_is_looked_up",
    "test_re_analysing_a_corrected_test_returns_the_correction",
    "tests/regression/test_orders.py::test_a_refund_larger_than_the_order_total_is_refused",
]


@pytest.mark.parametrize("label", ORDINARY)
def test_a_long_ordinary_label_is_stored_as_uploaded(label):
    assert len(label) >= 40
    assert scrub_run_label(label) == label
    assert scrub_label_text(label) == label
    names = display_names({"test_name": label, "suite_name": label})
    assert (names["test_name"], names["suite_name"]) == (label, label)


def test_the_stored_name_script_leaves_a_long_test_name_alone():
    name = "test_the_api_path_scrubs_the_labels_before_the_run_is_looked_up"
    row = SimpleNamespace(test_name=name, class_name="tests.regression.test_ingest.TestLabels")

    assert _scrub_row(row, CANONICAL_NAME_FIELDS) is False
    assert row.test_name == name


# ── two builds stay two builds ───────────────────────────────────────────────


def test_two_different_builds_are_not_stored_under_one_label():
    one, two = (f"e2e-{ident.hex}-jenkins" for ident in _ids(2))
    project = uuid.uuid4()

    assert scrub_run_label(one) != scrub_run_label(two)
    # The API path matches a re-upload on this identity; without a CI run URL the build label is
    # the only part of it that differs between two builds of one job.
    identities = {
        ingestion_pipeline.build_ingestion_identity(
            project_id=project, build_number=scrub_run_label(label), jenkins_job="payments/nightly",
        )
        for label in (one, two)
    }
    assert len(identities) == 2


@pytest.mark.asyncio
async def test_the_bucket_path_looks_a_long_build_label_up_as_uploaded():
    from app.models.schemas import SentinelFile

    class _Stop(Exception):
        pass

    project = SimpleNamespace(id=uuid.uuid4(), ocp_namespace=None)
    statements: list[object] = []

    async def _execute(statement):
        statements.append(statement)
        if len(statements) == 1:  # the project lookup
            return SimpleNamespace(scalar_one_or_none=lambda: project)
        raise _Stop  # the run lookup: what it matches on is what this test reads

    label = f"e2e-{_ids(1)[0].hex}-jenkins"
    sentinel = SentinelFile(project_id=str(project.id), build_number=label, jenkins_job="payments/nightly", branch="main")

    with pytest.raises(_Stop):
        await ingestion._upsert_test_run(SimpleNamespace(execute=_execute), sentinel, "uploads/p/r/")

    assert label in [str(value) for value in statements[1].compile().params.values()]


# ── credentials are still removed ────────────────────────────────────────────


@pytest.mark.parametrize(
    "alphabet, length",
    [(_HEX, 40), (_HEX, 64), (_ALNUM, 40), (_ALNUM, 48), (_ALNUM + "-_", 43), (_ALNUM + "+/", 44)],
    ids=["hex-40", "hex-64", "base62-40", "base62-48", "base64url-43", "base64-44"],
)
def test_a_random_token_in_a_label_is_still_removed(alphabet, length):
    for _ in range(200):
        token = _pick(length, alphabet)
        for label in (token, f"nightly-{token}", f"deploy_{token}_prod", f"test_api[{token}]"):
            stored = scrub_run_label(label)
            assert token not in stored and REDACTED in stored, label
            assert display_names({"test_name": label})["test_name"] == stored


def test_the_words_around_a_token_are_kept():
    token = _pick(64, _HEX)

    assert _untagged(scrub_run_label(f"nightly-{token}")) == f"nightly-{REDACTED}"
    assert _untagged(scrub_run_label(f"release/{token}")) == f"release/{REDACTED}"
    assert scrub_run_label("nightly-" + "gh" + "p_" + _pick(36, _ALNUM)).startswith("nightly-")


def test_a_piece_of_forty_or_more_characters_with_a_digit_is_replaced_whatever_surrounds_it():
    """A bare 40-hex value (a commit SHA, or a hex key) is not told apart by shape; it stays replaced."""
    value = _pick(40, _HEX)
    assert any(char.isdigit() for char in value)

    assert _untagged(scrub_run_label(value)) == REDACTED
    assert _untagged(scrub_run_label(f"main-{value}")) == f"main-{REDACTED}"
    assert _untagged(scrub_run_label(f"{value}-1")) == f"{REDACTED}-1"
    # CamelCase letters alone are a name, however long. A digit in the same word, or no upper case at
    # all, and it is a possible key.
    word = "shouldReturnTheDiscountedPriceWhenTheCouponIsValidAndNotExpired"
    assert scrub_run_label(word) == word
    assert _untagged(scrub_run_label(word + "7")) == REDACTED
    assert _untagged(scrub_run_label(word.lower())) == REDACTED


@pytest.mark.parametrize(
    "label",
    [
        "nightly-20261210T101530Z-eu-west-1-regression",          # a compact timestamp: upper case with digits
        "payments-service-Build42-integration-tests-nightly",     # one mixed piece
    ],
)
def test_a_name_with_a_piece_that_mixes_upper_case_and_digits_is_still_replaced(label):
    """Known and deliberate: such a piece is what random base62 looks like, so the run is not read as a name."""
    assert _untagged(scrub_run_label(label)) == REDACTED


# ── only labels change ───────────────────────────────────────────────────────


def test_failure_text_and_stored_history_keep_the_stricter_rule():
    label = f"e2e-{_ids(1)[0].hex}-jenkins"

    assert token_pass(label) == REDACTED
    assert label_token_pass(label) == label


@pytest.mark.parametrize(
    "text",
    ["", "build-4711", ORDINARY[0], ORDINARY[2], "main-" + "0123456789abcdef" * 3, "a" * 39 + "/" + "b" * 41],
)
def test_the_label_pass_is_idempotent(text):
    once = label_token_pass(text)

    assert label_token_pass(once) == once
