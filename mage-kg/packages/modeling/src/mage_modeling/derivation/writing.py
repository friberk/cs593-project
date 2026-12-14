"""What a turn may write, and what code writes for it: the turn's writable patterns, less the
pieces' files and the files code generates, and the scaffolds applied to its model.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath

from mage_core.json import JsonValue
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.sysml import ModelEdit, ModelFacts, SysmlDocument, SysmlInvalid, SysmlTool

from mage_modeling.checks import Problem
from mage_modeling.derivation.model_files import gated_path, in_a_piece
from mage_modeling.derivation.names import SPEC_FILES, SUFFIX, definition_of
from mage_modeling.derivation.part_graph import part_own_tests
from mage_modeling.derivation.reads import pairs_of, read_facts
from mage_modeling.derivation.spec_readings import Completed, SpecChecks
from mage_modeling.recipe import PartRef, Pass, Scaffold, ScaffoldInput, Turn
from mage_modeling.scaffolds.refused import refused_edit


class Writable:
    """What a turn may write, and what code writes for it in memory: over the run's files, the
    SysML tool and the specifications' checks."""

    def __init__(self, files: RunFiles, sysml: SysmlTool, spec_checks: SpecChecks) -> None:
        self._files = files
        self._sysml = sysml
        self._spec_checks = spec_checks

    async def agent_writable(
        self, turn: Turn, part: PartRef, one: Pass, pieces: Sequence[str], checkout: Path
    ) -> tuple[str, ...]:
        """The patterns the turn's agent may write (`_writable`), and for a turn with `generates`
        never a file code writes: a pattern that reaches one is replaced by the paths of the
        specification files in the checkout it matches that are the agent's."""
        patterns = _writable(turn, part, one, pieces)
        if turn.generates is None:
            return patterns
        files = self._files
        facts = await read_facts(self._sysml, await files.model_files(checkout))
        if facts is None:
            return patterns
        completed = await self._spec_checks.complete(
            turn.generates,
            part,
            facts,
            await files.texts(checkout, SPEC_FILES),
            within=None if part.is_root else part.path,
            run=True,
        )
        return _narrowed(patterns, completed)

    async def scaffolded(
        self,
        turn: Turn,
        scaffolds: Sequence[Scaffold],
        part: PartRef,
        frozen: FrozenIndex,
        documents: Sequence[SysmlDocument],
        facts: ModelFacts,
        result: JsonValue,
        *,
        prepare: bool = False,
    ) -> tuple[tuple[SysmlDocument, ...], ModelFacts, tuple[Problem, ...]]:
        """The documents and their facts with what `scaffolds` give written into them, in
        memory, each scaffold seeing what the one before it wrote; and an `invalid` problem, at
        its document, for each edit the tool refused, whose scaffold then writes nothing. Code
        writes no piece's file, which its own agent owns, and `prepare` creates only documents
        that are not there; the edits that would are left out. Nothing is written to disk."""

        async def given(held: Sequence[SysmlDocument], read: ModelFacts) -> ScaffoldInput:
            return await self.scaffold_input(turn, part, frozen, held, read, result)

        scaffolded, read, refused, _ = await apply_scaffolds(
            self._sysml,
            scaffolds,
            given,
            documents,
            facts,
            owner=gated_path(part, documents),
            prepare=prepare,
        )
        return scaffolded, read, refused

    async def scaffold_input(
        self,
        turn: Turn,
        part: PartRef,
        frozen: FrozenIndex,
        documents: Sequence[SysmlDocument],
        facts: ModelFacts,
        result: JsonValue,
        *,
        own_requests: tuple[Mapping[str, JsonValue], ...] = (),
    ) -> ScaffoldInput:
        """What a scaffold or a refusal of the turn is given: the model as it stands, the part's
        own pairs for a turn with ties, its own test files for a turn shown the tests, the
        round's result (`{}` before the agent) and the requests the round was given as its own
        (at the gate)."""
        pairs = (
            await pairs_of(self._files, facts, documents, frozen, only=definition_of(part))
            if turn.ties
            else None
        )
        own_tests = (
            frozenset(
                await part_own_tests(
                    self._files,
                    None if part.is_root else definition_of(part),
                    documents,
                    facts,
                    frozen,
                )
            )
            if "tests" in turn.evidence
            else None
        )
        return ScaffoldInput(
            part=part,
            facts=facts,
            documents=tuple(documents),
            tests=frozen.tests,
            own_tests=own_tests,
            pairs=pairs,
            result=result if isinstance(result, dict) else {},
            own_requests=own_requests,
        )


async def apply_scaffolds(
    sysml: SysmlTool,
    scaffolds: Sequence[Scaffold],
    given: Callable[[Sequence[SysmlDocument], ModelFacts], Awaitable[ScaffoldInput]],
    documents: Sequence[SysmlDocument],
    facts: ModelFacts,
    *,
    owner: str,
    prepare: bool = False,
) -> tuple[tuple[SysmlDocument, ...], ModelFacts, tuple[Problem, ...], tuple[ModelEdit, ...]]:
    """The documents and their facts with what `scaffolds` give written into them, in memory, each
    scaffold given (`given`) what the one before it wrote; an `invalid` problem, at its document,
    for each edit the tool refused, whose scaffold then writes nothing; and the edits written.
    Code writes no piece's file of the part whose path is `owner` (`gated_path`), which its own
    agent owns, and `prepare` creates only documents that are not there; the edits that would are
    left out. Nothing is written to disk. The one function that applies scaffolds: the runner and
    the toy's replay call it."""
    present = frozenset(document.path for document in documents)
    refused: list[Problem] = []
    written: list[ModelEdit] = []
    scaffolded = tuple(documents)
    for scaffold in scaffolds:
        edits = tuple(
            edit
            for edit in scaffold(await given(scaffolded, facts))
            if not in_a_piece(edit.document, owner) and not (prepare and edit.document in present)
        )
        if not edits:  # nothing to write, so the tool is not called
            continue
        try:
            edited = await sysml.edit(scaffolded, edits)
            # the editor holds the model to its errors alone: a name it leaves declared twice,
            # or a model the tool cannot convert, is found only when the facts are read
            edited_facts = await sysml.facts(edited)
        except SysmlInvalid as error:
            refused.extend(_refused(error, edits))
            continue
        scaffolded, facts = edited, edited_facts
        written.extend(edits)
    return scaffolded, facts, tuple(refused), tuple(written)


def _refused(error: SysmlInvalid, edits: Sequence[ModelEdit]) -> list[Problem]:
    """The problems of a scaffold's edits the tool refused: each at the document of the edit it
    names (`repr(edit)` before the tool's reason), worded for the agent."""
    found: list[Problem] = []
    for problem in error.problems:
        edit = next((e for e in edits if problem.message.startswith(f"{e!r}: ")), None)
        if edit is None:
            found.append(Problem("invalid", problem.path, refused_edit(None, problem.message)))
        else:
            reason = problem.message.removeprefix(f"{edit!r}: ")
            found.append(Problem("invalid", edit.document, refused_edit(edit, reason)))
    return found


def _writable(turn: Turn, part: PartRef, one: Pass, pieces: Sequence[str]) -> tuple[str, ...]:
    """The turn's writable patterns, less those that reach a file of one of the part's pieces in
    a pass over every part: there each piece has an agent of its own, which owns its file (spec
    11.1, 11.2), so a part cut again with an instruction writes only its own files."""
    if one.scope != "every part" or not pieces:
        return turn.writable(part)
    owned = [PurePosixPath(f"/{part.path}/{piece}{SUFFIX}") for piece in pieces]
    return tuple(
        pattern
        for pattern in turn.writable(part)
        if not any(file.full_match(pattern) for file in owned)
    )


def _narrowed(patterns: Sequence[str], completed: Completed) -> tuple[str, ...]:
    """`patterns` less the files code writes: a pattern that matches none of them stays as it is;
    one that matches some is replaced by the paths of the checkout's specification files it
    matches that code does not write (the agent's Fill). Patterns have the leading `/` of
    `_writable`."""
    code = {f"/{path}" for path in completed.generated}
    held = [f"/{file.path}" for file in completed.files]
    narrowed: list[str] = []
    for pattern in patterns:
        reached = [path for path in held if PurePosixPath(path).full_match(pattern)]
        if not code.intersection(reached):
            narrowed.append(pattern)
            continue
        narrowed.extend(path for path in reached if path not in code and path not in narrowed)
    return tuple(narrowed)
