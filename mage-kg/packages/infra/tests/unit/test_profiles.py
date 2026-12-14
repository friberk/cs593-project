import pytest
from mage_infra.agents.profiles import PROFILES, AgentProfile, profile_for


def test_codex_profile_is_the_spikes_record() -> None:
    assert profile_for("codex") == AgentProfile(
        name="codex",
        command=("codex-acp",),
        model_option="model",
        effort_option="reasoning_effort",
        mode_option="mode",
        mode="workspace-write",
        review_mode="read-only",
        tool_name="mcp__{server}__{tool}",
        rate_limit_marks=(
            "rate limit",
            "rate limited",
            "429",
            "usage limit",
            "too many requests",
        ),
        quota_marks=("quota exceeded", "usageLimitExceeded", "insufficient quota"),
        dev_home_variable="CODEX_HOME",
        dev_auth_method="api-key",
        dev_key_variables=("CODEX_API_KEY", "OPENAI_API_KEY"),
        dev_login_file="auth.json",
    )
    assert set(PROFILES) == {"codex"}


def test_defaults_of_a_profile() -> None:
    profile = AgentProfile(name="x", command=("x",))

    assert profile.model_option == "model"
    assert profile.effort_option is None
    assert profile.tool_wait_s == 45.0
    assert profile.tool_name == "{tool}"


def test_an_unknown_agent_with_a_command_gets_the_defaults() -> None:
    profile = profile_for("mine", "my-agent acp")

    assert profile == AgentProfile(name="mine", command=("my-agent", "acp"))


def test_a_command_replaces_the_known_agents_command() -> None:
    profile = profile_for("codex", "/opt/codex-acp --flag")

    assert profile.command == ("/opt/codex-acp", "--flag")
    assert profile.mode == "workspace-write"


@pytest.mark.parametrize("command", ["", "   ", "codex-acp 'open"])
def test_a_command_that_names_no_command_is_refused(command: str) -> None:
    with pytest.raises(ValueError, match="command"):
        profile_for("codex", command)


def test_an_unknown_agent_without_a_command_names_the_known_ones() -> None:
    with pytest.raises(ValueError, match="codex"):
        profile_for("nobody")
