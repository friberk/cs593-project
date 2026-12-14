"""The toy's finished model, edits of its frozen graph, and the real tools that hold them to the
exact checks and show an agent the code graph's evidence: shared by the acceptance tests that
change the graph (`test_graph_changes_what_mage_accepts.py`,
`test_graph_changes_what_an_agent_is_shown.py`,
`test_graph_changes_what_mage_accepts_of_a_verification_case.py`,
`test_graph_changes_what_mage_accepts_of_a_systems_case.py`,
`test_graph_changes_what_mage_accepts_of_a_crossing.py`,
`test_graph_changes_what_mage_accepts_of_a_separation.py` and others).

The model is the toy's script's writes and edits applied in order, with MAGE's own library file.
`Toy` reads its facts with the real OpenSysML tool, folds the frozen graph's relations with the
real run files, and reads a file a requirement cites from the toy repository. Nothing here
changes the toy repository or its scripted derivation.
"""

import hashlib
import json
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.sysml import (
    ElementKind,
    ModelEdit,
    ModelFacts,
    RenderedView,
    SysmlDocument,
    SysmlInvalid,
    ViewNotRendered,
)
from mage_indexing.graphify_adapter import is_test_path, read_graph
from mage_modeling.cases import cited_files, reach_groups, reach_needed
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.crossings import PartCrossings, render_crossings
from mage_modeling.derivation.model_files import gated_path
from mage_modeling.derivation.part_graph import (
    code_shape,
    part_crossings,
    part_own_tests,
    part_pairs,
    part_separations,
    pieces_text,
    reach_of_tests,
)
from mage_modeling.derivation.writing import apply_scaffolds
from mage_modeling.evidence import (
    boundary_groups,
    folders_of,
    no_code,
    render_declared,
    render_folders,
    render_piece_ports,
    singletons,
)
from mage_modeling.findings import Findings, findings
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.patterns import matched
from mage_modeling.recipe import PartRef, ScaffoldInput, Turn
from mage_modeling.specs import SpecInputs
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.ties import (
    PartPairs,
    Separations,
    parts_with_pieces,
    piece_files,
    render_pairs,
    wait_problems,
)

from mage_infra.fs.reading import FsFileReader
from mage_infra.index.store import FsIndexStore
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import STRUCTURE_TURNS, TURNS, ToyTurn
from mage_infra.testing.toy_repo import ToyIndex

BILLING_CODE = "services/billing.py"
PAYMENTS_CODE = "services/payments/"

type Model = dict[str, str]


def the_toys_model(turns: Sequence[ToyTurn] = STRUCTURE_TURNS) -> Model:
    """The toy's model as `turns` leave it, by default as the structure pass does: their writes
    and edits of SysML files applied in order, with MAGE's own library file; no ids (the exact
    checks do not need them). The two acceptance tests of ADR 0041 and ADR 0042 hold the
    structure pass's model."""
    files = _written(turns, {MAGE_FILE: MAGE_SYSML})
    return {path: text for path, text in files.items() if path.endswith(".sysml")}


def the_toys_fills(turns: Sequence[ToyTurn] = TURNS) -> Model:
    """The specification files the agents of `turns` write, by default every pass of the script:
    each part's `Fill` files (`Bookshop/Billing/BillingFill.tla`, and Checkout's beside Payments'
    in `Bookshop/Payments/`). Code writes every other file of each module from the model and
    from these (`Turn.generates`)."""
    files = _written(turns, {})
    return {path: text for path, text in files.items() if path.endswith(".tla")}


def _written(turns: Sequence[ToyTurn], files: Model) -> Model:
    """`files` with the writes and edits of `turns` applied in order (notes are a tool's, not a
    file's)."""
    for turn in turns:
        for step in turn.steps:
            if step["kind"] == "write":
                files[str(step["path"])] = str(step["content"])
            elif step["kind"] == "edit":
                files = edited(files, str(step["path"]), str(step["old"]), str(step["new"]))
    return files


def the_toys_finished_model() -> Model:
    """The toy's model as its agent passes leave it: every pass of the script (`TURNS`), the
    verification cases and the requirements included; the acceptance test of a verification
    case holds it. The specification pass writes no SysML: its files are `the_toys_fills()`.
    The views pass is computed, not scripted: its `Bookshop/Views.sysml` is `views_documents`
    over this model."""
    return the_toys_model(TURNS)


def held_in(pass_name: str) -> frozenset[str]:
    """The duties the checks hold in a pass, as the runner's: what the stages of the passes up
    to it, its own included, give."""
    held: set[str] = set()
    for one in RECIPE.passes:
        held.update(given for name in one.stages for given in STAGES[name].gives)
        if one.name == pass_name:
            return frozenset(held)
    raise AssertionError(f"no pass {pass_name} in the recipe")


def edited(files: Mapping[str, str], file: str, old: str, new: str) -> Model:
    """A copy of `files` with `old`, which must be in `file` exactly once, replaced by `new`."""
    assert files[file].count(old) == 1, f"{old!r} is not once in {file}"
    return {**files, file: files[file].replace(old, new)}


_CHECKOUT_PERFORMS = """\
        port invoices : ~Billing::InvoicePort;
        port paymentRequests : PaymentRequestsPort;
        perform action chargeOrder : ChargeOrder {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
            in port invoices = Checkout::invoices;
        }
        perform action refund : Refund {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
        }
        port gateway : ~Gateway::ChargePort;
"""
_PAYMENTS_JOINS = """\
        connection charging connect checkout.gateway to gateway.charges;
"""
_PAYMENTS_BINDS = """\
        bind checkout.paymentRequests = paymentRequests;
        bind checkout.invoices = invoices;
"""
_PAYMENTS_PERFORMS = """\
        port cards : ~Gateway::ChargePort;
        connection charging connect cards to gateway.charges;
        dependency checkoutUsesGateway from checkout to gateway;
        perform action chargeOrder : ChargeOrder {
            in port paymentRequests = Payments::paymentRequests;
            in port gateway = Payments::cards;
            in port invoices = Payments::invoices;
        }
        perform action refund : Refund {
            in port paymentRequests = Payments::paymentRequests;
            in port gateway = Payments::cards;
        }
"""


def payments_performing(model: Mapping[str, str]) -> Model:
    """The toy's model (as the behavior pass or a later one leaves it) with Payments, a part with
    pieces, performing its two ways in itself, as the real run of 2026-11-30 (`toy-4`) cut it:
    Checkout keeps its files and performs nothing; Payments takes orders and refunds at its own
    `paymentRequests`, asks Gateway, its piece, through its own port `cards` joined to
    `gateway.charges`, and asks Billing through its own `invoices` (rulings R40)."""
    file = "Bookshop/Payments.sysml"
    found = edited(model, file, _CHECKOUT_PERFORMS, "")
    found = edited(found, file, _PAYMENTS_JOINS, _PAYMENTS_PERFORMS)
    return edited(found, file, _PAYMENTS_BINDS, "")


_COMMENT_STRING_OR_BRACE = re.compile(r'/\*.*?\*/|"(?:[^"\\]|\\.)*"|[{}]', re.DOTALL)
_COMMENT_OR_SEND = re.compile(r"/\*.*?\*/|\bsend\b[^;]*;", re.DOTALL)


def action_body(text: str, name: str) -> str:
    """The text of `action def <name> { ... }` in `text` up to its closing brace: what lies between
    the braces, a block inside it (a realization) and a brace in a doc comment or a string
    included. A name with no action definition is refused."""
    header = re.search(rf"\baction def {re.escape(name)}\s*\{{", text)
    if header is None:
        raise ValueError(f"no action def {name}")
    depth = 1
    for found in _COMMENT_STRING_OR_BRACE.finditer(text, header.end()):
        depth += {"{": 1, "}": -1}.get(found.group(), 0)
        if depth == 0:
            return text[header.end() : found.start()]
    raise ValueError(f"action def {name} is not closed")


def sends(body: str) -> list[str]:
    """Each `send ... ;` statement of an action's text, from the keyword to the semicolon. A
    `send` inside a doc comment is no statement."""
    return [found.group() for found in _COMMENT_OR_SEND.finditer(body) if found.group()[0] == "s"]


def without_the_relations(
    graph_file: Path, into: Path, one: str = BILLING_CODE, other: str = PAYMENTS_CODE
) -> Path:
    """A copy of the frozen graph with every relation between a file of `one` and a file of
    `other` taken out, written to `into`: by default between Billing's file and Payments' files.
    Each is a file, a folder when it ends in `/`, or a pattern when it holds `*` (as
    `services/payments/*.py`, the files directly in that folder)."""
    data = json.loads(graph_file.read_text("utf-8"))
    file_of = {node["id"]: node.get("source_file", "") for node in data["nodes"]}

    def within(file: str, files: str) -> bool:
        if "*" in files:
            return bool(file) and PurePosixPath(file).full_match(files)
        return file.startswith(files) if files.endswith("/") else file == files

    def between(link: Mapping[str, str]) -> bool:
        source, target = file_of.get(link["source"], ""), file_of.get(link["target"], "")
        return (within(source, one) and within(target, other)) or (
            within(source, other) and within(target, one)
        )

    kept = [link for link in data["links"] if not between(link)]
    assert len(kept) < len(data["links"]), f"the toy's graph relates {one} and {other}"
    into.write_text(json.dumps({**data, "links": kept}), encoding="utf-8")
    return into


def without_the_node(graph_file: Path, into: Path, file: str, symbol: str) -> Path:
    """A copy of the frozen graph without the node of `file` that is the symbol `symbol` (a
    function's label is `symbol()`), and without every relation that has it at an end, written to
    `into`."""
    data = json.loads(graph_file.read_text("utf-8"))
    gone = {
        node["id"]
        for node in data["nodes"]
        if node.get("source_file") == file and node["label"].removesuffix("()") == symbol
    }
    assert gone, f"the toy's graph has no node {symbol} in {file}"
    data["nodes"] = [node for node in data["nodes"] if node["id"] not in gone]
    data["links"] = [
        link for link in data["links"] if link["source"] not in gone and link["target"] not in gone
    ]
    into.write_text(json.dumps(data), encoding="utf-8")
    return into


def with_a_relation(
    graph_file: Path,
    into: Path,
    source_file: str,
    target_file: str,
    relation: str = "calls",
) -> Path:
    """A copy of the frozen graph with one relation more, from the first node of `source_file` to
    the first node of `target_file`, written to `into`: the counterpart of
    `without_the_relations`. Each file is a file of the graph."""
    data = json.loads(graph_file.read_text("utf-8"))

    def first_node(file: str) -> str:
        found = sorted(
            (node for node in data["nodes"] if node.get("source_file") == file),
            key=lambda node: (int(node.get("source_location", "L0").removeprefix("L")), node["id"]),
        )
        assert found, f"the toy's graph has no node in {file}"
        return str(found[0]["id"])

    link = {
        "source": first_node(source_file),
        "target": first_node(target_file),
        "relation": relation,
        "_origin": "ast",
        "confidence": "EXTRACTED",
        "confidence_score": 1.0,
        "context": "call",
        "source_file": source_file,
        "source_location": "L1",
        "weight": 1.0,
    }
    into.write_text(json.dumps({**data, "links": [*data["links"], link]}), encoding="utf-8")
    return into


def with_a_file(graph_file: Path, into: Path, file: str, function: str) -> Path:
    """A copy of the frozen graph with one file more, `file`, holding one function, `function`,
    and no relation to any other file, written to `into`: a file whose calls the graph does not
    see."""
    data = json.loads(graph_file.read_text("utf-8"))
    stem = re.sub(r"[^A-Za-z0-9]+", "_", file.removesuffix(".py")).strip("_")
    node = {"_origin": "ast", "file_type": "code", "source_file": file}
    nodes = [
        {**node, "id": stem, "label": PurePosixPath(file).name, "source_location": "L1"},
        {**node, "id": f"{stem}_{function}", "label": f"{function}()", "source_location": "L3"},
    ]
    assert not {n["id"] for n in nodes} & {n["id"] for n in data["nodes"]}, f"{file} is new"
    link = {
        "source": stem,
        "target": f"{stem}_{function}",
        "relation": "contains",
        "_origin": "ast",
        "confidence": "EXTRACTED",
        "confidence_score": 1.0,
        "source_file": file,
        "source_location": "L3",
        "weight": 1.0,
    }
    data = {**data, "nodes": [*data["nodes"], *nodes], "links": [*data["links"], link]}
    into.write_text(json.dumps(data), encoding="utf-8")
    return into


def the_turn(turn: ToyTurn) -> Turn:
    """The turn of the recipe's stages that the script's `turn` plays."""
    found = getattr(STAGES[turn.stage], turn.kind)
    assert isinstance(found, Turn), f"{turn.name}: the stage {turn.stage} has no {turn.kind} turn"
    return found


def part_of(turn: ToyTurn) -> PartRef:
    """The part whose turn the script's `turn` is."""
    return PartRef(
        path=turn.path, file=f"{turn.path}.sysml" if turn.path else "", is_root=turn.root
    )


def result_of(turn: ToyTurn) -> dict[str, object]:
    """The turn's result as the runner hands it to the hooks: what its last step submits,
    validated by the stage's result type and dumped as JSON (what the engine's agent returns)."""
    *_, last = turn.steps
    submitted = last["arguments"]["result"]
    return the_turn(turn).result_type.model_validate(submitted).model_dump(mode="json")


@dataclass(frozen=True)
class Hooked:
    """What a turn's hooks did to a model: the documents as they are left, the edits written, and
    what stopped them (an edit the tool refused, or a sentence of the turn's `refusals`)."""

    documents: tuple[SysmlDocument, ...]
    written: tuple[ModelEdit, ...]
    refused: tuple[str, ...]

    @property
    def model(self) -> Model:
        return {document.path: document.text for document in self.documents}


async def scaffold_edits(
    tool: OpenSysmlTool,
    documents: Sequence[SysmlDocument],
    frozen: FrozenIndex,
    run_files: RunFiles,
    turn: ToyTurn,
    kind: Literal["prepare", "scaffolds"],
    *,
    result: Mapping[str, object] | None = None,
) -> Hooked:
    """Plays the turn's `prepare` (before the agent) or its `scaffolds` and then its `refusals`
    (after it) over `documents`, as the runner does: through `apply_scaffolds`, the one function
    that applies them, given what the runner gives (the model's facts, the part's own pairs for a
    turn with ties and its own test files for a turn shown the tests, and the turn's `result`,
    by default its script's last reply for `scaffolds` and `{}` for `prepare`). Nothing is
    written to disk. A model whose facts cannot be read is left as it is, for the checks to
    report."""
    definition = the_turn(turn)
    part = part_of(turn)
    before = tuple(documents)
    try:
        facts = await tool.facts(before)
    except SysmlInvalid:
        return Hooked(before, (), ())
    given_result = {} if kind == "prepare" else (result if result is not None else result_of(turn))
    name = part.path.rsplit("/", 1)[-1]
    owner = None if part.is_root else f"{name}::{name}"

    async def given(held: Sequence[SysmlDocument], read: ModelFacts) -> ScaffoldInput:
        return ScaffoldInput(
            part=part,
            facts=read,
            documents=tuple(held),
            tests=frozen.tests,
            own_tests=(
                frozenset(await part_own_tests(run_files, owner, held, read, frozen))
                if "tests" in definition.evidence
                else None
            ),
            pairs=(
                await part_pairs(
                    run_files,
                    read,
                    frozenset(document.path for document in held),
                    frozen,
                    only=f"{name}::{name}",
                )
                if definition.ties
                else None
            ),
            result=given_result,
        )

    scaffolded, read, invalid, written = await apply_scaffolds(
        tool,
        definition.prepare if kind == "prepare" else definition.scaffolds,
        given,
        before,
        facts,
        owner=gated_path(part, before),
        prepare=kind == "prepare",
    )
    refused = [problem.message for problem in invalid]
    if kind == "scaffolds":
        end = await given(scaffolded, read)
        refused += [sentence for refusal in definition.refusals for sentence in refusal(end)]
    return Hooked(scaffolded, written, tuple(refused))


@dataclass(frozen=True)
class Toy:
    """The toy's index and the real tools that hold a model to it."""

    index: ToyIndex
    folder: Path
    tool: OpenSysmlTool

    @property
    def graph(self) -> Path:
        return self.index.graph_file

    def without_relations(self, one: str = BILLING_CODE, other: str = PAYMENTS_CODE) -> Path:
        """A copy of the toy's graph without the relations between `one` and `other`
        (`without_the_relations`), by default between Billing and Payments."""
        name = re.sub(r"[^A-Za-z0-9]+", "-", f"{one} {other}").strip("-")
        return without_the_relations(
            self.graph, self.folder / f"graph-without-{name}.json", one, other
        )

    def with_a_test_file(
        self, file: str, function: str, text: str | None = None
    ) -> tuple[Toy, Path]:
        """The toy with one test file more (`file`, with the test function `function`), kept by
        the walk and in a copy of its graph (`with_a_file`) with no relation to any code, and
        that graph. With `text`, the file is written with it into a copy of the repository, which
        the toy then reads (the cases cite the lines a test observes on)."""
        name = re.sub(r"[^A-Za-z0-9]+", "-", file).strip("-")
        graph = with_a_file(self.graph, self.folder / f"graph-with-{name}.json", file, function)
        kept = replace(self.index, kept=self.index.kept | {file}, graph_file=graph)
        if text is not None:
            repository = self.folder / f"repo-with-{name}"
            shutil.copytree(self.index.repository, repository)
            (repository / file).parent.mkdir(parents=True, exist_ok=True)
            raw = text.encode("utf-8")
            (repository / file).write_bytes(raw)
            digests = {**self.index.digests, file: hashlib.sha256(raw).hexdigest()}
            kept = replace(kept, repository=repository, digests=digests)
        return replace(self, index=kept), graph

    def frozen(self, graph_file: Path) -> FrozenIndex:
        """The toy's index as a run freezes it, with `graph_file` as its graph."""
        graphed = {node.file for node in read_graph(graph_file).nodes}
        code = self.index.kept & graphed
        return FrozenIndex(
            version_label="toy",
            kept=self.index.kept,
            code=code,
            graph_file=graph_file,
            report_file=self.index.report_file,
            manifest={},
            tests=frozenset(path for path in code if is_test_path(path)),
            digests=dict(self.index.digests),
        )

    @property
    def run_files(self) -> FsRunFiles:
        async def repo_dir(_repository_id: str) -> Path:
            return self.index.repository

        return FsRunFiles(self.folder, FsIndexStore(repo_dir), repo_dir=repo_dir)

    async def folders_text(self, graph_file: Path) -> str:
        """What the system turn is shown of the folders: the text of `render_folders` over the
        run files' relations folded onto the folders of every code file, and onto each file, the
        test files left out, as the runner leaves them."""
        frozen = self.frozen(graph_file)
        untested = frozen.code - frozen.tests
        folders = folders_of(untested)
        return render_folders(
            folders,
            await self.run_files.relations(frozen, folders),
            await self.run_files.relations(frozen, singletons(untested)),
        )

    async def hooks(
        self,
        files: Mapping[str, str],
        turn: ToyTurn,
        graph_file: Path | None = None,
        kind: Literal["prepare", "scaffolds"] = "scaffolds",
        *,
        result: Mapping[str, object] | None = None,
    ) -> Hooked:
        """What the turn's hooks do to the model `files` against the graph `graph_file` (by
        default the toy's own): `scaffold_edits` over the real tool and the run files."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        return await scaffold_edits(
            self.tool,
            documents,
            self.frozen(graph_file or self.graph),
            self.run_files,
            turn,
            kind,
            result=result,
        )

    async def pairs_text(self, files: Mapping[str, str], part: str, graph_file: Path) -> str:
        """What a connecting turn of `part` (a definition, as `Payments::Payments`) is shown of
        its pieces, in the model `files` and the graph `graph_file`: the related pairs and how
        the model ties each, then the pieces' ports, the test files left out, as the runner
        leaves them."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        assert await self.tool.check(documents) == (), "the model is valid"
        facts = await self.tool.facts(documents)
        model_files = frozenset(files)
        pairs = await part_pairs(
            self.run_files, facts, model_files, self.frozen(graph_file), only=part
        )
        pieces = parts_with_pieces(facts, model_files)[part]
        return f"{render_pairs(facts, pairs)}\n\n{render_piece_ports(facts, pieces)}"

    async def pieces_text(self, files: Mapping[str, str], part: str, graph_file: Path) -> str:
        """What a turn of `part` (a definition, as `Bookshop::Bookshop` for the system) that is
        given the pieces evidence is shown of its pieces before any tie: the related pairs, the
        totals, and the pairs that need a reason why they are separate pieces with what the model
        states for each, in the model `files` and the graph `graph_file`, the test files left
        out, as the runner words them (`pieces_text`, its one builder)."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        assert await self.tool.check(documents) == (), "the model is valid"
        facts = await self.tool.facts(documents)
        return await pieces_text(
            self.run_files, facts, frozenset(files), self.frozen(graph_file), part
        )

    async def boundary_text(self, files: Mapping[str, str], part: str, graph_file: Path) -> str:
        """What a cutting turn of `part` (a definition, as `Payments::Payments`) is shown of what
        crosses its boundary, in the model `files` and the graph `graph_file`, the test files
        left out: each crossing with how the model answers it now, then what the parts it uses
        declare now, as the runner words them."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        assert await self.tool.check(documents) == (), "the model is valid"
        facts = await self.tool.facts(documents)
        frozen = self.frozen(graph_file)
        own, _ = boundary_groups(facts, frozenset(files), part, frozen.code - frozen.tests)
        if not own:
            return no_code("boundary")
        (found,) = await part_crossings(self.run_files, facts, frozenset(files), frozen, only=part)
        sections = (render_crossings(facts, found), render_declared(found.crossings, facts))
        return "\n\n".join(section for section in sections if section)

    async def crossings(
        self, files: Mapping[str, str], graph_file: Path
    ) -> tuple[PartCrossings, ...]:
        """What crosses the boundary of each part with a file of its own, in the model `files`
        and the graph `graph_file`, as the runner gives the checks it (`part_crossings`, its one
        builder)."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        assert await self.tool.check(documents) == (), "the model is valid"
        facts = await self.tool.facts(documents)
        return await part_crossings(
            self.run_files, facts, frozenset(files), self.frozen(graph_file), only=None
        )

    async def separations(
        self, files: Mapping[str, str], graph_file: Path
    ) -> tuple[Separations, ...]:
        """The pairs of each part's pieces that need a reason why they are separate pieces, in the
        model `files` and the graph `graph_file`, as the runner gives the checks them
        (`part_separations`, its one builder)."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        assert await self.tool.check(documents) == (), "the model is valid"
        facts = await self.tool.facts(documents)
        return await part_separations(
            self.run_files, facts, frozenset(files), self.frozen(graph_file), only=None
        )

    async def shape_text(self, files: Mapping[str, str], part: str | None, graph_file: Path) -> str:
        """What a system turn (`part` is `None`: all the code) or a cutting turn of `part` (a
        definition, as `Payments::Payments`) is shown of the shape of the code graph over the
        part's code files, in the model `files` and the graph `graph_file`, the test files left
        out, as the runner words it."""
        frozen = self.frozen(graph_file)
        code = frozen.code - frozen.tests
        if part is not None:
            documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
            assert await self.tool.check(documents) == (), "the model is valid"
            facts = await self.tool.facts(documents)
            realized = set[str]()
            for element in facts.elements:
                if element.qualified_name == part:
                    for pattern in element.realizations:
                        realized |= matched(pattern, code)
            code = frozenset(realized)
        return await code_shape(self.run_files, frozen, code)

    async def findings(self, files: Mapping[str, str], graph_file: Path) -> Findings:
        """The findings of the model (`mage_modeling.findings`), its facts read by the real tool
        and the reach of the test files folded from `graph_file`, as the runner folds them."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        facts = await self.tool.facts(documents)
        frozen = self.frozen(graph_file)
        groups = reach_groups(facts, frozenset(files), frozen.code, frozen.tests)
        return findings(
            facts,
            frozen.tests,
            await reach_of_tests(self.run_files, frozen, groups),
            graph=await self.run_files.code_graph(frozen),
        )

    async def problems(
        self,
        files: Mapping[str, str],
        graph_file: Path,
        *,
        held: frozenset[str] = frozenset(),
        again: frozenset[str] | None = None,
        published: Mapping[str, str] | None = None,
        keeps: frozenset[ElementKind] | None = None,
        crossings: bool = False,
        separations: bool = False,
        specifications: SpecInputs | None = None,
        views: bool = False,
        ids_before: Mapping[str, str] | None = None,
    ) -> list[tuple[str, str]]:
        """Every problem the exact checks find in the whole model, as `(code, where)`, with its
        facts read by the real tool, every part's pairs taken from `graph_file` and the duties
        `held`: the final checks of a pass that has a connecting turn, or of a pass of step 5.
        The reach of the test files is folded from `graph_file` too, and a cited file's text is
        read from the toy repository, as the runner reads them. With `again` (the pieces a
        turn's result names), each part's waits for a piece are held to it, as MAGE's gate holds
        them (`wait-unnamed`). With `published` (the model as the run last published it) and
        `keeps`, what it holds is kept as a turn with those `keeps` must keep it. With
        `crossings`, every part's crossings are held to their answers (`part_crossings`), as the
        final checks of a pass with a cutting turn hold them. With `separations`, the pairs of
        every part's pieces that need a reason are held to its `@Mage::Separate` statements
        (`part_separations`), as the final checks of a pass with a system or cutting turn hold
        them. With `specifications`, the parts' specifications are held as the runner gives them,
        from the verdicts pass on; with `views`, each view of the model is rendered by the real
        tool and held to it, as the final checks of every pass hold them. With `ids_before` (each
        id of the run's last published version and the name of the element that had it), the ids
        are held to it as in a pass after the first (`id-removed`, `id-written`, `id-moved`)."""
        documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
        assert await self.tool.check(documents) == (), "the model is valid"
        facts = await self.tool.facts(documents)
        frozen = self.frozen(graph_file)
        run_files = self.run_files
        pairs: list[PartPairs] = []
        for part, pieces in parts_with_pieces(facts, frozenset(files)).items():
            groups = piece_files(facts, pieces, frozen.code)
            relations = await run_files.relations(frozen, groups)
            pairs.append(PartPairs(part, tuple(sorted(groups)), relations))
        test_reach = None
        if reach_needed(facts, held):
            groups = reach_groups(facts, frozenset(files), frozen.code, frozen.tests)
            test_reach = await reach_of_tests(run_files, frozen, groups)
        published_facts = None
        if published is not None:
            published_documents = [
                SysmlDocument(path, published[path]) for path in sorted(published)
            ]
            published_facts = await self.tool.facts(published_documents)
        reader = FsFileReader()
        texts = {
            path: await reader.read_text(str(self.index.repository), path)
            for path in sorted(cited_files(facts, frozen.kept))
        }
        found = exact_checks(
            CheckInput(
                problems=(),
                facts=facts,
                kept=frozen.kept,
                code=frozen.code,
                ids_before=ids_before or {},
                part=None,
                own_agent_pieces=frozenset(),
                model_files=frozenset(files),
                pairs=tuple(pairs),
                tests=frozen.tests,
                held=held,
                test_reach=test_reach,
                texts=texts,
                published=published_facts,
                keeps=keeps,
                crossings=await part_crossings(
                    run_files, facts, frozenset(files), frozen, only=None
                )
                if crossings
                else None,
                separations=await part_separations(
                    run_files, facts, frozenset(files), frozen, only=None
                )
                if separations
                else None,
                rendered=await self._rendered(facts, documents) if views else None,
                specifications=specifications,
                graph=await run_files.code_graph(frozen),
            )
        )
        if again is not None:  # each part's waits held to `again`, as MAGE's gate holds them
            found = (
                *found,
                *(
                    problem
                    for part in sorted(parts_with_pieces(facts, frozenset(files)))
                    for problem in wait_problems(facts, part, again)
                ),
            )
        return [(problem.code, problem.where) for problem in found]

    async def _rendered(
        self, facts: ModelFacts, documents: Sequence[SysmlDocument]
    ) -> dict[str, RenderedView | str] | None:
        views = sorted(e.qualified_name for e in facts.elements if e.kind == "view")
        if not views:
            return None
        rendered: dict[str, RenderedView | str] = {}
        for view in views:
            try:
                rendered[view] = await self.tool.render(documents, view)
            except ViewNotRendered as refused:
                rendered[view] = refused.reason
        return rendered
