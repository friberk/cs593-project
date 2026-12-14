"""The TLA+ the `specification` texts show, held to the real SANY and TLC (never a rule of our own):
the agent's file of the toy's Billing (`FORM`), beside the modules code writes for Billing (the
skeleton's goldens), is read by SANY, and TLC checks it under the cfgs code writes from its tags:
the base holds, with every generated step taken and the hold kept; the scenario of two requests
at once breaks the unstated property; and the test's outcome is reachable. Its ties hold to the
toy's real code graph and to the toy's model as the real OpenSysML reads it."""

import subprocess
from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.specs import SpecFile, SpecReading
from mage_core.sysml import SysmlDocument
from mage_indexing.graphify_adapter import read_graph
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_repo import ToyIndex
from mage_modeling.specs import PartSpec
from mage_modeling.specs.configs import configs, negations
from mage_modeling.specs.decisions import unset_problems
from mage_modeling.specs.generate import chained
from mage_modeling.specs.holds import element_problems
from mage_modeling.specs.obligations import (
    requirement_problems,
    shared_problems,
    shared_variables,
)
from mage_modeling.specs.skeleton import leaf_files
from mage_modeling.specs.tags import read_tags
from mage_modeling.stages.specification import DECISION_FORM, FORM

REPOSITORY = Path(__file__).resolve().parents[4]
JAR = default_jar()
# graphify warns when one process indexes a second root; the toy is indexed once per module
# (`toy_index`), as every module that indexes it does
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

GOLDENS = REPOSITORY / "packages" / "modeling" / "tests" / "data" / "toy_skeleton"
MODULES = ("BillingState", "BillingFill", "Billing")


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


def _files() -> tuple[SpecFile, ...]:
    """Billing's generated modules with `FORM` as its agent file, and the negations code appends
    to the run module for the tags of `FORM`."""
    run = (GOLDENS / "Billing.tla").read_text(encoding="utf-8")
    head, _, _ = run.rpartition("====")
    return (
        SysmlDocument("BillingState.tla", (GOLDENS / "BillingState.tla").read_text("utf-8")),
        SysmlDocument("BillingFill.tla", FORM),
        SysmlDocument(
            "Billing.tla", f"{head}{negations(read_tags(FORM, 'BillingFill.tla'))}====\n"
        ),
    )


@pytest.fixture
def tlc(tmp_path: Path) -> TlcSpecChecker:
    return TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")


async def _readings(tlc: TlcSpecChecker) -> dict[str, SpecReading]:
    files = _files()
    return {module: await tlc.read(files, module) for module in MODULES}


async def test_sany_reads_the_form_beside_the_modules_code_writes(tlc: TlcSpecChecker) -> None:
    readings = await _readings(tlc)
    fill = {o.name for o in readings["BillingFill"].operators}
    assert {"IssueInvoice_Load", "IssueInvoice_Store", "Outcome_numbered"} <= fill
    assert set(readings["BillingFill"].variables) == {"counter", "loaded", "phase", "invoices"}


async def test_tlc_checks_the_form_under_the_cfgs_code_writes_from_its_tags(
    tlc: TlcSpecChecker,
) -> None:
    reading = chained("Billing", await _readings(tlc))
    assert reading is not None
    made = {c.name: c for c in configs("Billing", reading, read_tags(FORM, "BillingFill.tla"))}
    assert set(made) == {"Billing", "Billing_concurrent", "Billing_test_numbered"}
    files = _files()

    base = await tlc.check(files, "Billing", made["Billing"], deadline_s=120.0)
    concurrent = await tlc.check(files, "Billing", made["Billing_concurrent"], deadline_s=120.0)
    outcome = await tlc.check(files, "Billing", made["Billing_test_numbered"], deadline_s=120.0)

    assert (base.outcome, base.violated) == ("holds", None), base.message
    assert base.coverage["IssueInvoice_takeRequest"] > 0
    assert base.coverage["IssueInvoice_issue"] > 0
    assert (concurrent.outcome, concurrent.violated) == ("violated", "InvoiceNumbersUnique")
    assert (outcome.outcome, outcome.violated) == ("violated", "NotOutcome_numbered")


async def test_the_form_s_ties_hold_to_the_toy_s_code_graph_and_its_model(
    tlc: TlcSpecChecker, toy_index: ToyIndex
) -> None:
    toy = toy_index
    raw = read_graph(toy.graph_file)
    graph = CodeGraph(
        tuple(
            GraphNode(
                id=n.id,
                label=n.label,
                kind=n.kind,
                language=n.language,
                file=n.file,
                line=n.line,
                end_line=n.end_line,
                exits=n.exits,
                observations=n.observations,
            )
            for n in raw.nodes
        ),
        tuple(GraphRelation(r.source, r.target, r.relation) for r in raw.relations),
    )
    texts = {path: (toy.repository / path).read_text("utf-8") for path in toy.kept}
    tool = await OpenSysmlTool.start()
    try:
        model = the_toys_finished_model()
        facts = await tool.facts([SysmlDocument(p, t) for p, t in model.items()])
    finally:
        await tool.close()
    files = _files()
    spec = PartSpec(
        "Billing::Billing", "Billing", files, chained("Billing", await _readings(tlc)), (), ()
    )
    generated = {f.path: f.text for f in files if f.path != "BillingFill.tla"}
    # the ties of the generated elements are in the generated files, the agent's in its own
    tags = read_tags("\n".join(f.text for f in files), "BillingFill.tla")

    assert element_problems(spec, tags, facts, graph, texts, generated) == []


async def test_the_form_states_what_a_specification_owes(tlc: TlcSpecChecker) -> None:
    """Rulings R43: the form's shared counter and its invoices are compared two at once
    (`InvoiceNumbersUnique`) and written by two issuers in the scenario `concurrent`, and the
    toy's one requirement Billing's system satisfies is stated by `InvoicesHaveANumber`."""
    tool = await OpenSysmlTool.start()
    try:
        model = the_toys_finished_model()
        facts = await tool.facts([SysmlDocument(p, t) for p, t in model.items()])
    finally:
        await tool.close()
    reading = chained("Billing", await _readings(tlc))
    assert reading is not None
    spec = PartSpec("Billing::Billing", "Billing", _files(), reading, (), ())
    tags = {"Billing::Billing": read_tags(FORM, "BillingFill.tla")}

    assert {v.name for v in shared_variables(reading)} == {"counter", "invoices"}
    assert shared_problems((spec,), tags) == []
    assert requirement_problems((spec,), tags, facts) == []


# --- a decision's attribute (`mtk-dq6.37`) -------------------------------------------------------

ACCOUNTS = """\
package Accounts {
    item def AccountForm;
    item def Page {
        attribute name : ScalarValues::String;
    }
    port def AccountWebPort {
        doc /* Account forms in, pages out. */
        in item form : AccountForm;
        out item page : Page;
    }

    action def UpdateAccount {
        doc /* Way in: a submitted account form. */
        in port requests : AccountWebPort;
        action takeForm accept form : AccountForm via requests;
        attribute hasErrors : ScalarValues::Boolean;
        attribute idMatches : ScalarValues::Boolean;
        action validate;
        decide validation;
        decide identity;
        action showForm send new Page(name = "form") via requests;
        action showEdit send new Page(name = "edit") via requests;
        action save;
        action showAccount send new Page(name = "account") via requests;
        first start then takeForm;
        first takeForm then validate;
        first validate then validation;
        first validation if hasErrors then showForm;
        first validation if not hasErrors then identity;
        first identity if not idMatches then showEdit;
        first identity if idMatches then save;
        first showForm then takeForm;
        first showEdit then takeForm;
        first save then showAccount;
        first showAccount then takeForm;
    }

    part def Accounts {
        doc /* The accounts, as the web pages keep them. */
        port accountRequests : AccountWebPort;
        perform action updateAccount : UpdateAccount {
            in port requests = Accounts::accountRequests;
        }
    }
}
"""


async def test_the_example_of_a_decisions_attribute_is_checked_with_both_ways_taken(
    tlc: TlcSpecChecker,
) -> None:
    tool = await OpenSysmlTool.start()
    try:
        documents = [SysmlDocument("Shop/Accounts.sysml", ACCOUNTS)]
        assert await tool.check(documents) == ()
        facts = await tool.facts(documents)
    finally:
        await tool.close()
    generated = leaf_files("Accounts::Accounts", facts)
    stub_effect = (  # the stub chooses both attributes freely (`mtk-dq6.49`)
        "UpdateAccount_validate_Effect(p) ==\n"
        "    /\\ \\E v \\in BOOLEAN : attr_UpdateAccount_hasErrors' = "
        "[attr_UpdateAccount_hasErrors EXCEPT ![p] = v]\n"
        "    /\\ \\E v \\in BOOLEAN : attr_UpdateAccount_idMatches' = "
        "[attr_UpdateAccount_idMatches EXCEPT ![p] = v]\n"
        "    /\\ UNCHANGED agentVars\n"
    )
    assert stub_effect in generated.stub.text
    fill = generated.stub.text.replace(stub_effect, DECISION_FORM)
    files = (generated.state, SysmlDocument(generated.stub.path, fill), generated.run)
    readings = {m: await tlc.read(files, m) for m in ("AccountsState", "AccountsFill", "Accounts")}
    reading = chained("Accounts", readings)
    assert reading is not None
    base = configs("Accounts", reading, read_tags(fill, generated.stub.path))[0]

    run = await tlc.check(files, "Accounts", base, deadline_s=120.0)

    assert run.outcome == "holds", run.message
    assert {a: n for a, n in run.coverage.items() if a.startswith("UpdateAccount_") and not n} == {}
    spec = PartSpec("Accounts::Accounts", "Accounts", files, reading, (), (run,))
    assert unset_problems(spec, facts) == []
