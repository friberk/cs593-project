"""`mage setup`: the five skills copied recursively where each agent looks for them, and MAGE's
tools registered with each agent's own command.

No test touches a real home folder or runs a real agent: the home is a temporary folder, the agents
are executables the test makes (found on a PATH the test sets), and `run` is a function of the test.
"""

import json
import os
import re
import shutil
import stat
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from mage_engine import setup as mage_setup
from mage_engine.setup import (
    CODEX,
    INSTALLS,
    AgentInstall,
    Completed,
    NotACommand,
    Report,
    Servers,
    _is_mages,  # pyright: ignore[reportPrivateUsage]
    run_command,
    servers_from_json,
    setup,
)
from mage_infra.agents.packet import piece_line, review_line
from mage_infra.agents.profiles import PROFILES
from mage_infra.mcp.model_tools import model_tools
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from mage_infra.skills import canonical_skill_names, packaged_skills_root

SKILLS = canonical_skill_names()


def _packaged(skill: str) -> bytes:
    return (packaged_skills_root() / skill / "SKILL.md").read_bytes()


def _packaged_tree(skill: str) -> dict[Path, bytes]:
    root = packaged_skills_root() / skill
    return {
        path.relative_to(root): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink() and path.name != ".DS_Store"
    }


def _ours(skill: str, extra: str = "") -> str:
    """A text of a skill that carries MAGE's marker, as an older install left it."""
    return _packaged(skill).decode() + extra


class FakeAgents:
    """What `run` answers for one agent: `mcp list` shows the servers added so far, each with the
    command it starts."""

    def __init__(self, *, list_fails: bool = False, add_fails: bool = False) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.registered: dict[str, tuple[str, ...]] = {}
        self.list_fails = list_fails
        self.add_fails = add_fails

    def __call__(self, command: Sequence[str]) -> Completed:
        self.calls.append(tuple(command))
        if tuple(command[1:3]) == ("mcp", "list"):
            if self.list_fails:
                return Completed(1, "", "cannot read settings")
            listing = [
                {"name": name, "transport": {"type": "stdio", "command": c[0], "args": list(c[1:])}}
                for name, c in self.registered.items()
            ]
            return Completed(0, json.dumps(listing), "")
        if tuple(command[1:3]) == ("mcp", "add"):
            if self.add_fails:
                return Completed(1, "", "refused")
            at = list(command).index("--")
            self.registered[command[at - 1]] = tuple(command[at + 1 :])
            return Completed(0, "", "")
        raise AssertionError(f"an unexpected command: {command}")

    def adds(self) -> list[tuple[str, ...]]:
        return [call for call in self.calls if tuple(call[1:3]) == ("mcp", "add")]


def _fake_agent(name: str = "fakeagent") -> AgentInstall:
    return AgentInstall(
        name=name,
        executable=name,
        skills_folder=Path(".fakeagent/skills"),
        mcp_add=(name, "mcp", "add"),
        mcp_list=(name, "mcp", "list"),
        mcp_remove=(name, "mcp", "remove"),
        listed_servers=servers_from_json,
        acp_command=f"{name}-acp",
        acp_install=f"install {name}-acp",
    )


def _outcomes(report: Report) -> dict[str, str]:
    return {name: result.outcome for name, result in report.agents[0].skills.items()}


def _executable(folder: Path, name: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / name
    file.write_text("#!/bin/sh\n")
    file.chmod(file.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    return folder


@pytest.fixture
def bin_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "bin"
    folder.mkdir()
    return folder


def test_setup_skills_matches_canonical_six_skills() -> None:
    assert len(mage_setup.SKILLS) == 6
    assert canonical_skill_names() == mage_setup.SKILLS


@pytest.mark.parametrize("skill", SKILLS)
def test_is_mages_returns_true_for_all_six_packaged_skills(skill: str) -> None:
    assert _is_mages(_packaged(skill)) is True


def test_the_six_skills_are_copied_recursively_where_the_agent_looks(
    home: Path, bin_folder: Path
) -> None:
    _executable(bin_folder, "fakeagent")

    report = setup([_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder))

    for skill in SKILLS:
        target_root = home / ".fakeagent/skills" / skill
        installed = {
            path.relative_to(target_root): path.read_bytes()
            for path in sorted(target_root.rglob("*"))
            if path.is_file()
        }
        assert installed == _packaged_tree(skill)
    assert _outcomes(report) == dict.fromkeys(SKILLS, "installed")


def test_recursive_install_copies_clean_skills_and_references(home: Path, bin_folder: Path) -> None:
    _executable(bin_folder, "fakeagent")

    setup([_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder))

    skills = home / ".fakeagent/skills"
    assert (skills / "mage-modeling/references/stages/system-intro.md").is_file()
    assert (skills / "mage-sysml-v2/references/syntax.md").is_file()
    assert (skills / "mage-spec-generation/references/writing-a-fill.md").is_file()
    assert (skills / "mage-code-analysis/references/deciding-what-to-specify.md").is_file()
    assert (skills / "mage-design/SKILL.md").is_file()
    assert (skills / "mage-design/references/magicgrid-process.md").is_file()
    assert (skills / "mage-design/references/model-artifact-checklist.md").is_file()
    for retired in (
        "mage-modeling/LEARNED.md",
        "mage-sysml-v2/LEARNED.md",
        "mage-sysml-v2/LICENSE",
        "mage-sysml-v2/NOTICE.md",
        "mage-spec-generation/LEARNED.md",
        "mage-spec-generation/LICENSE",
        "mage-spec-generation/NOTICE.md",
        "mage-spec-generation/references/guide.md",
        "mage-code-analysis/LICENSE",
        "mage-code-analysis/NOTICE.md",
        "mage-code-analysis/references/guide.md",
    ):
        assert not (skills / retired).exists()


def test_the_agents_own_command_registers_mage_mcp_once(home: Path, bin_folder: Path) -> None:
    _executable(bin_folder, "fakeagent")
    run = FakeAgents()

    report = setup([_fake_agent()], run=run, home=home, path=str(bin_folder))

    assert run.adds() == [("fakeagent", "mcp", "add", "mage", "--", "mage", "mcp")]
    assert report.agents[0].registration == "registered"


def test_a_second_run_changes_nothing_and_adds_nothing(home: Path, bin_folder: Path) -> None:
    _executable(bin_folder, "fakeagent")
    run = FakeAgents()
    setup([_fake_agent()], run=run, home=home, path=str(bin_folder))
    written = {file: file.stat().st_mtime_ns for file in home.rglob("*") if file.is_file()}

    report = setup([_fake_agent()], run=run, home=home, path=str(bin_folder))

    assert len(run.adds()) == 1
    assert {file: file.stat().st_mtime_ns for file in home.rglob("*") if file.is_file()} == written
    assert _outcomes(report) == dict.fromkeys(SKILLS, "unchanged")
    assert report.agents[0].registration == "already registered"


def test_a_skill_of_mage_that_differs_is_replaced_and_a_file_of_the_user_stays(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    _executable(bin_folder, "fakeagent")
    elsewhere = tmp_path / "elsewhere.md"
    elsewhere.write_text("external user note")
    folder = home / ".fakeagent/skills/mage"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(_ours("mage", "\nan older line\n"))
    (folder / "notes.md").write_text("the user's own file")

    spec_folder = home / ".fakeagent/skills/mage-spec-generation"
    (spec_folder / "references").mkdir(parents=True)
    (spec_folder / "SKILL.md").write_bytes(_packaged("mage-spec-generation"))
    (spec_folder / "references/writing-a-fill.md").write_text("an older fill guide")
    (spec_folder / "references/user-link.md").symlink_to(elsewhere)

    report = setup([_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder))

    assert (folder / "SKILL.md").read_bytes() == _packaged("mage")
    assert (folder / "notes.md").read_text() == "the user's own file"
    assert (spec_folder / "references/writing-a-fill.md").read_bytes() == (
        packaged_skills_root() / "mage-spec-generation/references/writing-a-fill.md"
    ).read_bytes()
    assert (spec_folder / "references/user-link.md").is_symlink()
    assert elsewhere.read_text() == "external user note"
    assert _outcomes(report)["mage"] == "updated"
    assert _outcomes(report)["mage-spec-generation"] == "updated"


def test_an_agent_that_is_not_installed_is_reported_and_skipped(
    home: Path, bin_folder: Path
) -> None:
    run = FakeAgents()

    report = setup([_fake_agent()], run=run, home=home, path=str(bin_folder))

    assert report.agents[0].found is False
    assert run.calls == []
    assert list(home.iterdir()) == []


def test_nothing_is_written_under_a_repository(
    home: Path, bin_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "code.py").write_text("x = 1\n")
    monkeypatch.chdir(repository)
    _executable(bin_folder, "fakeagent")

    setup([_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder))

    assert [file.name for file in repository.rglob("*")] == ["code.py"]


def test_a_listing_that_fails_registers_nothing_and_says_why(home: Path, bin_folder: Path) -> None:
    _executable(bin_folder, "fakeagent")
    run = FakeAgents(list_fails=True)

    report = setup([_fake_agent()], run=run, home=home, path=str(bin_folder))

    assert run.adds() == []
    assert report.agents[0].registration == "failed: cannot read settings"
    assert report.failed


def test_an_add_that_fails_is_reported(home: Path, bin_folder: Path) -> None:
    _executable(bin_folder, "fakeagent")

    report = setup([_fake_agent()], run=FakeAgents(add_fails=True), home=home, path=str(bin_folder))

    assert report.agents[0].registration == "failed: refused"
    assert report.failed


def test_the_report_says_which_acp_command_it_found_and_which_adapter_is_missing(
    home: Path, bin_folder: Path
) -> None:
    _executable(bin_folder, "fakeagent")
    _executable(bin_folder, "other")
    _executable(bin_folder, "other-acp")

    report = setup(
        [_fake_agent(), _fake_agent("other")],
        run=FakeAgents(),
        home=home,
        path=str(bin_folder),
    )

    first, second = report.agents
    assert first.acp_path is None
    assert second.acp_path == str(bin_folder / "other-acp")
    text = "\n".join(report.lines())
    assert "fakeagent-acp is missing: install it with install fakeagent-acp" in text
    assert f"other-acp found at {bin_folder / 'other-acp'}" in text


def test_the_report_names_what_was_installed_and_registered(home: Path, bin_folder: Path) -> None:
    _executable(bin_folder, "fakeagent")

    report = setup([_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder))

    text = "\n".join(report.lines())
    assert "fakeagent" in text
    for skill in SKILLS:
        assert f"{skill}: installed" in text
    assert "mage mcp: registered" in text


def test_the_codex_record_holds_what_its_documentation_says() -> None:
    # Sources and dates are in the comments of `mage_engine.setup`.
    codex = next(agent for agent in INSTALLS if agent.name == "codex")

    assert codex.executable == "codex"
    assert codex.skills_folder == Path(".agents/skills")
    assert codex.mcp_add == ("codex", "mcp", "add")
    assert codex.mcp_list == ("codex", "mcp", "list", "--json")


def test_the_codex_adapter_is_the_one_the_runner_starts() -> None:
    codex = next(agent for agent in INSTALLS if agent.name == "codex")

    assert (codex.acp_command,) == PROFILES["codex"].command


def test_the_names_of_the_servers_are_read_from_codex_json() -> None:
    listing = json.dumps(
        [
            {"name": "mage", "enabled": True, "transport": {"type": "stdio", "command": "mage"}},
            {"name": "docs", "enabled": True, "transport": {"type": "streamable_http"}},
        ],
        indent=2,
    )

    assert servers_from_json(listing) == {"mage": ("mage",), "docs": NotACommand()}
    assert servers_from_json("[]") == {}


def test_a_stdio_server_is_read_with_its_command_and_arguments() -> None:
    listing = json.dumps(
        [{"name": "mage", "transport": {"type": "stdio", "command": "mage", "args": ["mcp"]}}]
    )

    assert servers_from_json(listing) == {"mage": ("mage", "mcp")}


def test_the_mage_skill_names_only_tools_the_server_lists_and_each_of_them() -> None:
    text = _packaged("mage").decode()
    tools = model_tools(lambda: pytest.fail("no ports"))  # pyright: ignore[reportArgumentType]
    arguments = {name for tool in tools for name in tool.arguments.model_fields}
    named = set(re.findall(r"`([a-z_]+)`", text))
    in_the_table = set(re.findall(r"^\| `([a-z_]+)` \|", text, flags=re.MULTILINE))

    assert in_the_table == set(MODEL_TOOL_NAMES)
    assert named <= set(MODEL_TOOL_NAMES) | arguments | {"mage"}


# What the review of the epic found (finding 8): setup writes only what is its own.


def _setup_one(home: Path, bin_folder: Path, run: FakeAgents | None = None) -> Report:
    _executable(bin_folder, "fakeagent")
    return setup([_fake_agent()], run=run or FakeAgents(), home=home, path=str(bin_folder))


def test_a_skill_of_the_user_symlinked_from_another_folder_is_left_alone(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    dotfiles = tmp_path / "dotfiles/mage"
    dotfiles.mkdir(parents=True)
    (dotfiles / "SKILL.md").write_text("---\nname: mage\ndescription: mine\n---\n")
    skills = home / ".fakeagent/skills"
    skills.mkdir(parents=True)
    (skills / "mage").symlink_to(dotfiles, target_is_directory=True)

    report = _setup_one(home, bin_folder)

    assert (dotfiles / "SKILL.md").read_text() == "---\nname: mage\ndescription: mine\n---\n"
    assert [file.name for file in dotfiles.iterdir()] == ["SKILL.md"]
    assert _outcomes(report)["mage"] == "kept yours"
    assert f"kept yours: {skills / 'mage'}" in "\n".join(report.lines())
    assert report.failed


def test_a_skill_file_that_is_a_symlink_is_not_written_through(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere.md"
    elsewhere.write_text(_ours("mage"))  # even one that carries the marker
    folder = home / ".fakeagent/skills/mage"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").symlink_to(elsewhere)

    report = _setup_one(home, bin_folder)

    assert elsewhere.read_text() == _ours("mage")
    assert (folder / "SKILL.md").is_symlink()
    assert _outcomes(report)["mage"] == "kept yours"


def test_a_skill_without_the_marker_is_the_users_and_is_kept(home: Path, bin_folder: Path) -> None:
    folder = home / ".fakeagent/skills/mage-modeling"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: mage-modeling\ndescription: my own\n---\n")

    report = _setup_one(home, bin_folder)

    assert (folder / "SKILL.md").read_text().endswith("my own\n---\n")
    assert not (folder / "references").exists()
    assert _outcomes(report) == {
        **dict.fromkeys(SKILLS, "installed"),
        "mage-modeling": "kept yours",
    }
    assert report.failed


def test_a_directory_where_the_skill_file_should_be_is_kept_and_does_not_crash(
    home: Path, bin_folder: Path
) -> None:
    (home / ".fakeagent/skills/mage/SKILL.md").mkdir(parents=True)

    report = _setup_one(home, bin_folder)

    assert _outcomes(report) == {**dict.fromkeys(SKILLS, "installed"), "mage": "kept yours"}
    assert report.failed


def test_an_agent_folder_that_is_a_file_fails_that_agent_and_the_others_still_run(
    home: Path, bin_folder: Path
) -> None:
    (home / ".fakeagent").write_text("a file where a folder should be")
    _executable(bin_folder, "fakeagent")
    _executable(bin_folder, "other")

    other = replace(_fake_agent("other"), skills_folder=Path(".other/skills"))

    report = setup([_fake_agent(), other], run=FakeAgents(), home=home, path=str(bin_folder))

    first, second = report.agents
    assert all(r.outcome == "failed" and r.reason for r in first.skills.values())
    assert "  skill mage: failed: " in "\n".join(report.lines())
    assert {r.outcome for r in second.skills.values()} == {"installed"}
    assert report.failed


def test_a_server_named_mage_that_starts_something_else_is_reported_and_left_alone(
    home: Path, bin_folder: Path
) -> None:
    run = FakeAgents()
    run.registered["mage"] = ("othertool", "serve")

    report = _setup_one(home, bin_folder, run)

    assert run.adds() == []
    assert report.agents[0].registration == (
        "registered with another command: othertool serve; left as it is"
    )
    assert report.failed


def test_a_server_named_mage_with_mages_command_is_already_registered(
    home: Path, bin_folder: Path
) -> None:
    run = FakeAgents()
    run.registered["mage"] = ("mage", "mcp")

    report = _setup_one(home, bin_folder, run)

    assert report.agents[0].registration == "already registered"
    assert not report.failed


def test_a_listing_that_gives_names_only_counts_a_server_named_mage_as_registered(
    home: Path, bin_folder: Path
) -> None:
    _executable(bin_folder, "fakeagent")

    def names_only(_listing: str) -> Servers:
        return {"mage": None}

    agent = replace(_fake_agent(), listed_servers=names_only)

    report = setup([agent], run=FakeAgents(), home=home, path=str(bin_folder))

    assert report.agents[0].registration == "already registered"


def test_the_modeling_skill_is_installed_with_its_stage_files_byte_for_byte(
    home: Path, bin_folder: Path
) -> None:
    _setup_one(home, bin_folder)

    stages = home / ".fakeagent/skills/mage-modeling/references/stages"
    installed = {file.name: file.read_bytes() for file in stages.iterdir()}
    packaged_stages = {
        file.name: file.read_bytes()
        for file in (packaged_skills_root() / "mage-modeling/references/stages").iterdir()
        if file.is_file()
    }
    assert installed == packaged_stages
    workflows = home / ".fakeagent/skills/mage/references/workflows"
    installed_workflows = {file.name: file.read_bytes() for file in workflows.iterdir()}
    packaged_workflows = {
        file.name: file.read_bytes()
        for file in (packaged_skills_root() / "mage/references/workflows").iterdir()
        if file.is_file()
    }
    assert installed_workflows == packaged_workflows
    assert installed_workflows != {}


def test_every_stage_file_the_modeling_skill_names_is_installed_and_none_is_unnamed(
    home: Path, bin_folder: Path
) -> None:
    _setup_one(home, bin_folder)

    folder = home / ".fakeagent/skills/mage-modeling"
    named = set(re.findall(r"`references/stages/([a-z-]+\.md)`", (folder / "SKILL.md").read_text()))
    installed = {file.name for file in (folder / "references/stages").iterdir()}
    assert named == installed
    assert installed != set()


def test_the_skills_point_into_no_path_of_mages_source() -> None:
    for skill in SKILLS:
        text = _packaged(skill).decode()
        assert "packages/" not in text
        assert "mage_modeling" not in text
        assert "VENDORED" not in text


def test_a_nested_managed_dir_symlink_is_not_written_through(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    folder = home / ".fakeagent/skills/mage-modeling"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(_ours("mage-modeling", "\nan older line\n"))
    (folder / "references").symlink_to(elsewhere, target_is_directory=True)

    report = _setup_one(home, bin_folder)

    assert list(elsewhere.iterdir()) == []
    assert (folder / "SKILL.md").read_text().endswith("an older line\n")
    assert _outcomes(report)["mage-modeling"] == "kept yours"
    assert report.failed


def test_a_nested_managed_file_symlink_is_not_written_through(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "guide.md"
    elsewhere.write_text("user guide")
    folder = home / ".fakeagent/skills/mage-spec-generation"
    (folder / "references").mkdir(parents=True)
    (folder / "SKILL.md").write_text(_ours("mage-spec-generation", "\nan older line\n"))
    (folder / "references/writing-a-fill.md").symlink_to(elsewhere)

    report = _setup_one(home, bin_folder)

    assert elsewhere.read_text() == "user guide"
    assert (folder / "SKILL.md").read_text().endswith("an older line\n")
    assert (folder / "references/writing-a-fill.md").is_symlink()
    assert _outcomes(report)["mage-spec-generation"] == "kept yours"
    assert report.failed


def test_a_second_run_leaves_all_recursive_skill_files_unchanged(
    home: Path, bin_folder: Path
) -> None:
    _setup_one(home, bin_folder)
    written = {file: file.stat().st_mtime_ns for file in home.rglob("*") if file.is_file()}

    report = _setup_one(home, bin_folder)

    assert {file: file.stat().st_mtime_ns for file in home.rglob("*") if file.is_file()} == written
    assert _outcomes(report) == dict.fromkeys(SKILLS, "unchanged")


def test_setup_writes_nothing_outside_the_home_it_is_given(
    home: Path, bin_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    def tree() -> set[Path]:
        return {p for p in tmp_path.rglob("*") if home not in p.parents and p != home}

    _executable(bin_folder, "fakeagent")
    before = tree()
    _setup_one(home, bin_folder)

    assert tree() == before


def test_the_report_says_each_path_written_whether_mage_is_on_the_path_and_how_to_undo(
    home: Path, bin_folder: Path
) -> None:
    _executable(bin_folder, "mage")

    text = "\n".join(_setup_one(home, bin_folder).lines())

    skills = home / ".fakeagent/skills"
    for skill in SKILLS:
        assert f"skill {skill}: installed at {skills / skill}" in text
    assert f"mage found at {bin_folder / 'mage'}" in text
    assert "to undo: fakeagent mcp remove mage" in text
    expected_folders = " and ".join(str(skills / skill) for skill in SKILLS)
    assert f"to undo: delete {expected_folders}" in text


def test_the_report_says_when_mage_is_not_on_the_path(home: Path, bin_folder: Path) -> None:
    text = "\n".join(_setup_one(home, bin_folder).lines())

    assert "mage is missing from the PATH" in text
    assert "mage mcp" in text


def test_the_undo_step_names_no_folder_that_is_the_users(home: Path, bin_folder: Path) -> None:
    folder = home / ".fakeagent/skills/mage"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("mine")

    text = "\n".join(_setup_one(home, bin_folder).lines())

    undo = [line.strip() for line in text.splitlines() if "delete" in line]
    expected = " and ".join(str(home / ".fakeagent/skills" / s) for s in SKILLS if s != "mage")
    assert undo == [f"to undo: delete {expected}"]


def test_the_codex_record_names_the_command_that_removes_a_server() -> None:
    # `codex mcp remove --help`, read on 2026-12-04: `Usage: codex mcp remove [OPTIONS] <NAME>`.
    codex = next(agent for agent in INSTALLS if agent.name == "codex")

    assert codex.mcp_remove == ("codex", "mcp", "remove")


@pytest.mark.parametrize("skill", ["mage", "mage-modeling", "mage-design"])
def test_each_skill_says_a_session_mage_started_does_not_use_it(skill: str) -> None:
    text = " ".join(_packaged(skill).decode().split())
    # What MAGE's own sessions begin with, from the code that writes it.
    first_lines = (piece_line("").strip(), review_line("").strip())

    assert first_lines == ("Piece of work:", "Review of the piece of work:")
    for line in first_lines:
        assert line in text


@pytest.mark.parametrize("skill", SKILLS)
def test_each_skill_carries_the_marker_that_makes_it_mages(skill: str) -> None:
    text = _packaged(skill).decode()

    assert text.startswith("---\n")
    front = text.split("\n---\n", 1)[0].splitlines()
    assert "metadata:" in front
    assert '  mage-managed: "true"' in front


def test_a_command_that_does_not_exist_is_a_failed_run_not_an_exception() -> None:
    done = run_command(("/no/such/command-of-mage",))

    assert done.returncode != 0
    assert done.stderr


def test_a_command_that_takes_too_long_is_a_failed_run_that_says_so() -> None:
    done = run_command((sys.executable, "-c", "import time; time.sleep(30)"), timeout_s=0.3)

    assert done.returncode != 0
    assert "timed out after 0.3 s" in done.stderr


def test_a_command_that_runs_gives_its_output() -> None:
    done = run_command((sys.executable, "-c", "print('hi')"))

    assert (done.returncode, done.stdout.strip()) == (0, "hi")


# What the second pass of the review found (findings 5 to 7).


def test_a_skill_folder_holding_the_users_files_and_no_skill_file_is_kept_yours(
    home: Path, bin_folder: Path
) -> None:
    folder = home / ".fakeagent/skills/mage"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("the user's own")

    report = _setup_one(home, bin_folder)
    text = "\n".join(report.lines())

    assert _outcomes(report)["mage"] == "kept yours"
    assert [p.name for p in folder.iterdir()] == ["notes.txt"]
    assert f"skill mage: kept yours: {folder}" in text
    assert re.search(rf"delete .*{re.escape(str(folder))}(?!-)", text) is None  # not undone
    assert report.failed


def test_an_empty_skill_folder_is_installed_over(home: Path, bin_folder: Path) -> None:
    (home / ".fakeagent/skills/mage").mkdir(parents=True)

    assert _outcomes(_setup_one(home, bin_folder))["mage"] == "installed"


@pytest.mark.parametrize(
    "leaving", ["notes.md", "references/notes.txt", "references/stages/mine.md"]
)
def test_a_folder_with_a_name_that_is_not_packaged_is_the_users(
    home: Path, bin_folder: Path, leaving: str
) -> None:
    folder = home / ".fakeagent/skills/mage-modeling"
    (folder / leaving).parent.mkdir(parents=True)
    (folder / leaving).write_text("the user's own")

    report = _setup_one(home, bin_folder)

    assert _outcomes(report)["mage-modeling"] == "kept yours"
    assert not (folder / "SKILL.md").exists()
    assert (folder / leaving).read_text() == "the user's own"


class ListedAs(FakeAgents):
    """An agent whose listing holds a server `mage` of a given transport."""

    def __init__(self, transport: dict[str, object]) -> None:
        super().__init__()
        self.transport = transport

    def __call__(self, command: Sequence[str]) -> Completed:
        if tuple(command[1:3]) == ("mcp", "list"):
            return Completed(0, json.dumps([{"name": "mage", "transport": self.transport}]), "")
        return super().__call__(command)


def test_a_server_named_mage_that_is_a_url_is_the_users_and_is_not_offered_for_removal(
    home: Path, bin_folder: Path
) -> None:
    run = ListedAs({"type": "streamable_http", "url": "https://example.test/mcp"})

    report = _setup_one(home, bin_folder, run)
    text = "\n".join(report.lines())

    assert run.adds() == []
    assert report.agents[0].registration == "registered as something else: left as it is"
    assert report.failed
    assert "mcp remove" not in text


def test_a_listing_of_names_only_says_to_check_what_the_server_starts_before_removing_it(
    home: Path, bin_folder: Path
) -> None:
    _executable(bin_folder, "fakeagent")

    def names_only(_listing: str) -> Servers:
        return {"mage": None}

    agent = replace(_fake_agent(), listed_servers=names_only)

    report = setup([agent], run=FakeAgents(), home=home, path=str(bin_folder))
    text = "\n".join(report.lines())

    assert report.agents[0].registration == "already registered"
    assert "to undo: fakeagent mcp remove mage" in text
    assert "check what it starts first" in text


def test_a_server_that_was_registered_with_mages_command_has_a_plain_undo_line(
    home: Path, bin_folder: Path
) -> None:
    run = FakeAgents()
    run.registered["mage"] = ("mage", "mcp")

    text = "\n".join(_setup_one(home, bin_folder, run).lines())

    assert "to undo: fakeagent mcp remove mage" in text
    assert "check what it starts first" not in text


def test_a_directory_at_a_nested_managed_file_is_found_before_anything_is_written(
    home: Path, bin_folder: Path
) -> None:
    folder = home / ".fakeagent/skills/mage-modeling"
    (folder / "references/stages/system-intro.md").mkdir(parents=True)
    (folder / "references/stages/system-task.md").write_text("an edited stage")
    (folder / "SKILL.md").write_text(_ours("mage-modeling", "\nan older text\n"))

    report = _setup_one(home, bin_folder)

    assert _outcomes(report)["mage-modeling"] == "kept yours"
    assert (folder / "references/stages/system-task.md").read_text() == "an edited stage"
    assert (folder / "SKILL.md").read_text().endswith("an older text\n")
    assert report.failed


def test_project_mode_installs_skills_under_project_repository_and_leaves_home_empty(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _executable(bin_folder, "fakeagent")

    report = setup(
        [_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder), project=project
    )

    assert list(home.iterdir()) == []
    for skill in SKILLS:
        copied = project / ".fakeagent/skills" / skill / "SKILL.md"
        assert copied.read_bytes() == _packaged(skill)
    assert _outcomes(report) == dict.fromkeys(SKILLS, "installed")
    assert not report.failed


@pytest.mark.parametrize("use_project", [False, True], ids=["home", "project"])
@pytest.mark.parametrize("ancestor", [".fakeagent", ".fakeagent/skills"])
def test_symlinked_ancestor_directory_is_kept_without_creating_dirs(
    home: Path, bin_folder: Path, tmp_path: Path, use_project: bool, ancestor: str
) -> None:
    external = tmp_path / "external"
    external.mkdir()
    base = tmp_path / "project" if use_project else home
    base.mkdir(exist_ok=True)
    link = base / ancestor
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(external, target_is_directory=True)
    _executable(bin_folder, "fakeagent")

    report = setup(
        [_fake_agent()],
        run=FakeAgents(),
        home=home,
        path=str(bin_folder),
        project=base if use_project else None,
    )

    assert list(external.iterdir()) == []
    assert _outcomes(report) == dict.fromkeys(SKILLS, "kept yours")
    assert all(result.path == link for result in report.agents[0].skills.values())
    assert report.failed


def test_symlinked_project_directory_is_rejected_without_writing_into_target(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    external = tmp_path / "external"
    external.mkdir()
    project = tmp_path / "project-link"
    project.symlink_to(external, target_is_directory=True)
    _executable(bin_folder, "fakeagent")

    report = setup(
        [_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder), project=project
    )

    assert list(external.iterdir()) == []
    assert list(home.iterdir()) == []
    assert _outcomes(report) == dict.fromkeys(SKILLS, "kept yours")
    assert all(result.path == project for result in report.agents[0].skills.values())
    assert report.failed


def test_hardlinked_skill_and_managed_file_are_kept_without_modifying_targets(
    home: Path, bin_folder: Path, tmp_path: Path
) -> None:
    ext_skill = tmp_path / "external_skill.md"
    ext_skill_text = _ours("mage", "\nextra line\n")
    ext_skill.write_text(ext_skill_text)
    mage_dir = home / ".fakeagent/skills/mage"
    mage_dir.mkdir(parents=True)
    os.link(ext_skill, mage_dir / "SKILL.md")

    ext_guide = tmp_path / "external_guide.md"
    ext_guide.write_text("external guide text")
    spec_dir = home / ".fakeagent/skills/mage-spec-generation"
    (spec_dir / "references").mkdir(parents=True)
    (spec_dir / "SKILL.md").write_text(_ours("mage-spec-generation", "\nan older line\n"))
    os.link(ext_guide, spec_dir / "references/writing-a-fill.md")

    report = _setup_one(home, bin_folder)

    assert _outcomes(report)["mage"] == "kept yours"
    assert _outcomes(report)["mage-spec-generation"] == "kept yours"
    assert ext_skill.read_text() == ext_skill_text
    assert ext_guide.read_text() == "external guide text"
    assert (spec_dir / "SKILL.md").read_text().endswith("an older line\n")
    assert report.failed


def test_skill_md_is_written_first_so_interrupted_install_recovers_on_rerun(
    home: Path, bin_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged_keys = list(mage_setup._packaged_files(packaged_skills_root() / "mage-modeling"))  # pyright: ignore[reportPrivateUsage]
    assert packaged_keys[0] == Path("SKILL.md")

    written_order: list[Path] = []
    real_install_skill = mage_setup._install_skill  # pyright: ignore[reportPrivateUsage]

    def fail_on_second_file(skill: str, root: Path) -> mage_setup.SkillResult:
        if skill != "mage-modeling":
            return real_install_skill(skill, root)
        packaged = mage_setup._packaged_files(packaged_skills_root() / skill)  # pyright: ignore[reportPrivateUsage]
        for index, (rel, content) in enumerate(packaged.items()):
            written_order.append(rel)
            if index == 1:
                raise OSError(13, "simulated interruption", str(root / rel))
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        return mage_setup.SkillResult("installed", root)

    monkeypatch.setattr(mage_setup, "_install_skill", fail_on_second_file)
    _executable(bin_folder, "fakeagent")
    first = setup([_fake_agent()], run=FakeAgents(), home=home, path=str(bin_folder))

    assert written_order[:2] == [Path("SKILL.md"), packaged_keys[1]]
    assert _outcomes(first)["mage-modeling"] == "failed"
    assert (home / ".fakeagent/skills/mage-modeling/SKILL.md").is_file()

    monkeypatch.undo()
    second = _setup_one(home, bin_folder)

    assert _outcomes(second)["mage-modeling"] == "updated"
    assert not second.failed
    installed_dir = home / ".fakeagent/skills/mage-modeling"
    for rel, expected in _packaged_tree("mage-modeling").items():
        assert (installed_dir / rel).read_bytes() == expected


@pytest.mark.parametrize("swap_kind", ["file", "parent_dir"])
def test_post_preflight_symlink_swap_during_write_is_refused(
    home: Path, bin_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swap_kind: str
) -> None:
    external = tmp_path / "external"
    external.mkdir()
    outside_target = external / "guide.md"
    outside_target.write_text("do not overwrite")
    skill_dir = home / ".fakeagent/skills/mage-spec-generation"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(_ours("mage-spec-generation", "\nstale\n"))

    refs_dir = skill_dir / "references"
    original_mkdir = Path.mkdir
    swapped = False

    def swap_during_write_loop(
        self: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        nonlocal swapped
        original_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)
        if not swapped and self == refs_dir:
            swapped = True
            if swap_kind == "parent_dir":
                self.rmdir()
                self.symlink_to(external, target_is_directory=True)
            else:
                (self / "writing-a-fill.md").symlink_to(outside_target)

    monkeypatch.setattr(Path, "mkdir", swap_during_write_loop)
    report = _setup_one(home, bin_folder)

    assert swapped
    assert _outcomes(report)["mage-spec-generation"] == "kept yours"
    assert outside_target.read_text() == "do not overwrite"
    assert report.failed


def test_setup_prunes_legacy_mage_modeling_stages_while_preserving_user_files(
    home: Path, bin_folder: Path
) -> None:
    first = _setup_one(home, bin_folder)
    assert not first.failed

    skill_dir = home / ".fakeagent/skills/mage-modeling"
    legacy_dir = skill_dir / "stages"
    legacy_dir.mkdir()
    legacy_stage = legacy_dir / "system-intro.md"
    legacy_stage.write_text("stale stage")
    user_stage_note = legacy_dir / "my-notes.md"
    user_stage_note.write_text("keep my stage notes")
    user_root_note = skill_dir / "notes.md"
    user_root_note.write_text("keep root notes")

    with_user_file = _setup_one(home, bin_folder)
    assert not with_user_file.failed
    assert _outcomes(with_user_file)["mage-modeling"] == "updated"
    assert not legacy_stage.exists()
    assert user_stage_note.read_text() == "keep my stage notes"
    assert legacy_dir.is_dir()
    assert user_root_note.read_text() == "keep root notes"

    user_stage_note.unlink()
    legacy_stage.write_text("stale stage again")
    empty_dir_cleanup = _setup_one(home, bin_folder)
    assert not empty_dir_cleanup.failed
    assert _outcomes(empty_dir_cleanup)["mage-modeling"] == "updated"
    assert not legacy_stage.exists()
    assert not legacy_dir.exists()
    assert user_root_note.read_text() == "keep root notes"


@pytest.mark.parametrize("trap_kind", ["symlink", "hardlink"])
def test_setup_refuses_symlink_or_hardlink_at_retired_path(
    home: Path, bin_folder: Path, tmp_path: Path, trap_kind: str
) -> None:
    _setup_one(home, bin_folder)
    external = tmp_path / "external.md"
    external.write_text("keep external target")

    skill_dir = home / ".fakeagent/skills/mage-modeling"
    legacy_dir = skill_dir / "stages"
    legacy_dir.mkdir()
    trap = legacy_dir / "system-intro.md"
    if trap_kind == "symlink":
        trap.symlink_to(external)
    else:
        os.link(external, trap)

    report = _setup_one(home, bin_folder)
    assert _outcomes(report)["mage-modeling"] == "kept yours"
    assert report.failed
    assert trap.is_symlink() if trap_kind == "symlink" else trap.exists()
    assert external.read_text() == "keep external target"


def test_setup_never_prunes_retired_paths_inside_user_owned_skill(
    home: Path, bin_folder: Path
) -> None:
    skill_dir = home / ".fakeagent/skills/mage-modeling"
    (skill_dir / "stages").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("# My custom mage-modeling\n")
    (skill_dir / "stages/system-intro.md").write_text("user content")

    report = _setup_one(home, bin_folder)
    assert _outcomes(report)["mage-modeling"] == "kept yours"
    assert (skill_dir / "stages/system-intro.md").read_text() == "user content"


def test_setup_upgrade_prunes_all_retired_vendored_files_while_keeping_user_notes(
    home: Path, bin_folder: Path
) -> None:
    first = _setup_one(home, bin_folder)
    assert not first.failed

    skills = home / ".fakeagent/skills"
    retired_files = (
        "mage-modeling/LEARNED.md",
        "mage-sysml-v2/LEARNED.md",
        "mage-sysml-v2/LICENSE",
        "mage-sysml-v2/NOTICE.md",
        "mage-spec-generation/LEARNED.md",
        "mage-spec-generation/LICENSE",
        "mage-spec-generation/NOTICE.md",
        "mage-spec-generation/references/guide.md",
        "mage-code-analysis/LICENSE",
        "mage-code-analysis/NOTICE.md",
        "mage-code-analysis/references/guide.md",
        "mage-code-analysis/references/deep-analysis.md",
    )
    for rel in retired_files:
        path = skills / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("legacy MAGE artifact")
    (skills / "mage-spec-generation/notes.md").write_text("user notes stay")

    report = _setup_one(home, bin_folder)
    assert not report.failed
    for skill_name in (
        "mage-modeling",
        "mage-sysml-v2",
        "mage-spec-generation",
        "mage-code-analysis",
    ):
        assert _outcomes(report)[skill_name] == "updated"
    for rel in retired_files:
        assert not (skills / rel).exists(), f"retired file still present: {rel}"
    assert (skills / "mage-spec-generation/notes.md").read_text() == "user notes stay"


def test_installs_remains_codex_only() -> None:
    assert INSTALLS == (CODEX,)


@pytest.mark.parametrize(
    ("present", "expected_snippet", "absent_snippet"),
    [
        ("claude", "claude plugin install mage", "agy plugin install"),
        ("agy", "agy plugin install", "claude plugin install"),
    ],
)
def test_setup_emits_single_line_plugin_hint_when_claude_or_agy_is_on_path(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    present: str,
    expected_snippet: str,
    absent_snippet: str,
) -> None:
    def fake_which(command: str, mode: int = os.F_OK, path: str | None = None) -> str | None:
        del mode, path
        return f"/usr/local/bin/{command}" if command == present else None

    monkeypatch.setattr(shutil, "which", fake_which)

    report = setup(INSTALLS, run=FakeAgents(), home=home)
    lines = report.lines()
    hint_lines = [line for line in lines if expected_snippet in line]

    assert not report.failed
    assert len(hint_lines) == 1
    assert "plugin/" in hint_lines[0]
    assert absent_snippet not in "\n".join(lines)


def test_setup_omits_plugin_hints_when_neither_claude_nor_agy_is_on_path(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_which(command: str, mode: int = os.F_OK, path: str | None = None) -> str | None:
        del command, mode, path
        return None

    monkeypatch.setattr(shutil, "which", no_which)

    report = setup(INSTALLS, run=FakeAgents(), home=home)
    text = "\n".join(report.lines())

    assert not report.failed
    assert "claude plugin install" not in text
    assert "agy plugin install" not in text
