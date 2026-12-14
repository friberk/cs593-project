"""What a pass may write: an element's kind is allowed once the duty it belongs to holds."""

from dataclasses import replace

import pytest
from mage_core.sysml import ElementKind, ModelElement, ModelFacts
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.kinds import KIND_NEEDS, kind_problems
from mage_modeling.problems import Problem


def element(name: str, kind: ElementKind) -> ModelElement:
    return ModelElement(name, kind, "Bookshop/Billing.sysml", "Documented.", None, (), ())


def facts(*elements: ModelElement, libraries: frozenset[str] = frozenset()) -> ModelFacts:
    return ModelFacts(elements, libraries)


def codes(facts_: ModelFacts, held: set[str]) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in kind_problems(facts_, frozenset(held))]


def whole_input(facts_: ModelFacts) -> CheckInput:
    return CheckInput(
        problems=(),
        facts=facts_,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset(),
    )


def whole(facts_: ModelFacts, held: set[str]) -> list[str]:
    given = replace(whole_input(facts_), held=frozenset(held))
    return [p.code for p in exact_checks(given) if "library" in p.code]


def package_problems(facts_: ModelFacts, held: set[str]) -> list[tuple[str, str]]:
    given = replace(whole_input(facts_), held=frozenset(held))
    return [(p.code, p.where) for p in exact_checks(given) if p.code == "package-named-as-library"]


@pytest.mark.parametrize(
    ("kind", "duty", "held_before"),
    [
        ("port def", "structure", {"parts"}),
        ("port", "structure", {"parts"}),
        ("item def", "structure", {"parts"}),
        ("connection", "structure", {"parts"}),
        ("action def", "behavior", {"parts", "structure"}),
        ("state def", "behavior", {"parts", "structure"}),
        ("perform", "behavior", {"parts", "structure"}),
        ("verification def", "verification", {"parts", "structure", "behavior"}),
        ("requirement def", "requirements", {"parts", "structure", "behavior", "verification"}),
        ("requirement", "requirements", {"verification"}),
        ("use case def", "requirements", {"verification"}),
        ("view", "views", {"requirements"}),
        ("view def", "views", {"requirements"}),
        ("viewpoint def", "views", {"requirements"}),
    ],
)
def test_a_kind_is_refused_before_its_duty_and_passes_once_it_holds(
    kind: ElementKind, duty: str, held_before: set[str]
) -> None:
    found = facts(element("Billing::Thing", kind))

    assert codes(found, held_before) == [("kind-not-allowed", "Billing::Thing")]
    assert codes(found, {*held_before, duty}) == []


def test_the_message_names_the_pass_the_kind_belongs_to() -> None:
    (problem,) = kind_problems(facts(element("Billing::Run", "action def")), frozenset({"parts"}))

    assert isinstance(problem, Problem)
    assert "action def" in problem.message
    assert "behavior" in problem.message


@pytest.mark.parametrize("kind", ["flow", "concern def"])
@pytest.mark.parametrize(
    "held",
    [{"parts"}, {"parts", "structure", "behavior", "verification", "requirements"}],
)
def test_a_flow_and_a_concern_def_are_refused_in_every_pass(
    kind: ElementKind, held: set[str]
) -> None:
    assert codes(facts(element("Billing::Thing", kind)), held) == [
        ("kind-not-allowed", "Billing::Thing")
    ]


@pytest.mark.parametrize("kind", sorted(KIND_NEEDS))
def test_no_kind_is_refused_when_the_caller_holds_no_duty(kind: ElementKind) -> None:
    # No turn of a real derivation holds no duty (the system pass holds `parts`): an empty
    # `held` means the caller did not say, as every other input of the checks means "not checked".
    assert codes(facts(element("Billing::Thing", kind)), set()) == []
    assert [
        p.code
        for p in exact_checks(
            replace(whole_input(facts(element("Billing::Thing", kind))), held=frozenset())
        )
        if p.code == "kind-not-allowed"
    ] == []


@pytest.mark.parametrize("kind", ["other", "package", "part def", "part"])
def test_a_kind_with_no_duty_is_never_refused(kind: ElementKind) -> None:
    assert kind not in KIND_NEEDS or KIND_NEEDS[kind] is not None
    assert codes(facts(element("Billing::Thing", kind)), set()) == []


@pytest.mark.parametrize("name", ["Actions", "Views", "Mage", "ScalarValues", "SysML"])
def test_a_top_level_package_named_as_a_library_is_refused(name: str) -> None:
    found = facts(element(name, "package"))

    assert package_problems(found, {"views"}) == [("package-named-as-library", name)]


def test_a_package_of_the_model_or_a_nested_one_is_not_refused() -> None:
    found = facts(element("Billing", "package"), element("Billing::Actions", "package"))

    assert package_problems(found, set()) == []


def test_actions_is_refused_before_the_behavior_pass_and_allowed_in_it() -> None:
    found = facts(libraries=frozenset({"Actions"}))

    assert whole(found, {"parts", "structure"}) == ["library-not-allowed"]
    assert whole(found, {"parts", "structure", "behavior"}) == []


def test_the_view_libraries_are_refused_before_the_views_pass_and_allowed_in_it() -> None:
    found = facts(libraries=frozenset({"Views", "StandardViewDefinitions"}))

    assert whole(found, {"requirements"}) == ["library-not-allowed", "library-not-allowed"]
    assert whole(found, {"views"}) == []


def test_with_no_duty_held_every_library_of_a_pass_is_allowed() -> None:
    """No duty held: the caller did not say, so no library is refused for its pass (R34)."""
    found = facts(
        libraries=frozenset(
            {
                "Actions",
                "Views",
                "StandardViewDefinitions",
                "SysML",
                "OpenSysMLRenderings",
                "VerificationCases",
            }
        )
    )

    assert whole(found, set()) == []


def test_with_no_duty_held_a_library_no_pass_may_import_is_still_refused() -> None:
    found = facts(libraries=frozenset({"Actions", "Quantities"}))

    assert [(p.code, p.where) for p in exact_checks(whole_input(found)) if "library" in p.code] == [
        ("library-not-allowed", "Quantities")
    ]


def test_the_library_of_the_specifications_is_allowed_once_they_are_held() -> None:
    found = facts(libraries=frozenset({"VerificationCases"}))

    assert whole(found, {"verification"}) == ["library-not-allowed"]
    assert whole(found, {"specification"}) == []
