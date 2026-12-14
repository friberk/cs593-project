"""The exported OpenAPI document is the input of `mise run gen:client`.

The generated web client is committed, and `gen_client.py --check` compares it with a fresh
generation, so the export must be the same bytes every time and must not need an engine.
"""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from mage_engine.api import app as app_module
from mage_engine.api.config import AppConfig
from mage_engine.api.openapi import openapi_document, write_openapi


def test_openapi_document_is_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"

    write_openapi(first)
    write_openapi(second)

    assert first.read_bytes() == second.read_bytes()
    document = json.loads(first.read_text())
    assert first.read_text() == json.dumps(document, sort_keys=True)


def test_openapi_document_describes_the_api() -> None:
    operation = openapi_document()["paths"]["/api/health"]["get"]

    assert operation["operationId"] == "getHealth"


def test_the_openapi_document_has_no_git_labels_and_no_trees() -> None:
    schemas = openapi_document()["components"]["schemas"]

    assert "GitLabelsOut" not in schemas
    assert "TreeChangedPayload" not in schemas


def test_health_is_tagged_health() -> None:
    """Orval splits the client by tag: an untagged operation lands in `endpoints/default/`."""
    operation = openapi_document()["paths"]["/api/health"]["get"]

    assert operation["tags"] == ["health"]


def test_export_needs_no_running_engine(tmp_path: Path) -> None:
    """A fresh process, no MAGE_* settings and an empty home: nothing is started or written."""
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAGE_")}
    env["HOME"] = str(home)

    result = subprocess.run(
        [sys.executable, "-m", "mage_engine.api.openapi"],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert json.loads(result.stdout) == openapi_document()
    assert list(home.iterdir()) == []


def test_info_version_is_a_constant() -> None:
    """The version is in the header of every generated file, so a release must not move it."""
    assert openapi_document()["info"]["version"] == "0.1.0"


def test_the_document_carries_openapi_version(monkeypatch: pytest.MonkeyPatch) -> None:
    # FastAPI's own default is also 0.1.0: only a moved constant shows the app uses it.
    monkeypatch.setattr(app_module, "OPENAPI_VERSION", "9.9.9")

    assert openapi_document()["info"]["version"] == "9.9.9"


async def test_the_served_document_is_the_exported_one(
    make_client: Callable[..., httpx.AsyncClient], config: AppConfig
) -> None:
    """The web client is generated from the export; the engine must serve that same contract."""
    client = make_client(config, headers={"Authorization": f"Bearer {config.token}"})

    served = (await client.get("/api/openapi.json")).json()

    assert served == openapi_document()


def test_the_code_map_view_is_one_opaque_schema_with_a_version() -> None:
    """The engine checks only the envelope: one `CodeMapViewDocument` for both directions, whose
    only required property is `version` and which allows every other key."""
    schemas = openapi_document()["components"]["schemas"]

    assert [name for name in schemas if name.startswith("CodeMapViewDocument")] == [
        "CodeMapViewDocument"
    ]
    document = schemas["CodeMapViewDocument"]
    assert document["required"] == ["version"]
    assert document["additionalProperties"] is True
    assert document["properties"]["version"]["type"] == "integer"
    assert document["properties"]["version"]["minimum"] == 1


def test_the_trace_route_is_in_the_document() -> None:
    operation = openapi_document()["paths"]["/api/repositories/{repository_id}/model/trace"]["get"]

    assert operation["operationId"] == "getModelTrace"
    assert operation["tags"] == ["models"]
    parameters = {p["name"]: p for p in operation["parameters"]}
    assert set(parameters) == {"repository_id", "from", "direction"}
    assert parameters["from"]["schema"]["minLength"] == 1
    assert parameters["from"]["schema"]["maxLength"] == 1024
    assert parameters["direction"]["schema"]["enum"] == ["down", "up"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TraceOut"
    }
