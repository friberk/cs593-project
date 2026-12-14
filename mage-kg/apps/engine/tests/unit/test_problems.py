"""Domain errors answer as RFC 9457 problem details (`application/problem+json`)."""

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest
from mage_core.browse import DirectoryUnreadable, NotADirectory, PathNotFound
from mage_core.errors import DomainError
from mage_core.index.model import VersionLabel
from mage_core.repositories import (
    FolderNotAllowed,
    Repository,
    RepositoryAlreadyAdded,
    RepositoryNotFound,
    RepositoryNotIndexed,
)
from mage_core.runs import RunAlreadyActive, RunNotCancellable, RunNotFound, RunStatus
from mage_core.sysml import ViewNotRendered
from mage_core.testing.app import FakeApp
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.usecases.codemap import IndexSuperseded, NodeNotFound
from mage_core.usecases.derive import DeriveBaselineUnavailable, DeriveRequestInvalid
from mage_core.usecases.trace import TraceNotFound
from mage_core.usecases.views import ModelNotPublished
from mage_core.viewstate import CodeMapViewTooLarge
from mage_engine.api.app import create_app
from mage_engine.api.config import AppConfig
from mage_engine.api.problems import InternalErrorMiddleware
from starlette.types import Message, Receive, Scope, Send

MakeClient = Callable[..., httpx.AsyncClient]
PROBLEM_JSON = "application/problem+json"

# The plan's Problems table, row by row: the error, then the answer it must give.
PROBLEMS: list[tuple[DomainError, int, str, str, str, dict[str, str]]] = [
    (
        DirectoryUnreadable("/work/private"),
        403,
        "directory-unreadable",
        "MAGE cannot read this folder",
        "MAGE cannot read /work/private.",
        {},
    ),
    (
        PathNotFound("/work/missing"),
        404,
        "path-not-found",
        "No such folder",
        "There is no folder at /work/missing.",
        {},
    ),
    (
        NotADirectory("/work/notes.txt"),
        422,
        "not-a-directory",
        "Not a folder",
        "/work/notes.txt is not a folder.",
        {},
    ),
    (
        FolderNotAllowed("/", "filesystem-root"),
        422,
        "folder-not-allowed",
        "MAGE cannot add this folder",
        "/ is the filesystem root.",
        {},
    ),
    (
        FolderNotAllowed("/data/mage", "own-folder"),
        422,
        "folder-not-allowed",
        "MAGE cannot add this folder",
        "/data/mage is MAGE's own data folder.",
        {},
    ),
    (
        FolderNotAllowed("/data/mage/logs", "inside-own-folder"),
        422,
        "folder-not-allowed",
        "MAGE cannot add this folder",
        "/data/mage/logs is inside MAGE's own data folder.",
        {},
    ),
    (
        RepositoryAlreadyAdded("repo_alpha", "/work/alpha"),
        409,
        "repository-already-added",
        "Already added",
        "/work/alpha is already added.",
        {"repository_id": "repo_alpha"},
    ),
    (
        RepositoryNotFound("repo_missing"),
        404,
        "repository-not-found",
        "Repository not found",
        "There is no repository repo_missing.",
        {},
    ),
    (
        RunNotFound("run_missing"),
        404,
        "run-not-found",
        "Run not found",
        "There is no run run_missing.",
        {},
    ),
    (
        RunAlreadyActive("repo_alpha", "run_active"),
        409,
        "run-already-active",
        "A run is already active",
        "Run run_active of repository repo_alpha is still active.",
        {"run_id": "run_active"},
    ),
    (
        RunNotCancellable("run_done", RunStatus.FAILED),
        409,
        "run-not-cancellable",
        "The run has already finished",
        "Run run_done has already finished (failed).",
        {},
    ),
    (
        RepositoryNotIndexed("repo_alpha"),
        409,
        "repository-not-indexed",
        "This repository is not indexed yet",
        "Repository repo_alpha has no index yet.",
        {},
    ),
    (
        IndexSuperseded("repo_alpha", VersionLabel("v1"), VersionLabel("v2")),
        409,
        "index-superseded",
        "This version is no longer current",
        "Version v1 of repository repo_alpha is superseded by v2.",
        {"current": "v2"},
    ),
    (
        NodeNotFound("repo_alpha", "app_pay", "unknown"),
        404,
        "node-not-found",
        "No such node",
        "app_pay is not in repo_alpha.",
        {},
    ),
    (
        NodeNotFound("repo_alpha", "requests", "no-source"),
        404,
        "node-not-found",
        "No such node",
        "requests has no source in repo_alpha.",
        {},
    ),
    (
        ModelNotPublished("repo_alpha"),
        404,
        "model-not-published",
        "No model is published yet",
        "Repository repo_alpha has no published model yet.",
        {},
    ),
    (
        ViewNotRendered("BookshopViews::tree", "no view named BookshopViews::tree"),
        404,
        "view-not-found",
        "No such view",
        "The published model has no view BookshopViews::tree.",
        {},
    ),
    (
        TraceNotFound("repo_alpha", "services/billing.py#issue_invoice"),
        404,
        "trace-not-found",
        "No such node in the trace",
        "The published trace has no node services/billing.py#issue_invoice.",
        {},
    ),
    (
        CodeMapViewTooLarge("repo_alpha", 1_048_577),
        413,
        "view-too-large",
        "This view is too large to save",
        "The code map view of repo_alpha is 1048577 bytes, over the 1 MiB limit.",
        {},
    ),
    (
        DeriveRequestInvalid(
            "parts-with-full",
            "parts may only be specified when scope is 'drifted'.",
        ),
        422,
        "derive-request-invalid",
        "Invalid derivation request",
        "parts may only be specified when scope is 'drifted'.",
        {},
    ),
    (
        DeriveBaselineUnavailable("repo_alpha"),
        409,
        "derive-baseline-unavailable",
        "No eligible derivation baseline",
        "Repository repo_alpha has no eligible full semantic baseline "
        "(workflow revision 25 or newer); run a full derivation first.",
        {},
    ),
]


@pytest.fixture
async def raising_client(
    config: AppConfig,
) -> AsyncIterator[Callable[[Exception], httpx.AsyncClient]]:
    """Clients of an app with one extra route, `GET /api/raise`, that raises the given error."""
    clients: list[httpx.AsyncClient] = []

    def make(error: Exception) -> httpx.AsyncClient:
        app = create_app(config, [])

        async def raise_it() -> None:
            raise error

        app.add_api_route("/api/raise", raise_it)
        clients.append(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=f"http://127.0.0.1:{config.port}",
                headers={"Authorization": f"Bearer {config.token}"},
            )
        )
        return clients[-1]

    yield make
    for client in clients:
        await client.aclose()


@pytest.mark.parametrize(
    ("error", "status", "slug", "title", "detail", "extensions"),
    PROBLEMS,
    ids=[f"{index}-{type(row[0]).__name__}" for index, row in enumerate(PROBLEMS)],
)
async def test_domain_errors_map_to_problem_json(
    raising_client: Callable[[Exception], httpx.AsyncClient],
    error: DomainError,
    status: int,
    slug: str,
    title: str,
    detail: str,
    extensions: dict[str, str],
) -> None:
    response = await raising_client(error).get("/api/raise")

    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json() == {
        "type": f"urn:magetk:problem:{slug}",
        "title": title,
        "status": status,
        "detail": detail,
        "instance": "/api/raise",
        **extensions,
    }


async def test_request_validation_is_a_problem(make_client: MakeClient, config: AppConfig) -> None:
    client = make_client(config, headers={"Authorization": f"Bearer {config.token}"})

    response = await client.post("/api/repositories", json={"name": "alpha"})

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json() == {
        "type": "urn:magetk:problem:validation-error",
        "title": "Invalid request",
        "status": 422,
        "detail": "body.path: Field required.",
        "instance": "/api/repositories",
        "errors": [{"loc": "body.path", "msg": "Field required", "type": "missing"}],
    }


# The error statuses each operation can answer; every one is documented as a `Problem`.
ERROR_STATUSES = {
    "listRepositories": set[str](),
    "addRepository": {"403", "404", "409", "422"},
    "getRepository": {"404", "422"},
    "removeRepository": {"404", "422"},
    "indexRepository": {"404", "422"},
    "listRuns": {"422"},
    "cancelRun": {"404", "409", "422"},
    "browseDirectories": {"403", "404", "422"},
    "streamEvents": {"422"},
    "getCodeMap": {"404", "409", "422"},
    "getCodeNode": {"404", "409", "422"},
    "searchCodeNodes": {"404", "409", "422"},
    "getCodeExcerpt": {"404", "409", "422"},
    "getCodeMapView": {"404", "422"},
    "saveCodeMapView": {"404", "413", "422"},
    "checkConformance": {"404", "422"},
    "startDerive": {"404", "409", "422"},
}


def _operations(config: AppConfig) -> dict[str, dict[str, Any]]:
    document = create_app(config, []).openapi()
    return {
        operation["operationId"]: operation
        for item in document["paths"].values()
        for operation in item.values()
    }


def test_every_route_lists_the_problems_it_can_answer(config: AppConfig) -> None:
    operations = _operations(config)

    documented = {
        operation_id: {status for status in operations[operation_id]["responses"] if status >= "4"}
        for operation_id in ERROR_STATUSES
    }

    assert documented == ERROR_STATUSES


def test_add_repository_documents_an_unreadable_folder(config: AppConfig) -> None:
    """Resolving the path can be refused by the operating system (a macOS privacy denial)."""
    responses = _operations(config)["addRepository"]["responses"]

    assert "MAGE cannot read this folder" in responses["403"]["description"]


def test_error_responses_are_problem_json_only(config: AppConfig) -> None:
    """Only `application/problem+json`: the generated client's error mocks take their content
    type from here. Health's 503 is its report, not a problem."""
    for operation_id, operation in _operations(config).items():
        for status, response in operation["responses"].items():
            if status < "4" or operation_id == "getHealth":
                continue
            assert response["content"] == {
                PROBLEM_JSON: {"schema": {"$ref": "#/components/schemas/Problem"}}
            }, (operation_id, status)
    components = create_app(config, []).openapi()["components"]["schemas"]
    assert "HTTPValidationError" not in components


SECRET = "the-token-is-hunter2"


class BrokenRepositoryStore(FakeRepositoryStore):
    """A store whose listing fails in a way no handler knows, with a secret in its message."""

    async def list_all(self) -> list[Repository]:
        raise RuntimeError(f"cannot list: {SECRET}")


@pytest.fixture
def broken_client(make_client: MakeClient, config: AppConfig, world: FakeApp) -> httpx.AsyncClient:
    return make_client(
        config,
        headers={"Authorization": f"Bearer {config.token}", "Origin": "tauri://localhost"},
        ports=replace(world.ports, repositories=BrokenRepositoryStore()),
    )


async def test_an_unexpected_error_answers_a_500_internal_error_problem(
    broken_client: httpx.AsyncClient,
) -> None:
    response = await broken_client.get("/api/repositories")

    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json() == {
        "type": "urn:magetk:problem:internal-error",
        "title": "Something went wrong in the engine",
        "status": 500,
        "detail": "The engine failed with RuntimeError.",
        "instance": "/api/repositories",
    }
    assert SECRET not in response.text  # the class only, never the message
    # inside CORS, so the desktop window can read it like every other problem
    assert response.headers["access-control-allow-origin"] == "tauri://localhost"


async def test_an_unexpected_error_is_logged_at_error_with_its_traceback(
    broken_client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="mage_engine.api.problems"):
        await broken_client.get("/api/repositories")

    (record,) = [r for r in caplog.records if r.name == "mage_engine.api.problems"]
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None
    assert record.exc_info[0] is RuntimeError
    assert "/api/repositories" in record.getMessage()


async def test_an_error_after_the_response_started_is_left_to_the_server() -> None:
    """A stream that fails midway cannot be answered again: the error goes on to the server,
    and nothing more is sent."""

    async def streams_then_fails(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("the stream broke")

    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    middleware = InternalErrorMiddleware(streams_then_fails)
    scope: Scope = {"type": "http", "method": "GET", "path": "/api/events", "headers": []}

    with pytest.raises(RuntimeError, match="the stream broke"):
        await middleware(scope, receive, send)

    assert [message["type"] for message in sent] == ["http.response.start"]
