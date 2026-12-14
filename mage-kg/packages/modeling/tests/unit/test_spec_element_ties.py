from collections.abc import Mapping
from dataclasses import dataclass, replace

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeKind
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import (
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    Step,
    SysmlDocument,
)
from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec
from mage_modeling.specs.holds import element_problems
from mage_modeling.specs.tags import CodeTie, SpecTags, Tagged

DIR = "Bookshop/Billing"
FILL = f"{DIR}/BillingFill.tla"
STATE = f"{DIR}/BillingState.tla"
RUN = f"{DIR}/Billing.tla"
CODE = "services/billing.py"

BILLING_PY = """from dataclasses import dataclass

_counter = 0

class Invoice:
    number: str

def issue_invoice(order_id: str, total: float) -> Invoice:
    global _counter
    _counter += 1
    return Invoice(number=f"INV-{_counter:05d}")

def other():
    pass
"""

STATE_TEXT = """---- MODULE BillingState ----
\\* @model Billing Billing::Billing
CONSTANTS Req, IssueInvoiceInst
VARIABLES step_IssueInvoice, ch_invoices_amount
====
"""

RUN_TEXT = """---- MODULE Billing ----
IssueInvoice_takeRequest(p) ==
    /\\ TRUE
IssueInvoice_issue(p) ==
    /\\ TRUE
Init == GenInit /\\ AgentInit
Spec == Init
====
"""


def _op(name: str, line: int, calls: tuple[str, ...] = ()) -> SpecOperator:
    return SpecOperator(name, 0, line, frozenset(), frozenset(), frozenset(calls))


READING = SpecReading(
    module="Billing",
    extends=("BillingFill",),
    constants=("Req", "IssueInvoiceInst", "MaxInvoices"),
    variables=("step_IssueInvoice", "ch_invoices_amount", "counter"),
    operators=(
        _op("IssueInvoice_takeRequest", 3, ("IssueInvoice_takeRequest_Guard",)),
        _op("IssueInvoice_issue", 5),
        _op("Init", 7),
        _op("agentVars", 4),
        _op("AgentInit", 5),
        _op("AgentNext", 6, ("IssueInvoice_Load",)),
        _op("IssueInvoice_Load", 8, ("loadedOf",)),
        _op("loadedOf", 9),
        _op("IssueInvoice_takeRequest_Guard", 10),
        _op("Bound_Req", 11),
        _op("InvoicesHaveANumber", 20),
        _op("InvoiceNumbersUnique", 22),
    ),
)


def _el(name: str, kind: ElementKind) -> ModelElement:
    return ModelElement(name, kind, "Bookshop/Billing.sysml", "Doc.", None, (), ())


ELEMENTS: tuple[tuple[str, ElementKind], ...] = (
    ("Billing::Billing", "part def"),
    ("Billing::IssueInvoice", "action def"),
    ("Billing::IssueInvoice::takeRequest", "accept"),
    ("Billing::IssueInvoice::issue", "send"),
    ("Billing::Billing::invoices", "port"),
    ("Billing::Invoice", "item def"),
    ("BookshopRequirements::paidOrderIsInvoiced", "requirement"),
    ("BookshopRequirements::PaidOrderIsInvoiced", "requirement def"),
)

FACTS = ModelFacts(
    elements=tuple(_el(name, kind) for name, kind in ELEMENTS),
    libraries=frozenset(),
    performs=(Perform("Billing::Billing", "Billing::Billing::issue", "Billing::IssueInvoice", ()),),
    steps=(
        Step("Billing::IssueInvoice", "takeRequest", "accept", "invoices", None),
        Step("Billing::IssueInvoice", "issue", "send", "invoices", None),
    ),
)


def _node(
    id_: str, label: str, kind: NodeKind, line: int | None, end_line: int | None = None
) -> GraphNode:
    return GraphNode(id_, label, kind, "python", CODE, line, end_line=end_line)


GRAPH = CodeGraph(
    nodes=(
        _node("f", "billing.py", "file", None),
        _node("inv", "Invoice", "class", 5, end_line=6),
        _node("inv_number", ".number", "symbol", 6, end_line=6),
        _node("issue", "issue_invoice()", "function", 8, end_line=11),
        _node("other", "other()", "function", 13, end_line=14),
    ),
    relations=(GraphRelation("inv", "inv_number", "contains"),),
)

TEXTS = {CODE: BILLING_PY}

DEF_LINE = "def issue_invoice(order_id: str, total: float) -> Invoice:"


def _t(*texts: str, line: int = 3) -> tuple[Tagged, ...]:
    return tuple(Tagged(text, line) for text in texts)


def _c(symbol: str, quote: str, *, path: str = CODE, line: int = 3) -> tuple[CodeTie, ...]:
    return (CodeTie(path, symbol, quote, line),)


CLEAN_TAGS = SpecTags(
    model={
        "Billing": _t("Billing::Billing"),
        "step_IssueInvoice": _t("Billing::IssueInvoice"),
        "ch_invoices_amount": _t("Billing::Billing::invoices"),
        "counter": _t("Billing::IssueInvoice"),
        "MaxInvoices": _t("Billing::IssueInvoice"),
        "IssueInvoice_takeRequest": _t("Billing::IssueInvoice::takeRequest"),
        "IssueInvoice_issue": _t("Billing::IssueInvoice::issue"),
        "IssueInvoice_Load": _t("Billing::IssueInvoice"),
        "InvoicesHaveANumber": _t("Billing::Invoice"),
        "InvoiceNumbersUnique": _t("Billing::Invoice"),
    },
    code={
        "ch_invoices_amount": _c("issue_invoice", DEF_LINE),
        "counter": _c("issue_invoice", "_counter += 1"),
        "IssueInvoice_takeRequest": _c("issue_invoice", DEF_LINE),
        "IssueInvoice_issue": _c("issue_invoice", 'return Invoice(number=f"INV-{_counter:05d}")'),
        "IssueInvoice_Load": _c("issue_invoice", "_counter += 1"),
    },
    requirement={"InvoicesHaveANumber": _t("BookshopRequirements::paidOrderIsInvoiced")},
    unstated={"InvoiceNumbersUnique": _t('"No file says a number is its own."')},
    says={"InvoiceNumbersUnique": _t('"An invoice number is never used twice."')},
    bound={"MaxInvoices": _t('"A model-checking bound."')},
)


@dataclass(frozen=True)
class World:
    spec: PartSpec
    tags: SpecTags
    facts: ModelFacts
    graph: CodeGraph
    texts: Mapping[str, str]
    generated: Mapping[str, str]

    def problems(self) -> list[Problem]:
        return element_problems(
            self.spec, self.tags, self.facts, self.graph, self.texts, self.generated
        )

    def codes(self) -> list[str]:
        return [p.code for p in self.problems()]


def clean() -> World:
    generated = {STATE: STATE_TEXT, RUN: RUN_TEXT}
    files = tuple(
        SysmlDocument(path, text)
        for path, text in {**generated, FILL: "---- MODULE BillingFill ----\n===="}.items()
    )
    spec = PartSpec("Billing::Billing", "Billing", files, READING, (), ())
    return World(spec, CLEAN_TAGS, FACTS, GRAPH, TEXTS, generated)


def test_the_clean_specification_has_no_problem() -> None:
    assert clean().problems() == []


def test_a_generated_file_that_is_not_what_code_writes_is_refused() -> None:
    world = clean()
    changed = {**world.generated, RUN: RUN_TEXT.replace("TRUE", "FALSE")}
    problems = replace(world, generated=changed).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-generated-changed", FILL)]
    assert RUN in problems[0].message


def test_a_generated_file_that_is_missing_is_refused() -> None:
    world = clean()
    files = tuple(f for f in world.spec.files if f.path != STATE)
    problems = replace(world, spec=replace(world.spec, files=files)).problems()
    assert [p.code for p in problems] == ["spec-generated-changed"]
    assert STATE in problems[0].message


def test_another_part_s_generated_files_are_not_this_part_s() -> None:
    world = clean()
    other = {**world.generated, f"{DIR}/BillingXState.tla": "x", "Other/Gateway.tla": "y"}
    assert replace(world, generated=other).problems() == []


def test_a_file_of_another_folder_named_as_this_part_s_composition_is_not_this_part_s() -> None:
    """A system named `BillingSystem` has its run module at `BillingSystem/BillingSystem.tla`,
    the name a composition of Billing would have: it is the system's, in the system's folder, and
    not Billing's (`mtk-r1u.67`)."""
    world = clean()
    system = {**world.generated, "Bookshop/BillingSystem.tla": "---- MODULE BillingSystem ----"}
    assert replace(world, generated=system).problems() == []


def renamed_world(old: str, new: str) -> World:
    """The clean world with the part's module named `new` in place of `old`: its files, its
    module and the tag of the module."""
    world = clean()
    files = tuple(
        SysmlDocument(f.path.replace(old, new), f.text.replace(old, new)) for f in world.spec.files
    )
    spec = replace(world.spec, module=new, files=files, reading=replace(READING, module=new))
    model = {**world.tags.model, new: world.tags.model[old]}
    generated = {p.replace(old, new): t.replace(old, new) for p, t in world.generated.items()}
    return replace(world, spec=spec, tags=replace(world.tags, model=model), generated=generated)


def test_a_leaf_whose_name_ends_in_system_is_held_as_a_leaf() -> None:
    """A leaf named `BillingSystem` has its run module at `BillingSystem.tla`, which ends as a
    composition's `<N>System.tla` does: its generated actions still need their code ties, as
    every leaf's do (`mtk-r1u.67`)."""
    world = renamed_world("Billing", "BillingSystem")
    assert world.problems() == []
    code = {k: v for k, v in world.tags.code.items() if k != "IssueInvoice_takeRequest"}
    problems = replace(world, tags=replace(world.tags, code=code)).problems()
    assert [(p.code, p.message.split()[0]) for p in problems] == [
        ("spec-tie-missing", "IssueInvoice_takeRequest")
    ]


def test_an_element_with_no_model_tie_is_refused_at_its_line() -> None:
    world = clean()
    model = {k: v for k, v in world.tags.model.items() if k != "counter"}
    problems = replace(world, tags=replace(world.tags, model=model)).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-tie-missing", FILL)]
    assert "counter" in problems[0].message
    assert "@model" in problems[0].message


def test_a_property_with_no_model_tie_is_refused_at_the_operator_line() -> None:
    world = clean()
    model = {k: v for k, v in world.tags.model.items() if k != "InvoicesHaveANumber"}
    problems = replace(world, tags=replace(world.tags, model=model)).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-tie-missing", f"{FILL}:20")]


def test_the_module_needs_a_model_tie() -> None:
    world = clean()
    model = {k: v for k, v in world.tags.model.items() if k != "Billing"}
    problems = replace(world, tags=replace(world.tags, model=model)).problems()
    assert [p.code for p in problems] == ["spec-tie-missing"]


def test_an_agent_variable_with_no_code_tie_is_refused() -> None:
    world = clean()
    code = {k: v for k, v in world.tags.code.items() if k != "counter"}
    problems = replace(world, tags=replace(world.tags, code=code)).problems()
    assert [p.code for p in problems] == ["spec-tie-missing"]
    assert "@code" in problems[0].message


def test_a_generated_action_and_a_channel_need_a_code_tie() -> None:
    world = clean()
    code = {
        k: v
        for k, v in world.tags.code.items()
        if k not in ("IssueInvoice_takeRequest", "ch_invoices_amount")
    }
    problems = replace(world, tags=replace(world.tags, code=code)).problems()
    assert [p.code for p in problems] == ["spec-tie-missing", "spec-tie-missing"]
    assert sorted(p.message.split()[0] for p in problems) == [
        "IssueInvoice_takeRequest",
        "ch_invoices_amount",
    ]


def test_a_generated_state_variable_needs_no_code_tie() -> None:
    assert "step_IssueInvoice" not in clean().tags.code
    assert clean().problems() == []


def test_an_agent_action_needs_a_code_tie() -> None:
    world = clean()
    code = {k: v for k, v in world.tags.code.items() if k != "IssueInvoice_Load"}
    problems = replace(world, tags=replace(world.tags, code=code)).problems()
    assert [p.code for p in problems] == ["spec-tie-missing"]
    assert "IssueInvoice_Load" in problems[0].message


def test_a_bound_needs_no_code_tie() -> None:
    world = clean()
    assert "MaxInvoices" not in world.tags.code
    assert world.tags.bound["MaxInvoices"]
    assert world.problems() == []


def test_an_agent_constant_with_no_bound_and_no_code_tie_is_refused() -> None:
    world = clean()
    problems = replace(world, tags=replace(world.tags, bound={})).problems()
    assert [p.code for p in problems] == ["spec-tie-missing"]
    assert "MaxInvoices" in problems[0].message


def test_a_composition_s_generated_actions_need_no_code_tie() -> None:
    world = clean()
    generated = {**world.generated, f"{DIR}/BillingSystem.tla": "---- MODULE BillingSystem ----"}
    files = (*world.spec.files, replace(world.spec.files[0], path=f"{DIR}/BillingSystem.tla"))
    code = {k: v for k, v in world.tags.code.items() if k != "IssueInvoice_takeRequest"}
    problems = replace(
        world,
        spec=replace(world.spec, files=files),
        generated=generated,
        tags=replace(world.tags, code=code),
    ).problems()
    assert [p.code for p in problems if p.code == "spec-tie-missing"] == []


SYSTEM = f"{DIR}/BillingSystem.tla"
SYSTEM_TEXT = """---- MODULE BillingSystem ----
VARIABLES Leaf_counter, orphan
Leaf == INSTANCE Leaf WITH
    counter <- Leaf_counter,
    Req <- Req
====
"""


def test_a_composition_s_variable_renamed_from_a_leaf_is_tied_through_the_leaf() -> None:
    """The leaf's own tag is the one tie of `Leaf_counter` (the leaf's check holds it, and the
    trace follows the rename to it); a variable of the composition that renames nothing still
    needs its own."""
    world = clean()
    files = (*world.spec.files, SysmlDocument(SYSTEM, SYSTEM_TEXT))
    reading = replace(READING, variables=(*READING.variables, "Leaf_counter", "orphan"))
    problems = replace(
        world,
        spec=replace(world.spec, files=files, reading=reading),
        generated={**world.generated, SYSTEM: SYSTEM_TEXT},
    ).problems()
    assert [(p.code, p.message) for p in problems] == [
        ("spec-tie-missing", "orphan has no @model tie.")
    ]


def test_a_model_tie_that_names_no_element_is_refused_at_its_tag() -> None:
    world = clean()
    model = {**world.tags.model, "counter": (Tagged("Billing::IssueInvoice::nope", 31),)}
    problems = replace(world, tags=replace(world.tags, model=model)).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-model-unknown", f"{FILL}:31")]
    assert "Billing::IssueInvoice::nope" in problems[0].message


def test_a_code_tie_to_a_file_the_graph_does_not_hold_is_refused() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("issue_invoice", "x", path="services/none.py", line=9)}
    problems = replace(world, tags=replace(world.tags, code=code)).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-code-path", f"{FILL}:9")]


def test_a_code_tie_to_a_symbol_the_file_has_no_node_for_is_refused() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("_counter", "_counter += 1")}
    assert [p.code for p in replace(world, tags=replace(world.tags, code=code)).problems()] == [
        "spec-code-symbol"
    ]


def test_a_refused_code_symbol_lists_the_accepted_tokens_of_that_file() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("issue_invoice()", "_counter += 1")}
    [problem] = replace(world, tags=replace(world.tags, code=code)).problems()
    assert problem.code == "spec-code-symbol"
    assert (
        f"Accepted symbols in {CODE}: Invoice, billing.py, issue_invoice, number, other."
        in problem.message
    )


def test_a_quote_that_is_not_in_the_file_is_refused() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("issue_invoice", "_counter += 2")}
    assert [p.code for p in replace(world, tags=replace(world.tags, code=code)).problems()] == [
        "spec-code-quote"
    ]


def test_an_empty_quote_is_refused() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("issue_invoice", "  ")}
    assert [p.code for p in replace(world, tags=replace(world.tags, code=code)).problems()] == [
        "spec-code-quote"
    ]


def test_a_quote_in_the_file_but_outside_the_symbol_is_refused() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("other", "_counter += 1")}
    assert [p.code for p in replace(world, tags=replace(world.tags, code=code)).problems()] == [
        "spec-code-outside"
    ]


def test_a_multiline_quote_inside_end_line_holds_and_fails_without_end_line() -> None:
    world = clean()
    body_quote = (
        'global _counter\n    _counter += 1\n    return Invoice(number=f"INV-{_counter:05d}")'
    )
    code = {**world.tags.code, "counter": _c("issue_invoice", body_quote)}
    assert replace(world, tags=replace(world.tags, code=code)).problems() == []

    # Without end_line, _CodeIndex.placed falls back to [line, line + 1), refusing body quotes.
    without_end_lines = CodeGraph(
        nodes=tuple(replace(n, end_line=None) for n in world.graph.nodes),
        relations=world.graph.relations,
    )
    problems = replace(
        world, graph=without_end_lines, tags=replace(world.tags, code=code)
    ).problems()
    assert any(
        p.code == "spec-code-outside" and p.message.startswith("counter: @code") for p in problems
    )


def test_a_multiline_quote_crossing_past_end_line_is_refused() -> None:
    world = clean()
    crossing_quote = 'return Invoice(number=f"INV-{_counter:05d}")\n\ndef other():'
    code = {**world.tags.code, "counter": _c("issue_invoice", crossing_quote)}
    assert [p.code for p in replace(world, tags=replace(world.tags, code=code)).problems()] == [
        "spec-code-outside"
    ]


def test_a_quote_with_other_white_space_is_still_found() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("issue_invoice", "global   _counter\n _counter += 1")}
    assert replace(world, tags=replace(world.tags, code=code)).problems() == []


def test_a_quote_may_be_inside_a_nested_symbol_of_the_symbol() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("Invoice", "number: str")}
    assert replace(world, tags=replace(world.tags, code=code)).problems() == []


def test_a_files_own_node_holds_the_whole_file() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("billing.py", "_counter = 0")}
    assert replace(world, tags=replace(world.tags, code=code)).problems() == []


def test_a_quote_may_be_found_in_a_second_place_inside_the_symbol() -> None:
    world = clean()
    text = BILLING_PY.replace("def other():\n    pass", "def other():\n    _counter += 1")
    code = {**world.tags.code, "counter": _c("other", "_counter += 1")}
    assert replace(world, tags=replace(world.tags, code=code), texts={CODE: text}).problems() == []


def test_a_file_the_graph_holds_but_whose_text_is_not_given_has_no_quote_to_find() -> None:
    world = clean()
    assert "spec-code-quote" in replace(world, texts={}).codes()


def test_a_property_with_neither_requirement_nor_unstated_is_refused() -> None:
    world = clean()
    tags = replace(world.tags, requirement={})
    problems = replace(world, tags=tags).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-property-untied", f"{FILL}:20")]


def test_a_requirement_that_is_no_requirement_usage_of_the_model_is_refused() -> None:
    world = clean()
    for named in ("BookshopRequirements::PaidOrderIsInvoiced", "Nowhere::nothing"):
        tags = replace(world.tags, requirement={"InvoicesHaveANumber": _t(named, line=14)})
        problems = replace(world, tags=tags).problems()
        assert [(p.code, p.where) for p in problems] == [("spec-property-untied", f"{FILL}:14")]
        assert named in problems[0].message


def test_a_refused_requirement_names_the_requirement_usages_of_the_model() -> None:
    world = clean()
    tags = replace(
        world.tags,
        requirement={
            "InvoicesHaveANumber": _t("BookshopRequirements::PaidOrderIsInvoiced", line=14)
        },
    )
    [problem] = replace(world, tags=tags).problems()
    assert problem.code == "spec-property-untied"
    assert (
        "Requirement usages in the model: BookshopRequirements::paidOrderIsInvoiced."
        in problem.message
    )


def test_a_refused_requirement_when_the_model_has_no_requirement_usages_says_so() -> None:
    world = clean()
    facts = replace(
        world.facts,
        elements=tuple(e for e in world.facts.elements if e.kind != "requirement"),
    )
    tags = replace(
        world.tags,
        requirement={
            "InvoicesHaveANumber": _t("BookshopRequirements::PaidOrderIsInvoiced", line=14)
        },
    )
    [problem] = replace(world, facts=facts, tags=tags).problems()
    assert problem.code == "spec-property-untied"
    assert (
        "The model has no requirement usages (use @unstated with a reason and @says)."
        in problem.message
    )


def test_an_unstated_property_needs_a_reason_and_a_says() -> None:
    world = clean()
    for tags in (
        replace(world.tags, unstated={"InvoiceNumbersUnique": _t('""')}),
        replace(world.tags, says={}),
        replace(world.tags, says={"InvoiceNumbersUnique": _t('" "')}),
    ):
        problems = replace(world, tags=tags).problems()
        assert [p.code for p in problems] == ["spec-property-untied"]


def test_a_property_that_states_a_requirement_needs_no_unstated() -> None:
    world = clean()
    assert "InvoicesHaveANumber" not in world.tags.unstated
    assert world.problems() == []


def test_a_helper_a_guard_a_bound_and_the_agent_s_plumbing_are_no_properties() -> None:
    # loadedOf (called by an action), IssueInvoice_takeRequest_Guard, Bound_Req, agentVars,
    # AgentInit and AgentNext carry no property ties, and the clean specification is clean.
    for name in (
        "loadedOf",
        "IssueInvoice_takeRequest_Guard",
        "Bound_Req",
        "agentVars",
        "AgentInit",
        "AgentNext",
    ):
        assert name not in CLEAN_TAGS.requirement
        assert name not in CLEAN_TAGS.unstated
    assert clean().problems() == []


def test_an_outcome_s_own_bound_is_no_property() -> None:
    """`mtk-dq6.55`: `TestBound_<outcome>_<constant>` is a bound, as `Scenario_…` is."""
    world = clean()
    own = _op("TestBound_numbered_Req", 31)
    reading = replace(READING, operators=(*READING.operators, own))
    assert replace(world, spec=replace(world.spec, reading=reading)).problems() == []


def test_an_operator_of_the_generated_files_is_no_property() -> None:
    world = clean()
    reading = replace(READING, operators=(*READING.operators, _op("Spec", 30)))
    assert replace(world, spec=replace(world.spec, reading=reading)).problems() == []


def test_a_specification_the_checker_could_not_read_still_has_its_tags_held() -> None:
    world = clean()
    code = {**world.tags.code, "counter": _c("issue_invoice", "_counter += 2")}
    spec = replace(world.spec, reading=None)
    assert [
        p.code for p in replace(world, spec=spec, tags=replace(world.tags, code=code)).problems()
    ] == ["spec-code-quote"]


def test_the_same_input_gives_the_same_problems_in_the_same_order() -> None:
    world = clean()
    tags = replace(world.tags, requirement={}, model={})
    first = replace(world, tags=tags).problems()
    assert first == replace(world, tags=tags).problems()
    assert first == sorted(first, key=lambda p: (p.code, p.where, p.message))


def test_the_code_a_one_at_a_time_reason_ties_to_is_held_as_a_code_tie() -> None:
    world = clean()
    held = (CodeTie(CODE, "issue_invoice", "global _counter", 9), "One caller.")
    absent = (CodeTie(CODE, "issue_invoice", "with _lock:", 9), "A lock.")

    kept = replace(world, tags=replace(world.tags, one_at_a_time={"counter": held}))
    missing = replace(world, tags=replace(world.tags, one_at_a_time={"counter": absent}))

    assert kept.problems() == []
    [problem] = missing.problems()
    assert (problem.code, problem.where) == ("spec-code-quote", f"{FILL}:9")
    assert "@one-at-a-time" in problem.message
