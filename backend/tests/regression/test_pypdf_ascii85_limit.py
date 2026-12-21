"""Exercise the pypdf resource limit with tiny synthetic streams."""
from base64 import a85encode
from dataclasses import replace

import pytest
from pypdf import filters
from pypdf.errors import LimitReachedError


@pytest.mark.parametrize("raw", [b"testlookup", b"abcdefgh"])
def test_ascii85_obeys_configured_output_limit(monkeypatch, raw):
    # Keep the input harmless: reduce the limit to exercise the exact boundary
    # without allocating a large stream or constructing a malicious document.
    config = filters.get_configuration()
    monkeypatch.setattr(filters, "get_configuration", lambda: replace(
        config, ascii85_maximum_output_length=len(raw),
    ))
    encoded = a85encode(raw, adobe=True)
    assert filters.ASCII85Decode.decode(encoded) == raw
    monkeypatch.setattr(filters, "get_configuration", lambda: replace(
        config, ascii85_maximum_output_length=len(raw) - 1,
    ))
    with pytest.raises(LimitReachedError):
        filters.ASCII85Decode.decode(encoded)
