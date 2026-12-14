"""The engine's OpenAPI document, exported without starting an engine.

`scripts/web/gen_client.py` turns it into the web client (`mise run gen:client`).
`python -m mage_engine.api.openapi` prints it on stdout, compact and with sorted keys, so two
exports of the same API are the same bytes. Formatting is the client pipeline's job.
"""

import json
import sys
from pathlib import Path
from typing import Any

from mage_engine.api.app import OPENAPI_VERSION, create_app
from mage_engine.api.config import AppConfig

__all__ = ["OPENAPI_VERSION", "openapi_document", "write_openapi"]

# Nothing here is served or checked: the app is only asked to describe itself.
_PLACEHOLDER_CONFIG = AppConfig(
    port=1,
    token="x" * 43,
    allowed_origins=(),
    web_dist=None,
)


def openapi_document() -> dict[str, Any]:
    """The document `/api/openapi.json` serves (`OPENAPI_VERSION`, problems as
    `application/problem+json` only)."""
    # No lifespan and no ports, so no data folder, database or job runner is opened.
    return create_app(_PLACEHOLDER_CONFIG, []).openapi()


def _render() -> str:
    return json.dumps(openapi_document(), sort_keys=True)


def write_openapi(path: Path) -> None:
    path.write_text(_render(), encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.write(_render())
