"""Where an engine keeps its state: the per-user data folder and the files inside it.

Resolving paths never touches the disk; `run_engine` creates the folder.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import mage_engine

Profile = Literal["prod", "dev", "e2e"]  # a plain alias: Typer reads Literal options


def checkout_key(root: Path) -> str:
    """The first 8 hex characters of the SHA-256 of the canonical checkout path.

    The Rust shell computes the same key; both sides share the test vectors.
    """
    canonical = str(root.resolve())
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def repo_root() -> Path | None:
    """The source checkout holding the engine, or None when it runs from an installed package."""
    candidate = Path(mage_engine.__file__).resolve().parents[4]
    return candidate if (candidate / "pyproject.toml").is_file() else None


@dataclass(frozen=True)
class EnginePaths:
    data_dir: Path
    lock: Path
    discovery: Path
    database: Path
    backups: Path
    log_file: Path
    dbos_database: Path
    work: Path

    @property
    def own_folders(self) -> tuple[Path, ...]:
        """MAGE's own folders: never listed, watched or added as a repository."""
        return (self.data_dir, self.log_file.parent)

    @classmethod
    def resolve(
        cls, profile: Profile, repo_root: Path | None, override: Path | None
    ) -> EnginePaths:
        if override is not None:
            # Absolute, because `mage status` hands the paths to other processes.
            data_dir = override.absolute()
        else:
            base = Path.home() / ".mage"
            if profile == "prod":
                data_dir = base
            else:
                if repo_root is None:
                    raise ValueError(
                        f"the {profile} profile is keyed by the source checkout, and none was "
                        "found; pass --data-dir"
                    )
                data_dir = base / profile / checkout_key(repo_root)
        return cls(
            data_dir=data_dir,
            lock=data_dir / "engine.lock",
            discovery=data_dir / "engine.json",
            database=data_dir / "mage.sqlite3",
            backups=data_dir / "backups",
            log_file=data_dir / "logs" / "engine.log",
            dbos_database=data_dir / "dbos.sqlite3",
            work=data_dir / "work",
        )
