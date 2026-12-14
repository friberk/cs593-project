"""What the index worker and the engine say to each other.

The worker writes JSON lines to the engine: one `{"type": "phase", "phase": ...}` as each phase
starts, then one `{"type": "outcome", ...}`. Both sides use these functions, so a line is read the
way it was written. A line is ASCII (`ensure_ascii`), so no path, whatever bytes it holds, can break
the line or fail to encode. The engine refuses any line that is not exactly one of these messages.

The engine starts the worker with a request file: `IndexRequest` as JSON.
"""

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, cast, get_args

from mage_core.index.model import (
    IndexCounts,
    IndexDiagnostics,
    IndexFailure,
    IndexFailureType,
    IndexPhase,
    VersionLabel,
)
from mage_core.index.worker import Indexed, IndexRequest


class ProtocolError(ValueError):
    """A line that is not a message of the protocol."""


@dataclass(frozen=True)
class PhaseMessage:
    phase: IndexPhase


@dataclass(frozen=True)
class OutcomeMessage:
    outcome: Indexed | IndexFailure


def phase_line(phase: IndexPhase) -> str:
    return _line({"type": "phase", "phase": phase})


def outcome_line(outcome: Indexed | IndexFailure) -> str:
    if isinstance(outcome, Indexed):
        return _line({"type": "outcome", "outcome": "indexed", "indexed": asdict(outcome)})
    return _line({"type": "outcome", "outcome": "failed", "failure": asdict(outcome)})


def decode_line(line: str | bytes) -> PhaseMessage | OutcomeMessage:
    """The message a line holds; raises `ProtocolError` for anything else."""
    try:
        data: object = json.loads(line)
    except ValueError as error:  # not JSON, or not UTF-8
        raise ProtocolError("the line is not JSON") from error
    message = _object(data, "the line")
    match message.get("type"):
        case "phase":
            return PhaseMessage(_phase(message.get("phase")))
        case "outcome":
            return OutcomeMessage(_outcome(message))
        case other:
            raise ProtocolError(f"unknown message type {other!r}")


def write_request(file: Path, request: IndexRequest) -> None:
    file.write_text(json.dumps(asdict(request)), encoding="utf-8")


def read_request(file: Path) -> IndexRequest:
    data = _object(json.loads(file.read_text(encoding="utf-8")), "the request")
    return IndexRequest(**{name: _str(data.get(name), name) for name in _names(IndexRequest)})


def _line(message: dict[str, Any]) -> str:
    return json.dumps(message) + "\n"


def _outcome(message: dict[str, object]) -> Indexed | IndexFailure:
    match message.get("outcome"):
        case "indexed":
            return _indexed(_object(message.get("indexed"), "indexed"))
        case "failed":
            return _failure(_object(message.get("failure"), "failure"))
        case other:
            raise ProtocolError(f"unknown outcome {other!r}")


def _indexed(data: dict[str, object]) -> Indexed:
    _exactly(data, _names(Indexed), "indexed")
    counts = _object(data["counts"], "counts")
    diagnostics = _object(data["diagnostics"], "diagnostics")
    _exactly(counts, _names(IndexCounts), "counts")
    _exactly(diagnostics, _names(IndexDiagnostics), "diagnostics")
    return Indexed(
        version_label=VersionLabel(_str(data["version_label"], "version_label")),
        graphify_version=_str(data["graphify_version"], "graphify_version"),
        counts=IndexCounts(**{name: _int(counts[name], name) for name in counts}),
        diagnostics=IndexDiagnostics(
            **{name: _strings(diagnostics[name], name) for name in diagnostics}
        ),
        kept=_strings(data["kept"], "kept"),
        report_sha256=_optional_str(data.get("report_sha256"), "report_sha256"),
        manifest_sha256=_optional_str(data.get("manifest_sha256"), "manifest_sha256"),
        digests_sha256=_optional_str(data.get("digests_sha256"), "digests_sha256"),
        graph_sha256=_optional_str(data.get("graph_sha256"), "graph_sha256"),
    )


def _failure(data: dict[str, object]) -> IndexFailure:
    _exactly(data, _names(IndexFailure), "failure")
    kind = _str(data["type"], "type")
    if kind not in get_args(IndexFailureType):
        raise ProtocolError(f"unknown failure type {kind!r}")
    return IndexFailure(kind, _str(data["detail"], "detail"))  # pyright: ignore[reportArgumentType]


def _phase(value: object) -> IndexPhase:
    phase = _str(value, "phase")
    if phase not in get_args(IndexPhase):
        raise ProtocolError(f"unknown phase {phase!r}")
    return phase  # pyright: ignore[reportReturnType] - checked against the literal's members


def _names(record: type) -> set[str]:
    return {field.name for field in fields(record)}


def _exactly(data: dict[str, object], names: set[str], what: str) -> None:
    if set(data) != names:
        raise ProtocolError(f"{what} has the keys {sorted(data)}, not {sorted(names)}")


def _object(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ProtocolError(f"{what} is not an object")
    return {str(key): item for key, item in cast(dict[object, object], value).items()}


def _str(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise ProtocolError(f"{what} is not text")
    return value


def _optional_str(value: object, what: str) -> str | None:
    if value is None:
        return None
    return _str(value, what)


def _int(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ProtocolError(f"{what} is not a whole number")
    return value


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ProtocolError(f"{what} is not a list")
    return tuple(_str(item, what) for item in cast(list[object], value))
