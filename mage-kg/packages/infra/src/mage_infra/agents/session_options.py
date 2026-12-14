"""What a session's config options are set to, from the agent's record and what is wanted, and
the reasons a person reads when the agent does not offer or take a value. Pure: the ACP adapter
(`mage_infra.agents.acp`) reads the options off the wire and sets them."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mage_infra.agents.profiles import AgentProfile
from mage_infra.agents.sessions import AgentUnavailable, Wanted

Offered = Mapping[str, tuple[str, ...]]
"""The values the agent offers, by option id (an option that takes no value offers none)."""


@dataclass(frozen=True)
class Setting:
    what: str  # model, effort or mode
    option: str | None  # the id of the agent's option; None: its record names none
    value: str


def settings_of(profile: AgentProfile, wanted: Wanted) -> list[Setting]:
    """What is set for a session, in order: the model, then the effort, then the mode (the
    profile's when none is wanted); a None value leaves the agent's own default."""
    candidates = (
        ("model", profile.model_option, wanted.model),
        ("effort", profile.effort_option, wanted.effort),
        ("mode", profile.mode_option, wanted.mode or profile.mode),
    )
    return [Setting(what, option, value) for what, option, value in candidates if value is not None]


def check_offered(agent: str, offered: Offered, settings: Sequence[Setting]) -> None:
    """Raises `AgentUnavailable` for the first setting the agent has no option for, or whose
    value it does not offer."""
    for setting in settings:
        what, value = setting.what, setting.value
        values = None if setting.option is None else offered.get(setting.option)
        if values is None:
            raise AgentUnavailable(
                f"The agent {agent} has no setting for the {what}: leave the {what} unset in "
                "MAGE's settings."
            )
        if value not in values:
            raise AgentUnavailable(
                f"The agent {agent} does not offer the {what} `{value}`: it offers "
                f"{', '.join(values)}. Choose one of those in MAGE's settings."
            )


def not_taken(agent: str, setting: Setting) -> AgentUnavailable:
    """The agent answered the setting of a value with another value."""
    return AgentUnavailable(
        f"The agent {agent} did not take the {setting.what} `{setting.value}` when MAGE set it. "
        "Choose another in MAGE's settings, or update the agent."
    )


def not_set(agent: str, setting: Setting) -> AgentUnavailable:
    """The agent answered the setting of a value with an error."""
    return AgentUnavailable(
        f"The agent {agent} answered with an error when MAGE set the {setting.what} "
        f"`{setting.value}`. Look at the agent's own log, then start again."
    )
