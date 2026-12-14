"""The `SpecChecker` the engine holds: it finds Java and the TLA+ tools jar when a specification is
first checked, not when the engine starts (ruling R12).

Only the `specification` and `verdicts` passes call a checker. An engine on a machine with no Java
or no jar must still start and run every other pass, so nothing here runs at start-up. When a check
finds a tool missing it raises `ToolFailed` (`TOOLS`, the run's `tool-failed`) whose cause says what
is missing and how to get it, and the next check looks again, so the user can fix the machine and
derive again without restarting the engine.

**Java** is given to `TlcSpecChecker` as an absolute path that runs where the checks run. The first
of these that does is used:

1. the program given (`MAGE_JAVA`), and no other: a Java the user named that does not run is an
   error, not a reason to take another;
2. `JAVA_HOME/bin/java`;
3. `java` on the `PATH`, made absolute.

A program "runs" when `java -version` exits 0 in the checks' own working folder. That is what a
mise shim outside its repository, and the macOS stub, fail. The jar is the one given
(`MAGE_TLA_JAR`) or the one that ships inside this package (`default_jar`, ADR 0057).
"""

import asyncio
import itertools
import os
import re
import shutil
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from mage_core.errors import ToolFailed
from mage_core.specs import SpecConfig, SpecFile, SpecLogContext, SpecReading, SpecRun

from mage_infra.specs.tlc import SpecLogSink, SpecRawLog, TlcSpecChecker

TOOLS = "TLA+ tools"
"""The tool a missing Java or jar names (`ToolFailed.tool`)."""

JAR_VERSION = "2026.12.03.193208"
"""The version of the `tla2tools.jar` MAGE ships, as TLC prints it (`TLC2 Version …`; upstream
commit `5073dc5`, the pre-release `v1.8.0`). See `tools/README.md` and ADR 0057."""

JAR_SHA256 = "05d7411488abe0abaa2a9f6c8cbb2a1cfa5003e25775b3b8e4c80999bb32f63e"
"""The SHA-256 of that jar; a unit test holds the packaged file to it."""

PROBE_DEADLINE_S = 30.0
"""How long `java -version` may take before the program counts as not running."""


def default_jar() -> Path:
    """The jar that ships inside `mage_infra` (`specs/tools/tla2tools.jar`)."""
    return Path(__file__).parent / "tools" / "tla2tools.jar"


class LocatedSpecChecker:
    """See the module's text. `environ` is the environment Java is looked for in (the process's
    own when `None`); `heap_mb` is passed to `TlcSpecChecker`."""

    def __init__(
        self,
        work: Path,
        *,
        java: Path | None = None,
        jar: Path | None = None,
        heap_mb: int | None = None,
        environ: Mapping[str, str] | None = None,
        log_sink: SpecLogSink | None = None,
    ) -> None:
        self._work = work
        self._java = java
        self._jar = jar if jar is not None else default_jar()
        self._heap_mb = heap_mb
        self._environ = os.environ if environ is None else environ
        self._log_sink = log_sink
        self._attempts = itertools.count(1)
        self._found: TlcSpecChecker | None = None
        self._finding = asyncio.Lock()

    async def read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
        return await (await self._checker()).read(files, module)

    async def check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        *,
        deadline_s: float,
        log_context: SpecLogContext | None = None,
    ) -> SpecRun:
        sink = self._log_sink if self._log_sink is not None else self._write_raw_log
        return await (await self._checker()).check(
            files,
            module,
            config,
            deadline_s=deadline_s,
            log_context=log_context,
            log_sink=sink,
        )

    async def locate(self) -> None:
        """Looks for the tools as a check would, and checks nothing: returns when both are found,
        and raises the `ToolFailed` a check would raise when one is not.
        A caller that must know before it starts a derivation (the dev script) asks this."""
        await self._checker()

    async def _checker(self) -> TlcSpecChecker:
        async with self._finding:
            if self._found is None:
                self._found = await self._locate()
            return self._found

    async def _locate(self) -> TlcSpecChecker:
        java, java_problem = await self._find_java()
        jar_problem = (
            None
            if self._jar.is_file()
            else (
                f"The TLA+ tools jar is missing: there is no file at {self._jar}. "
                "Set MAGE_TLA_JAR to a copy of it, or leave MAGE_TLA_JAR unset for the jar that "
                "ships with MAGE."
            )
        )
        problems = [problem for problem in (java_problem, jar_problem) if problem]
        if java is None or jar_problem is not None:
            raise ToolFailed(TOOLS, " ".join(problems))
        return TlcSpecChecker(java, self._jar, self._work, heap_mb=self._heap_mb)

    async def _write_raw_log(self, raw: SpecRawLog) -> None:
        if raw.log_context is None or raw.log_context.run_dir is None:
            return
        slug = _safe_segment(raw.log_context.piece_slug, fallback="checks")
        cfg = _safe_segment(raw.config, fallback="cfg")
        attempt_id = f"{next(self._attempts):04d}_{uuid.uuid4().hex[:8]}"
        target = raw.log_context.run_dir / "tlc" / slug / f"{cfg}__{attempt_id}.log"
        await asyncio.to_thread(_write_log_file, target, raw.stdout, raw.stderr)

    async def _find_java(self) -> tuple[Path | None, str | None]:
        failures: list[str] = []
        for candidate in self._candidates():
            why = await self._refusal(candidate)
            if why is None:
                return candidate, None
            failures.append(f"{candidate}: {why}")
        what = "; ".join(failures) if failures else "no Java was found"
        return None, (
            f"Java does not run ({what}). Install it with `mise install` in the MAGE repository "
            "(it pins temurin-21), or set MAGE_JAVA to a Java program."
        )

    def _candidates(self) -> list[Path]:
        if self._java is not None:
            return [self._java]
        found: list[Path] = []
        home = self._environ.get("JAVA_HOME")
        for path in (str(Path(home) / "bin") if home else None, self._environ.get("PATH")):
            program = shutil.which("java", path=path) if path is not None else None
            if program is not None and Path(program).absolute() not in found:
                found.append(Path(program).absolute())
        return found

    async def _refusal(self, java: Path) -> str | None:
        """Why `java` does not run in the checks' working folder, or `None` when it does."""
        await asyncio.to_thread(self._work.mkdir, parents=True, exist_ok=True)
        try:
            process = await asyncio.create_subprocess_exec(
                str(java),
                "-version",
                cwd=self._work,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env={"PATH": self._environ.get("PATH", ""), "HOME": str(Path.home())},
            )
        except OSError as error:
            return error.strerror or type(error).__name__
        try:
            async with asyncio.timeout(PROBE_DEADLINE_S):
                output, _ = await process.communicate()
        except TimeoutError:
            process.kill()
            await process.wait()
            return f"`java -version` did not finish within {PROBE_DEADLINE_S:g} s"
        if process.returncode == 0:
            return None
        said = output.decode("utf-8", errors="replace").strip()
        return said.splitlines()[0] if said else f"`java -version` exited {process.returncode}"


_UNSAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_segment(raw: str, *, fallback: str) -> str:
    """Sanitize a path segment to a single filesystem-safe component with no traversal."""
    normalized = raw.replace("/", "__").replace("\\", "__").replace("..", "_")
    cleaned = _UNSAFE_SEGMENT.sub("_", normalized).strip("._")
    return cleaned or fallback


def _write_log_file(target: Path, stdout: str, stderr: str) -> None:
    """Write full raw TLC stdout and stderr to `target`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    parts: list[str] = []
    if stdout:
        parts.append(stdout)
    if stderr:
        if parts and not parts[-1].endswith("\n"):
            parts.append("\n")
        parts.append("--- stderr ---\n")
        parts.append(stderr)
    target.write_text("".join(parts), encoding="utf-8")
