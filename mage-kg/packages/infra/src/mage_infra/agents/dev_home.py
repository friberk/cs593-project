"""A settings folder of MAGE's own for a coding agent: the dev script's smoke tests only (its
`--dev-home`). Signing in with a key writes the agent's login file, so it must never happen in
the user's own settings folder; nothing here reads or writes that folder."""

import shutil
import tempfile
from pathlib import Path

from mage_infra.agents.profiles import AgentProfile
from mage_infra.agents.sessions import AgentUnavailable

PREFIX = "mage-agent-home-"


def fresh_home(profile: AgentProfile) -> tuple[str, Path]:
    """The variable the agent reads its settings folder from, and a new folder for it, made after
    removing those a killed process left behind (their names start with `PREFIX`)."""
    if profile.dev_home_variable is None:
        raise AgentUnavailable(
            f"The agent {profile.name} has no settings folder MAGE can set: run it without the dev "
            "home."
        )
    for left in Path(tempfile.gettempdir()).glob(f"{PREFIX}*"):
        shutil.rmtree(left, ignore_errors=True)
    return profile.dev_home_variable, Path(tempfile.mkdtemp(prefix=PREFIX))


def remove_home(home: Path | None) -> None:
    if home is not None:
        shutil.rmtree(home, ignore_errors=True)
