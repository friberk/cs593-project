"""The lines an index worker writes to the engine, and the request file it is started with."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mage_core.index.model import IndexFailure
from mage_core.index.worker import IndexRequest
from mage_core.testing.index.worker import an_indexed
from mage_infra.index.protocol import (
    OutcomeMessage,
    PhaseMessage,
    ProtocolError,
    decode_line,
    outcome_line,
    phase_line,
    read_request,
    write_request,
)

FAILURE = IndexFailure("worker-failed", "the index worker stopped with exit status 1")


def test_a_phase_line_decodes_to_its_phase() -> None:
    assert decode_line(phase_line("analyse")) == PhaseMessage("analyse")


def test_an_indexed_outcome_decodes_to_the_same_values() -> None:
    indexed = an_indexed("abc")

    assert decode_line(outcome_line(indexed)) == OutcomeMessage(indexed)


def test_an_indexed_outcome_with_artifact_digests_round_trips() -> None:
    indexed = replace(
        an_indexed("abc"),
        report_sha256="1" * 64,
        manifest_sha256="2" * 64,
        digests_sha256="3" * 64,
        graph_sha256="4" * 64,
    )

    assert decode_line(outcome_line(indexed)) == OutcomeMessage(indexed)


def test_a_failure_outcome_decodes_to_the_same_failure() -> None:
    assert decode_line(outcome_line(FAILURE)) == OutcomeMessage(FAILURE)


def test_a_line_is_one_line_whatever_the_paths_hold() -> None:
    odd = replace(
        an_indexed(),
        kept=(
            "a\nb.py",
            "c" + chr(0x2028) + "d.py",
            "caf" + chr(0xE9) + ".py",
            "bad" + chr(0xDCFF) + "name.py",
        ),
    )

    line = outcome_line(odd)

    assert line.endswith("\n")
    assert line.count("\n") == 1
    assert line.isascii()
    assert decode_line(line) == OutcomeMessage(odd)


def test_a_long_outcome_line_decodes_as_a_whole() -> None:
    long = replace(an_indexed(), kept=tuple(f"src/package/module_{n}.py" for n in range(20_000)))

    assert decode_line(outcome_line(long)) == OutcomeMessage(long)


def _indexed_message() -> dict[str, Any]:
    return json.loads(outcome_line(an_indexed()))


def _without(message: dict[str, Any], *path: str) -> dict[str, Any]:
    target = message
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return message


def _with(message: dict[str, Any], value: Any, *path: str) -> dict[str, Any]:
    target = message
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return message


@pytest.mark.parametrize(
    "line",
    [
        "",
        "not json\n",
        "[1, 2]\n",
        '{"type": "progress", "done": 1}\n',
        '{"type": "phase", "phase": "dance"}\n',
        '{"type": "phase"}\n',
        '{"type": "outcome", "outcome": "shrugged"}\n',
        json.dumps(
            {"type": "outcome", "outcome": "failed", "failure": {"type": "nope", "detail": "x"}}
        ),
        json.dumps({"type": "outcome", "outcome": "failed", "failure": {"type": "worker-failed"}}),
        json.dumps(_without(_indexed_message(), "indexed", "counts", "nodes")),
        json.dumps(_with(_indexed_message(), "many", "indexed", "counts", "nodes")),
        json.dumps(_with(_indexed_message(), True, "indexed", "counts", "nodes")),
        json.dumps(_with(_indexed_message(), "a.py", "indexed", "kept")),
        json.dumps(_with(_indexed_message(), [1], "indexed", "kept")),
        json.dumps(_with(_indexed_message(), "x", "indexed", "diagnostics", "ignored")),
        json.dumps(_without(_indexed_message(), "indexed", "diagnostics", "sensitive")),
        json.dumps(_with(_indexed_message(), 3, "indexed", "version_label")),
    ],
)
def test_a_line_that_is_no_valid_message_is_refused(line: str) -> None:
    with pytest.raises(ProtocolError):
        decode_line(line)


def test_a_line_may_be_given_as_the_bytes_read_from_a_pipe() -> None:
    assert decode_line(phase_line("walk").encode()) == PhaseMessage("walk")


def test_a_request_file_round_trips(tmp_path: Path) -> None:
    request = IndexRequest("att_1", "r1", "/work/repo", "/data/index")
    file = tmp_path / "request.json"

    write_request(file, request)

    assert read_request(file) == request
