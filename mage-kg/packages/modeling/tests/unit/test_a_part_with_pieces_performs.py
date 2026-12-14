"""A part with pieces that performs the action arriving at it (rulings R40), in the shape of the
first real run on spring-petclinic (2026-11-30): `VetController` holds its roster (`Vets`, which
performs nothing) and receives the web request itself. The facts are those the real OpenSysML tool
gives for that model rewritten small, as read on 2026-11-30:

    part def VetController {
        port webRequests : VetWebPort;
        part roster : Vets;
        perform action showVets : ShowVets { in port webRequests = VetController::webRequests; }
    }
    part def VeterinaryCare {
        port webRequests : VetWebPort;
        part controller : VetController;
        bind controller.webRequests = webRequests;
    }

The perform passes the exact checks; the specification's generator writes `VetController`'s own
actions as a module of their own (`VetControllerOwn`), so no composition above it leaves them out
(rulings R40, executable support).
"""

from mage_core.sysml import (
    Bind,
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    Succession,
)
from mage_modeling.performs import perform_problems
from mage_modeling.specs.compose import left_out
from mage_modeling.specs.generate import (
    generated_files,
    generates_nothing,
    not_specified,
    unwritten,
)
from mage_modeling.steps import step_problems

FILE = "PetClinic/VeterinaryCare.sysml"
CARE = "VeterinaryCare::VeterinaryCare"
CONTROLLER = "VeterinaryCare::VetController"
VETS = "VeterinaryCare::Vets"
SHOW = "VeterinaryCare::ShowVets"
WEB = "VeterinaryCare::VetWebPort"


def element(name: str, kind: ElementKind) -> ModelElement:
    return ModelElement(name, kind, FILE, None, None, (), ())


FACTS = ModelFacts(
    elements=(
        element("VeterinaryCare", "package"),
        element("VeterinaryCare::VetPageRequest", "item def"),
        element("VeterinaryCare::VetListing", "item def"),
        element(WEB, "port def"),
        element(f"{WEB}::pageRequest", "item"),
        element(f"{WEB}::listing", "item"),
        element(SHOW, "action def"),
        element(f"{SHOW}::webRequests", "port"),
        element(f"{SHOW}::takePage", "accept"),
        element(f"{SHOW}::answer", "send"),
        element(VETS, "part def"),
        element(CONTROLLER, "part def"),
        element(f"{CONTROLLER}::webRequests", "port"),
        element(f"{CONTROLLER}::roster", "part"),
        element(f"{CONTROLLER}::showVets", "perform"),
        element(f"{CONTROLLER}::showVets::webRequests", "port"),
        element(CARE, "part def"),
        element(f"{CARE}::webRequests", "port"),
        element(f"{CARE}::controller", "part"),
    ),
    libraries=frozenset(),
    references=(
        (f"{SHOW}::webRequests", WEB),
        (f"{CONTROLLER}::roster", VETS),
        (f"{CONTROLLER}::showVets", SHOW),
        (f"{CONTROLLER}::webRequests", WEB),
        (f"{CARE}::controller", CONTROLLER),
        (f"{CARE}::webRequests", WEB),
    ),
    ports=(
        PortTyping(f"{SHOW}::webRequests", WEB, False),
        PortTyping(f"{CONTROLLER}::webRequests", WEB, False),
        PortTyping(f"{CARE}::webRequests", WEB, False),
    ),
    binds=(Bind(CARE, FILE, (f"{CONTROLLER}::webRequests", f"{CARE}::webRequests")),),
    performs=(
        Perform(
            CONTROLLER,
            f"{CONTROLLER}::showVets",
            SHOW,
            (("webRequests", f"{CONTROLLER}::webRequests"),),
        ),
    ),
    directed=(
        DirectedFeature(SHOW, "webRequests", "in", "port", WEB),
        DirectedFeature(WEB, "listing", "out", "item", "VeterinaryCare::VetListing"),
        DirectedFeature(WEB, "pageRequest", "in", "item", "VeterinaryCare::VetPageRequest"),
    ),
    steps=(
        Step(
            SHOW,
            "answer",
            "send",
            f"{SHOW}::webRequests",
            None,
            None,
            "new VeterinaryCare::VetListing",
        ),
        Step(
            SHOW,
            "takePage",
            "accept",
            f"{SHOW}::webRequests",
            "VeterinaryCare::VetPageRequest",
            "pageRequest",
        ),
    ),
    successions=(
        Succession(SHOW, "answer", "takePage", False),
        Succession(SHOW, "start", "takePage", False),
        Succession(SHOW, "takePage", "answer", False),
    ),
)


def test_the_controller_performing_the_request_that_arrives_at_it_passes_the_checks() -> None:
    assert perform_problems(FACTS) == []
    assert step_problems(FACTS) == []


def test_the_controller_whose_roster_performs_nothing_is_written_from_its_own_actions() -> None:
    # rulings R40, executable support: its own actions are a module of their own
    assert unwritten(CONTROLLER, FACTS) == ()
    assert generates_nothing(CONTROLLER, FACTS) == ()
    paths = sorted(f.path for f in generated_files(CONTROLLER, FACTS, (), {}))
    assert paths == [
        "PetClinic/VeterinaryCare/VetControllerOwn.tla",
        "PetClinic/VeterinaryCare/VetControllerOwnFill.tla",
        "PetClinic/VeterinaryCare/VetControllerOwnState.tla",
    ]


def test_no_composition_above_the_controller_leaves_its_action_out() -> None:
    assert left_out(CARE, FACTS) == ()
    assert left_out(CONTROLLER, FACTS) == ()
    assert not_specified(CARE, FACTS) == ()
