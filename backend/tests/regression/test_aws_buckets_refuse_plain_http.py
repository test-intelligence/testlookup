"""The AWS reference Terraform makes both buckets refuse requests without TLS.

``infra/aws/terraform/modules/data`` created the telemetry and knowledge
buckets encrypted at rest and closed to the public, but with no bucket policy.
S3 also answers plain HTTP, so a client configured with an ``http://``
endpoint would have sent test evidence and documents unencrypted and S3 would
have accepted them. A deny-only bucket policy now refuses every request where
``aws:SecureTransport`` is false, on every bucket the module creates.

Read as text: no Terraform binary is needed, and the checks are the ones a
reviewer would make.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.regression

MODULE = Path(__file__).resolve().parents[3] / "infra" / "aws" / "terraform" / "modules" / "data" / "main.tf"


def _block(text: str, header: str) -> str:
    start = text.index(header)
    depth = 0
    for index in range(text.index("{", start), len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return text[start:index + 1]
    raise AssertionError(f"unterminated block: {header}")


@pytest.fixture(scope="module")
def module() -> str:
    return MODULE.read_text(encoding="utf-8")


def test_the_policy_document_denies_every_action_without_tls(module):
    document = _block(module, 'data "aws_iam_policy_document" "bucket_tls_only"')
    assert re.search(r'effect\s*=\s*"Deny"', document)
    assert re.search(r'actions\s*=\s*\["s3:\*"\]', document)
    assert re.search(r'variable\s*=\s*"aws:SecureTransport"', document)
    assert re.search(r'values\s*=\s*\["false"\]', document)
    assert re.search(r'test\s*=\s*"Bool"', document)
    assert "Allow" not in document, "the statement grants nothing"


def test_it_covers_the_bucket_and_everything_in_it(module):
    document = _block(module, 'data "aws_iam_policy_document" "bucket_tls_only"')
    assert "each.value.arn," in document and '"${each.value.arn}/*"' in document


def test_it_applies_to_every_principal(module):
    document = _block(module, 'data "aws_iam_policy_document" "bucket_tls_only"')
    principals = _block(document, "principals")
    assert re.search(r'type\s*=\s*"\*"', principals) and re.search(r'identifiers\s*=\s*\["\*"\]', principals)


def test_every_bucket_the_module_creates_gets_the_policy(module):
    document = _block(module, 'data "aws_iam_policy_document" "bucket_tls_only"')
    policy = _block(module, 'resource "aws_s3_bucket_policy" "tls_only"')
    for block in (document, policy):
        assert re.search(r"for_each\s*=\s*aws_s3_bucket\.this\b", block)
    assert "data.aws_iam_policy_document.bucket_tls_only[each.key].json" in policy
    assert re.search(r"bucket\s*=\s*each\.value\.id", policy)
    assert module.count('resource "aws_s3_bucket" ') == 1, "a second bucket resource would need the policy too"


def test_the_policy_waits_for_the_public_access_block(module):
    policy = _block(module, 'resource "aws_s3_bucket_policy" "tls_only"')
    assert "depends_on = [aws_s3_bucket_public_access_block.this]" in policy
