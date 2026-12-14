"""Unit tests for `mage_infra.agents.submission`: allowed writes, preparation, and receipt
recording over neutral `code_graph.dotted`."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

from mage_core.agents import Opened, TurnRequest
from mage_core.testing.agents import a_request
from mage_infra.agents import record as records
from mage_infra.agents.record import Record
from mage_infra.agents.review import NotActedOn
from mage_infra.agents.submission import (
    Submission,
    allowed,
    outside,
    prepared,
    recorded,
    save_receipt,
    typed,
    with_changes,
)
from pydantic import BaseModel

_ROOT = Path(__file__).resolve().parents[4]
_SUBMISSION_SRC = _ROOT / "packages" / "infra" / "src" / "mage_infra" / "agents" / "submission.py"


class _Summary(BaseModel):
    summary: str


def _turn(tmp_path: Path, **changes: object) -> TurnRequest:
    req = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0"),
        result_type=_Summary,
        writable=("/Shop.sysml", "/Shop/*.sysml"),
    )
    return replace(req, **changes)  # type: ignore[arg-type]


def test_allowed_and_outside_reject_dotted_paths_mage_library_and_unwritable_files(
    tmp_path: Path,
) -> None:
    request = _turn(tmp_path, writable=("/**",))

    assert allowed(request, "Shop.sysml")
    assert allowed(request, "Shop/Till.sysml")
    assert not allowed(request, "Mage.sysml")
    assert not allowed(request, ".git")
    assert not allowed(request, ".env")
    assert not allowed(request, "Shop/.hidden.sysml")
    assert not allowed(request, ".mage/state.json")

    strict = _turn(tmp_path, writable=("/Shop.sysml",))
    assert allowed(strict, "Shop.sysml")
    assert not allowed(strict, "Other.sysml")
    assert outside(strict)("Other.sysml")
    assert outside(strict)(".git")
    assert not outside(strict)("Shop.sysml")


def test_submission_imports_dotted_from_code_graph_not_packet() -> None:
    tree = ast.parse(_SUBMISSION_SRC.read_text(encoding="utf-8"), filename=str(_SUBMISSION_SRC))
    imported_from: list[tuple[str | None, list[str]]] = [
        (node.module, [alias.name for alias in node.names])
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    ]
    assert any(mod == "mage_infra.code_graph" and "dotted" in names for mod, names in imported_from)
    assert all(mod != "mage_infra.agents.packet" for mod, _ in imported_from)


def test_typed_parses_object_or_json_string_and_rejects_extra_fields() -> None:
    ok_dict, err1 = typed(_Summary, {"summary": "done"})
    assert err1 is None
    assert ok_dict == {"summary": "done"}

    ok_json, err2 = typed(_Summary, '{"summary": "from json"}')
    assert err2 is None
    assert ok_json == {"summary": "from json"}

    bad_extra, err3 = typed(_Summary, {"summary": "done", "extra": 1})
    assert bad_extra is None
    assert err3 is not None
    assert "extra" in err3

    bad_type, err4 = typed(_Summary, "not-json")
    assert bad_type is None
    assert err4 is not None
    assert "not a JSON object" in err4


def test_prepared_puts_back_outside_and_dotted_files_and_strips_code_only_statements(
    tmp_path: Path,
) -> None:
    async def open_obligations(_checkout: Path, _not_kept: tuple[str, ...] = ()) -> Opened:
        return Opened((), ends=True)

    request = _turn(
        tmp_path,
        writable=("/Shop/TillFill.tla",),
        open_obligations=open_obligations,
    )
    fill_path = request.checkout / "Shop" / "TillFill.tla"
    fill_path.parent.mkdir(parents=True, exist_ok=True)
    before = {
        "Shop/TillFill.tla": b"---- MODULE TillFill ----\n====\n",
        "Other.sysml": b"package Other;\n",
        ".git": b"gitdir: /store\n",
    }
    fill_path.write_bytes(
        b'---- MODULE TillFill ----\n\\* @open Safe "agent wrote"\nSafe == TRUE\n====\n'
    )
    (request.checkout / "Other.sysml").write_bytes(b"tampered\n")
    (request.checkout / ".git").write_bytes(b"tampered git\n")

    taken = {
        "Shop/TillFill.tla": fill_path.read_bytes(),
        "Other.sysml": b"tampered\n",
        ".git": b"tampered git\n",
    }
    sub = prepared(request, before, taken, {"summary": "ok"}, (), "work")

    assert sub.put_back == (".git", "Other.sysml")
    assert sub.unstated == ("Shop/TillFill.tla",)
    assert (request.checkout / "Other.sysml").read_bytes() == b"package Other;\n"
    assert (request.checkout / ".git").read_bytes() == b"gitdir: /store\n"
    assert b"@open" not in fill_path.read_bytes()
    assert b"@open" not in sub.taken["Shop/TillFill.tla"]

    answer = with_changes("accepted.", sub)
    assert "/.git, /Other.sysml" in answer
    assert "/Shop/TillFill.tla" in answer


def test_recorded_and_save_receipt_persist_to_record(tmp_path: Path) -> None:
    request = _turn(tmp_path, writable=("/Shop.sysml",))
    record = Record(request.message_id, request.thread_id)
    sub = Submission(
        phase="revision",
        result={"summary": "ok"},
        declined=(NotActedOn(objection=1, reason="owned elsewhere", owner="/Other.sysml"),),
        taken={"Shop.sysml": b"package Shop;\n", "Other.sysml": b"package Other;\n"},
        put_back=("Other.sysml",),
        unstated=(),
    )

    out = recorded(request, record, "revision", {"summary": "ok"}, "accepted.", sub)
    assert out == "accepted."
    save_receipt(request, record, sub)

    loaded = records.read(request)
    assert loaded is not None
    assert len(loaded.submissions) == 1
    assert loaded.submissions[0]["put_back"] == ["Other.sysml"]
    assert loaded.receipt is not None
    assert loaded.receipt["phase"] == "revision"
    saved_folder = request.run_dir / str(loaded.receipt["saved"])
    assert (saved_folder / "Shop.sysml").read_bytes() == b"package Shop;\n"
    assert not (saved_folder / "Other.sysml").exists()
