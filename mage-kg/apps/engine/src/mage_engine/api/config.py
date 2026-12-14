"""Static configuration of the engine API (built from settings by the composition root)."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    port: int
    token: str
    allowed_origins: tuple[str, ...]
    web_dist: Path | None
    sse_heartbeat_s: float = 15.0
    """Seconds without an event after which the event stream sends a `heartbeat` comment."""


def session_cookie_name(port: int) -> str:
    """Cookies ignore ports, so each engine instance names its cookie after its own port."""
    return f"mage_session_{port}"
