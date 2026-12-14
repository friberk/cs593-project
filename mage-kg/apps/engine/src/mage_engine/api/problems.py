"""Domain errors as RFC 9457 problem details: `application/problem+json`, `type`
`urn:magetk:problem:<slug>`.

`PROBLEMS` is the plan's Problems table. `install_problem_handlers` answers each of its errors, and
request validation, as a `Problem`; `InternalErrorMiddleware` answers any other exception as
`internal-error`. Routes list what they can answer with `problem_responses`, and
`problem_json_only` makes the OpenAPI document show those answers as `application/problem+json`
alone.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypedDict

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mage_core.browse import DirectoryUnreadable, NotADirectory, PathNotFound
from mage_core.errors import DomainError
from mage_core.repositories import (
    FolderNotAllowed,
    FolderNotAllowedReason,
    RepositoryAlreadyAdded,
    RepositoryNotFound,
    RepositoryNotIndexed,
)
from mage_core.runs import RunAlreadyActive, RunNotCancellable, RunNotFound
from mage_core.sysml import ViewNotRendered
from mage_core.usecases.codemap import IndexSuperseded, NodeNotFound
from mage_core.usecases.derive import DeriveBaselineUnavailable, DeriveRequestInvalid
from mage_core.usecases.trace import TraceNotFound
from mage_core.usecases.views import ModelNotPublished
from mage_core.viewstate import CODE_MAP_VIEW_MAX_BYTES, CodeMapViewTooLarge
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mage_engine.api.schemas import Problem

logger = logging.getLogger(__name__)

PROBLEM_JSON = "application/problem+json"
_TYPE_PREFIX = "urn:magetk:problem:"


@dataclass(frozen=True)
class ProblemKind:
    status: int
    slug: str
    title: str


PROBLEMS: Mapping[type[DomainError], ProblemKind] = {
    DirectoryUnreadable: ProblemKind(403, "directory-unreadable", "MAGE cannot read this folder"),
    PathNotFound: ProblemKind(404, "path-not-found", "No such folder"),
    NotADirectory: ProblemKind(422, "not-a-directory", "Not a folder"),
    FolderNotAllowed: ProblemKind(422, "folder-not-allowed", "MAGE cannot add this folder"),
    RepositoryAlreadyAdded: ProblemKind(409, "repository-already-added", "Already added"),
    RepositoryNotFound: ProblemKind(404, "repository-not-found", "Repository not found"),
    RunNotFound: ProblemKind(404, "run-not-found", "Run not found"),
    RunAlreadyActive: ProblemKind(409, "run-already-active", "A run is already active"),
    RunNotCancellable: ProblemKind(409, "run-not-cancellable", "The run has already finished"),
    RepositoryNotIndexed: ProblemKind(
        409, "repository-not-indexed", "This repository is not indexed yet"
    ),
    IndexSuperseded: ProblemKind(409, "index-superseded", "This version is no longer current"),
    NodeNotFound: ProblemKind(404, "node-not-found", "No such node"),
    ModelNotPublished: ProblemKind(404, "model-not-published", "No model is published yet"),
    ViewNotRendered: ProblemKind(404, "view-not-found", "No such view"),
    TraceNotFound: ProblemKind(404, "trace-not-found", "No such node in the trace"),
    CodeMapViewTooLarge: ProblemKind(413, "view-too-large", "This view is too large to save"),
    DeriveRequestInvalid: ProblemKind(422, "derive-request-invalid", "Invalid derivation request"),
    DeriveBaselineUnavailable: ProblemKind(
        409, "derive-baseline-unavailable", "No eligible derivation baseline"
    ),
}
_NOT_ALLOWED: Mapping[FolderNotAllowedReason, str] = {
    "filesystem-root": "{path} is the filesystem root.",
    "own-folder": "{path} is MAGE's own data folder.",
    "inside-own-folder": "{path} is inside MAGE's own data folder.",
}
VALIDATION = ProblemKind(422, "validation-error", "Invalid request")
INTERNAL_ERROR = ProblemKind(500, "internal-error", "Something went wrong in the engine")
"""Any exception no handler takes. Not declared on routes: the OpenAPI document leaves it out."""


class _Extensions(TypedDict, total=False):
    repository_id: str
    run_id: str
    current: str


def problem_responses(
    *errors: type[DomainError], validation: bool = True
) -> dict[int | str, dict[str, Any]]:
    """The `responses=` of a route that can raise `errors`: a `Problem` for each status they
    answer (and 422 for request validation, unless the route takes no input)."""
    kinds = [PROBLEMS[error] for error in errors] + ([VALIDATION] if validation else [])
    responses: dict[int | str, dict[str, Any]] = {}
    for status in sorted({kind.status for kind in kinds}):
        titles = sorted({kind.title for kind in kinds if kind.status == status})
        responses[status] = {
            "model": Problem,
            "description": "; ".join(titles),
            "content": {PROBLEM_JSON: {}},
        }
    return responses


def problem_json_only(document: dict[str, Any]) -> dict[str, Any]:
    """Every response whose schema is `Problem` gets `application/problem+json` as its only
    content (FastAPI also lists the route's own media type there)."""
    for item in document.get("paths", {}).values():
        for operation in item.values():
            for response in operation.get("responses", {}).values():
                schemas = [media.get("schema") for media in response.get("content", {}).values()]
                problem = next(
                    (s for s in schemas if s and s.get("$ref", "").endswith("/Problem")), None
                )
                if problem is not None:
                    response["content"] = {PROBLEM_JSON: {"schema": problem}}
    return document


def install_problem_handlers(app: FastAPI) -> None:
    for error_type in PROBLEMS:
        app.add_exception_handler(error_type, _domain_error)
    app.add_exception_handler(RequestValidationError, _validation_error)


async def _domain_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, DomainError)
    kind = PROBLEMS[type(error)]
    return _answer(
        Problem(
            type=_TYPE_PREFIX + kind.slug,
            title=kind.title,
            status=kind.status,
            detail=_detail(error),
            instance=request.url.path,
            **_extensions(error),
        )
    )


async def _validation_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    issues = [
        {
            "loc": ".".join(str(part) for part in issue["loc"]),
            "msg": str(issue["msg"]),
            "type": str(issue["type"]),
        }
        for issue in error.errors()
    ]
    first = issues[0]
    return _answer(
        Problem(
            type=_TYPE_PREFIX + VALIDATION.slug,
            title=VALIDATION.title,
            status=VALIDATION.status,
            detail=f"{first['loc']}: {first['msg']}.",
            instance=request.url.path,
            errors=issues,
        )
    )


class InternalErrorMiddleware:
    """Answers an exception that no handler took as a 500 `internal-error` problem whose detail
    names only the exception's class, and logs it at ERROR with its traceback.

    It is the innermost middleware, so its answer passes through CORS and a cross-origin client
    (the desktop window) can read it. Starlette's own handler for `Exception` sits outside every
    middleware, and re-raises to the server, which would log the error a second time.

    An error after the response started (a stream that breaks midway) cannot be answered again:
    it goes on to the server.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = False

        async def watching(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self._app(scope, receive, watching)
        except Exception as error:
            if started:
                raise
            logger.error("%s %s failed", scope["method"], scope["path"], exc_info=error)
            answer = _answer(
                Problem(
                    type=_TYPE_PREFIX + INTERNAL_ERROR.slug,
                    title=INTERNAL_ERROR.title,
                    status=INTERNAL_ERROR.status,
                    detail=f"The engine failed with {type(error).__name__}.",
                    instance=scope["path"],
                )
            )
            await answer(scope, receive, send)


def _answer(problem: Problem) -> JSONResponse:
    return JSONResponse(
        problem.model_dump(mode="json", exclude_none=True),
        status_code=problem.status,
        media_type=PROBLEM_JSON,
    )


def _detail(error: DomainError) -> str:
    """One plain sentence naming the path or id."""
    match error:
        case DirectoryUnreadable(path=path):
            return f"MAGE cannot read {path}."
        case PathNotFound(path=path):
            return f"There is no folder at {path}."
        case NotADirectory(path=path):
            return f"{path} is not a folder."
        case FolderNotAllowed(path=path, reason=reason):
            return _NOT_ALLOWED[reason].format(path=path)
        case RepositoryAlreadyAdded(path=path):
            return f"{path} is already added."
        case RepositoryNotFound(repository_id=repository_id):
            return f"There is no repository {repository_id}."
        case RunNotFound(run_id=run_id):
            return f"There is no run {run_id}."
        case RunAlreadyActive(repository_id=repository_id, run_id=run_id):
            return f"Run {run_id} of repository {repository_id} is still active."
        case RunNotCancellable(run_id=run_id, status=status):
            return f"Run {run_id} has already finished ({status})."
        case RepositoryNotIndexed(repository_id=repository_id):
            return f"Repository {repository_id} has no index yet."
        case IndexSuperseded(repository_id=repository_id, asked=asked, current=current):
            return f"Version {asked} of repository {repository_id} is superseded by {current}."
        case NodeNotFound(repository_id=repository_id, node_id=node_id, reason="no-source"):
            return f"{node_id} has no source in {repository_id}."
        case NodeNotFound(repository_id=repository_id, node_id=node_id):
            return f"{node_id} is not in {repository_id}."
        case ModelNotPublished(repository_id=repository_id):
            return f"Repository {repository_id} has no published model yet."
        case ViewNotRendered(view=view):
            return f"The published model has no view {view}."
        case TraceNotFound(start=start):
            return f"The published trace has no node {start}."
        case CodeMapViewTooLarge(repository_id=repository_id, size=size):
            limit_mib = CODE_MAP_VIEW_MAX_BYTES // (1024 * 1024)
            return (
                f"The code map view of {repository_id} is {size} bytes, "
                f"over the {limit_mib} MiB limit."
            )
        case DeriveRequestInvalid(detail=detail):
            return detail
        case DeriveBaselineUnavailable(repository_id=repository_id):
            return (
                f"Repository {repository_id} has no eligible full semantic baseline "
                "(workflow revision 25 or newer); run a full derivation first."
            )
        case _:
            raise TypeError(f"no problem detail for {type(error).__name__}")


def _extensions(error: DomainError) -> _Extensions:
    match error:
        case RepositoryAlreadyAdded(repository_id=repository_id):
            return {"repository_id": repository_id}
        case RunAlreadyActive(run_id=run_id):
            return {"run_id": run_id}
        case IndexSuperseded(current=current):
            return {"current": current}
        case _:
            return {}
