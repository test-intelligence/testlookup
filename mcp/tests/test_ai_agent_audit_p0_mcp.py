"""Regression tests for AI Agent Audit P0 MCP issue #1036 (mcp/find_api.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import find_api  # noqa: E402


@pytest.mark.parametrize(
    "given,candidate,expected",
    [
        ("https://app.example.com", "https://api.example.com", True),
        ("https://app.example.com", "https://app.example.com:8443", True),
        ("https://app.example.com", "https://evil-attacker.net", False),
        ("https://app.example.com", "https://169.254.169.254", False),
        ("http://127.0.0.1:3000", "http://127.0.0.1:8000", True),
        ("http://127.0.0.1:3000", "http://localhost:8000", True),
        ("http://127.0.0.1:3000", "https://169.254.169.254", False),
        ("http://127.0.0.1:3000", "https://api.example.com", True),
    ],
)
def test_find_api_allowed_blocks_cross_site_and_metadata(given, candidate, expected):
    assert find_api.allowed(httpx.URL(given), httpx.URL(candidate)) is expected
