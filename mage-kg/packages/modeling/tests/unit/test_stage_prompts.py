"""The stage prompts live in Jinja2 templates (`*.md.j2`) and raw worked forms (`*-form.md`) under
`stages/prompts/`, and render the exact bytes a person last read."""

import hashlib
import json
import re
from pathlib import Path

import jinja2
import mage_modeling.stages as stages_package
import pytest
from mage_modeling import evidence
from mage_modeling.recipe import PartRef, Turn, TurnFacts
from mage_modeling.stages import STAGES
from mage_modeling.stages import prompts as prompts_package
from pydantic import TypeAdapter

_STAGES_DIR = Path(stages_package.__file__).parent
_PROMPTS_DIR = _STAGES_DIR / "prompts"

# (stage, slot, SHA-256 of the instructions, SHA-256 of the rubric), as a person last read them:
# a change to a stage prompt changes these in a commit of its own.
_DIGESTS = (
    (
        "system",
        "before",
        "046e3fff148c6202eee02b256620ab229400eac7160d3939ebfe2d7d3a423891",
        "b354066a52fb480855964a9a90833ca9a0873b9feb7228a9c74176967a6b4e24",
    ),
    (
        "structure",
        "before",
        "a38d95a59117f4d0f832442f73899318fbcb823903aef28bcc36749e3497e44c",
        "cd1ffe7fd566ec9d46964cfd286be8559f47a5fc80ae7956c3e3d9061132be8e",
    ),
    (
        "structure",
        "after",
        "b5f666800e711ba65f4e844b6c7bf31ee287774c00141c6a25da583d79f686d2",
        "8c73534f42f974ad0a6fcf992abaa730d0682a5a13b204c332f9819a41ec4419",
    ),
    (
        "behavior",
        "after",
        "393d92b7388baf17f3160102037e3848d8fd43563dbead4dbf9e63bbf52fa7e7",
        "de93df5ed4b54af458a0778491e3379dddebb26c93e53901be02719aa90b7f7b",
    ),
    (
        "verification",
        "after",
        "a19aae1f1a7fe9f2b9fc62f19392b4ee4ff4599a1c8af7f9bdd69d8b9a6387c7",
        "b1d9c16c6460995131769a7d64a93c1b048387eda303d65f18fb0cd01b7d4f98",
    ),
    (
        "requirements",
        "after",
        "8d474d4f67c435741047744f28783b8b8f31a045d16080878fcc97f2431430bd",
        "6c0966ee7871dabab73f09bbcdc05d2eedc3f4fc6193a718db2c248c7018ebe1",
    ),
    (
        "specification",
        "after",
        "b1b00f73c9d3601bfa465486ec9717b34e15f8b63260461850b264ff75a4f7b8",
        "5cf823f6407887ed9bfdf1fc243d97b501984ba046ad53854fc6ced55c7772d5",
    ),
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize(("stage", "slot", "instructions", "rubric"), _DIGESTS)
def test_every_stage_text_is_what_it_was(
    stage: str, slot: str, instructions: str, rubric: str
) -> None:
    turn = getattr(STAGES[stage], slot)

    assert _sha(turn.instructions) == instructions
    assert _sha(turn.rubric) == rubric


def _files() -> dict[str, str]:
    found: dict[str, str] = {}
    for pattern in ("*.md.j2", "*-form.md"):
        for path in sorted(_PROMPTS_DIR.glob(pattern)):
            found[path.relative_to(_PROMPTS_DIR).as_posix()] = path.read_text(encoding="utf-8")
    return found


def _stem(filename: str) -> str:
    return filename.removesuffix(".md.j2").removesuffix(".md")


def test_no_long_paragraph_is_in_two_files() -> None:
    seen: dict[str, str] = {}
    for name, body in _files().items():
        for paragraph in {p.strip() for p in body.split("\n\n") if len(p.strip()) >= 200}:
            assert seen.setdefault(paragraph, name) == name, (
                f"a paragraph is in {seen[paragraph]} and in {name}: keep it in one place"
            )


def test_every_file_is_read_by_a_stage() -> None:
    sources = "".join(path.read_text() for path in _STAGES_DIR.glob("*.py"))
    rendered = prompts_package.rendered()
    assert set(rendered) == {f"{_stem(name)}.md" for name in _files()}
    for name in _files():
        stem = _stem(name)
        assert re.search(rf'prompt\(\s*"{re.escape(stem)}"', sources), name


def test_the_names_are_the_stage_prompts() -> None:
    files = {_stem(name) for name in _files()}

    assert set(prompts_package.NAMES) == files


def test_a_value_stands_where_a_prompt_names_it() -> None:
    rendered = prompts_package.rendered()
    assert set(rendered) == {f"{name}.md" for name in prompts_package.NAMES}
    for filename, body in rendered.items():
        assert "{{fragment:" not in body, filename
        assert "{{value:" not in body, filename
        if not filename.endswith("-form.md"):
            assert "{{ " not in body, filename


def test_an_unknown_prompt_is_refused() -> None:
    with pytest.raises(FileNotFoundError):
        prompts_package.render("no-such-text")
    with pytest.raises(FileNotFoundError):
        prompts_package.prompt("no-such-text")


def test_missing_template_variable_fails_strictly() -> None:
    with pytest.raises(jinja2.UndefinedError):
        prompts_package.render("system-rubric")


def test_form_file_rejects_template_kwargs_and_cannot_be_included() -> None:
    with pytest.raises(ValueError, match="form"):
        prompts_package.render("specification-form", X="1")
    with pytest.raises(jinja2.TemplateNotFound):
        prompts_package.ENVIRONMENT.from_string('{% include "specification-form.md" %}').render()


# What a coding agent's session has: its working folder, the repository where it lies, and MAGE's
# work tools. The old agent's places and tools are gone, and no text may send an agent to them.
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
    "query_graph",
    "get_node",
    "get_neighbors",
    "get_community",
    "god_nodes",
    "graph_stats",
    "shortest_path",
    "TurnOutput",
)
INTERNAL_WORDS = re.compile(r"\b(turns?|graders?|direct)\b", re.IGNORECASE)

_PARTS = (
    PartRef(path="Bookshop", file="Bookshop.sysml", is_root=True),
    PartRef(path="Bookshop/Payments", file="Bookshop/Payments.sysml", is_root=False),
)
_FACTS = TurnFacts(
    code_files=("services/billing.py",),
    model_files=("Bookshop.sysml", "Bookshop/Payments.sysml"),
    pieces=("Gateway",),
    notes_files=("AGENTS.md", "Bookshop/Payments.md"),
)


def _turns() -> list[tuple[str, Turn]]:
    return [
        (f"{name}.{slot}", turn)
        for name, stage in STAGES.items()
        for slot in ("before", "after")
        if isinstance(turn := getattr(stage, slot), Turn)
    ]


def _agent_texts() -> dict[str, str]:
    """Every text of a stage that reaches an agent: the rendered Markdown files, each turn's
    instructions, rubric and messages, and each result type's JSON schema."""
    texts = dict(prompts_package.rendered())
    for name, turn in _turns():
        texts[f"{name} instructions"] = turn.instructions
        texts[f"{name} rubric"] = turn.rubric
        texts[f"{name} schema"] = json.dumps(TypeAdapter(turn.result_type).json_schema())
        for part in _PARTS:
            texts[f"{name} message at {part.path}"] = turn.message(part, _FACTS, "")
    return texts


def test_no_stage_text_names_a_place_or_tool_that_is_gone() -> None:
    for name, body in _agent_texts().items():
        named = [gone for gone in GONE if gone in body]
        assert not named, f"{name} names {named}"


def test_no_text_says_turn_grader_or_direct() -> None:
    for name, body in _agent_texts().items():
        said = sorted({found.group(0) for found in INTERNAL_WORDS.finditer(body)})
        assert not said, f"{name} says {said}"


def test_no_title_of_the_evidence_says_turn_grader_or_direct() -> None:
    titles = {
        name: value
        for name, value in vars(evidence).items()
        if isinstance(value, str) and not name.startswith("__")
    }
    for name, body in titles.items():
        said = sorted({found.group(0) for found in INTERNAL_WORDS.finditer(body)})
        assert not said, f"evidence.{name} says {said}"


def test_every_rubric_says_it_is_the_rules_of_a_review() -> None:
    for name, turn in _turns():
        assert turn.rubric.startswith("These are the rules of your review"), name
