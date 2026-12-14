"""Shared versioned URL-safe base64 JSON cursor codec."""

import base64
import binascii
import json
import re
from collections.abc import Mapping
from typing import cast

_B64_URLSAFE_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def encode_token(prefix: str, payload: Mapping[str, object]) -> str:
    """Encode `payload` as a `<prefix><unpadded-base64url(canonical-json)>` token."""
    raw = json.dumps(
        dict(payload),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{prefix}{body}"


def decode_token(prefix: str, token: str) -> dict[str, object] | None:
    """Decode a `<prefix>`-prefixed base64url JSON object token, or `None` if invalid."""
    if not token.startswith(prefix):
        return None
    body = token.removeprefix(prefix)
    if not body or not _B64_URLSAFE_RE.fullmatch(body):
        return None
    padded = body + ("=" * (-len(body) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed: object = json.loads(raw.decode("utf-8"))
    except binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return cast(dict[str, object], parsed)
