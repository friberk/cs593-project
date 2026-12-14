"""What a piece of work keeps of itself (ruling R41): one record a piece of work,
`<run_dir>/pieces/<message id>.json`, read back by its message id, with how it ended."""

import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mage_core.agents import TurnRequest, TurnResult, Usage
from mage_core.testing.agents import a_request
from mage_infra.agents import record as records
from pydantic import BaseModel


class Summary(BaseModel):
    summary: str


def a_turn(tmp_path: Path) -> TurnRequest:
    return replace(
        a_request(tmp_path, message_id="system/@root/system.before.0", message="Model the shop."),
        instructions="You write SysML.",
        result_type=Summary,
        writable=("/Shop.sysml", "/Shop/*.sysml"),
        repository=tmp_path / "repository",
        notes_file="AGENTS.md",
    )


def test_a_saved_record_is_read_back_by_its_turns_message_id(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    saved = records.Record(request.message_id, request.thread_id, context_characters=7)

    records.save(request, saved)

    assert records.read(request) == saved
    (path,) = (request.run_dir / "pieces").iterdir()
    assert json.loads(path.read_text())["context_characters"] == 7


def test_a_record_is_saved_under_the_name_its_message_id_gives_it_in_the_run_folder(
    tmp_path: Path,
) -> None:
    request = a_turn(tmp_path)

    records.save(request, records.Record(request.message_id, request.thread_id))

    assert (request.run_dir / records.name_of(request.message_id)).is_file()
    assert records.name_of("a/b c#d") == "pieces/a%2Fb%20c%23d.json"


def test_a_turn_with_no_record_reads_none(tmp_path: Path) -> None:
    assert records.read(a_turn(tmp_path)) is None


def test_an_ended_piece_of_work_is_read_back_with_what_its_agent_used(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    usage = Usage(prompts=2, tool_calls=5, tokens=900, cached_tokens=600, output_tokens=40)
    ended = TurnResult("satisfied", {"summary": "Done."}, None, usage)

    records.end(request, records.Record(request.message_id, request.thread_id), ended)

    saved = records.read(request)
    assert saved is not None
    assert saved.result is not None
    assert records.turn_result(saved.result) == ended


def test_a_piece_whose_prompts_gave_no_usage_is_read_back_with_how_many(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    usage = Usage(prompts=3, tokens=900, unreported_prompts=2)
    ended = TurnResult("satisfied", {"summary": "Done."}, None, usage)

    records.end(request, records.Record(request.message_id, request.thread_id), ended)

    saved = records.read(request)
    assert saved is not None
    assert saved.result is not None
    assert records.turn_result(saved.result).usage.unreported_prompts == 2


def test_the_record_keeps_when_its_agent_first_met_a_rate_limit(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    first = records.Record(request.message_id, request.thread_id, rate_limited_at=1_800_000_000.5)

    records.save(request, first)

    saved = records.read(request)
    assert saved is not None
    assert saved.rate_limited_at == 1_800_000_000.5


def test_a_record_written_before_the_rate_limits_were_kept_reads_none_for_them(
    tmp_path: Path,
) -> None:
    request = a_turn(tmp_path)
    records.save(request, records.Record(request.message_id, request.thread_id))
    (path,) = (request.run_dir / "pieces").iterdir()
    written = json.loads(path.read_text())
    del written["rate_limited_at"]
    path.write_text(json.dumps(written))

    saved = records.read(request)

    assert saved is not None
    assert saved.rate_limited_at is None


def test_a_record_written_before_answers_at_the_call_were_kept_reads_none_answered(
    tmp_path: Path,
) -> None:
    request = a_turn(tmp_path)
    records.save(request, records.Record(request.message_id, request.thread_id))
    (path,) = (request.run_dir / "pieces").iterdir()
    written = json.loads(path.read_text())
    del written["answered"]
    path.write_text(json.dumps(written))

    saved = records.read(request)

    assert saved is not None
    assert saved.answered == []


def test_a_save_cut_off_leaves_the_record_before_it_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = a_turn(tmp_path)
    before = records.Record(request.message_id, request.thread_id, context_characters=7)
    records.save(request, before)
    write_text = Path.write_text

    def cut_off(path: Path, text: str, *args: Any, **kwargs: Any) -> int:
        write_text(path, text[: len(text) // 2], *args, **kwargs)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", cut_off)
    with pytest.raises(OSError, match="No space left"):
        records.save(request, replace(before, context_characters=8))
    monkeypatch.undo()

    assert records.read(request) == before
    assert [p.name for p in (request.run_dir / "pieces").iterdir()] == [
        records.name_of(request.message_id).removeprefix("pieces/")
    ]


@pytest.mark.parametrize(
    "written",
    ['{"message_id": "system/@', "[1, 2]", "null", '{"message_id": "a"}'],
)
def test_a_record_that_cannot_be_read_is_logged_and_read_as_none(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, written: str
) -> None:
    request = a_turn(tmp_path)
    path = request.run_dir / records.name_of(request.message_id)
    path.parent.mkdir(parents=True)
    path.write_text(written)

    with caplog.at_level(logging.WARNING, logger=records.__name__):
        assert records.read(request) is None

    assert request.message_id in caplog.text
    assert written not in caplog.text


def test_a_file_a_writable_pattern_covers_is_writable(tmp_path: Path) -> None:
    request = a_turn(tmp_path)

    assert records.writable(request, "/Shop/Till.sysml")
    assert not records.writable(request, "/Elsewhere/Till.sysml")


def test_mages_library_is_never_writable(tmp_path: Path) -> None:
    request = replace(a_turn(tmp_path), writable=("/**",))

    assert not records.writable(request, "/Mage.sysml")


def test_an_old_record_without_telemetry_fields_reads_empty_defaults(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    records.save(request, records.Record(request.message_id, request.thread_id))
    (path,) = (request.run_dir / "pieces").iterdir()
    written = json.loads(path.read_text())
    for key in ("tool_calls", "caps_hit"):
        written.pop(key, None)
    path.write_text(json.dumps(written))

    saved = records.read(request)

    assert saved is not None
    assert saved.tool_calls == {}
    assert saved.caps_hit == {}


def test_record_round_trips_telemetry_fields(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    record = records.Record(
        request.message_id,
        request.thread_id,
        tool_calls={"check": 2, "read": 1, "submit": 1},
        caps_hit={"MAX_FOLDER_PAIRS": 1},
    )

    records.save(request, record)

    saved = records.read(request)
    assert saved == record


def test_record_save_omits_legacy_fallback_keys_while_read_tolerates_them(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    record = records.Record(request.message_id, request.thread_id, presented_files=["a.py"])
    records.save(request, record)

    path = request.run_dir / records.name_of(request.message_id)
    raw = json.loads(path.read_text(encoding="utf-8"))
    for legacy_key in ("omitted", "left_out", "code_dropped"):
        assert legacy_key not in raw

    raw["omitted"] = ["old.py"]
    raw["left_out"] = ["old.sysml"]
    raw["code_dropped"] = ["old.py"]
    path.write_text(json.dumps(raw), encoding="utf-8")

    loaded = records.read(request)
    assert loaded == record


def test_record_read_ignores_unknown_keys_and_keeps_known_fields(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    path = request.run_dir / records.name_of(request.message_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "message_id": request.message_id,
                "thread_id": request.thread_id,
                "context_characters": 42,
                "legacy_removed": "historical-value",
                "new": 1,
            }
        ),
        encoding="utf-8",
    )

    saved = records.read(request)

    assert saved is not None
    assert saved.message_id == request.message_id
    assert saved.thread_id == request.thread_id
    assert saved.context_characters == 42


def test_old_record_without_new_telemetry_fields_reads_clean_defaults(tmp_path: Path) -> None:
    request = a_turn(tmp_path)
    path = request.run_dir / records.name_of(request.message_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"message_id": request.message_id, "thread_id": request.thread_id}),
        encoding="utf-8",
    )

    saved = records.read(request)

    assert saved is not None
    assert saved.presented_files == []
    assert saved.seen_files == []
    assert saved.acp_tool_calls == []
    assert saved.effective_effort is None
    assert saved.cached is False
    assert saved.context_snapshots == []
    assert saved.writer_usage is None
    assert saved.reviewer_usage is None
    assert saved.explicit_checks == 0
    assert saved.queue_wait_ms is None
    assert saved.native_tool_calls == 0


def test_record_round_trips_all_new_telemetry_fields_and_preserves_none_vs_zero(
    tmp_path: Path,
) -> None:
    request = a_turn(tmp_path)
    writer = records.usage_dict(
        Usage(
            prompts=2,
            tool_calls=3,
            tokens=100,
            cached_tokens=40,
            output_tokens=10,
            fresh_input_tokens=0,
        )
    )
    reviewer = records.usage_dict(
        Usage(
            prompts=1,
            tool_calls=1,
            tokens=50,
            cached_tokens=None,
            output_tokens=5,
            fresh_input_tokens=None,
        )
    )
    record = records.Record(
        request.message_id,
        request.thread_id,
        presented_files=["Shop.sysml", "services/billing.py"],
        seen_files=["services/billing.py"],
        acp_tool_calls=[{"call_id": "c1", "role": "writer", "status": "completed"}],
        effective_effort="medium",
        cached=True,
        context_snapshots=[{"used": 1000, "size": 200000}],
        writer_usage=writer,
        reviewer_usage=reviewer,
        explicit_checks=3,
        queue_wait_ms=12.5,
        native_tool_calls=2,
    )

    records.save(request, record)

    saved = records.read(request)
    assert saved == record
    assert saved is not None
    assert saved.writer_usage is not None
    assert saved.writer_usage["fresh_input_tokens"] == 0
    assert saved.writer_usage["fresh_input_tokens"] is not None
    assert saved.reviewer_usage is not None
    assert saved.reviewer_usage["fresh_input_tokens"] is None
    raw = json.loads((request.run_dir / records.name_of(request.message_id)).read_text())
    assert raw["writer_usage"]["fresh_input_tokens"] == 0
    assert raw["reviewer_usage"]["fresh_input_tokens"] is None


def test_usage_dict_preserves_none_vs_zero() -> None:
    zero = records.usage_dict(Usage(prompts=1, fresh_input_tokens=0))
    missing = records.usage_dict(Usage(prompts=1, fresh_input_tokens=None))

    assert zero["fresh_input_tokens"] == 0
    assert zero["fresh_input_tokens"] is not None
    assert missing["fresh_input_tokens"] is None
