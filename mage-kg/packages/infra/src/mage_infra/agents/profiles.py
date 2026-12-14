"""What differs between coding agents, as one record each (design section 7).

No code branches on an agent's name: the runner reads the record.
"""

import shlex
from collections.abc import Mapping
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class AgentProfile:
    name: str
    command: tuple[str, ...]
    """Looked up on the PATH."""
    model_option: str | None = "model"
    """The id of the ACP session config option that sets the model; None: there is none."""
    effort_option: str | None = None
    mode_option: str | None = None
    mode: str | None = None
    """The writer's mode: the one in which the agent asks the most."""
    review_mode: str | None = None
    """The reviewer's mode: one that cannot write."""
    tool_wait_s: float = 45.0
    """Under the agent's own limit on one tool call."""
    tool_name: str = "{tool}"
    """How the agent names an MCP tool to its model: the name in the model's eyes, which the
    prompt uses. It is not how the agent's ACP adapter titles the call: MAGE recognises an MCP
    tool call by the raw input of its start, of exactly the shape Codex's adapter gives one
    (`acp_client.mcp_call`). An agent that titles its MCP calls otherwise, or gives their raw
    input only in a later update (never an MCP call to MAGE, so refused as its kind), gets a rule
    of its own with its profile."""
    rate_limit_marks: tuple[str, ...] = ()
    """An error holding one of these is a rate limit."""
    quota_marks: tuple[str, ...] = ()
    """An error holding one of these means the agent's account is out of quota: waiting does not
    help. Read as `rate_limit_marks` are, and checked before them. A mark written in camel case
    (`usageLimitExceeded`) matches the same word written so in the agent's data, and no other."""
    dev_home_variable: str | None = None
    """For the dev script's `--dev-home` only."""
    dev_auth_method: str | None = None
    dev_key_variables: tuple[str, ...] = ()
    dev_login_file: str | None = None
    """The file the agent's sign-in writes in its settings folder (`dev_home_variable`): after a
    dev home's sign-in MAGE checks that it is there, never what it holds (`acp_running`)."""


PROFILES: Mapping[str, AgentProfile] = {
    "codex": AgentProfile(
        name="codex",
        command=("codex-acp",),
        model_option="model",
        effort_option="reasoning_effort",
        mode_option="mode",
        mode="workspace-write",
        review_mode="read-only",
        tool_name="mcp__{server}__{tool}",
        quota_marks=("quota exceeded", "usageLimitExceeded", "insufficient quota"),
        rate_limit_marks=(
            "rate limit",
            "rate limited",
            "429",
            "usage limit",
            "too many requests",
        ),
        dev_home_variable="CODEX_HOME",
        dev_auth_method="api-key",
        dev_key_variables=("CODEX_API_KEY", "OPENAI_API_KEY"),
        # "`file` stores credentials in `auth.json` under `CODEX_HOME` (defaults to `~/.codex`)."
        # (Codex's authentication docs, https://learn.chatgpt.com/docs/auth, read 2026-12-04).
        # Its other stores (the OS keyring) write no file: a sign-in there is refused too.
        dev_login_file="auth.json",
    ),
}


def command_of(text: str) -> tuple[str, ...]:
    """`text` split into a command and its arguments as a POSIX shell would (`shlex`); a
    `ValueError` that says why it names no command. The text itself is never quoted."""
    try:
        words = tuple(shlex.split(text))
    except ValueError as error:
        raise ValueError(f"cannot be split into a command and its arguments: {error}") from None
    if not words:
        raise ValueError("must name a command, and it is empty")
    return words


def check_known(agent: str) -> None:
    """A `ValueError` naming the known agents, for an agent that has no record: such an agent
    needs its command."""
    if agent not in PROFILES:
        names = ", ".join(sorted(PROFILES))
        raise ValueError(
            f"no agent MAGE knows is named {agent!r}: the known agents are {names}; another "
            "agent needs its ACP command as well"
        )


def profile_for(agent: str, command: str | None = None) -> AgentProfile:
    """The record of a known agent, with its command replaced when one is given; an unknown agent
    needs a command and gets the defaults. A `ValueError` for an unknown agent without a command,
    and for a command that names none (`command_of`)."""
    if command is None:
        check_known(agent)
        return PROFILES[agent]
    known = PROFILES.get(agent)
    if known is None:
        return AgentProfile(name=agent, command=command_of(command))
    return replace(known, command=command_of(command))
