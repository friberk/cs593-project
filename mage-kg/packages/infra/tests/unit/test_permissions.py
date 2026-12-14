"""What a session is permitted (`mage_infra.agents.permissions.permit`): one rule a test, and the
paths that try to leave what it may read or write."""

import ast
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.agents import TurnRequest
from mage_core.testing.agents import a_request
from mage_infra.agents import permissions as permissions_mod
from mage_infra.agents.permissions import permit
from mage_infra.agents.sessions import Asked, ToolServer
from mage_infra.skills import packaged_skills_root

TOOLS = ToolServer(name="mage", command=("mage-mcp",), env={})


@pytest.fixture
def request_(tmp_path: Path) -> TurnRequest:
    """A piece of work whose checkout holds one model file and its `.git` pointer, over a
    repository that kept `services/billing.py` and not `.env`."""
    request = a_request(tmp_path, message_id="behavior/Bookshop/behavior.after.0")
    (request.checkout / "Bookshop.sysml").write_text("package Bookshop;\n")
    (request.checkout / ".git").write_text("gitdir: /elsewhere/store\n")
    repository = request.repository
    (repository / "services").mkdir(parents=True)
    (repository / "services" / "billing.py").write_text("def issue_invoice(): ...\n")
    (repository / ".env").write_text("PAYMENT_KEY=secret\n")
    return replace(request, kept=frozenset({"services/billing.py"}))


def a_call(server: str | None, tool: str = "submit") -> Asked:
    return Asked(kind="other", paths=(), server=server, tool=tool)


def test_a_call_of_mages_own_server_is_allowed(request_: TurnRequest) -> None:
    assert permit(request_, TOOLS)(a_call("mage"))


def test_a_call_of_another_server_is_refused(request_: TurnRequest) -> None:
    assert not permit(request_, TOOLS)(a_call("github"))


@pytest.mark.parametrize("kind", ["execute", "edit", "read"])
def test_a_call_of_mages_own_server_with_a_location_is_refused(
    request_: TurnRequest, kind: str
) -> None:
    """An MCP call names no file: one that carries a location is something else."""
    asked = Asked(kind=kind, paths=(request_.checkout / "Bookshop.sysml",), server="mage", tool="x")
    assert not permit(request_, TOOLS)(asked)


def read(*paths: Path) -> Asked:
    return Asked(kind="read", paths=paths, server=None, tool=None)


def test_a_read_inside_the_checkout_is_allowed(request_: TurnRequest) -> None:
    decide = permit(request_, TOOLS)
    assert decide(read(request_.checkout / "Bookshop.sysml"))
    assert decide(read(request_.checkout / "Bookshop" / "Billing.sysml"))  # not there yet


def test_a_read_of_a_kept_file_of_the_repository_is_allowed(request_: TurnRequest) -> None:
    assert permit(request_, TOOLS)(read(request_.repository / "services" / "billing.py"))


def test_a_read_under_the_packaged_skills_folder_is_allowed(request_: TurnRequest) -> None:
    skill = min(packaged_skills_root().rglob("SKILL.md"))
    assert permit(request_, TOOLS)(read(skill))


def test_custom_skill_roots_allow_reads_and_refuse_sibling_escapes_and_edits(
    request_: TurnRequest, tmp_path: Path
) -> None:
    root_a = tmp_path / "skills_a"
    root_b = tmp_path / "skills_b"
    sibling = tmp_path / "skills_a_sibling"
    (root_a / "mage").mkdir(parents=True)
    (root_b / "mage-modeling").mkdir(parents=True)
    sibling.mkdir(parents=True)
    skill_a = root_a / "mage" / "SKILL.md"
    skill_b = root_b / "mage-modeling" / "SKILL.md"
    sibling_file = sibling / "SKILL.md"
    skill_a.write_text("# mage\n")
    skill_b.write_text("# mage-modeling\n")
    sibling_file.write_text("# sibling\n")
    (root_a / "mage" / "escape.md").symlink_to(request_.repository / ".env")

    decide = permit(request_, TOOLS, skill_roots=(root_a, root_b))
    assert decide(read(skill_a))
    assert decide(read(skill_b))
    assert not decide(read(sibling_file))
    assert not decide(read(root_a / "mage" / "escape.md"))
    assert not decide(edit(skill_a))
    assert not decide(edit(skill_b))


def test_empty_skill_roots_refuses_packaged_skills_reads(request_: TurnRequest) -> None:
    assert not permit(request_, TOOLS, skill_roots=())(
        read(min(packaged_skills_root().rglob("SKILL.md")))
    )


def test_default_skill_roots_has_no_legacy_specular_fallback() -> None:
    assert not hasattr(permissions_mod, "SPECULAR")


def test_a_read_of_a_file_the_walk_did_not_keep_is_refused(request_: TurnRequest) -> None:
    assert not permit(request_, TOOLS)(read(request_.repository / ".env"))


def test_a_read_outside_the_checkout_the_kept_files_and_the_skills_is_refused(
    request_: TurnRequest, tmp_path: Path
) -> None:
    decide = permit(request_, TOOLS)
    assert not decide(read(tmp_path / "elsewhere.txt"))
    assert not decide(read(Path("/etc/passwd")))
    assert not decide(read(request_.repository))  # the repository's folder is no kept file


def test_a_read_is_refused_when_one_of_its_paths_is(request_: TurnRequest) -> None:
    allowed = request_.checkout / "Bookshop.sysml"
    assert not permit(request_, TOOLS)(read(allowed, request_.repository / ".env"))


def test_a_read_of_the_checkouts_dotted_names_is_refused(request_: TurnRequest) -> None:
    """The checkout's `.git` leads to the whole store: no agent sees it."""
    decide = permit(request_, TOOLS)
    assert not decide(read(request_.checkout / ".git"))
    assert not decide(read(request_.checkout / ".mage" / "anything"))


def test_a_checkout_reached_through_a_symlink_is_allowed(
    request_: TurnRequest, tmp_path: Path
) -> None:
    linked = tmp_path / "linked-checkout"
    linked.symlink_to(request_.checkout, target_is_directory=True)
    request = replace(request_, checkout=linked)
    decide = permit(request, TOOLS)
    assert decide(read(request_.checkout / "Bookshop.sysml"))  # resolved by the adapter
    assert decide(read(linked / "Bookshop.sysml"))  # or not


def test_a_path_with_dotdot_that_leaves_the_checkout_is_refused(request_: TurnRequest) -> None:
    decide = permit(request_, TOOLS)
    assert not decide(read(request_.checkout / ".." / "repository" / ".env"))
    assert not decide(read(request_.checkout / "Bookshop" / ".." / ".." / "notes" / "x.md"))


def test_a_link_inside_the_checkout_that_leads_out_of_it_is_refused(
    request_: TurnRequest,
) -> None:
    (request_.checkout / "key").symlink_to(request_.repository / ".env")
    (request_.checkout / "up").symlink_to(request_.repository, target_is_directory=True)
    decide = permit(request_, TOOLS)
    assert not decide(read(request_.checkout / "key"))
    assert not decide(read(request_.checkout / "up" / ".env"))


def test_a_kept_link_to_a_file_the_walk_did_not_keep_is_refused(request_: TurnRequest) -> None:
    (request_.repository / "services" / "config.py").symlink_to(request_.repository / ".env")
    request = replace(request_, kept=request_.kept | {"services/config.py"})
    assert not permit(request, TOOLS)(read(request.repository / "services" / "config.py"))


def test_a_repository_path_with_a_space_and_an_accent_is_read(tmp_path: Path) -> None:
    request = a_request(tmp_path, message_id="m")
    repository = tmp_path / "Mon dépôt"
    (repository / "docs").mkdir(parents=True)
    (repository / "docs" / "café notes.md").write_text("Every paid order gets an invoice.\n")
    request = replace(request, repository=repository, kept=frozenset({"docs/café notes.md"}))
    assert permit(request, TOOLS)(read(repository / "docs" / "café notes.md"))


def edit(*paths: Path) -> Asked:
    return Asked(kind="edit", paths=paths, server=None, tool=None)


def test_an_edit_inside_the_checkout_is_allowed(request_: TurnRequest) -> None:
    decide = permit(request_, TOOLS)
    assert decide(edit(request_.checkout / "Bookshop.sysml"))
    assert decide(edit(request_.checkout / "Bookshop" / "Billing.sysml"))  # a new file


def test_an_edit_outside_the_checkout_is_refused(request_: TurnRequest, tmp_path: Path) -> None:
    decide = permit(request_, TOOLS)
    assert not decide(edit(request_.repository / "services" / "billing.py"))  # kept, read-only
    assert not decide(edit(min(packaged_skills_root().rglob("SKILL.md"))))
    assert not decide(edit(tmp_path / "beside-the-checkout.txt"))
    assert not decide(edit(request_.checkout / ".." / "beside-the-checkout.txt"))


def test_an_edit_of_the_checkouts_git_pointer_or_a_dotted_top_level_name_is_refused(
    request_: TurnRequest,
) -> None:
    decide = permit(request_, TOOLS)
    assert not decide(edit(request_.checkout / ".git"))
    assert not decide(edit(request_.checkout / ".mage" / "state.json"))
    assert not decide(edit(request_.checkout / "Bookshop" / ".." / ".git"))


def test_an_edit_of_the_checkout_itself_is_refused(request_: TurnRequest) -> None:
    assert not permit(request_, TOOLS)(edit(request_.checkout))


def test_an_edit_is_refused_when_one_of_its_paths_is(request_: TurnRequest) -> None:
    allowed = request_.checkout / "Bookshop.sysml"
    assert not permit(request_, TOOLS)(edit(allowed, Path("/etc/hosts")))


def test_the_checkout_is_the_one_there_when_the_permits_were_made(
    request_: TurnRequest, tmp_path: Path
) -> None:
    """A checkout replaced by a link afterwards leads nowhere the permits allow."""
    decide = permit(request_, TOOLS)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    request_.checkout.rename(tmp_path / "moved")
    request_.checkout.symlink_to(elsewhere, target_is_directory=True)

    assert not decide(edit(elsewhere / "Bookshop.sysml"))
    assert not decide(edit(request_.checkout / "Bookshop.sysml"))
    assert not decide(read(elsewhere / "Bookshop.sysml"))


def test_an_edit_through_a_link_that_leads_out_of_the_checkout_is_refused(
    request_: TurnRequest,
) -> None:
    (request_.checkout / "up").symlink_to(request_.repository, target_is_directory=True)
    assert not permit(request_, TOOLS)(edit(request_.checkout / "up" / "services" / "new.py"))


def test_an_edit_in_a_checkout_reached_through_a_symlink_is_allowed(
    request_: TurnRequest, tmp_path: Path
) -> None:
    linked = tmp_path / "linked-checkout"
    linked.symlink_to(request_.checkout, target_is_directory=True)
    decide = permit(replace(request_, checkout=linked), TOOLS)
    assert decide(edit(request_.checkout / "Bookshop.sysml"))
    assert decide(edit(linked / "Bookshop" / "Billing.sysml"))


def test_a_reviewer_is_allowed_no_edit(request_: TurnRequest) -> None:
    decide = permit(request_, TOOLS, edits=False)
    assert not decide(edit(request_.checkout / "Bookshop.sysml"))
    assert decide(read(request_.checkout / "Bookshop.sysml"))
    assert decide(a_call("mage"))


@pytest.mark.parametrize("kind", ["execute", "fetch", "delete", "move", "search", "other"])
def test_a_shell_the_web_and_every_other_kind_are_refused(request_: TurnRequest, kind: str) -> None:
    asked = Asked(kind=kind, paths=(request_.checkout / "Bookshop.sysml",), server=None, tool=None)
    assert not permit(request_, TOOLS)(asked)


@pytest.mark.parametrize("server", [None, "mage"])
@pytest.mark.parametrize("kind", [None, ""])
def test_a_call_whose_start_the_session_never_saw_is_refused(
    request_: TurnRequest, kind: str | None, server: str | None
) -> None:
    """The adapter builds `Asked` from the calls it kept by id; an unknown id has no kind."""
    asked = Asked(
        kind=kind,
        paths=(request_.checkout / "Bookshop.sysml",),
        server=server,
        tool="submit",
    )
    assert not permit(request_, TOOLS)(asked)


@pytest.mark.parametrize("kind", ["read", "edit"])
def test_a_read_or_an_edit_with_no_path_is_refused(request_: TurnRequest, kind: str) -> None:
    assert not permit(request_, TOOLS)(Asked(kind=kind, paths=(), server=None, tool=None))


def test_a_path_that_is_not_absolute_or_cannot_be_resolved_is_refused(
    request_: TurnRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ACP's paths are absolute; a relative one would be held to wherever the engine runs."""
    monkeypatch.chdir(request_.checkout)
    decide = permit(request_, TOOLS)
    assert not decide(read(Path("Bookshop.sysml")))
    assert not decide(edit(Path("Bookshop.sysml")))
    assert not decide(read(request_.checkout / "Book\x00shop.sysml"))


def test_permissions_uses_code_graph_kept_file_and_refuses_kept_dotted_entries(
    request_: TurnRequest,
) -> None:
    src = Path(permissions_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported_modules = [
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert "mage_infra.code_graph" in imported_modules
    assert "mage_infra.agents.packet" not in imported_modules

    ci_dir = request_.repository / ".github"
    ci_dir.mkdir(parents=True, exist_ok=True)
    ci_file = ci_dir / "ci.yml"
    ci_file.write_text("name: ci\n", encoding="utf-8")
    request_with_dot = replace(request_, kept=request_.kept | {".github/ci.yml"})
    assert not permit(request_with_dot, TOOLS)(read(ci_file))
