"""Status 200 does not prove that a provider's API answered (``http_client.json_body``)."""
from __future__ import annotations

import httpx
import pytest

from app.core.http_client import json_body


@pytest.mark.parametrize(("answer", "shape", "read"), [
    (httpx.Response(200, json={"id": 7}), dict, {"id": 7}),
    (httpx.Response(200, json=[1, 2]), list, [1, 2]),
    (httpx.Response(204), dict, {}),
    (httpx.Response(200), list, []),
    (httpx.Response(200, text="<html>Sign in</html>"), dict, None),
    (httpx.Response(200, content=b"\xff\xfe\x00{"), dict, None),
    (httpx.Response(200, json={"message": "moved"}), list, None),
    (httpx.Response(200, json=["moved"]), dict, None),
    (httpx.Response(200, text="null"), dict, None),
], ids=["an object", "a list", "no content", "an empty body", "a sign-in page", "bytes that are no text",
        "an object for a list", "a list for an object", "null"])
def test_an_answer_is_read_only_when_it_is_the_json_that_was_asked_for(answer, shape, read):
    assert json_body(answer, shape) == read
