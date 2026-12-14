"""Unit tests for the shared versioned base64url cursor codec."""

from __future__ import annotations

import base64
import json

from mage_core.cursors import decode_token, encode_token


def test_encode_and_decode_token_round_trips_mapping() -> None:
    payload = {
        "repository": "repo-1",
        "offset": 42,
        "label": "café",
        "optional": None,
    }
    token = encode_token("c1.", payload)

    assert token.startswith("c1.")
    assert "=" not in token
    assert decode_token("c1.", token) == payload


def test_encode_token_is_canonical_across_key_order_and_uses_compact_utf8_json() -> None:
    token_a = encode_token("v1.", {"b": 2, "a": "π"})
    token_b = encode_token("v1.", {"a": "π", "b": 2})

    assert token_a == token_b
    body = token_a.removeprefix("v1.")
    padded = body + ("=" * (-len(body) % 4))
    raw_json = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    assert raw_json == '{"a":"π","b":2}'


def test_decode_token_rejects_malformed_or_non_dict_tokens() -> None:
    def _encode_raw(raw: bytes) -> str:
        return "c1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    assert decode_token("c1.", "") is None
    assert decode_token("c1.", "c1.") is None
    assert decode_token("c1.", "c2.e30") is None
    assert decode_token("c1.", "e30") is None
    # Padded base64url or non-urlsafe characters must fail strict charset check.
    assert decode_token("c1.", "c1.e30=") is None
    assert decode_token("c1.", "c1.abc+def") is None
    assert decode_token("c1.", "c1.abc/def") is None
    assert decode_token("c1.", "c1.not!valid") is None
    assert decode_token("c1.", "c1.e30\n") is None
    # Base64 length mod 4 == 1 is invalid base64.
    assert decode_token("c1.", "c1.a") is None
    # Invalid UTF-8.
    assert decode_token("c1.", _encode_raw(b"\xff\xfe")) is None
    # Invalid JSON.
    assert decode_token("c1.", _encode_raw(b"{not-json")) is None
    # Valid JSON but not a JSON object.
    for value in ([1, 2], "text", 123, True, None):
        assert decode_token("c1.", _encode_raw(json.dumps(value).encode("utf-8"))) is None
