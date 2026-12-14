"""Engine settings: CLI options override `MAGE_*` environment variables, which override defaults."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal, cast

from mage_infra.agents.piece import validate_stage_effort
from mage_infra.agents.profiles import check_known, command_of
from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from mage_engine.runtime.paths import Profile, repo_root


def _default_web_dist() -> Path | None:
    root = repo_root()
    return root / "apps" / "web" / "dist" if root is not None else None


class EngineSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MAGE_")

    profile: Profile = "prod"
    data_dir: Path | None = None
    port: int = Field(default=0, ge=0, le=65535)
    engine_token: SecretStr | None = None
    web_dist: Path | None = Field(default_factory=_default_web_dist)
    web_port: int = 5173
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    browse_start: Path | None = None
    """Where the add dialog opens (`MAGE_BROWSE_START`), absolute; None means the home folder."""
    jobs_polling_interval_s: float = Field(default=0.5, gt=0)
    """How often DBOS polls its queue and notifications for jobs."""
    java: Path | None = None
    """The Java program the TLA+ checks run (`MAGE_JAVA`), absolute; None looks for one
    (`JAVA_HOME`, then the `PATH`) when a check first runs. The engine starts without Java."""
    tla_jar: Path | None = None
    """The TLA+ tools jar (`MAGE_TLA_JAR`), absolute; None means the one that ships with
    `mage_infra` (`mage_infra.specs.default_jar`, ADR 0057)."""
    spec_checks: Literal["full", "fast"] = "full"
    """The profile of the specification checks' deadlines (`MAGE_SPEC_CHECKS`,
    `mage_modeling.specs.checked.PROFILES`): `full` gives a leaf's cfg 120 s and a composition's
    300 s; `fast` 20 s, 60 s, and 10 s to a test outcome's or a premise's cfg. A verdict states
    the deadline its run had."""
    agent_command: str | None = None
    """The agent's command (`MAGE_AGENT_COMMAND`), split with `shlex`; None: the profile's own.
    Declared before `agent`, whose check reads it."""
    agent: str = "codex"
    """The coding agent the work runs in (`MAGE_AGENT`), a key of `mage_infra.agents.profiles`;
    another agent needs its command (`MAGE_AGENT_COMMAND`)."""
    agent_model: str | None = None
    """The model of the working agent (`MAGE_AGENT_MODEL`); None: the agent's own default."""
    agent_effort: str | None = None
    """The working agent's effort (`MAGE_AGENT_EFFORT`); None: the agent's own default."""
    stage_effort: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)
    """Per-stage writer effort overrides (`MAGE_STAGE_EFFORT`), parsed from JSON object or
    comma-separated `stage=effort` pairs; empty by default."""
    review_model: str | None = None
    """The reviewer's model (`MAGE_REVIEW_MODEL`); None: the agent's own default."""
    review_effort: str | None = None
    """The reviewer's effort (`MAGE_REVIEW_EFFORT`); None: the agent's own default."""
    review: Literal["all", "behavior-specification", "off"] = "behavior-specification"
    """Which pieces of work get a review (`MAGE_REVIEW`)."""
    acp_additional_dirs: Literal["off", "packaged"] = "off"
    """Which read-only skill directory MAGE asks the ACP session to advertise as an additional
    directory (`MAGE_ACP_ADDITIONAL_DIRS`): `"off"` (the default) passes none and relies on the
    prompt's packaged skills floor pointer; `"packaged"` passes `packaged_skills_root()` when the
    agent advertises the capability and the piece lists skills; never `request.repository`."""
    agent_sessions: int = Field(default=4, ge=1, le=16)
    """How many agent sessions run at once (`MAGE_AGENT_SESSIONS`)."""
    work_limit_s: float = Field(default=600, gt=0)
    """The time of a piece of work (`MAGE_WORK_LIMIT_S`)."""
    spec_work_limit_s: float = Field(default=1200, gt=0)
    """The time of a specification's piece of work (`MAGE_SPEC_WORK_LIMIT_S`)."""
    rate_limit_patience_s: float = Field(default=1800, ge=0)
    """How long a rate limit is waited for (`MAGE_RATE_LIMIT_PATIENCE_S`)."""
    tla_heap_mb: int = Field(default=2048, ge=512)
    """The heap of each TLA+ check's JVM, in megabytes (`MAGE_TLA_HEAP_MB`). Java's own default is
    a quarter of the machine's memory, and parts' checks run side by side. Not measured: the
    measuring task of the specifications (g4.26) decides whether 2048 suits real parts."""

    @field_validator("engine_token")
    @classmethod
    def _token_not_empty(cls, token: SecretStr | None) -> SecretStr | None:
        if token is not None and not token.get_secret_value():
            raise ValueError("must not be empty")
        return token

    @field_validator("agent_command")
    @classmethod
    def _names_a_command(cls, command: str | None) -> str | None:
        if command is not None:
            command_of(command)
        return command

    @field_validator("agent")
    @classmethod
    def _known_or_given_its_command(cls, agent: str, info: ValidationInfo) -> str:
        # `agent_command` is missing from `info.data` when its own check refused it
        if "agent_command" in info.data and info.data["agent_command"] is None:
            check_known(agent)
        return agent

    @field_validator("browse_start")
    @classmethod
    def _browse_start_absolute(cls, start: Path | None) -> Path | None:
        if start is not None and not start.is_absolute():
            raise ValueError(f"the browse start folder must be absolute: {start}")
        return start

    @field_validator("java", "tla_jar")
    @classmethod
    def _tool_absolute(cls, tool: Path | None) -> Path | None:
        # The checks run in a folder of their own, where a relative path names something else.
        if tool is not None and not tool.is_absolute():
            raise ValueError(f"the path must be absolute: {tool}")
        return tool

    @field_validator("stage_effort", mode="before")
    @classmethod
    def _parse_stage_effort(cls, value: object) -> dict[str, str]:
        if isinstance(value, str):
            raw_map = _parse_stage_effort_text(value)
        elif isinstance(value, Mapping):
            raw_map = _coerce_stage_effort_mapping(cast(Mapping[object, object], value))
        else:
            raise ValueError(
                "MAGE_STAGE_EFFORT must be a mapping, JSON object, or stage=effort list"
            )
        return validate_stage_effort(raw_map)


def _coerce_stage_effort_mapping(mapping: Mapping[object, object]) -> dict[str, str]:
    coerced: dict[str, str] = {}
    for key, val in mapping.items():
        if not isinstance(key, str) or not isinstance(val, str):
            raise ValueError("MAGE_STAGE_EFFORT keys and values must be strings")
        coerced[key] = val
    return coerced


def _parse_stage_effort_text(text: str) -> dict[str, str]:
    stripped = text.strip()
    if not stripped:
        return {}
    if stripped.startswith("{"):
        try:
            loaded = json.loads(stripped)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid MAGE_STAGE_EFFORT JSON: {error}") from None
        if not isinstance(loaded, dict):
            raise ValueError("MAGE_STAGE_EFFORT JSON must be an object")
        return _coerce_stage_effort_mapping(cast(Mapping[object, object], loaded))
    if stripped.startswith("["):
        raise ValueError("MAGE_STAGE_EFFORT must be a JSON object or comma-separated stage=effort")
    parsed: dict[str, str] = {}
    for item in stripped.split(","):
        entry = item.strip()
        if not entry:
            raise ValueError("MAGE_STAGE_EFFORT contains an empty entry")
        if "=" not in entry:
            raise ValueError(f"invalid MAGE_STAGE_EFFORT entry {entry!r}: expected stage=effort")
        raw_stage, raw_effort = entry.split("=", 1)
        stage = raw_stage.strip()
        if stage in parsed:
            raise ValueError(f"duplicate stage {stage!r} in MAGE_STAGE_EFFORT")
        parsed[stage] = raw_effort
    return parsed


def load_settings(**options: object) -> EngineSettings:
    """Settings with the given CLI options on top; an option left as None falls through to env."""
    given = {name: value for name, value in options.items() if value is not None}
    return EngineSettings.model_validate(given)
