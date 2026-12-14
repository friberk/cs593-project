"""What an agent's session is told names only the tools and places it really has: MAGE's work
tools (`WORK_TOOLS`) by their short names, its working folder, the repository where it lies and the
vendored skills' folder; and it says nothing of how MAGE is built ("turn", "grader", "direct").
The stage texts' own rules are in `packages/modeling/tests/unit/test_stage_texts.py`; these hold
the texts that `mage_infra` adds, and a packet as a session is given it, on the toy."""

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

from mage_core.agents import TurnRequest
from mage_core.testing.agents import a_request, checks_of_answer
from mage_infra.agents import spec_state as spec_state_mod
from mage_infra.agents.packet import WRITER_TOOL_NAMES, assemble, header, skills_floor_line
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.review import (
    REVIEW_OPENING,
    REVIEW_RULES,
    REVISE_TEXT,
    NotActedOn,
    Objection,
    TurnReview,
)
from mage_infra.agents.reviewing import REVIEWER_TOOL_NAMES
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.sessions import Asked, ToolServer
from mage_infra.agents.work import WorkRegistry
from mage_infra.mcp.tools import WORK_TOOLS
from mage_infra.skills import packaged_skills_root
from mage_infra.testing.agent_script import ask, end, submit, tool
from mage_infra.testing.sessions import TOKEN_VARIABLE, ScriptedSessions, VirtualTime
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_repo import write_toy_repo
from mage_modeling.recipe import PartRef, Turn, TurnFacts
from mage_modeling.stages import STAGES
from mage_modeling.stages.specification import SPECIFICATION
from pydantic import BaseModel

GONE = (
    "/repo/",
    "/memory/",
    "/skills/",
    "/overview/",
    "/specular/",
    "read_file",
    "edit_file",
    "write_file",
    "`task`",
    "graph_evidence",
    "run_exact_checks",
    "check_model",
    "TurnOutput",
    "TurnReview",
)
INTERNAL_WORDS = re.compile(r"\b(turns?|graders?|direct)\b", re.IGNORECASE)
# A name a text calls as a tool: "call `submit`", "calls `evidence`", or "`read` serves ..."; a
# call in the code (`describe()`) or a name of the model (`orderPayments`) is no tool: a tool's
# name is lower-case letters and underscores.
CALLED = re.compile(r"\bcall(?:s|ing)?\s+`([a-z_]+)`")
SAID_TO_DO = re.compile(r"`([a-z_]+)`\s+(?:runs|gives|serves|lists|shows|writes|reads)\b")
CODEX_NAMES = "mcp__mage-work__{tool}"

INFRA_TEXTS = {
    "REVIEW_OPENING": REVIEW_OPENING,
    "REVIEW_RULES": REVIEW_RULES,
    "REVISE_TEXT": REVISE_TEXT,
    # a review's answer and a declined objection reach an agent as the fields of its tools
    **{
        f"{model.__name__}.{name}": field.description or ""
        for model in (TurnReview, Objection, NotActedOn)
        for name, field in model.model_fields.items()
    },
}


class Summary(BaseModel):
    summary: str


def short(tool: str) -> str:
    return tool


def codex(tool: str) -> str:
    return CODEX_NAMES.format(tool=tool)


def a_piece(tmp_path: Path, **changes: object) -> TurnRequest:
    request = replace(
        a_request(tmp_path, message_id="behavior/Bookshop/Payments/behavior.after.0"),
        result_type=Summary,
    )
    return replace(request, **changes)  # pyright: ignore[reportArgumentType]


def gone_from(body: str) -> list[str]:
    """The places and tools of `GONE` that `body` names. The packaged skills folder is a real
    place, so its resolved path is no old place even if its parent folder holds `/skills/`."""
    skills_root = packaged_skills_root()
    body = body.replace(str(skills_root.resolve()), "").replace(str(skills_root), "")
    return [gone for gone in GONE if gone in body]


def said(body: str) -> list[str]:
    return sorted({found.group(0) for found in INTERNAL_WORDS.finditer(body)})


def tools_named(body: str) -> set[str]:
    return {*CALLED.findall(body), *SAID_TO_DO.findall(body)}


def test_writer_tool_names_are_the_work_audiences_tools() -> None:
    assert not hasattr(spec_state_mod, "REFINE_TEXT")
    assert tuple(tool.name for tool in WORK_TOOLS if "work" in tool.audiences) == WRITER_TOOL_NAMES
    assert (
        tuple(tool.name for tool in WORK_TOOLS if "review" in tool.audiences) == REVIEWER_TOOL_NAMES
    )
    assert {"other_kept", "list_files"} <= set(WRITER_TOOL_NAMES)
    assert {"other_kept", "list_files"} <= set(REVIEWER_TOOL_NAMES)


def test_the_header_says_the_texts_use_the_short_names(tmp_path: Path) -> None:
    text = header(a_piece(tmp_path), codex)

    assert (
        "The texts below call MAGE's tools by their short names: `submit` is "
        "`mcp__mage-work__submit`, `check` is `mcp__mage-work__check`, and so on."
    ) in text


def test_the_header_names_the_skills_folder_of_a_piece_of_work_with_skills(
    tmp_path: Path,
) -> None:
    skilled = a_piece(tmp_path, skills=("mage-spec-generation", "mage-code-analysis"))
    with_skills = header(skilled, codex)
    without = header(a_piece(tmp_path), codex)
    floor = skills_floor_line(skilled)

    assert floor is not None
    assert str(packaged_skills_root().resolve()) in floor
    assert floor in with_skills
    assert str(packaged_skills_root().resolve()) not in without
    assert "Read MAGE derivation skills if needed" not in without


def test_every_tool_a_text_names_is_in_the_table(tmp_path: Path) -> None:
    table = {tool.name for tool in WORK_TOOLS}
    texts = dict(INFRA_TEXTS)
    texts["header"] = header(a_piece(tmp_path), short)
    for name, turn in _turns():
        texts[f"{name} instructions"] = turn.instructions
        texts[f"{name} rubric"] = turn.rubric

    for name, body in texts.items():
        assert tools_named(body) <= table, f"{name} names {tools_named(body) - table}"


def test_the_texts_name_the_work_tools() -> None:
    """The table test above would pass on texts that call no tool at all."""
    named = set[str]().union(*(tools_named(turn.instructions) for _, turn in _turns()))

    assert {
        "check",
        "evidence",
        "owed_items",
        "graph_context",
        "call_slice",
        "read",
        "other_kept",
        "list_files",
        "notes",
        "submit",
    } <= named
    for _, turn in _turns():
        assert "It takes no argument." not in turn.instructions
        assert "`section`" in turn.instructions


def test_no_text_of_mage_infra_names_a_place_or_tool_that_is_gone(tmp_path: Path) -> None:
    texts = {**INFRA_TEXTS, "header": header(a_piece(tmp_path, skills=("x",)), codex)}

    for name, body in texts.items():
        named = gone_from(body)
        assert not named, f"{name} names {named}"


def test_no_text_of_mage_infra_says_turn_grader_or_direct(tmp_path: Path) -> None:
    texts = {**INFRA_TEXTS, "header": header(a_piece(tmp_path, skills=("x",)), codex)}

    for name, body in texts.items():
        assert not said(body), f"{name} says {said(body)}"


async def test_a_packet_on_the_toy_names_nothing_gone_and_says_no_turn_grader_or_direct(
    tmp_path: Path,
) -> None:
    """Each stage's piece of work, as a session is given it, on the toy's finished model: the
    header, then what `assemble` builds."""
    for name, turn in _turns():
        request = await _toy_piece(tmp_path / name.replace(".", "-"), turn)
        context = await assemble(request, None)
        packet = f"{header(request, codex)}\n\n{context.human}\n\n{context.system}"

        named = gone_from(packet)
        assert not named, f"{name} names {named}"
        assert not said(packet), f"{name} says {said(packet)}"


async def test_canonical_specification_writer_and_reviewer_advertise_and_permit_packaged_skills(
    tmp_path: Path,
) -> None:
    spec_turn = SPECIFICATION.after
    assert spec_turn is not None
    assert spec_turn.skills == ("mage-spec-generation", "mage-code-analysis")
    request = replace(await _toy_piece(tmp_path / "spec", spec_turn), stage=SPECIFICATION.name)
    skills_root = packaged_skills_root().resolve()
    advertised_paths = [
        skills_root / "mage-spec-generation" / "SKILL.md",
        skills_root / "mage-spec-generation" / "references" / "writing-a-fill.md",
        skills_root / "mage-spec-generation" / "references" / "faults-and-bounds.md",
        skills_root / "mage-spec-generation" / "references" / "properties.md",
        skills_root / "mage-spec-generation" / "references" / "counterexample-triage.md",
        skills_root / "mage-code-analysis" / "SKILL.md",
        skills_root / "mage-code-analysis" / "references" / "deciding-what-to-specify.md",
        skills_root / "mage-code-analysis" / "references" / "shared-state.md",
        skills_root / "mage-code-analysis" / "references" / "messages-between-parts.md",
        skills_root / "mage-code-analysis" / "references" / "state-machines.md",
    ]
    for path in advertised_paths:
        assert path.is_file(), f"advertised skill path missing: {path}"

    def make_server(token: str) -> ToolServer:
        return ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: token})

    writer_permits = permit(request, make_server("w"), edits=True)
    reviewer_permits = permit(request, make_server("r"), edits=False)
    for path in advertised_paths:
        assert writer_permits(Asked("read", (path,), None, None))
        assert not writer_permits(Asked("edit", (path,), None, None))
        assert reviewer_permits(Asked("read", (path,), None, None))
        assert not reviewer_permits(Asked("edit", (path,), None, None))

    registry, time = WorkRegistry(), VirtualTime()
    sample_a = str(skills_root / "mage-spec-generation" / "references" / "writing-a-fill.md")
    sample_b = str(
        skills_root / "mage-code-analysis" / "references" / "deciding-what-to-specify.md"
    )
    script = {
        request.message_id: [
            [
                ask("read", sample_a, expect="allowed"),
                ask("write", sample_a, expect="refused"),
                submit({"summary": "ok", "again": []}),
                end(),
            ]
        ],
        f"{request.message_id}#review": [
            [
                ask("read", sample_b, expect="allowed"),
                ask("write", sample_b, expect="refused"),
                tool("objections", verdict="satisfied", objections=[], expect="Recorded"),
                end(),
            ]
        ],
    }
    settings = RunnerSettings()
    sessions = ScriptedSessions(script, registry)
    runner = SessionRunner(
        sessions,
        registry,
        settings,
        tools=make_server,
        permits=permit,
        steps=steps_for(settings, sessions, registry, make_server, permit, "read-only"),
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )
    (request.checkout / "answer.txt").write_text("right", encoding="utf-8")

    result = await runner.run_turn(request, exact_checks=checks_of_answer)

    assert result.ending == "satisfied"
    floor = skills_floor_line(request)
    assert floor is not None
    writer_session, reviewer_session = sessions.opened
    assert floor in writer_session.prompts[0]
    assert floor in reviewer_session.prompts[0]


def test_derivation_skills_use_mage_vocabulary_and_only_work_tools() -> None:
    table = {tool.name for tool in WORK_TOOLS}
    skills_root = packaged_skills_root()
    for skill in ("mage-sysml-v2", "mage-spec-generation", "mage-code-analysis"):
        for md in sorted((skills_root / skill).rglob("*.md")):
            body = "\n".join(
                line
                for line in md.read_text(encoding="utf-8").splitlines()
                if not line.startswith("Sourced/adapted from:")
            )
            rel = md.relative_to(skills_root)
            assert tools_named(body) <= table, f"{rel} names {tools_named(body) - table}"
            assert not gone_from(body), f"{rel} names {gone_from(body)}"
            assert not said(body), f"{rel} says {said(body)}"
            assert not re.findall(r"\bcomponents?\b", body, re.IGNORECASE), (
                f"{rel} uses banned word 'component'"
            )


def _turns() -> list[tuple[str, Turn]]:
    return [
        (f"{name}.{slot}", turn)
        for name, stage in STAGES.items()
        for slot in ("before", "after")
        if isinstance(turn := getattr(stage, slot), Turn)
    ]


async def _toy_piece(root: Path, turn: Turn) -> TurnRequest:
    repository = root / "repository"
    write_toy_repo(repository)
    kept = frozenset(
        path.relative_to(repository).as_posix()
        for path in repository.rglob("*")
        if path.is_file()
        and not path.name.startswith(".")
        and not path.relative_to(repository).as_posix().startswith("suppliers/")
    )
    request = replace(
        a_request(root, message_id="a/Bookshop/Payments/piece.after.0"),
        repository=repository,
        kept=kept,
        result_type=turn.result_type,
        instructions=turn.instructions,
        review_rules=turn.rubric,
        notes_file="Bookshop/Payments.md",
        notes_read=("AGENTS.md", "Bookshop/Payments.md"),
        code_files=("services/payments/api.py",),
        read_files=("docs/requirements.md", "tests/test_payments.py"),
        skills=turn.skills,
    )
    digests = {
        path: hashlib.sha256((repository / path).read_bytes()).hexdigest() for path in sorted(kept)
    }
    request.graph_file.parent.mkdir(parents=True, exist_ok=True)
    request.graph_file.with_name("digests.json").write_text(json.dumps(digests), encoding="utf-8")
    for path, text in the_toys_finished_model().items():
        (request.checkout / path).parent.mkdir(parents=True, exist_ok=True)
        (request.checkout / path).write_text(text)
    (request.notes_dir / "Bookshop").mkdir(parents=True)
    (request.notes_dir / "AGENTS.md").write_text("The shop sells books.\n")
    (request.notes_dir / "Bookshop/Payments.md").write_text("Payments charges cards.\n")
    part = PartRef(path="Bookshop/Payments", file="Bookshop/Payments.sysml", is_root=False)
    facts = TurnFacts(
        code_files=("services/payments/api.py",),
        model_files=tuple(the_toys_finished_model()),
        pieces=("Gateway",),
        notes_files=("AGENTS.md", "Bookshop/Payments.md"),
    )
    return replace(request, message=turn.message(part, facts, ""))
