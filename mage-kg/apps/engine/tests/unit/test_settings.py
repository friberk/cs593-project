import os
from pathlib import Path

import pytest
from mage_engine.runtime.paths import repo_root
from mage_engine.settings import EngineSettings, load_settings
from pydantic import ValidationError


def test_cli_options_override_env_and_env_overrides_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAGE_PORT", "4100")
    monkeypatch.setenv("MAGE_PROFILE", "dev")

    # The CLI passes None for every option the user did not give.
    settings = load_settings(port=4200, profile=None, data_dir=None)

    assert settings.port == 4200  # option beats env
    assert settings.profile == "dev"  # env beats default
    assert settings.web_port == 5173  # default


def test_defaults() -> None:
    settings = load_settings()

    assert settings.profile == "prod"
    assert settings.data_dir is None
    assert settings.port == 0
    assert settings.engine_token is None
    assert settings.log_level == "info"
    assert settings.jobs_polling_interval_s == 0.5


def test_agent_settings_defaults() -> None:
    settings = load_settings()

    assert settings.agent == "codex"
    assert settings.agent_command is None
    assert settings.agent_model is None
    assert settings.agent_effort is None
    assert settings.review_model is None
    assert settings.review_effort is None
    assert settings.review == "behavior-specification"
    assert "second_look" not in EngineSettings.model_fields
    assert settings.agent_sessions == 4
    assert settings.work_limit_s == 600
    assert settings.spec_work_limit_s == 1200
    assert settings.rate_limit_patience_s == 1800
    assert settings.acp_additional_dirs == "off"
    assert settings.stage_effort == {}


def test_acp_additional_dirs_comes_from_env_and_rejects_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAGE_ACP_ADDITIONAL_DIRS", "packaged")
    assert load_settings().acp_additional_dirs == "packaged"

    monkeypatch.setenv("MAGE_ACP_ADDITIONAL_DIRS", "repository")
    with pytest.raises(ValidationError, match="acp_additional_dirs"):
        load_settings()


def test_an_agent_mage_does_not_know_is_taken_with_its_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAGE_AGENT", "mine")
    monkeypatch.setenv("MAGE_AGENT_COMMAND", "my-agent --acp")

    settings = load_settings()

    assert (settings.agent, settings.agent_command) == ("mine", "my-agent --acp")


def test_an_agent_mage_does_not_know_is_refused_without_its_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAGE_AGENT", "claude")

    with pytest.raises(ValidationError, match="the known agents are codex") as refused:
        load_settings()
    assert [error["loc"] for error in refused.value.errors()] == [("agent",)]


@pytest.mark.parametrize("command", ["", " \t", "codex-acp 'open"])
def test_an_agent_command_that_names_no_command_is_refused(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.setenv("MAGE_AGENT_COMMAND", command)

    with pytest.raises(ValidationError) as refused:
        load_settings()
    assert [error["loc"] for error in refused.value.errors()] == [("agent_command",)]


def test_a_bad_review_value_names_its_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_REVIEW", "sometimes")

    with pytest.raises(ValidationError, match="review"):
        load_settings()


@pytest.mark.parametrize("sessions", ["0", "17"])
def test_agent_sessions_is_one_to_sixteen(monkeypatch: pytest.MonkeyPatch, sessions: str) -> None:
    monkeypatch.setenv("MAGE_AGENT_SESSIONS", sessions)

    with pytest.raises(ValidationError, match="agent_sessions"):
        load_settings()


def test_browse_start_must_be_absolute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_BROWSE_START", "code")

    with pytest.raises(ValidationError, match="must be absolute"):
        load_settings()


def test_browse_start_comes_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_BROWSE_START", "/Volumes/My Work")

    assert load_settings().browse_start == Path("/Volumes/My Work")


def test_browse_start_defaults_to_none() -> None:
    # None here; the composition root reads it as the home folder.
    assert load_settings().browse_start is None


def test_mage_browse_roots_is_no_longer_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_BROWSE_ROOTS", os.pathsep.join(["/Users/alice", "code"]))

    settings = load_settings()  # a relative entry would have been refused

    assert "browse_roots" not in type(settings).model_fields


def test_jobs_polling_interval_comes_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_JOBS_POLLING_INTERVAL_S", "0.02")

    assert load_settings().jobs_polling_interval_s == 0.02


def test_engine_token_comes_from_env_and_stays_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_ENGINE_TOKEN", "fixed-token")

    settings = load_settings()

    assert settings.engine_token is not None
    assert settings.engine_token.get_secret_value() == "fixed-token"
    assert "fixed-token" not in repr(settings)


def test_web_dist_defaults_to_the_checkout_build() -> None:
    root = repo_root()
    assert root is not None

    assert load_settings().web_dist == root / "apps" / "web" / "dist"


def test_web_dist_env_overrides_the_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MAGE_WEB_DIST", str(tmp_path))

    assert load_settings().web_dist == tmp_path


@pytest.mark.parametrize("port", ["-1", "65536"])
def test_port_out_of_range_is_rejected(monkeypatch: pytest.MonkeyPatch, port: str) -> None:
    monkeypatch.setenv("MAGE_PORT", port)

    with pytest.raises(ValidationError):
        load_settings()


def test_an_empty_engine_token_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_ENGINE_TOKEN", "")

    with pytest.raises(ValidationError, match="must not be empty"):
        load_settings()


def test_the_tla_tools_are_found_by_the_engine_unless_it_is_told_where_they_are() -> None:
    settings = load_settings()

    assert settings.java is None
    assert settings.tla_jar is None
    assert settings.tla_heap_mb == 2048


def test_java_and_the_tla_jar_and_the_heap_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_JAVA", "/opt/jdk/bin/java")
    monkeypatch.setenv("MAGE_TLA_JAR", "/opt/tla/tla2tools.jar")
    monkeypatch.setenv("MAGE_TLA_HEAP_MB", "4096")

    settings = load_settings()

    assert settings.java == Path("/opt/jdk/bin/java")
    assert settings.tla_jar == Path("/opt/tla/tla2tools.jar")
    assert settings.tla_heap_mb == 4096


@pytest.mark.parametrize("name", ["MAGE_JAVA", "MAGE_TLA_JAR"])
def test_java_and_the_tla_jar_must_be_absolute(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The checks run in a folder of their own, where a relative path means something else."""
    monkeypatch.setenv(name, "tools/java")

    with pytest.raises(ValidationError, match="must be absolute"):
        load_settings()


def test_the_heap_cannot_be_set_below_what_tlc_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_TLA_HEAP_MB", "64")

    with pytest.raises(ValidationError, match="greater than or equal to 512"):
        load_settings()


def test_the_specification_checks_run_with_the_full_deadlines_unless_told_fast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert load_settings().spec_checks == "full"

    monkeypatch.setenv("MAGE_SPEC_CHECKS", "fast")

    assert load_settings().spec_checks == "fast"


def test_the_specification_checks_have_two_profiles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGE_SPEC_CHECKS", "quick")

    with pytest.raises(ValidationError):
        load_settings()


def test_the_old_paths_settings_are_gone() -> None:
    """The work runs in the agent's sessions alone: no setting picks another path, and the
    efforts are the agent's own (`agent_effort`, `review_effort`)."""
    names = set(EngineSettings.model_fields)

    assert names.isdisjoint({"turns", "direct_skills", "worker_effort", "grader_effort"})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", {}),
        ("   ", {}),
        ("system=low", {"system": "low"}),
        (
            "system=low, structure=medium, specification=high",
            {"system": "low", "structure": "medium", "specification": "high"},
        ),
        ('{"system": "low", "behavior": "high"}', {"system": "low", "behavior": "high"}),
    ],
    ids=["empty", "whitespace", "single-kv", "multi-kv", "json-object"],
)
def test_stage_effort_parses_env_formats(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: dict[str, str]
) -> None:
    monkeypatch.setenv("MAGE_STAGE_EFFORT", raw)

    assert load_settings().stage_effort == expected


def test_stage_effort_accepts_direct_mapping() -> None:
    settings = load_settings(stage_effort={"verification": "low", "requirements": "medium"})

    assert settings.stage_effort == {"verification": "low", "requirements": "medium"}


@pytest.mark.parametrize(
    "raw",
    [
        "bogus=low",
        '{"bogus": "low"}',
        "views=low",
        "verdicts=medium",
        "=low",
        "system=",
        "system=   ",
        '{"system": ""}',
        "system",
        "system=low,",
        "system=low,system=high",
        '["system"]',
        '{"system": 1}',
        '{"system": "low"',
    ],
    ids=[
        "unknown-stage-kv",
        "unknown-stage-json",
        "computed-views",
        "computed-verdicts",
        "empty-stage",
        "empty-effort",
        "whitespace-effort",
        "empty-effort-json",
        "missing-equals",
        "trailing-comma",
        "duplicate-stage",
        "json-list",
        "non-string-value",
        "malformed-json",
    ],
)
def test_stage_effort_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("MAGE_STAGE_EFFORT", raw)

    with pytest.raises(ValidationError, match="stage_effort"):
        load_settings()
