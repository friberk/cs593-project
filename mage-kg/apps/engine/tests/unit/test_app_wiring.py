import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from mage_core.testing.health import FakeHealthProbe
from mage_engine.api.app import create_app
from mage_engine.api.config import AppConfig


def test_create_app_serves_the_given_probes(config: AppConfig) -> None:
    probe_a = FakeHealthProbe("a")

    app = create_app(config, [probe_a])

    assert app.state.probes == [probe_a]


def test_every_route_except_the_spa_fallback_is_under_api(
    config: AppConfig, tmp_path: Path
) -> None:
    """The token check guards `/api`; a route elsewhere would silently skip it.

    Public API only: the documented paths (every included router shows up there) plus the
    routes registered directly on the app. An undocumented router included off `/api` would
    escape this check, so API routers must stay in the schema.
    """
    app = create_app(replace(config, web_dist=tmp_path), [])

    paths = [*app.openapi()["paths"], *(getattr(route, "path", "") for route in app.routes)]

    outside_api = {p for p in paths if p and p != "/api" and not p.startswith("/api/")}
    assert outside_api == {"/{path:path}"}


# The web client is generated from these: an operation id or a tag that moves renames a generated
# function or file, so the full set is pinned.
STABLE_OPERATIONS = {
    ("get", "/api/health"): ("getHealth", "health"),
    ("get", "/api/repositories"): ("listRepositories", "repositories"),
    ("post", "/api/repositories"): ("addRepository", "repositories"),
    ("get", "/api/repositories/{repository_id}"): ("getRepository", "repositories"),
    ("delete", "/api/repositories/{repository_id}"): ("removeRepository", "repositories"),
    ("get", "/api/repositories/{repository_id}/code-map-view"): ("getCodeMapView", "repositories"),
    ("put", "/api/repositories/{repository_id}/code-map-view"): ("saveCodeMapView", "repositories"),
    ("post", "/api/repositories/{repository_id}/index"): ("indexRepository", "codemap"),
    ("get", "/api/repositories/{repository_id}/code-map"): ("getCodeMap", "codemap"),
    ("get", "/api/repositories/{repository_id}/code-node"): ("getCodeNode", "codemap"),
    ("get", "/api/repositories/{repository_id}/code-search"): ("searchCodeNodes", "codemap"),
    ("get", "/api/repositories/{repository_id}/code-excerpt"): ("getCodeExcerpt", "codemap"),
    ("post", "/api/repositories/{repository_id}/derive"): ("startDerive", "models"),
    ("get", "/api/repositories/{repository_id}/model"): ("getModel", "models"),
    ("get", "/api/repositories/{repository_id}/model/views"): ("listModelViews", "models"),
    ("get", "/api/repositories/{repository_id}/model/view"): ("getModelView", "models"),
    ("get", "/api/repositories/{repository_id}/model/trace"): ("getModelTrace", "models"),
    ("get", "/api/runs"): ("listRuns", "runs"),
    ("post", "/api/runs/{run_id}/cancel"): ("cancelRun", "runs"),
    ("get", "/api/browse"): ("browseDirectories", "browse"),
    ("get", "/api/events"): ("streamEvents", "events"),
}


def test_openapi_has_the_stable_operation_ids(config: AppConfig) -> None:
    document = create_app(config, []).openapi()

    operations = {
        (method, path): (operation["operationId"], *operation["tags"])
        for path, item in document["paths"].items()
        for method, operation in item.items()
    }

    assert operations == STABLE_OPERATIONS


def test_stream_events_carries_run_event_out(config: AppConfig) -> None:
    """The client skips the stream's operation but needs its event types: the frames' `data`
    must reference `RunEventOut`, and that union every event member."""
    document = create_app(config, []).openapi()
    stream = document["paths"]["/api/events"]["get"]["responses"]["200"]["content"]

    data = stream["text/event-stream"]["itemSchema"]["properties"]["data"]

    assert data["contentSchema"] == {"$ref": "#/components/schemas/RunEventOut"}
    members = document["components"]["schemas"]["RunEventOut"]["oneOf"]
    assert len(members) == 11


def test_problem_reaches_the_openapi_components(config: AppConfig) -> None:
    problem = create_app(config, []).openapi()["components"]["schemas"]["Problem"]

    assert sorted(problem["required"]) == ["detail", "status", "title", "type"]
    extensions = ("repository_id", "run_id", "errors")
    for name in ("instance", *extensions):
        # optional, and never null: an absent extension is left out of the answer
        assert name in problem["properties"]
        assert "null" not in str(problem["properties"][name])


def test_no_deprecated_alias_remains(config: AppConfig) -> None:
    """The transition aliases are gone from the contract, and nothing is marked deprecated."""
    document = create_app(config, []).openapi()
    schemas = document["components"]["schemas"]

    def properties(schema: str) -> dict[str, Any]:
        found: dict[str, Any] = schemas[schema]["properties"]
        return found

    def const_of(schema: str, name: str) -> str:
        found: str = properties(schema)[name]["const"]
        return found

    def enum_of(schema: str, name: str) -> list[str]:
        found: list[str] = properties(schema)[name]["enum"]
        return found

    assert "/api/repositories/{repository_id}/sync" not in document["paths"]
    assert {"SnapshotOut", "SkippedEntryOut"}.isdisjoint(schemas)
    assert "snapshot" not in properties("RepositoryOut")
    assert "snapshot_id" not in properties("RunOut")
    assert "snapshot_id" not in properties("RunFinishedPayload")
    assert "roots" not in properties("DirectoryListingOut")
    assert "toplevel" not in properties("Problem")
    assert const_of("RunOut", "kind") == "derive"  # no `sync`, no `scan`
    assert const_of("RunQueuedPayload", "kind") == "derive"
    assert "tree_id" not in properties("RunOut")
    assert "tree_id" not in properties("RunFinishedPayload")
    assert {"TreeChangedPayload", "ScanErrorOut", "SkipCountsOut"}.isdisjoint(schemas)
    assert enum_of("RunOut", "trigger") == ["added", "manual"]  # not nullable any more
    assert "trigger" in schemas["RunOut"]["required"]
    assert "until" in properties("RunOut")
    assert "include_views" in properties("RunOut")
    assert "StartDerive" in schemas
    assert "deprecated" not in json.dumps(document).lower()
