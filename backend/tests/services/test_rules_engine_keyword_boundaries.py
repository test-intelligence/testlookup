"""Short rule keywords match as words, not inside other words (issue 1099).

"oom" matched "room", "zoom" and "boom", so a failed assertion about a meeting
room was explained as "Container/process ran out of memory (OOMKilled)". Three
readers share the pattern table, so each is held to the same answer.
"""
from __future__ import annotations

import pytest

from app.agents.investigator.workflow import _infra_keyword_hits
from app.services.kind_evidence import match_error_shape
from app.services.rules_engine import _PATTERNS, _WHOLE_WORDS, _WORD_STARTS, RulesEngine


def _rule(text: str) -> str | None:
    shape = match_error_shape(text)
    return shape[0] if shape else None


#: text -> the rule that must win. Every one of these used to match ``pattern.oom`` or ``pattern.auth``.
INSIDE_A_WORD = [
    ("Expected room A but was room B", "pattern.assertion"),
    ("Meeting room not available: expected 3 rooms but got 2", "pattern.assertion"),
    ("Expected zoom level 5 but was 4", "pattern.assertion"),
    ("bloom filter returned a wrong answer", None),
    ("boom", None),
    ("order 14013 was not shipped", None),
    ("took 4035 ms", None),
]

#: The real thing keeps its rule.
STILL_MATCHES = [
    ("OOMKilled", "pattern.oom"),
    ("pod was OOMKilled by the kubelet", "pattern.oom"),
    ("oom-killer invoked", "pattern.oom"),
    ("Invoked oom_kill_process", "pattern.oom"),
    ("exit reason: OOM", "pattern.oom"),
    ("redis.exceptions.OOMError: command not allowed", "pattern.oom"),
    ("java.lang.OutOfMemoryError: out of memory", "pattern.oom"),
    ("requests.exceptions.SSLError: bad handshake", "pattern.tls"),
    ("javax.net.ssl.SSLHandshakeException", "pattern.tls"),
    ("OpenSSL SSL_connect: SSL_ERROR_SYSCALL", "pattern.tls"),
    ("remote error: TLSv1.2 alert", "pattern.tls"),
    ("mTLS required", "pattern.tls"),
    ("HTTP 401", "pattern.auth"),
    ("status=403", "pattern.auth"),
]


@pytest.mark.parametrize("text,rule", INSIDE_A_WORD + STILL_MATCHES)
def test_the_rule_an_error_text_matches(text, rule):
    assert _rule(text) == rule


@pytest.mark.parametrize("text,rule", INSIDE_A_WORD + STILL_MATCHES)
def test_the_rules_engine_gives_the_same_answer(text, rule):
    got = RulesEngine.classify_test(text)
    expected = next((c for rid, _kw, c, _s in _PATTERNS if rid == rule), "UNKNOWN")
    assert got["failure_category"] == expected
    assert ("ran out of memory" in got["root_cause_summary"]) == (rule == "pattern.oom")


@pytest.mark.parametrize("text,rule", INSIDE_A_WORD + STILL_MATCHES)
def test_the_investigator_gives_the_same_answer(text, rule):
    infra = {rid for rid, _kw, category, _s in _PATTERNS if category == "INFRASTRUCTURE"}
    matched, hits = _infra_keyword_hits([{"test_name": "t", "error_text": text}])
    assert (matched, [h["rule_id"] for h in hits]) == ((1, [rule]) if rule in infra else (0, []))


def test_every_very_short_keyword_declares_its_boundary():
    """A new three-letter keyword is inside some word; it has to say how it is bounded."""
    short = {kw for _rid, keywords, _c, _s in _PATTERNS for kw in keywords if len(kw) <= 3}
    assert short == _WHOLE_WORDS | _WORD_STARTS
