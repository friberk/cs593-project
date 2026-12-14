"""`mage setup`: install the six skills where each coding agent looks for them, and register
MAGE's tools with each agent's own `mcp add` command.

It is narrow and safe to run twice. It writes only the six skill folders (`mage`, `mage-modeling`,
`mage-sysml-v2`, `mage-spec-generation`, `mage-code-analysis`, `mage-design`) under an agent's
skills folder, and
only where nothing is, the directory is empty, or the skill carries MAGE's marker (`MARKER`):
anything else at that place is the user's, is never written (a symlink at any ancestor, skill
folder, managed directory, or managed file is never followed to write), and is reported as kept.
Inside a skill folder that is MAGE's, it recursively copies and updates all packaged files while
leaving extra user files and user symlinks outside managed relative paths untouched. It runs only
the agent's own commands to list and add a server (each with a time limit); unless `--project` is
explicitly passed, it writes nothing under a repository and nothing about a key or a sign-in. An
agent that is not on the PATH is reported and skipped, and a failure with one agent never stops
the others. The report says each path written or kept and how to undo it.

What differs between agents is one record each (`AgentInstall`). Each fact in a record comes from
the agent's documentation, with its source and the date it was read in the comment beside it.
An agent whose facts could not all be confirmed has no record.
"""

import contextlib
import errno
import json
import os
import shlex
import shutil
import stat
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

from mage_infra.agents.profiles import PROFILES
from mage_infra.skills import canonical_skill_names, packaged_skills_root

SERVER = "mage"
"""The name MAGE's tools are registered under in an agent."""

SERVER_COMMAND = ("mage", "mcp")
"""What the agent starts for that server."""

SKILLS = canonical_skill_names()

MARKER = ("metadata:", '  mage-managed: "true"')
"""Two consecutive lines of a `SKILL.md`'s front matter that make the skill MAGE's. `metadata` is
the Agent Skills format's field for "additional properties not defined by the spec", a map from
string keys to string values, and the format recommends reasonably unique key names
(https://agentskills.io/specification, read on 2026-12-04). Codex's skills page names only `name`
and `description` and says nothing of other keys (https://learn.chatgpt.com/docs/build-skills,
read on 2026-12-04)."""

COMMAND_TIMEOUT_S = 30.0
"""How long one of an agent's own commands may run."""


@dataclass(frozen=True)
class Completed:
    """What running a command gave."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


type Run = Callable[[Sequence[str]], Completed]


def run_command(command: Sequence[str], timeout_s: float = COMMAND_TIMEOUT_S) -> Completed:
    """Run `command`, never raising: a command that is missing, cannot start or runs past
    `timeout_s` is a failed run that says why."""
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return Completed(124, "", f"{command[0]} timed out after {timeout_s:g} s")
    except OSError as exc:
        return Completed(127, "", f"could not start {command[0]}: {exc.strerror or exc}")
    return Completed(done.returncode, done.stdout, done.stderr)


@dataclass(frozen=True)
class NotACommand:
    """A server the agent lists that starts no command (a URL server)."""


type Servers = Mapping[str, tuple[str, ...] | NotACommand | None]
"""The servers an agent lists, each with the command it starts, `NotACommand` where it starts
none (a URL), or None where the listing gives no more than the name."""


def servers_from_json(listing: str) -> Servers:
    """The servers in a listing that is a JSON array of objects with a `name`: for a stdio server
    (a `transport` with a `command` and its `args`) the command it starts, `NotACommand` for a
    server of another transport, None where the entry says no more."""
    servers: dict[str, tuple[str, ...] | NotACommand | None] = {}
    entries = cast("list[dict[str, Any]]", json.loads(listing))
    for entry in entries:
        transport = cast("dict[str, Any]", entry.get("transport") or {})
        kind = transport.get("type")
        command = transport.get("command") if kind == "stdio" else None
        arguments = cast("list[Any]", transport.get("args") or [])
        name = str(entry["name"])
        if command is not None:
            servers[name] = (str(command), *(str(each) for each in arguments))
        else:
            servers[name] = None if kind in (None, "stdio") else NotACommand()
    return servers


@dataclass(frozen=True)
class AgentInstall:
    """What `setup` needs to know of one agent."""

    name: str
    executable: str
    """How the agent is found: a command on the PATH."""
    skills_folder: Path
    """Where the agent looks for skills, relative to the home (or `--project` repository)
    folder."""
    mcp_add: tuple[str, ...]
    """The agent's command up to the server's name: `setup` appends the name, `--` and the
    server's command."""
    mcp_list: tuple[str, ...]
    """The agent's command that lists the servers it has."""
    mcp_remove: tuple[str, ...]
    """The agent's command up to the server's name that removes a server: the way to undo
    `mcp_add`."""
    listed_servers: Callable[[str], Servers]
    """The servers in what `mcp_list` printed."""
    acp_command: str
    """The command that speaks ACP for this agent, found on the PATH."""
    acp_install: str
    """How a person gets it, when it is missing."""


# Codex. Read on 2026-12-03, and on 2026-12-04 for `mcp remove` and the listing's transport.
# - Skills: `$HOME/.agents/skills`, "Any skills checked into the user's personal folder"; each skill
#   is a folder with a `SKILL.md` that has `name` and `description`
#   (https://learn.chatgpt.com/docs/build-skills, the page developers.openai.com/codex/skills
#   redirects to). `$CODEX_HOME/skills` is the older location, kept for compatibility
#   (codex-rs/ext/skills/src/host_roots.rs in https://github.com/openai/codex).
# - `codex mcp add [OPTIONS] <NAME> (--url <URL> | -- <COMMAND>...)`, `codex mcp remove [OPTIONS]
#   <NAME>` (`codex mcp remove --help`, 2026-12-04) and `codex mcp list --json`, which prints a JSON
#   array of objects with a `name` and a `transport` (for a stdio server `type`, `command`, `args`,
#   `env`, `env_vars` and `cwd`; `transport_json` in codex-rs/cli/src/mcp_cmd.rs, the same
#   repository).
# - The adapter: `@agentclientprotocol/codex-acp` for new installs, which puts `codex-acp` on the
#   PATH (https://github.com/zed-industries/codex-acp, README). The spike of 2026-12-03 measured it
#   (design section 13), and `mage_infra.agents.profiles.PROFILES["codex"]` starts the same command.
CODEX = AgentInstall(
    name="codex",
    executable="codex",
    skills_folder=Path(".agents/skills"),
    mcp_add=("codex", "mcp", "add"),
    mcp_list=("codex", "mcp", "list", "--json"),
    mcp_remove=("codex", "mcp", "remove"),
    listed_servers=servers_from_json,
    acp_command=PROFILES["codex"].command[0],
    acp_install="npm install -g @agentclientprotocol/codex-acp",
)

# Left out, because a fact could not be confirmed in the documentation (2026-12-03):
# - Claude Code: its skills folder (`~/.claude/skills/<name>/SKILL.md`) and `claude mcp add
#   --scope user <name> -- <command>` are documented (https://code.claude.com/docs/en/skills and
#   /mcp), and its adapter is `@agentclientprotocol/claude-agent-acp` (binary `claude-agent-acp`),
#   but the form of `claude mcp list`'s lines, and the exit code of `claude mcp get` for a server
#   that is not registered, are not documented, so there is no confirmed way to tell that MAGE is
#   registered already.
# - agy (Antigravity CLI): MCP servers are a JSON file (`~/.gemini/config/mcp_config.json`) edited
#   by hand or in the app; no `agy mcp add` command is documented
#   (https://antigravity.google/docs/settings?tab=cli).
INSTALLS: tuple[AgentInstall, ...] = (CODEX,)

type Outcome = Literal["installed", "updated", "unchanged", "kept yours", "failed"]

_OURS: tuple[Outcome, ...] = ("installed", "updated", "unchanged")


@dataclass(frozen=True)
class SkillResult:
    """What became of one skill: `kept yours` names the path that is the user's, `failed` says
    why."""

    outcome: Outcome
    path: Path
    reason: str = ""


@dataclass(frozen=True)
class AgentReport:
    name: str
    found: bool
    skills: dict[str, SkillResult] = field(default_factory=dict[str, SkillResult])
    registration: str | None = None
    """`registered`, `already registered`, `registered with another command: ...` or
    `failed: <why>`; None when the agent is not found."""
    remove_command: tuple[str, ...] = ()
    command_known: bool = True
    """False when the agent's listing gave `mage` as a name only, so that it is not known to be
    MAGE's server."""
    acp_command: str = ""
    acp_path: str | None = None
    acp_install: str = ""
    mage_path: str | None = None
    """Where `mage` is on the PATH: the registered command is the bare `mage mcp`."""

    @property
    def failed(self) -> bool:
        if any(result.outcome in ("kept yours", "failed") for result in self.skills.values()):
            return True
        return self.registration is not None and self.registration.startswith(
            ("failed", "registered with another command", "registered as something else")
        )

    def undo_lines(self) -> list[str]:
        """The two ways to undo: the agent's command that removes the server, and the skill
        folders that are MAGE's to delete (never one that was kept as the user's)."""
        lines: list[str] = []
        if self.registration in ("registered", "already registered"):
            line = f"  to undo: {shlex.join((*self.remove_command, SERVER))}"
            if not self.command_known:
                line += (
                    " (check what it starts first: the listing gives names only, and the server"
                    " may not be MAGE's)"
                )
            lines.append(line)
        folders = [str(r.path) for r in self.skills.values() if r.outcome in _OURS]
        if folders:
            lines.append(f"  to undo: delete {' and '.join(folders)}")
        return lines


@dataclass(frozen=True)
class Report:
    agents: tuple[AgentReport, ...]
    plugin_hints: tuple[str, ...] = ()

    @property
    def failed(self) -> bool:
        return any(agent.failed for agent in self.agents)

    def lines(self) -> list[str]:
        lines: list[str] = []
        for agent in self.agents:
            if not agent.found:
                lines.append(f"{agent.name}: not installed, skipped.")
                continue
            lines.append(f"{agent.name}:")
            for skill, result in agent.skills.items():
                match result.outcome:
                    case "kept yours":
                        lines.append(f"  skill {skill}: kept yours: {result.path}")
                    case "failed":
                        lines.append(f"  skill {skill}: failed: {result.reason}")
                    case outcome:
                        lines.append(f"  skill {skill}: {outcome} at {result.path}")
            lines.append(f"  {SERVER} mcp: {agent.registration}")
            if agent.acp_path is not None:
                lines.append(f"  {agent.acp_command} found at {agent.acp_path}")
            else:
                lines.append(
                    f"  {agent.acp_command} is missing: install it with {agent.acp_install}"
                )
            if agent.mage_path is not None:
                lines.append(f"  mage found at {agent.mage_path}")
            else:
                lines.append(
                    f"  mage is missing from the PATH: {agent.name} starts"
                    f" `{shlex.join(SERVER_COMMAND)}` and cannot until `mage` is on the PATH"
                    " its sessions have"
                )
            lines += agent.undo_lines()
        lines.extend(self.plugin_hints)
        return lines


def _plugin_hints(path: str | None) -> tuple[str, ...]:
    hints: list[str] = []
    if shutil.which("claude", path=path) is not None:
        hints.append(
            "claude detected: install the MAGE plugin (plugin/) with:"
            " claude plugin install mage --marketplace <mage-toolkit-repo>"
        )
    if shutil.which("agy", path=path) is not None:
        hints.append(
            "agy detected: install the MAGE plugin (plugin/) with:"
            " agy plugin install <mage-toolkit-repo>/plugin"
        )
    return tuple(hints)


def setup(
    agents: Sequence[AgentInstall],
    *,
    run: Run,
    home: Path,
    path: str | None = None,
    project: Path | None = None,
) -> Report:
    """Install the six skills for, and register MAGE's tools with, each of `agents` found on
    `path` (the PATH when None). Commands are run through `run`.

    When `project` is None (the default), skills go under `home / agent.skills_folder`. When
    `project` is given (the opt-in `--project` exception to writing under a repository), skills go
    under `project / agent.skills_folder` instead.
    """
    return Report(
        tuple(_one(agent, run, home, path, project) for agent in agents),
        plugin_hints=_plugin_hints(path),
    )


def _one(
    agent: AgentInstall, run: Run, home: Path, path: str | None, project: Path | None
) -> AgentReport:
    if shutil.which(agent.executable, path=path) is None:
        return AgentReport(agent.name, found=False)
    base = project if project is not None else home
    registration, command_known = _register(agent, run)
    return AgentReport(
        agent.name,
        found=True,
        skills={skill: _install(skill, base, agent.skills_folder) for skill in SKILLS},
        registration=registration,
        remove_command=agent.mcp_remove,
        command_known=command_known,
        acp_command=agent.acp_command,
        acp_path=shutil.which(agent.acp_command, path=path),
        acp_install=agent.acp_install,
        mage_path=shutil.which(SERVER_COMMAND[0], path=path),
    )


def _is_mages(skill_file: bytes) -> bool:
    """Whether the front matter of a `SKILL.md` carries `MARKER`."""
    text = skill_file.decode("utf-8", errors="replace")
    if not text.startswith("---\n"):
        return False
    front = text[4:].split("\n---\n", 1)[0].splitlines()
    return any(tuple(front[n : n + 2]) == MARKER for n in range(len(front)))


_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_UNSAFE = object()

_RETIRED_PATHS: Mapping[str, tuple[PurePosixPath, ...]] = {
    "mage-modeling": (PurePosixPath("LEARNED.md"),),
    "mage-sysml-v2": (
        PurePosixPath("LEARNED.md"),
        PurePosixPath("LICENSE"),
        PurePosixPath("NOTICE.md"),
    ),
    "mage-spec-generation": (
        PurePosixPath("LEARNED.md"),
        PurePosixPath("LICENSE"),
        PurePosixPath("NOTICE.md"),
        PurePosixPath("references/guide.md"),
        PurePosixPath("references/liveness-pattern.md"),
        PurePosixPath("references/base-spec-methodology.md"),
        PurePosixPath("references/mc-spec-pattern.md"),
    ),
    "mage-code-analysis": (
        PurePosixPath("LICENSE"),
        PurePosixPath("NOTICE.md"),
        PurePosixPath("references/guide.md"),
        PurePosixPath("references/deep-analysis.md"),
        PurePosixPath("references/concurrent-analysis.md"),
        PurePosixPath("references/distributed-analysis.md"),
    ),
}


def _retired_candidates(skill: str, packaged: Mapping[Path, bytes]) -> tuple[PurePosixPath, ...]:
    retired = list(_RETIRED_PATHS.get(skill, ()))
    if skill == "mage-modeling":
        retired.extend(
            PurePosixPath("stages") / rel.name
            for rel in packaged
            if rel.parent == Path("references/stages") and rel.suffix == ".md"
        )
    return tuple(retired)


def _prune_retired_paths(
    skill: str, root: Path, packaged: Mapping[Path, bytes]
) -> tuple[bool, Path | None]:
    """Unlink retired MAGE-owned files under a verified MAGE-managed `root` without following
    symlinks or touching hard-linked targets, removing empty retired subdirectories."""
    pruned = False
    for rel in _retired_candidates(skill, packaged):
        if Path(rel) in packaged:
            continue
        opened_fds: list[tuple[int, str]] = []
        try:
            try:
                root_fd = os.open(root, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
            except FileNotFoundError:
                continue
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    return pruned, root
                raise
            opened_fds.append((root_fd, ""))
            cur_path = root
            missing_parent = False
            for seg in rel.parent.parts:
                cur_path = cur_path / seg
                try:
                    next_fd = os.open(
                        seg, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=opened_fds[-1][0]
                    )
                except FileNotFoundError:
                    missing_parent = True
                    break
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        return pruned, cur_path
                    raise
                opened_fds.append((next_fd, seg))
            if missing_parent:
                continue
            parent_fd = opened_fds[-1][0]
            try:
                st = os.lstat(rel.name, dir_fd=parent_fd)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                return pruned, root / rel
            os.unlink(rel.name, dir_fd=parent_fd)
            pruned = True
            # Remove empty retired parent directories without crossing above `root`.
            while len(opened_fds) > 1:
                child_fd, seg_name = opened_fds.pop()
                os.close(child_fd)
                with contextlib.suppress(OSError):
                    os.rmdir(seg_name, dir_fd=opened_fds[-1][0])
        finally:
            for fd, _ in reversed(opened_fds):
                os.close(fd)
    return pruned, None


def _taken(path: Path, *, folder: bool) -> bool:
    """Whether something else than a plain file (a plain folder when `folder`) is at `path`: a
    symlink is never followed to write, and a directory or hard-linked file is refused."""
    if path.is_symlink():
        return True
    if not path.exists():
        return False
    if folder:
        return not path.is_dir()
    if not path.is_file():
        return True
    return path.stat(follow_symlinks=False).st_nlink > 1


def _symlinked_ancestor(base: Path, skills_folder: Path) -> Path | None:
    """Return the shallowest symlink at `base` or along `skills_folder` beneath it, or None."""
    if base.is_symlink():
        return base
    current = base
    for part in skills_folder.parts:
        current = current / part
        if current.is_symlink():
            return current
    return None


def _check_parent_chain(root: Path, rel_parent: Path) -> Path | None:
    """Return any segment along `root / rel_parent` that is not a plain directory, or None."""
    if _taken(root, folder=True):
        return root
    current = root
    for part in rel_parent.parts:
        current = current / part
        if _taken(current, folder=True):
            return current
    return None


def _packaged_files(source_root: Path) -> dict[Path, bytes]:
    """Return `{relative_path: bytes}` for every regular packaged file under `source_root` with
    `SKILL.md` ordered first so interrupted fresh installs still leave MAGE's marker."""
    if not source_root.is_dir():
        raise FileNotFoundError(f"packaged skill directory missing: {source_root}")
    candidates = sorted(
        (
            path.relative_to(source_root)
            for path in source_root.rglob("*")
            if path.is_file() and not path.is_symlink() and path.name != ".DS_Store"
        ),
        key=lambda rel: (rel != Path("SKILL.md"), rel.as_posix()),
    )
    files = {rel: (source_root / rel).read_bytes() for rel in candidates}
    if Path("SKILL.md") not in files:
        raise FileNotFoundError(f"packaged skill missing SKILL.md: {source_root}")
    return files


def _read_regular_at(parent_fd: int, name: str) -> bytes | object | None:
    """Read `name` under `parent_fd` without following symlinks or reading hard-linked files."""
    try:
        fd = os.open(name, os.O_RDONLY | _O_NOFOLLOW, dir_fd=parent_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EISDIR):
            return _UNSAFE
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return _UNSAFE
        chunks: list[bytes] = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _write_regular_at(parent_fd: int, name: str, content: bytes) -> bool:
    """Write `content` to `name` under `parent_fd`, refusing symlinks and hard-linked targets."""
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | _O_NOFOLLOW, 0o644, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EISDIR):
            return False
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        os.ftruncate(fd, 0)
        view = memoryview(content)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        return True
    finally:
        os.close(fd)


def _write_verified_file(root: Path, rel: Path, content: bytes) -> tuple[bool, Path | None]:
    """Verify parent containment and target safety, then write `content` if changed.

    Returns `(changed, unsafe_path)` where non-None `unsafe_path` means a symlink/hardlink was hit.
    """
    if (bad := _check_parent_chain(root, rel.parent)) is not None:
        return False, bad
    dest = root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if (bad := _check_parent_chain(root, rel.parent)) is not None:
        return False, bad
    resolved_root = root.resolve(strict=False)
    resolved_parent = dest.parent.resolve()
    if resolved_parent != resolved_root and not resolved_parent.is_relative_to(resolved_root):
        return False, dest.parent
    if _taken(dest, folder=False):
        return False, dest
    try:
        parent_fd = os.open(dest.parent, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            return False, dest.parent
        raise
    try:
        parent_lstat = os.lstat(dest.parent)
        parent_fstat = os.fstat(parent_fd)
        if (parent_fstat.st_dev, parent_fstat.st_ino) != (
            parent_lstat.st_dev,
            parent_lstat.st_ino,
        ):
            return False, dest.parent
        existing = _read_regular_at(parent_fd, dest.name)
        if existing is _UNSAFE:
            return False, dest
        if existing == content:
            return False, None
        if not _write_regular_at(parent_fd, dest.name, content):
            return False, dest
        return True, None
    finally:
        os.close(parent_fd)


def _install(skill: str, base: Path, skills_folder: Path) -> SkillResult:
    root = base / skills_folder / skill
    try:
        if (ancestor := _symlinked_ancestor(base, skills_folder)) is not None:
            return SkillResult("kept yours", ancestor)
        return _install_skill(skill, root)
    except OSError as exc:
        why = f"{exc.strerror}: {exc.filename}" if exc.strerror else str(exc)
        return SkillResult("failed", root, why)


def _install_skill(skill: str, root: Path) -> SkillResult:
    packaged = _packaged_files(packaged_skills_root() / skill)
    target_skill_md = root / "SKILL.md"
    if _taken(root, folder=True):
        return SkillResult("kept yours", root)
    if _taken(target_skill_md, folder=False):
        return SkillResult("kept yours", target_skill_md)
    ours = target_skill_md.is_file()
    if ours:
        try:
            root_fd = os.open(root, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                return SkillResult("kept yours", root)
            raise
        try:
            current_skill_bytes = _read_regular_at(root_fd, target_skill_md.name)
        finally:
            os.close(root_fd)
        if not isinstance(current_skill_bytes, bytes) or not _is_mages(current_skill_bytes):
            return SkillResult("kept yours", target_skill_md)
    if not ours and root.exists() and any(root.iterdir()):
        return SkillResult("kept yours", root)
    for rel in packaged:
        if (bad := _check_parent_chain(root, rel.parent)) is not None:
            return SkillResult("kept yours", bad)
        dest = root / rel
        if _taken(dest, folder=False):
            return SkillResult("kept yours", dest)
    changed = False
    for rel, content in packaged.items():
        wrote, unsafe = _write_verified_file(root, rel, content)
        if unsafe is not None:
            return SkillResult("kept yours", unsafe)
        changed = changed or wrote
    if not ours:
        return SkillResult("installed", root)
    pruned, unsafe = _prune_retired_paths(skill, root, packaged)
    if unsafe is not None:
        return SkillResult("kept yours", unsafe)
    return SkillResult("updated" if (changed or pruned) else "unchanged", root)


def _register(agent: AgentInstall, run: Run) -> tuple[str, bool]:
    """What became of the registration, and whether the server named `mage` is known to be MAGE's
    (False where the listing gave its name and no command)."""
    listed = run(agent.mcp_list)
    if listed.returncode != 0:
        return f"failed: {_why(listed)}", True
    try:
        servers = agent.listed_servers(listed.stdout)
    except ValueError, KeyError, TypeError, AttributeError:
        return f"failed: could not read the list of servers {agent.name} printed", True
    if SERVER in servers:
        command = servers[SERVER]
        if command is None:
            return "already registered", False
        if isinstance(command, NotACommand):
            return "registered as something else: left as it is", True
        if command == SERVER_COMMAND:
            return "already registered", True
        return f"registered with another command: {shlex.join(command)}; left as it is", True
    added = run((*agent.mcp_add, SERVER, "--", *SERVER_COMMAND))
    return ("registered" if added.returncode == 0 else f"failed: {_why(added)}"), True


def _why(done: Completed) -> str:
    return (done.stderr.strip() or done.stdout.strip() or f"exit {done.returncode}").splitlines()[0]
