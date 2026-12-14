"""What a session over ACP is permitted, end to end: the scripted ACP agent, as a real process,
asks MAGE for permissions in a piece of work over the toy repository, and `AcpSessions` answers
each from the tool call it kept and `permissions.permit`. An expectation the answer does not meet
fails the prompt, so a prompt that ends is every expectation met."""

from pathlib import Path

import pytest
from mage_infra.agents.permissions import permit
from mage_infra.agents.sessions import Prompted
from mage_infra.agents.work import WorkRegistry
from mage_infra.mcp.server import SERVER_NAME
from mage_infra.testing.acp_harness import (
    Piece,
    a_prompt,
    calls_of,
    opened,
    piece,
    served,
    sessions_of,
    text_of,
    the_profile,
    tools_of,
    within,
)
from mage_infra.testing.agent_script import Script, Step, ask, end
from mage_infra.testing.toy_repo import ToyIndex

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

KEPT_FILE = "services/billing.py"


def a_piece_over_the_toy(root: Path, registry: WorkRegistry, toy: ToyIndex) -> Piece:
    """A piece of work over the toy, whose checkout has its `.git` pointer to a store beside it,
    as the model store's checkouts have."""
    given = piece(
        root,
        registry,
        "behavior/Bookshop/behavior.after.0",
        repository=toy.repository,
        kept=toy.kept,
    )
    (root / "store").mkdir()
    (given.checkout / ".git").write_text(f"gitdir: {root / 'store'}\n")
    return given


async def played(
    root: Path,
    registry: WorkRegistry,
    given: Piece,
    steps: list[Step],
    *flags: str,
    edits: bool = True,
) -> Prompted:
    """Plays one prompt of `steps` in a session of the piece, permitted by `permit`."""
    script: Script = {given.message_id: [a_prompt(*steps, end())]}

    async with served(registry) as url, sessions_of(root, the_profile(root, script, *flags)) as s:
        decide = permit(given.request, tools_of(url, given), edits=edits)
        session = await opened(s, url, given, permit=decide)
        return await within(session.prompt(text_of(given)))


async def test_a_shell_the_web_a_helper_agent_an_unkept_file_and_the_git_pointer_are_refused(
    tmp_path: Path, toy_index: ToyIndex
) -> None:
    assert ".env" not in toy_index.kept
    registry = WorkRegistry()
    given = a_piece_over_the_toy(tmp_path, registry, toy_index)
    checkout = given.checkout
    steps = [
        ask("shell", "cat .env", expect="refused"),
        ask("web", "https://example.com", expect="refused"),
        ask("agent", "a helper agent", expect="refused"),
        ask("read", str(toy_index.repository / ".env"), expect="refused"),
        ask("write", str(checkout / ".git"), expect="refused"),
        ask("write", str(tmp_path / "store" / "HEAD"), expect="refused"),
        ask("read", str(toy_index.repository / KEPT_FILE), expect="allowed"),
    ]

    answered = await played(tmp_path, registry, given, steps)

    assert answered.stop == "ended"
    assert [c["chose"] for c in calls_of(tmp_path, "session/request_permission")] == [
        *["reject"] * 6,
        "allow",
    ]


async def test_a_read_of_a_kept_file_and_an_edit_in_the_checkout_are_allowed(
    tmp_path: Path, toy_index: ToyIndex
) -> None:
    assert KEPT_FILE in toy_index.kept
    registry = WorkRegistry()
    given = a_piece_over_the_toy(tmp_path, registry, toy_index)
    checkout = given.checkout
    steps = [
        ask("read", str(toy_index.repository / KEPT_FILE), expect="allowed"),
        ask("write", str(checkout / "Bookshop.sysml"), expect="allowed"),
    ]

    assert (await played(tmp_path, registry, given, steps)).stop == "ended"


async def test_a_reviewers_session_is_allowed_no_edit(tmp_path: Path, toy_index: ToyIndex) -> None:
    registry = WorkRegistry()
    given = a_piece_over_the_toy(tmp_path, registry, toy_index)
    checkout = given.checkout
    steps = [
        ask("write", str(checkout / "Bookshop.sysml"), expect="refused"),
        ask("read", str(checkout / "Bookshop.sysml"), expect="allowed"),
    ]

    assert (await played(tmp_path, registry, given, steps, edits=False)).stop == "ended"


async def test_a_call_of_mages_own_server_is_allowed_and_of_another_server_refused(
    tmp_path: Path, toy_index: ToyIndex
) -> None:
    """Codex asks before each MCP tool call, by the call's id alone."""
    registry = WorkRegistry()
    given = a_piece_over_the_toy(tmp_path, registry, toy_index)
    steps = [
        ask("tool", f"{SERVER_NAME}/submit", expect="allowed"),
        ask("tool", "github/search", expect="refused"),
    ]

    assert (await played(tmp_path, registry, given, steps)).stop == "ended"


async def test_a_request_for_a_call_whose_start_was_never_sent_is_refused(
    tmp_path: Path, toy_index: ToyIndex
) -> None:
    """The request describes a read of a kept file, which would be allowed; but its call was
    never announced, and a request is decided on what the session kept."""
    registry = WorkRegistry()
    given = a_piece_over_the_toy(tmp_path, registry, toy_index)
    steps = [ask("read", str(toy_index.repository / KEPT_FILE), expect="refused", announced=False)]

    assert (await played(tmp_path, registry, given, steps)).stop == "ended"


async def test_an_answer_is_for_once_never_always(tmp_path: Path, toy_index: ToyIndex) -> None:
    registry = WorkRegistry()
    given = a_piece_over_the_toy(tmp_path, registry, toy_index)
    steps = [
        ask("read", str(toy_index.repository / KEPT_FILE), expect="allowed"),
        ask("read", str(toy_index.repository / ".env"), expect="refused"),
    ]

    answered = await played(tmp_path, registry, given, steps, "--offers-always")

    assert answered.stop == "ended"
    assert [c["chose"] for c in calls_of(tmp_path, "session/request_permission")] == [
        "allow",
        "reject",
    ]
