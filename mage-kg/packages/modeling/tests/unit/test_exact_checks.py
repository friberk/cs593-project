from collections.abc import Collection, Mapping
from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.runfiles import Crossing, PairRelations, RelationExample
from mage_core.specs import SpecOperator, SpecReading, SpecRun
from mage_core.sysml import (
    CrossingAnswer,
    ElementKind,
    ModelElement,
    ModelFacts,
    NoRequirements,
    NotConnected,
    Separation,
    SysmlDocument,
    SysmlProblem,
)
from mage_core.testing.sysml import REPEATED_NAMES, FakeSysmlTool
from mage_modeling.checks import CheckInput, Problem, exact_checks, render
from mage_modeling.crossings import PartCrossings
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.ties import PartPairs, Separations

PAYMENT_FILES = frozenset(
    {
        "services/payments/api.py",
        "services/payments/gateway/client.py",
        "services/payments/gateway/retry.py",
        "services/payments/README.md",
    }
)
CODE_FILES = frozenset(f for f in PAYMENT_FILES if f.endswith(".py"))
# Every pass has run, so no kind or library is held back (`test_kinds.py` holds the passes apart).
EVERY_DUTY = ("parts", "structure", "behavior", "verification", "requirements", "views")


def an_element(
    qualified_name: str,
    kind: ElementKind = "part def",
    *,
    document: str = "Model.sysml",
    doc: str | None = "Documented.",
    element_id: str | None = None,
    realizations: tuple[str, ...] = (),
    unassigned: tuple[str, ...] = (),
) -> ModelElement:
    return ModelElement(qualified_name, kind, document, doc, element_id, realizations, unassigned)


def given(
    *elements: ModelElement,
    libraries: Collection[str] = (),
    problems: tuple[SysmlProblem, ...] = (),
    valid: bool = True,
    kept: Collection[str] = PAYMENT_FILES,
    code: Collection[str] = CODE_FILES,
    tests: Collection[str] = (),
    ids_before: Mapping[str, str] | None = None,
    part: str | None = None,
    own_agent_pieces: Collection[str] = (),
    model_files: Collection[str] = (),
    held: Collection[str] = EVERY_DUTY,
) -> CheckInput:
    kept_set = frozenset(kept)
    code_set = frozenset(code)
    model_set = frozenset(model_files)
    no_requirements = (
        (NoRequirements("Model", "services/payments/README.md", "Fixture non-code file."),)
        if "services/payments/README.md" in (kept_set - code_set - model_set)
        else ()
    )
    return CheckInput(
        problems=problems,
        facts=ModelFacts(elements, frozenset(libraries), no_requirements=no_requirements)
        if valid
        else None,
        kept=kept_set,
        code=code_set,
        tests=frozenset(tests),
        ids_before=ids_before or {},
        part=part,
        own_agent_pieces=frozenset(own_agent_pieces),
        model_files=model_set,
        held=frozenset(held),
    )


def codes(given_: CheckInput) -> list[str]:
    return [p.code for p in exact_checks(given_)]


@pytest.mark.parametrize("word", ["action", "state", "port"])
def test_a_reserved_agent_name_is_explained_before_the_tools_syntax_problem(word: str) -> None:
    document = SysmlDocument(
        "Lantern.sysml", f"package Lantern {{ part def Beacon; part {word} : Beacon; }}"
    )
    check = replace(
        given(
            valid=False,
            kept=(),
            code=(),
            model_files=(document.path,),
            problems=(SysmlProblem(document.path, 1, "expected identifier"),),
        ),
        documents=(document,),
    )

    problems = exact_checks(check)

    assert problems[0].code == "identifier-reserved"
    assert word in problems[0].message
    assert f"{word}2" in problems[0].message
    assert "reserved" in problems[0].message
    assert document.path in problems[0].where


def test_comments_strings_and_unrestricted_names_are_not_reserved_declarations() -> None:
    document = SysmlDocument(
        "Lantern.sysml",
        """
        package Lantern {
            // part action : Beacon;
            doc /* part state : Beacon; */
            part 'port' : Beacon;
            part 'accept port : Signal' : Beacon;
            in port : SignalPort;
            flow of Signal from source to target;
            attribute note = "part action : Beacon;";
        }
    """,
    )
    check = replace(given(valid=False, kept=(), code=()), documents=(document,))

    assert "identifier-reserved" not in codes(check)


@pytest.mark.parametrize(
    "declaration",
    [
        "part def action;",
        "action action accept signal : Signal via signals;",
        "action take accept port : Signal via signals;",
        "in about : ScalarValues::Boolean;",
        "alias port for Beacon;",
    ],
)
def test_reserved_names_in_definitions_steps_payloads_parameters_and_aliases_are_explained(
    declaration: str,
) -> None:
    document = SysmlDocument("Lantern.sysml", f"package Lantern {{ {declaration} }}")
    check = replace(given(valid=False, kept=(), code=()), documents=(document,))

    assert "identifier-reserved" in codes(check)


def test_a_reserved_crossing_name_says_what_to_write_in_the_statement() -> None:
    check = given(kept=(), code=())
    assert check.facts is not None
    check = replace(
        check,
        facts=replace(
            check.facts,
            crossing_answers=(
                CrossingAnswer(
                    "Lantern::Lantern", "Beacon::Beacon", "out", "port", "Beacon::Signal", ""
                ),
            ),
        ),
    )

    problems = exact_checks(check)

    assert problems[0].code == "identifier-reserved"
    assert 'through = "port2"' in problems[0].message


def a_part(
    part: str,
    *,
    patterns: tuple[str, ...],
    pieces: Mapping[str, tuple[str, ...]] | None = None,
    own_agent: Collection[str] = (),
    own_definitions: tuple[ModelElement, ...] = (),
    unassigned: tuple[str, ...] = (),
    kept: Collection[str] = PAYMENT_FILES,
    code: Collection[str] = CODE_FILES,
    tests: Collection[str] = (),
) -> CheckInput:
    """A model with one part, its pieces (an own-agent piece lives in its own file, any other
    in the part's) and the part's own definitions."""
    document = f"{part.split('::')[0]}.sysml"
    elements = [an_element(part, document=document, realizations=patterns, unassigned=unassigned)]
    for name, piece_patterns in (pieces or {}).items():
        piece_document = f"{name.split('::')[0]}.sysml" if name in own_agent else document
        elements.append(an_element(name, document=piece_document, realizations=piece_patterns))
    elements.extend(own_definitions)
    return given(
        *elements, kept=kept, code=code, tests=tests, part=part, own_agent_pieces=own_agent
    )


def a_clean_model() -> CheckInput:
    return a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={"Gateway::Gateway": ("services/payments/gateway/**",)},
        own_agent={"Gateway::Gateway"},
        own_definitions=(
            an_element(
                "Payments::ApiPort",
                "port def",
                document="Payments.sysml",
                realizations=("services/payments/api.py",),
            ),
        ),
    )


def test_an_invalid_model_reports_opensysmls_problems_and_nothing_else():
    given_ = given(
        valid=False,
        problems=(
            SysmlProblem("Payments.sysml", 4, "unresolved reference: Gateway"),
            SysmlProblem("Bookshop.sysml", 2, "expected '}'"),
        ),
    )
    assert exact_checks(given_) == (
        Problem("invalid", "Bookshop.sysml:2", "expected '}'"),
        Problem("invalid", "Payments.sysml:4", "unresolved reference: Gateway"),
    )


async def test_a_name_declared_twice_in_one_namespace_is_one_invalid_problem_per_repeat():
    documents = REPEATED_NAMES["two usages of one kind in a definition"]
    problems = await FakeSysmlTool().check(documents)

    rendered = render(exact_checks(given(valid=False, problems=problems)))

    assert rendered == (
        "invalid Bookshop/Payments.sysml:6: Payments::Payments::charges is declared more than once "
        "in its namespace (first at line 5): give them different names, or declare it once."
    )


async def test_a_name_first_declared_in_another_file_lies_in_that_file_too():
    tool = FakeSysmlTool()
    across = await tool.check(REPEATED_NAMES["a package in two files"])
    within = await tool.check(REPEATED_NAMES["two definitions in a package"])

    (repeat,) = exact_checks(given(valid=False, problems=across))
    (in_one_file,) = exact_checks(given(valid=False, problems=within))

    assert (repeat.where, repeat.also) == ("Bookshop/Refunds.sysml:1", "Bookshop/Payments.sysml")
    assert in_one_file.also is None


def test_a_library_outside_the_allowlist_is_a_problem():
    given_ = given(libraries=("ScalarValues", "Quantities"), code=())
    problems = exact_checks(given_)
    assert [(p.code, p.where) for p in problems] == [("library-not-allowed", "Quantities")]
    assert "remove the import" in problems[0].message


@pytest.mark.parametrize("library", ["Actions"])
def test_a_standard_behavior_library_is_allowed(library: str):
    # the names are the ones the real tool reports for the behavior forms
    # (test_behavior_text_examples.py)
    assert exact_checks(given(libraries=("ScalarValues", library), code=())) == ()


def only(given_: CheckInput, code: str) -> list[tuple[str, str]]:
    """What one rule reports, as `(where, ...)` pairs: the code is held, the rest is compared."""
    return [(p.where, p.message) for p in exact_checks(given_) if p.code == code]


def where_only(given_: CheckInput, code: str) -> list[str]:
    return [where for where, _ in only(given_, code)]


def test_a_pattern_that_matches_no_kept_file_is_a_problem():
    given_ = given(an_element("Payments::Payments", realizations=("services/paymens/**",)))
    assert where_only(given_, "pattern-matches-nothing") == ["Payments::Payments"]
    assert "services/paymens/**" in only(given_, "pattern-matches-nothing")[0][1]


def test_an_element_with_several_patterns_is_reported_for_the_one_that_matches_nothing():
    given_ = given(
        an_element(
            "Payments::Payments",
            realizations=(
                "services/payments/api.py",
                "services/nothing/**",
                "services/payments/*.md",
            ),
        )
    )
    problems = only(given_, "pattern-matches-nothing")
    assert len(problems) == 1
    assert "services/nothing/**" in problems[0][1]


def test_a_pattern_that_matches_only_non_code_kept_files_is_not_a_problem():
    given_ = given(an_element("Payments::Payments", realizations=("services/payments/*.md",)))
    assert where_only(given_, "pattern-matches-nothing") == []


def test_a_pattern_the_library_refuses_is_a_problem_and_never_raises():
    given_ = given(
        an_element("Payments::Payments", realizations=("../secrets/**", "services/payments/**")),
        an_element("Payments::Gateway", unassigned=("/etc/**",)),
    )
    assert where_only(given_, "pattern-invalid") == ["Payments::Gateway", "Payments::Payments"]
    assert "'..'" in only(given_, "pattern-invalid")[1][1]
    assert where_only(given_, "pattern-matches-nothing") == []


def test_a_part_or_port_definition_without_a_doc_is_a_problem():
    given_ = given(
        an_element("A::NoDoc", "part def", doc=None),
        an_element("A::EmptyDoc", "part def", doc=""),
        an_element("A::PortNoDoc", "port def", doc=None),
        an_element("A::Documented", "part def", doc="Says what it is."),
        an_element("A::ItemNoDoc", "item def", doc=None),
        an_element("A::usage", "part", doc=None),
    )
    assert where_only(given_, "doc-missing") == ["A::EmptyDoc", "A::NoDoc", "A::PortNoDoc"]


def test_what_a_record_states_open_is_no_problem_of_the_checks():
    """`mtk-dq6.55`: the places a record of the model states open (`owed.stated_places`, which
    the runner reads), dropped from the checks; every other problem stays."""
    given_ = replace(
        given(
            an_element("A::NoDoc", "part def", doc=None),
            an_element("A::Other", "part def", doc=None),
        ),
        stated_open=(("doc-missing", "A::NoDoc"),),
    )
    assert where_only(given_, "doc-missing") == ["A::Other"]


def test_a_record_statement_opens_one_problem_at_its_place():
    """`mtk-dq6.55`: a second problem of the code at the place, which appeared later, stays."""
    problems = (SysmlProblem("A.sysml", 1, "x"), SysmlProblem("A.sysml", 1, "y"))
    given_ = replace(given(problems=problems, valid=False), stated_open=(("invalid", "A.sysml:1"),))
    assert codes(given_).count("invalid") == 1


@pytest.mark.parametrize(
    "kind", ["action def", "verification def", "use case def", "requirement def"]
)
def test_a_behavior_case_or_requirement_definition_needs_a_doc(kind: ElementKind):
    given_ = given(an_element("A::NoDoc", kind, doc=None), an_element("A::Has", kind, doc="Says."))
    assert where_only(given_, "doc-missing") == ["A::NoDoc"]


def test_an_id_the_run_had_added_must_still_be_there():
    given_ = given(
        an_element("A::Renamed", element_id="id-1"),
        an_element("A::Other", element_id="id-3"),
        ids_before={"id-1": "A::Renamed", "id-2": "A::Gone", "id-3": "A::Other"},
    )
    assert where_only(given_, "id-removed") == ["id-2"]


ID_CODES = ("id-removed", "id-written", "id-moved")


def id_codes(given_: CheckInput) -> list[str]:
    return [problem.code for problem in exact_checks(given_) if problem.code in ID_CODES]


def an_id_problem(given_: CheckInput) -> Problem:
    (problem,) = [p for p in exact_checks(given_) if p.code in ID_CODES]
    return problem


def test_a_new_element_carrying_an_invented_id_is_id_written():
    given_ = given(
        an_element("A::Old", element_id="id-1"),
        an_element("A::New", element_id="invented"),
        ids_before={"id-1": "A::Old"},
    )
    assert where_only(given_, "id-written") == ["invented"]
    assert id_codes(given_) == ["id-written"]


def test_an_id_written_before_any_pass_added_ids_is_id_written():
    given_ = given(an_element("A::New", element_id="invented"))
    assert where_only(given_, "id-written") == ["invented"]


def test_the_message_of_id_written_names_the_element_and_says_to_remove_the_annotation():
    problem = an_id_problem(given(an_element("A::New", element_id="invented")))
    assert "A::New" in problem.message
    assert "remove" in problem.message


def test_an_element_copied_with_anothers_id_while_the_first_keeps_it_is_id_moved():
    given_ = given(
        an_element("A::Old", element_id="id-1"),
        an_element("A::Copy", element_id="id-1"),
        ids_before={"id-1": "A::Old"},
    )
    assert where_only(given_, "id-moved") == ["id-1"]
    assert where_only(given_, "id-written") == []
    assert where_only(given_, "id-removed") == []


def test_an_id_moved_off_its_element_onto_a_new_one_is_id_moved():
    given_ = given(
        an_element("A::Old", element_id=None),
        an_element("A::New", element_id="id-1"),
        ids_before={"id-1": "A::Old"},
    )
    assert where_only(given_, "id-moved") == ["id-1"]
    assert where_only(given_, "id-removed") == []


def test_the_message_of_id_moved_names_both_elements():
    problem = an_id_problem(
        given(
            an_element("A::Old"),
            an_element("A::New", element_id="id-1"),
            ids_before={"id-1": "A::Old"},
        )
    )
    assert "A::Old" in problem.message
    assert "A::New" in problem.message


def test_an_element_renamed_with_its_id_is_neither_written_nor_moved_nor_removed():
    given_ = given(
        an_element("B::Renamed", element_id="id-1"),
        ids_before={"id-1": "A::Old"},
    )
    assert id_codes(given_) == []


def test_an_element_that_keeps_its_id_where_it_was_is_not_judged():
    given_ = given(an_element("A::Old", element_id="id-1"), ids_before={"id-1": "A::Old"})
    assert id_codes(given_) == []


def test_an_element_with_no_id_is_not_judged():
    given_ = given(an_element("A::New"), ids_before={"id-1": "A::New"})
    assert where_only(given_, "id-removed") == ["id-1"]
    assert where_only(given_, "id-written") == []
    assert where_only(given_, "id-moved") == []


def test_ids_removable_allows_edits_and_removals_in_exempt_files_without_false_id_problems():
    given_ = replace(
        given(
            an_element("Billing::Billing", document="Bookshop/Billing.sysml", element_id="id-bill"),
            an_element(
                "BookshopRequirements::KeepReq",
                "requirement def",
                document="Bookshop/Requirements.sysml",
                element_id="id-req-keep",
            ),
            an_element(
                "BookshopRequirements::NewReq",
                "requirement def",
                document="Bookshop/Requirements.sysml",
                element_id=None,
            ),
            an_element(
                "PaymentsVerification::NewCase",
                "verification def",
                document="Bookshop/PaymentsVerification.sysml",
                element_id=None,
            ),
            ids_before={
                "id-bill": "Billing::Billing",
                "id-req-keep": "BookshopRequirements::KeepReq",
                "id-req-old": "BookshopRequirements::OldReq",
                "id-ver-old": "PaymentsVerification::OldCase",
            },
            code=(),
        ),
        ids_removable=frozenset({"id-req-keep", "id-req-old", "id-ver-old"}),
    )
    assert id_codes(given_) == []


def test_ids_removable_still_enforces_removed_written_and_moved_for_preserved_and_invented_ids():
    # Preserved id removed (not in ids_removable) -> id-removed
    removed_preserved = replace(
        given(
            an_element(
                "BookshopRequirements::KeepReq",
                "requirement def",
                document="Bookshop/Requirements.sysml",
                element_id="id-req-keep",
            ),
            ids_before={
                "id-bill": "Billing::Billing",
                "id-req-keep": "BookshopRequirements::KeepReq",
                "id-req-old": "BookshopRequirements::OldReq",
            },
            code=(),
        ),
        ids_removable=frozenset({"id-req-keep", "id-req-old"}),
    )
    assert [(p.code, p.where) for p in exact_checks(removed_preserved) if p.code in ID_CODES] == [
        ("id-removed", "id-bill")
    ]

    # Invented id not in ids_before -> id-written even inside exempt file
    invented_in_exempt = replace(
        given(
            an_element("Billing::Billing", document="Bookshop/Billing.sysml", element_id="id-bill"),
            an_element(
                "BookshopRequirements::NewReq",
                "requirement def",
                document="Bookshop/Requirements.sysml",
                element_id="invented-id",
            ),
            ids_before={
                "id-bill": "Billing::Billing",
                "id-req-old": "BookshopRequirements::OldReq",
            },
            code=(),
        ),
        ids_removable=frozenset({"id-req-old"}),
    )
    assert [(p.code, p.where) for p in exact_checks(invented_in_exempt) if p.code in ID_CODES] == [
        ("id-written", "invented-id")
    ]

    # Copied id onto another element while original remains -> id-moved
    moved = replace(
        given(
            an_element("Billing::Billing", document="Bookshop/Billing.sysml", element_id="id-bill"),
            an_element(
                "BookshopRequirements::KeepReq",
                "requirement def",
                document="Bookshop/Requirements.sysml",
                element_id="id-req-keep",
            ),
            an_element(
                "BookshopRequirements::Copy",
                "requirement def",
                document="Bookshop/Requirements.sysml",
                element_id="id-req-keep",
            ),
            ids_before={
                "id-bill": "Billing::Billing",
                "id-req-keep": "BookshopRequirements::KeepReq",
            },
            code=(),
        ),
        ids_removable=frozenset({"id-req-keep"}),
    )
    assert [(p.code, p.where) for p in exact_checks(moved) if p.code in ID_CODES] == [
        ("id-moved", "id-req-keep")
    ]


def test_exact_checks_exempt_files_and_ids_removable_combined_with_preserved_guard():
    from mage_core.sysml import Source

    req_file = "Bookshop/Requirements.sysml"
    pay_ver_file = "Bookshop/PaymentsVerification.sysml"
    bill_file = "Bookshop/Billing.sysml"
    req_source = (Source("docs/requirements.md", "System requirement."),)
    published = ModelFacts(
        elements=(
            an_element("Bookshop", "package", document="Bookshop.sysml", doc=None),
            an_element(
                "Bookshop::Bookshop", document="Bookshop.sysml", doc="System.", element_id="id-sys"
            ),
            an_element(
                "Bookshop::Bookshop::billing",
                "part",
                document="Bookshop.sysml",
                doc=None,
                element_id="id-sys-bill",
            ),
            an_element("Billing", "package", document=bill_file, doc=None),
            an_element(
                "Billing::Billing", document=bill_file, doc="Bills orders.", element_id="id-bill"
            ),
            an_element("PaymentsVerification", "package", document=pay_ver_file, doc=None),
            an_element(
                "PaymentsVerification::OldCase",
                "verification def",
                document=pay_ver_file,
                doc="Old case.",
                element_id="id-pay-ver",
            ),
            an_element("BookshopRequirements", "package", document=req_file, doc=None),
            replace(
                an_element(
                    "BookshopRequirements::OldReq",
                    "requirement def",
                    document=req_file,
                    doc="Old req.",
                    element_id="id-req",
                ),
                sources=req_source,
            ),
            an_element(
                "BookshopRequirements::oldReq",
                "requirement",
                document=req_file,
                doc=None,
                element_id="id-req-u",
            ),
        ),
        libraries=frozenset(),
        references=(
            ("Bookshop::Bookshop::billing", "Billing::Billing"),
            ("BookshopRequirements::oldReq", "BookshopRequirements::OldReq"),
        ),
    )
    updated_clean = ModelFacts(
        elements=(
            an_element("Bookshop", "package", document="Bookshop.sysml", doc=None),
            an_element(
                "Bookshop::Bookshop", document="Bookshop.sysml", doc="System.", element_id="id-sys"
            ),
            an_element(
                "Bookshop::Bookshop::billing",
                "part",
                document="Bookshop.sysml",
                doc=None,
                element_id="id-sys-bill",
            ),
            an_element("Billing", "package", document=bill_file, doc=None),
            an_element(
                "Billing::Billing", document=bill_file, doc="Bills orders.", element_id="id-bill"
            ),
            an_element("PaymentsVerification", "package", document=pay_ver_file, doc=None),
            an_element(
                "PaymentsVerification::NewCase",
                "verification def",
                document=pay_ver_file,
                doc="New case.",
            ),
            an_element("BookshopRequirements", "package", document=req_file, doc=None),
            replace(
                an_element(
                    "BookshopRequirements::NewReq",
                    "requirement def",
                    document=req_file,
                    doc="New req.",
                ),
                sources=req_source,
            ),
            an_element(
                "BookshopRequirements::newReq",
                "requirement",
                document=req_file,
                doc=None,
            ),
        ),
        libraries=frozenset(),
        references=(
            ("Bookshop::Bookshop::billing", "Billing::Billing"),
            ("BookshopRequirements::newReq", "BookshopRequirements::NewReq"),
        ),
    )
    exempt = frozenset({req_file, pay_ver_file})
    removable = frozenset({"id-pay-ver", "id-req", "id-req-u"})
    ids_map = {
        "id-sys": "Bookshop::Bookshop",
        "id-sys-bill": "Bookshop::Bookshop::billing",
        "id-bill": "Billing::Billing",
        "id-pay-ver": "PaymentsVerification::OldCase",
        "id-req": "BookshopRequirements::OldReq",
        "id-req-u": "BookshopRequirements::oldReq",
    }
    model_files = frozenset({"Bookshop.sysml", bill_file, pay_ver_file, req_file})
    clean_input = CheckInput(
        problems=(),
        facts=updated_clean,
        kept=frozenset({"docs/requirements.md"}),
        code=frozenset(),
        ids_before=ids_map,
        ids_removable=removable,
        part=None,
        own_agent_pieces=frozenset(),
        model_files=model_files,
        published=published,
        keeps=frozenset(),
        exempt_files=exempt,
    )
    assert exact_checks(clean_input) == ()

    # Mutating preserved Billing::Billing still fails published-changed + id-removed
    mutated_preserved = replace(
        updated_clean,
        elements=tuple(
            replace(e, doc="Mutated!", element_id=None)
            if e.qualified_name == "Billing::Billing"
            else e
            for e in updated_clean.elements
        ),
    )
    bad_input = replace(clean_input, facts=mutated_preserved)
    assert [(p.code, p.where) for p in exact_checks(bad_input)] == [
        ("id-removed", "id-bill"),
        ("published-changed", "Billing::Billing"),
    ]


def test_every_code_file_must_be_realized_or_listed_as_unassigned():
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/api.py",)),
    )
    assert where_only(given_, "not-covered") == [
        "services/payments/gateway/client.py",
        "services/payments/gateway/retry.py",
    ]


def test_a_file_under_an_unassigned_pattern_counts_as_accounted_for():
    given_ = given(
        an_element(
            "Payments::Payments",
            realizations=("services/payments/api.py",),
            unassigned=("services/payments/gateway/**",),
        ),
    )
    assert where_only(given_, "not-covered") == []


def test_a_file_matched_by_a_realization_and_an_unassigned_pattern_is_no_problem():
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        an_element("Payments::Other", kind="item def", unassigned=("services/payments/api.py",)),
    )
    assert [p for p in exact_checks(given_)] == []


def test_a_non_code_file_needs_no_element():
    given_ = given(an_element("Payments::Payments", realizations=("services/payments/**/*.py",)))
    assert where_only(given_, "not-covered") == []


def test_a_test_file_needs_no_element_for_whole_model_coverage():
    test_file = "tests/test_payments.py"
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        kept=PAYMENT_FILES | {test_file},
        code=CODE_FILES | {test_file},
        tests={test_file},
    )
    assert where_only(given_, "not-covered") == []


def test_a_non_test_code_file_is_still_not_covered_when_tests_are_left_out():
    test_file = "tests/test_payments.py"
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/api.py",)),
        kept=PAYMENT_FILES | {test_file},
        code=CODE_FILES | {test_file},
        tests={test_file},
    )
    assert where_only(given_, "not-covered") == [
        "services/payments/gateway/client.py",
        "services/payments/gateway/retry.py",
    ]


def test_a_verification_case_that_names_a_test_file_is_allowed():
    test_file = "tests/test_payments.py"
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        an_element("Verification::Case", "verification def", realizations=(test_file,)),
        kept=PAYMENT_FILES | {test_file},
        code=CODE_FILES | {test_file},
        tests={test_file},
    )
    assert codes(given_) == []


def test_inside_a_part_a_test_file_needs_no_piece_or_own_element():
    test_file = "services/payments/test_api.py"
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={"Gateway::Gateway": ("services/payments/gateway/**",)},
        own_agent={"Gateway::Gateway"},
        own_definitions=(
            an_element(
                "Payments::ApiPort",
                "port def",
                document="Payments.sysml",
                realizations=("services/payments/api.py",),
            ),
        ),
        kept=PAYMENT_FILES | {test_file},
        code=CODE_FILES | {test_file},
        tests={test_file},
    )
    assert where_only(given_, "not-covered") == []


def test_inside_a_part_every_code_file_belongs_to_a_piece_or_to_the_part_itself():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={"Gateway::Gateway": ("services/payments/gateway/**",)},
        own_agent={"Gateway::Gateway"},
    )
    # api.py is in no piece, and nothing of the part's own realizes or lists it
    assert where_only(given_, "not-covered") == ["services/payments/api.py"]


def test_a_definition_of_the_part_itself_covers_its_files():
    assert codes(a_clean_model()) == []


def test_a_file_the_part_lists_as_unassigned_counts_inside_the_part():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={"Gateway::Gateway": ("services/payments/gateway/**",)},
        own_agent={"Gateway::Gateway"},
        unassigned=("services/payments/api.py",),
    )
    assert where_only(given_, "not-covered") == []


def test_coverage_inside_a_part_ignores_files_outside_the_part():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/gateway/**",),
        pieces={"Gateway::Gateway": ("services/payments/gateway/client.py",)},
        own_agent={"Gateway::Gateway"},
        own_definitions=(
            an_element(
                "Payments::Retry",
                "item def",
                document="Payments.sysml",
                realizations=("services/payments/gateway/retry.py",),
            ),
        ),
    )
    assert where_only(given_, "not-covered") == []


def test_a_part_with_no_pieces_is_covered_by_itself():
    given_ = a_part("Payments::Payments", patterns=("services/payments/**",))
    assert where_only(given_, "not-covered") == []


def test_a_piece_may_not_reach_outside_its_part():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/gateway/**",),
        pieces={"Gateway::Gateway": ("services/payments/api.py", "services/payments/gateway/**")},
        own_agent={"Gateway::Gateway"},
    )
    problems = only(given_, "piece-outside-its-part")
    assert [where for where, _ in problems] == ["Gateway::Gateway"]
    assert "services/payments/api.py" in problems[0][1]


def test_a_piece_declared_in_the_parts_own_file_may_not_reach_outside_it_either():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/gateway/**",),
        pieces={"Payments::Gateway": ("services/payments/api.py",)},
    )
    assert where_only(given_, "piece-outside-its-part") == ["Payments::Gateway"]


def test_a_piece_whose_files_lie_inside_its_part_is_no_problem():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={
            "Gateway::Gateway": ("services/payments/gateway/**", "services/payments/README.md")
        },
        own_agent={"Gateway::Gateway"},
    )
    assert where_only(given_, "piece-outside-its-part") == []


def test_a_piece_with_its_own_agent_must_match_strictly_fewer_code_files_than_its_part():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={"Gateway::Gateway": ("services/payments/**",)},
        own_agent={"Gateway::Gateway"},
    )
    assert [p.code for p in exact_checks(given_)] == ["piece-not-smaller"]


def test_a_piece_that_matches_fewer_files_but_the_same_code_files_is_not_smaller():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),  # three code files and the README
        pieces={"Gateway::Gateway": ("services/payments/**/*.py",)},  # the same three
        own_agent={"Gateway::Gateway"},
    )
    assert where_only(given_, "piece-not-smaller") == ["Gateway::Gateway"]


def test_a_part_that_is_one_file_cannot_hand_a_piece_to_an_agent():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/api.py",),
        pieces={"Gateway::Gateway": ()},
        own_agent={"Gateway::Gateway"},
    )
    problems = only(given_, "piece-not-smaller")
    assert [where for where, _ in problems] == ["Gateway::Gateway"]
    assert "single" in problems[0][1]


def test_a_piece_of_the_parts_own_file_may_match_all_of_its_part():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={"Payments::Gateway": ("services/payments/**",)},
    )
    assert where_only(given_, "piece-not-smaller") == []


def test_two_pieces_may_overlap():
    given_ = a_part(
        "Payments::Payments",
        patterns=("services/payments/**",),
        pieces={
            "Gateway::Gateway": ("services/payments/gateway/client.py", "services/payments/api.py"),
            "Retry::Retry": ("services/payments/gateway/retry.py", "services/payments/api.py"),
        },
        own_agent={"Gateway::Gateway", "Retry::Retry"},
    )
    assert codes(given_) == []


def test_a_part_the_model_does_not_define_is_a_problem():
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        part="Payments::Missing",
    )
    assert where_only(given_, "invalid") == ["Payments::Missing"]


def test_a_part_that_is_no_part_definition_is_a_problem():
    given_ = given(
        an_element("Payments::Payments", "port def", realizations=("services/payments/**",)),
        part="Payments::Payments",
    )
    assert where_only(given_, "invalid") == ["Payments::Payments"]


def test_a_piece_with_its_own_agent_that_the_model_does_not_define_is_a_problem():
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        part="Payments::Payments",
        own_agent_pieces=("Gateway::Gateway",),
    )
    assert where_only(given_, "invalid") == ["Gateway::Gateway"]


def test_the_whole_model_check_ignores_pieces_and_has_no_part_to_check():
    given_ = given(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        own_agent_pieces=("Gateway::Gateway",),
    )
    assert codes(given_) == []


def test_an_invalid_model_without_a_reported_problem_is_still_a_problem():
    assert codes(given(valid=False)) == ["invalid"]


def misplaced(model_files: Collection[str], *, valid: bool = True) -> list[str]:
    return where_only(given(model_files=model_files, valid=valid), "file-misplaced")


def test_a_model_with_its_system_file_and_one_folder_of_files_has_every_file_in_place():
    files = ("Mage.sysml", "Bookshop.sysml", "Bookshop/Payments.sysml", "Bookshop/Orders.sysml")
    assert misplaced(files) == []


def test_a_piece_file_deeper_in_the_systems_folder_is_in_place():
    files = ("Bookshop.sysml", "Bookshop/Payments.sysml", "Bookshop/Payments/Gateway.sysml")
    assert misplaced(files) == []


def test_a_model_with_no_file_yet_has_none_misplaced():
    assert misplaced(()) == []
    assert misplaced(("Mage.sysml",)) == []


def test_a_model_with_files_in_one_folder_and_none_at_its_top_asks_for_the_systems_file():
    given_ = given(model_files=("Bookshop/Payments.sysml", "Bookshop/Orders.sysml"))
    [(where, message)] = only(given_, "file-misplaced")
    assert where == "Bookshop/Orders.sysml"
    assert message == (
        "The model has no file at its top: write the system's own file there, `Bookshop.sysml`."
    )


def test_a_model_with_files_in_several_folders_and_none_at_its_top_asks_for_the_systems_file():
    given_ = given(model_files=("PetClinic/X.sysml", "OwnerCare/Y.sysml"))
    [(where, message)] = only(given_, "file-misplaced")
    assert where == "OwnerCare/Y.sysml"
    assert message == (
        "The model has no file at its top: write the system's own file there, `<System>.sysml`, "
        "where <System> is the system's name."
    )


def test_a_model_with_no_file_at_all_asks_for_no_system_file():
    assert misplaced(()) == []
    assert misplaced(("Mage.sysml",)) == []


def test_two_top_files_named_after_folders_leave_the_systems_file_untold():
    files = ("PetClinic.sysml", "PetClinic/X.sysml", "OwnerCare.sysml", "OwnerCare/Sub.sysml")
    assert misplaced(files) == ["OwnerCare.sysml", "PetClinic.sysml"]


def test_every_file_at_the_top_is_misplaced_when_the_systems_file_cannot_be_told():
    files = ("PetClinic.sysml", "ClinicData.sysml", "OwnerCare.sysml")
    assert misplaced(files) == ["ClinicData.sysml", "OwnerCare.sysml", "PetClinic.sysml"]


def test_the_top_file_named_after_a_folder_is_the_systems_and_the_others_are_misplaced():
    files = ("PetClinic.sysml", "PetClinic/Owners.sysml", "OwnerCare.sysml")
    assert misplaced(files) == ["OwnerCare.sysml"]


def test_a_file_in_a_folder_other_than_the_systems_is_misplaced():
    files = ("Bookshop.sysml", "Bookshop/Payments.sysml", "Other/Orders.sysml")
    assert misplaced(files) == ["Other/Orders.sysml"]


def test_a_file_at_the_top_beside_a_system_file_with_a_folder_names_where_it_goes():
    given_ = given(model_files=("Bookshop.sysml", "Bookshop/Payments.sysml", "Orders.sysml"))
    [(where, message)] = only(given_, "file-misplaced")
    assert where == "Orders.sysml"
    assert message == (
        "A model has one file at its top, the system's own: if Orders.sysml is not it, move it "
        "to `<System>/Orders.sysml`, where <System> is the system's name."
    )


def test_a_file_outside_the_systems_folder_names_the_folder_to_move_it_into():
    given_ = given(model_files=("Bookshop.sysml", "Other/Orders.sysml"))
    [(where, message)] = only(given_, "file-misplaced")
    assert where == "Other/Orders.sysml"
    assert message == (
        "Other/Orders.sysml lies outside Bookshop/, the system's folder, where every model file "
        "but Bookshop.sysml lies: move it to `Bookshop/Orders.sysml`."
    )


def test_a_misplaced_file_is_reported_although_the_model_is_invalid():
    files = ("Bookshop.sysml", "Orders.sysml")
    problems = (SysmlProblem("Orders.sysml", 2, "expected '}'"),)
    given_ = given(model_files=files, valid=False, problems=problems)
    assert [p.code for p in exact_checks(given_)] == ["file-misplaced", "file-misplaced", "invalid"]


def test_a_clean_model_renders_as_zero_problems():
    assert render(exact_checks(a_clean_model())) == "0 problems"


def test_each_problem_renders_as_one_line_with_its_code_and_place():
    problems = [
        Problem("doc-missing", "A::B", "Add a doc."),
        Problem("id-removed", "id-2", "Put it back."),
    ]
    assert render(problems) == "doc-missing A::B: Add a doc.\nid-removed id-2: Put it back."


def test_problems_come_sorted_by_code_then_place():
    given_ = given(
        an_element("Z::Last", doc=None),
        an_element("A::First", doc=None),
        an_element("A::Second", "port def", realizations=("nothing/**",)),
        code=(),
    )
    assert [(p.code, p.where) for p in exact_checks(given_)] == [
        ("doc-missing", "A::First"),
        ("doc-missing", "Z::Last"),
        ("pattern-matches-nothing", "A::Second"),
    ]


def an_untied_pair(part: str, one: str, other: str) -> PartPairs:
    call = RelationExample("a.py", "a()", "calls", "b.py", "b()")
    return PartPairs(part, (one, other), (PairRelations(one, other, (("calls", 1),), (call,)),))


PAYMENTS_PAIR = an_untied_pair("Payments::Payments", "Gateway::Gateway", "Payments::Checkout")


def test_the_tie_checks_do_not_run_without_pairs():
    assert codes(replace(a_clean_model(), pairs=(PAYMENTS_PAIR,))) == ["relation-untied"]
    assert codes(a_clean_model()) == []


def test_the_tie_checks_do_not_run_on_an_invalid_model():
    given_ = replace(
        given(valid=False, problems=(SysmlProblem("Payments.sysml", 4, "expected '}'"),)),
        pairs=(PAYMENTS_PAIR,),
    )
    assert codes(given_) == ["invalid"]


def test_the_tie_checks_run_for_every_part_given():
    bookshop = an_untied_pair("Bookshop::Bookshop", "Billing::Billing", "Payments::Payments")
    given_ = replace(a_clean_model(), pairs=(PAYMENTS_PAIR, bookshop))

    assert [(p.code, p.where) for p in exact_checks(given_)] == [
        ("relation-untied", "Bookshop::Bookshop"),
        ("relation-untied", "Payments::Payments"),
    ]


def test_a_statement_for_an_unrelated_pair_is_reported_only_when_pairs_are_given():
    clean = a_clean_model()
    assert clean.facts is not None
    statement = NotConnected("Payments::Payments", "Gateway", "Checkout", "They never meet.")
    stated = replace(clean, facts=replace(clean.facts, not_connected=(statement,)))
    unrelated = PartPairs("Payments::Payments", ("Gateway::Gateway", "Payments::Checkout"), ())

    assert codes(replace(stated, pairs=(unrelated,))) == ["statement-unneeded"]
    assert codes(stated) == []


def an_unanswered_crossing(part: str, other: str) -> PartCrossings:
    call = RelationExample("a.py", "a()", "calls", "b.py", "b()")
    crossing = Crossing(other, True, (("calls", 1),), (call,), ("a.py",))
    return PartCrossings(part, f"Bookshop/{part.split('::')[0]}", (crossing,), {})


def test_the_crossing_checks_run_only_when_crossings_are_given():
    payments = an_unanswered_crossing("Payments::Payments", "Billing::Billing")

    assert codes(replace(a_clean_model(), crossings=(payments,))) == ["crossing-unanswered"]
    assert codes(a_clean_model()) == []


def test_the_crossing_checks_run_for_every_part_given_and_not_on_an_invalid_model():
    payments = an_unanswered_crossing("Payments::Payments", "Billing::Billing")
    billing = an_unanswered_crossing("Billing::Billing", "Payments::Payments")
    invalid = given(valid=False, problems=(SysmlProblem("Payments.sysml", 4, "expected '}'"),))

    assert [
        (p.code, p.where)
        for p in exact_checks(replace(a_clean_model(), crossings=(payments, billing)))
    ] == [
        ("crossing-unanswered", "Billing::Billing"),
        ("crossing-unanswered", "Payments::Payments"),
    ]
    assert codes(replace(invalid, crossings=(payments,))) == ["invalid"]


def test_the_pairs_that_need_a_reason_are_checked_only_when_separations_are_given():
    needing = Separations(PAYMENTS_PAIR, (("Gateway::Gateway", "Payments::Checkout"),))

    assert codes(replace(a_clean_model(), separations=(needing,))) == ["separation-unstated"]
    assert codes(a_clean_model()) == []


def test_a_stated_reason_clears_a_pair_that_needs_one():
    clean = a_clean_model()
    assert clean.facts is not None
    statement = Separation("Payments::Payments", "Gateway", "Checkout", "The bank's side.")
    stated = replace(clean, facts=replace(clean.facts, separations=(statement,)))
    needing = Separations(PAYMENTS_PAIR, (("Gateway::Gateway", "Payments::Checkout"),))

    assert codes(replace(stated, separations=(needing,))) == []


def test_the_separation_checks_do_not_run_on_an_invalid_model():
    given_ = replace(
        given(valid=False, problems=(SysmlProblem("Payments.sysml", 4, "expected '}'"),)),
        separations=(Separations(PAYMENTS_PAIR, (("Gateway::Gateway", "Payments::Checkout"),)),),
    )
    assert codes(given_) == ["invalid"]


# END


def test_view_libraries_are_allowed() -> None:
    assert (
        exact_checks(
            given(
                libraries={"Views", "StandardViewDefinitions", "SysML", "OpenSysMLRenderings"},
                code=(),
            )
        )
        == ()
    )


def test_an_unknown_library_is_refused_without_offering_view_libraries() -> None:
    view_libraries = {"Views", "StandardViewDefinitions", "SysML", "OpenSysMLRenderings"}
    found = exact_checks(given(libraries={"Unknown", *view_libraries}, code=()))

    assert [(p.code, p.where) for p in found] == [("library-not-allowed", "Unknown")]
    assert "ScalarValues" in found[0].message
    for library in view_libraries:
        assert library not in found[0].message


@pytest.mark.parametrize("rendered", [{}, {"ShopViews::parts": "unsupported rendering"}])
def test_a_view_missing_a_render_or_with_a_reason_is_unrendered(
    rendered: Mapping[str, str],
) -> None:
    data = replace(given(an_element("ShopViews::parts", "view"), code=()), rendered=rendered)
    found = exact_checks(data)
    assert [(p.code, p.where) for p in found] == [("view-unrendered", "ShopViews::parts")]
    if rendered:
        assert "unsupported rendering" in found[0].message


def test_rendering_is_optional_until_requested() -> None:
    assert exact_checks(given(an_element("ShopViews::parts", "view"), code=())) == ()


@pytest.mark.parametrize("has_content", ["none", "node", "row"])
def test_a_rendered_view_needs_a_node_or_a_row(has_content: str) -> None:
    from mage_core.sysml import RenderedView, ViewNode

    nodes = (ViewNode("one", "One", "part", None, "Shop::One", None, ()),)
    rendering = RenderedView(
        "ShopViews::parts",
        "table",
        nodes if has_content == "node" else (),
        (),
        ("Element",),
        (("Shop::One",),) if has_content == "row" else (),
        (),
    )
    data = replace(
        given(an_element("ShopViews::parts", "view"), code=()),
        rendered={"ShopViews::parts": rendering},
    )
    assert [(p.code, p.where) for p in exact_checks(data)] == (
        [("view-empty", "ShopViews::parts")] if has_content == "none" else []
    )


def test_only_view_usages_need_rendering() -> None:
    data = replace(given(an_element("ShopViews::Tree", "view def"), code=()), rendered={})
    assert exact_checks(data) == ()


# where a model's packages and files lie (`layout`)


def test_a_package_a_file_may_not_hold_is_misnamed() -> None:
    given_ = given(
        an_element("Bookshop", "package", document="Bookshop.sysml"),
        an_element("Billing", "package", document="Bookshop/Billing.sysml"),
        an_element("Billing::Billing", document="Bookshop/Billing.sysml"),
        an_element("Helpers", "package", document="Bookshop/Billing.sysml"),
        model_files=("Bookshop.sysml", "Bookshop/Billing.sysml"),
    )

    assert where_only(given_, "package-misnamed") == ["Helpers"]


def test_a_part_s_file_with_no_definition_is_reported_in_the_whole_model_only() -> None:
    elements = (
        an_element("Bookshop", "package", document="Bookshop.sysml"),
        an_element("Orders", "package", document="Bookshop/Orders.sysml"),
    )
    files = ("Bookshop.sysml", "Bookshop/Orders.sysml")

    assert where_only(given(*elements, model_files=files), "definition-missing") == [
        "Bookshop/Orders.sysml"
    ]
    assert (
        where_only(given(*elements, model_files=files, part="Orders::Orders"), "definition-missing")
        == []
    )


# TLA+ specifications (group 4): the checks hold every rule of `specs.checked.spec_problems`


BILLING_ALONE = an_element("Billing::Billing", document="Bookshop/Billing.sysml")


def _a_specification_with_a_step_never_taken() -> SpecInputs:
    """Billing's specification, whose generated action the base run never takes."""
    run_module = SysmlDocument(
        "Bookshop/Billing.tla",
        "---- MODULE Billing ----\n"
        "\\* @model Billing Billing::Billing\n"
        "\\* @model IssueInvoice_issue Billing::Billing\n"
        "IssueInvoice_issue == TRUE\n"
        "====\n",
    )
    fill = SysmlDocument("Bookshop/BillingFill.tla", "---- MODULE BillingFill ----\n====\n")
    reading = SpecReading(
        "Billing",
        (),
        (),
        (),
        (SpecOperator("IssueInvoice_issue", 0, 4, frozenset(), frozenset(), frozenset()),),
    )
    run = SpecRun("Billing", "holds", None, None, (), {"IssueInvoice_issue": 0}, 1, 1, 1, 0.1, "")
    spec = PartSpec("Billing::Billing", "Billing", (run_module, fill), reading, (), (run,))
    return SpecInputs((spec,), CodeGraph((), ()), {}, {run_module.path: run_module.text})


def test_the_specifications_given_are_held_to_their_rules() -> None:
    checked = replace(
        given(BILLING_ALONE, kept=(), code=()),
        specifications=_a_specification_with_a_step_never_taken(),
    )
    assert [(p.code, p.where) for p in exact_checks(checked)] == [
        ("spec-step-unreached", "Bookshop/BillingFill.tla")
    ]


def test_a_fill_that_says_component_is_refused_as_the_model_is() -> None:
    specs = _a_specification_with_a_step_never_taken()
    (spec,) = specs.parts
    run_module, fill = spec.files
    said = replace(fill, text=fill.text.replace("====\n", "\\* The billing component.\n====\n"))
    specs = replace(specs, parts=(replace(spec, files=(run_module, said)),))
    checked = replace(given(BILLING_ALONE, kept=(), code=()), specifications=specs)
    assert ("word-component", "Bookshop/BillingFill.tla:2") in [
        (p.code, p.where) for p in exact_checks(checked)
    ]


def test_no_specification_given_is_none_checked() -> None:
    assert codes(given(BILLING_ALONE, kept=(), code=())) == []


def test_a_part_named_as_another_with_an_ending_of_its_specification_files_is_a_problem():
    given_ = given(
        an_element("Payments::Payments", document="Payments.sysml"),
        an_element("Payments::GatewayState", document="Payments.sysml"),
        an_element("Gateway::Gateway", document="Gateway.sysml"),
        code=(),
    )
    (problem,) = [p for p in exact_checks(given_) if p.code == "part-name-collides"]
    assert (problem.where, problem.also) == ("Payments::GatewayState", "Gateway.sysml")


def test_coordinate_normalization_strips_only_path_line_col_and_line_numbers() -> None:
    from mage_modeling.checks import normalize_coordinates, structured_problems

    raw = (
        Problem(
            "invalid",
            "Bookshop/Payments.sysml:14:7",
            "Billing::Port1 has duplicate at line 14 (first at Bookshop/Billing.sysml:8:2) "
            "and http://localhost:8080/api at 12:30:00",
        ),
        Problem(
            "word-component",
            "Bookshop/Billing/BillingFill.tla:22",
            'Bookshop/Billing/BillingFill.tla:22 says "component" on Port2 with line1 intact',
        ),
    )

    structured = structured_problems(raw)

    assert structured[0].location == "Bookshop/Payments.sysml:14:7"
    assert structured[0].normalized_location == "Bookshop/Payments.sysml"
    assert structured[0].normalized_message == (
        "Billing::Port1 has duplicate at line <line> (first at Bookshop/Billing.sysml) "
        "and http://localhost:8080/api at 12:30:00"
    )
    assert structured[1].normalized_location == "Bookshop/Billing/BillingFill.tla"
    assert (
        structured[1].normalized_message
        == 'Bookshop/Billing/BillingFill.tla says "component" on Port2 with line1 intact'
    )
    assert normalize_coordinates("Billing::Port1") != normalize_coordinates("Billing::Port2")
    assert normalize_coordinates("Billing::Port2") != normalize_coordinates("Billing::Port3")


def test_check_report_and_found_preserve_multiset_multiplicity_for_exact_and_normalized() -> None:
    from mage_modeling.checks import check_report
    from mage_modeling.derivation import checking

    p1 = Problem("invalid", "Bookshop.sysml:2", "expected '}' at line 2")
    p2 = Problem("invalid", "Bookshop.sysml:9", "expected '}' at line 9")
    other = Problem("doc-missing", "Billing::Port1", "missing doc")
    port2 = Problem("doc-missing", "Billing::Port2", "missing doc")

    dup = checking.found("msg", [p1, p1])
    single_a = checking.found("msg", [p1])
    single_b = checking.found("msg", [p2])
    pair_ab = checking.found("msg", [p1, other])
    pair_ba = checking.found("msg", [other, p1])
    port_two = checking.found("msg", [port2])

    # [p, p] -> [p] MUST change BOTH exact and normalized digests (no set collapse!)
    assert checking.digest_of(dup) != checking.digest_of(single_a)
    assert checking.normalized_digest_of(dup) != checking.normalized_digest_of(single_a)
    # Moving line numbers changes exact digest, keeps normalized digest identical
    assert checking.digest_of(single_a) != checking.digest_of(single_b)
    assert checking.normalized_digest_of(single_a) == checking.normalized_digest_of(single_b)
    # Order-invariant multiset
    assert checking.digest_of(pair_ab) == checking.digest_of(pair_ba)
    assert checking.normalized_digest_of(pair_ab) == checking.normalized_digest_of(pair_ba)
    # Identifier digits Port1 vs Port2 remain distinct
    assert checking.normalized_digest_of(checking.found("msg", [other])) != (
        checking.normalized_digest_of(port_two)
    )

    report = check_report([p1, p1], staged=False)
    assert len(report.problems) == 2
    assert "expected '}'" in report.text


def test_planned_and_realization_on_same_element_is_planned_already_realized() -> None:
    from mage_core.sysml import Planned

    element = replace(
        an_element("Payments::Payments", realizations=("services/payments/**",)),
        planned=(Planned("services/payments/new.py", "Implement new endpoint"),),
    )
    problems = only(given(element, code=()), "planned-already-realized")

    assert len(problems) == 1
    assert problems[0][0] == "Payments::Payments"
    assert "@Mage::Planned" in problems[0][1]
    assert "@Mage::Realization" in problems[0][1]


def test_planned_and_way_in_on_same_action_is_planned_already_realized() -> None:
    from mage_core.sysml import Planned, WayInTie

    action = replace(
        an_element("Payments::ChargeOrder", "action def"),
        planned=(Planned("services/payments/api.py", "Add charge handler"),),
    )
    check = given(action, code=())
    assert check.facts is not None
    check = replace(
        check,
        facts=replace(
            check.facts,
            way_ins=(WayInTie("Payments::ChargeOrder", "services/payments/api.py", "charge"),),
        ),
    )

    problems = only(check, "planned-already-realized")

    assert len(problems) == 1
    assert problems[0][0] == "Payments::ChargeOrder"
    assert "@Mage::Planned" in problems[0][1]
    assert "@Mage::WayIn" in problems[0][1]


def test_planned_and_source_on_same_requirement_is_allowed() -> None:
    from mage_core.sysml import Planned, Source

    req = replace(
        an_element("BookshopRequirements::ChargeOnce", "requirement def"),
        sources=(Source("docs/requirements.md", "Charge each order once."),),
        planned=(Planned("services/payments/api.py", "Implement idempotency"),),
    )
    check = replace(
        given(req, kept=("docs/requirements.md",), code=()),
        texts={"docs/requirements.md": "Charge each order once."},
    )

    assert codes(check) == []


def test_planned_requires_non_empty_target_and_reason_and_valid_relative_target() -> None:
    from mage_core.sysml import Planned

    missing_both = replace(
        an_element("Billing::Billing"),
        planned=(Planned("", "  "),),
    )
    invalid_target = replace(
        an_element("Orders::Orders"),
        planned=(Planned("../outside.py", "Escape repo"),),
    )

    unread = only(given(missing_both, code=()), "statement-unread")
    assert [where for where, _ in unread] == ["Billing::Billing"]
    assert "target" in unread[0][1]
    assert "reason" in unread[0][1]

    bad_path = only(given(invalid_target, code=()), "pattern-invalid")
    assert [where for where, _ in bad_path] == ["Orders::Orders"]


def test_exact_checks_exempt_elements_protects_structure_during_behavior_pass() -> None:
    from mage_modeling.stages import BEHAVIOR

    assert BEHAVIOR.after is not None
    published = ModelFacts(
        elements=(
            an_element("Payments", "package", document="Bookshop/Payments.sysml", doc=None),
            an_element(
                "Payments::Payments",
                "part def",
                document="Bookshop/Payments.sysml",
                element_id="id-pay-def",
                realizations=("services/payments/api.py",),
            ),
            an_element(
                "Payments::PayPort",
                "port def",
                document="Bookshop/Payments.sysml",
                element_id="id-pay-port",
            ),
            an_element(
                "Payments::Charge",
                "action def",
                document="Bookshop/Payments.sysml",
                element_id="id-charge",
            ),
        ),
        libraries=frozenset(),
    )
    # Behavior turn edits Payments::Payments (structure!) and replaces Payments::Charge
    now = ModelFacts(
        elements=(
            an_element("Payments", "package", document="Bookshop/Payments.sysml", doc=None),
            an_element(
                "Payments::Payments",
                "part def",
                document="Bookshop/Payments.sysml",
                doc="Mutated by behavior!",
                element_id="id-pay-def",
                realizations=("services/payments/api.py",),
            ),
            an_element(
                "Payments::PayPort",
                "port def",
                document="Bookshop/Payments.sysml",
                element_id="id-pay-port",
            ),
            an_element(
                "Payments::Capture",
                "action def",
                document="Bookshop/Payments.sysml",
                element_id="id-capture",
            ),
            an_element(
                "Payments::ExtraPart",
                "part def",
                document="Bookshop/Payments.sysml",
                element_id="id-extra",
            ),
        ),
        libraries=frozenset(),
    )
    check = replace(
        CheckInput(
            problems=(),
            facts=now,
            kept=frozenset({"services/payments/api.py"}),
            code=frozenset(),
            ids_before={"id-pay-def": "Payments::Payments", "id-pay-port": "Payments::PayPort"},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset({"Bookshop/Payments.sysml"}),
            held=frozenset(EVERY_DUTY),
            published=published,
            keeps=BEHAVIOR.after.keeps,
            exempt_files=frozenset({"Bookshop/Payments.sysml"}),
            exempt_elements=frozenset({"Payments::Charge"}),
            ids_removable=frozenset({"id-charge"}),
        )
    )

    found = [
        (p.code, p.where)
        for p in exact_checks(check)
        if p.code in ("published-changed", "addition-not-allowed")
    ]
    assert sorted(found) == [
        ("addition-not-allowed", "Payments::ExtraPart"),
        ("published-changed", "Payments::Payments"),
    ]
