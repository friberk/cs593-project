"""The discovery file `engine.json`: how the shell, the CLI and Vite find a running engine.

It holds the per-launch token, so it is written with mode 0600, atomically (a reader never sees
half a file), and only an engine that answers its health check counts as running: a crash leaves
the file behind (Review Focus 2).
"""

import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mage_engine.runtime.paths import Profile


class Discovery(BaseModel):
    # Extra keys (from a newer engine) are ignored on read, as the shell and Vite do, and never
    # kept: a written file has exactly the fields below.
    model_config = ConfigDict(extra="ignore", frozen=True)

    url: str
    port: int
    pid: int = Field(gt=0)
    token: str = Field(repr=False)
    version: str
    started_at: str
    repo_root: str | None
    profile: Profile


def write_discovery(path: Path, discovery: Discovery) -> None:
    """Write via a 0600 temp file in the same folder, then `os.replace` it into place."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(discovery.model_dump_json())
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _on_loopback(discovery: Discovery) -> bool:
    """The url is exactly `http://127.0.0.1:<port>`, on the file's own port: the token goes nowhere
    else (the shell's reader and Vite's proxy apply the same rule)."""
    return discovery.url == f"http://127.0.0.1:{discovery.port}"


def read_discovery(path: Path) -> Discovery | None:
    """The discovery in `path`, or None when it is missing, unreadable, the wrong shape, or names
    an address other than loopback on its port."""
    try:
        discovery = Discovery.model_validate_json(path.read_bytes())
    except OSError, ValidationError:
        return None
    return discovery if _on_loopback(discovery) else None


def remove_discovery(path: Path, *, pid: int) -> None:
    """Remove the file only if it is this engine's: a newer engine may have replaced it."""
    discovery = read_discovery(path)
    if discovery is not None and discovery.pid == pid:
        path.unlink(missing_ok=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: the request carries the token, and only this engine may see it."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


# No proxies, whatever the environment says (a proxy would receive the token), and no redirects.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError, OverflowError:  # gone, or no pid this platform can hold
        return False
    except PermissionError:  # alive, but owned by another user
        return True
    return True


type _Probe = Literal["answers", "timed out", "no answer"]


def _probe(discovery: Discovery, timeout_s: float) -> _Probe:
    request = urllib.request.Request(
        f"{discovery.url}/api/health",
        headers={"Authorization": f"Bearer {discovery.token}"},
    )
    try:
        with _OPENER.open(request, timeout=timeout_s) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        with error:
            status, body = error.code, error.read()
    except TimeoutError:
        return "timed out"
    except urllib.error.URLError as error:
        return "timed out" if isinstance(error.reason, TimeoutError) else "no answer"
    except OSError:  # refused, reset
        return "no answer"
    if status not in (200, 503):
        return "no answer"
    try:
        return "answers" if isinstance(json.loads(body), dict) else "no answer"
    except ValueError:
        return "no answer"


def engine_state(
    discovery: Discovery, timeout_s: float = 1.0
) -> Literal["alive", "slow", "absent"]:
    """Whether the engine `discovery` names is `alive` (the url is loopback on its port, the pid is
    alive, and `/api/health` answers 200 or 503 JSON to the token), `slow` (the pid is alive and
    the probe only timed out: an engine whose loop is busy is there, not absent) or `absent`."""
    if not _on_loopback(discovery) or not _pid_alive(discovery.pid):
        return "absent"
    match _probe(discovery, timeout_s):
        case "answers":
            return "alive"
        case "timed out":
            return "slow"
        case "no answer":
            return "absent"


def engine_is_alive(discovery: Discovery, timeout_s: float = 1.0) -> bool:
    """The engine answers its health check (see `engine_state`)."""
    return engine_state(discovery, timeout_s) == "alive"
