"""What code writes of a part's specification in the part's own turn (plan "Taming the turns",
group 4, g4.17): the leaf files of the part and of the pieces it models in place, the composition
once a leaf has been read, the stub only while the agent's file is absent, the cfgs once the
module has been read, and the negations the test and premise cfgs check.

The model is a small shop, built by hand in the shapes the readers give: the system `Shop`
(`Shop.sysml`) has two pieces, `Till`, modelled in place in the system's file, and `Desk`, with a
file of its own (`Shop/Desk.sysml`); each performs one action of one accept and one send. The
readings are `FakeSpecChecker`'s of the files code wrote, as the runner would read them.
"""

from collections.abc import Sequence
from dataclasses import replace

from mage_core.specs import SpecFile, SpecReading
from mage_core.sysml import (
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    Succession,
    SysmlDocument,
)
from mage_core.testing.specs import FakeSpecChecker
from mage_modeling.findings import findings, render_findings
from mage_modeling.specs.checked import spec_parts, unspecified
from mage_modeling.specs.generate import (
    generated_files,
    generates_nothing,
    left_out,
    not_specified,
    specified_here,
    unwritten,
)
from mage_modeling.specs.skeleton import NotFollowed

SHOP_FILE = "Shop.sysml"
DESK_FILE = "Shop/Desk.sysml"
SHOP = "Shop::Shop"
TILL = "Shop::Till"
DESK = "Desk::Desk"
RING = "Shop::Ring"
GREET = "Desk::Greet"


def element(name: str, kind: ElementKind, document: str, *patterns: str) -> ModelElement:
    return ModelElement(name, kind, document, None, None, patterns, ())


def leaf(part: str, action: str, port_def: str, port: str, document: str, item: str) -> ModelFacts:
    """One leaf: a part that performs one action, which takes an item in through its port and
    sends one back."""
    package = part.split("::", 1)[0]
    return ModelFacts(
        elements=(
            element(port_def, "port def", document),
            element(action, "action def", document),
            element(part, "part def", document, f"shop/{part.rsplit('::', 1)[1].lower()}.py"),
            element(f"{part}::{port}", "port", document),
        ),
        libraries=frozenset(),
        ports=(
            PortTyping(f"{action}::{port}", port_def, False),
            PortTyping(f"{part}::{port}", port_def, False),
        ),
        directed=(
            DirectedFeature(port_def, "asked", "in", "item", f"{package}::{item}"),
            DirectedFeature(port_def, "answered", "out", "item", f"{package}::{item}"),
            DirectedFeature(action, port, "in", "port", port_def),
        ),
        performs=(Perform(part, f"{part}::run", action, ((port, f"{part}::{port}"),)),),
        steps=(
            Step(action, "take", "accept", f"{action}::{port}", f"{package}::{item}", "asked"),
            Step(action, "give", "send", f"{action}::{port}", None, sends=f"new {package}::{item}"),
        ),
        successions=(
            Succession(action, "start", "take", False),
            Succession(action, "take", "give", False),
            Succession(action, "give", "take", False),
        ),
    )


def model(*parts: ModelFacts, elements: Sequence[ModelElement] = ()) -> ModelFacts:
    return ModelFacts(
        elements=(*elements, *(e for p in parts for e in p.elements)),
        libraries=frozenset(),
        references=(("Shop::Shop::till", TILL), ("Shop::Shop::desk", DESK)),
        ports=tuple(x for p in parts for x in p.ports),
        directed=tuple(x for p in parts for x in p.directed),
        performs=tuple(x for p in parts for x in p.performs),
        steps=tuple(x for p in parts for x in p.steps),
        successions=tuple(x for p in parts for x in p.successions),
    )


TILL_FACTS = leaf(TILL, RING, "Shop::OrderPort", "orders", SHOP_FILE, "Order")
DESK_FACTS = leaf(DESK, GREET, "Desk::VisitPort", "visits", DESK_FILE, "Visit")
FACTS = model(
    TILL_FACTS,
    DESK_FACTS,
    elements=(
        element("Shop", "package", SHOP_FILE),
        element(SHOP, "part def", SHOP_FILE),
        element("Shop::Shop::till", "part", SHOP_FILE),
        element("Shop::Shop::desk", "part", SHOP_FILE),
        element("Desk", "package", DESK_FILE),
    ),
)


def paths(files: Sequence[SpecFile]) -> list[str]:
    return [f.path for f in files]


def text_of(files: Sequence[SpecFile], path: str) -> str:
    (found,) = [f.text for f in files if f.path == path]
    return found


async def read_all(files: Sequence[SpecFile]) -> dict[str, SpecReading]:
    """What the runner reads of every module among `files`, by module name."""
    checker = FakeSpecChecker()
    modules = [
        f.path.rsplit("/", 1)[-1].removesuffix(".tla") for f in files if f.path.endswith(".tla")
    ]
    return {m: await checker.read(tuple(files), m) for m in modules}


def with_fill(files: Sequence[SpecFile], path: str, text: str) -> tuple[SpecFile, ...]:
    return (*(f for f in files if f.path != path), SysmlDocument(path, text))


# --- what a turn writes --------------------------------------------------------------------------


def test_a_leaf_s_turn_writes_its_state_its_run_module_and_its_stub_in_its_folder() -> None:
    written = generated_files(DESK, FACTS, (), {})
    assert paths(written) == [
        "Shop/Desk/DeskState.tla",
        "Shop/Desk/Desk.tla",
        "Shop/Desk/DeskFill.tla",
    ]


def test_the_stub_is_written_only_while_the_agent_s_file_is_absent() -> None:
    first = generated_files(DESK, FACTS, (), {})
    filled = with_fill(first, "Shop/Desk/DeskFill.tla", text_of(first, "Shop/Desk/DeskFill.tla"))
    again = generated_files(DESK, FACTS, filled, {})
    assert "Shop/Desk/DeskFill.tla" not in paths(again)
    assert paths(again) == ["Shop/Desk/DeskState.tla", "Shop/Desk/Desk.tla"]


def test_the_same_model_and_files_give_the_same_text() -> None:
    assert generated_files(DESK, FACTS, (), {}) == generated_files(DESK, FACTS, (), {})


def test_a_part_specifies_the_pieces_it_models_in_place_and_never_a_piece_with_a_file() -> None:
    assert specified_here(SHOP, FACTS) == (TILL, SHOP)
    assert specified_here(DESK, FACTS) == (DESK,)
    written = generated_files(SHOP, FACTS, (), {})
    assert paths(written) == [
        "Shop/TillState.tla",
        "Shop/Till.tla",
        "Shop/TillFill.tla",
    ]


async def test_the_composition_is_written_once_a_leaf_of_it_has_been_read() -> None:
    desk = generated_files(DESK, FACTS, (), {})
    till = generated_files(SHOP, FACTS, (), {})
    readings = await read_all((*desk, *till))

    written = generated_files(SHOP, FACTS, (*desk, *till), readings)

    assert [p for p in paths(written) if "Till" not in p] == [
        "Shop/ShopSystem.tla",
        "Shop/Shop.tla",
        "Shop/ShopFill.tla",
    ]
    system = text_of(written, "Shop/ShopSystem.tla")
    assert "INSTANCE Desk" in system
    assert "INSTANCE Till" in system


async def test_a_composition_holds_only_the_leaves_whose_modules_were_read() -> None:
    desk = generated_files(DESK, FACTS, (), {})
    readings = await read_all(desk)

    written = generated_files(SHOP, FACTS, desk, readings)

    system = text_of(written, "Shop/ShopSystem.tla")
    assert "INSTANCE Desk" in system
    assert "INSTANCE Till" not in system


# --- the cfgs and the negations ------------------------------------------------------------------

FILL_TAGS = """\
\\* @assumption crowd "Two visitors at once: the desk has one clerk."
\\* @test welcomed tests/test_desk.py test_a_visitor_is_welcomed "assert badge"
Scenario_crowd_GreetInst == {"greet1", "greet2"}
Outcome_welcomed == TRUE
"""


def filled_desk() -> tuple[SpecFile, ...]:
    first = generated_files(DESK, FACTS, (), {})
    stub = text_of(first, "Shop/Desk/DeskFill.tla")
    fill = stub.replace("\n====", f"\n{FILL_TAGS}====")
    return with_fill(first, "Shop/Desk/DeskFill.tla", fill)


def test_no_cfg_is_written_before_the_module_has_been_read() -> None:
    assert not [p for p in paths(generated_files(DESK, FACTS, filled_desk(), {})) if ".cfg" in p]


async def test_the_cfgs_follow_the_agent_s_file_once_the_module_has_been_read() -> None:
    files = filled_desk()
    readings = await read_all(files)

    written = generated_files(DESK, FACTS, files, readings)

    assert [p for p in paths(written) if p.endswith(".cfg")] == [
        "Shop/Desk/Desk.cfg",
        "Shop/Desk/Desk_crowd.cfg",
        "Shop/Desk/Desk_test_welcomed.cfg",
    ]
    crowd = text_of(written, "Shop/Desk/Desk_crowd.cfg")
    assert "GreetInst <- Scenario_crowd_GreetInst" in crowd


def test_the_run_module_defines_the_negation_each_test_cfg_checks() -> None:
    written = generated_files(DESK, FACTS, filled_desk(), {})
    run = text_of(written, "Shop/Desk/Desk.tla")
    assert "NotOutcome_welcomed == vars = vars /\\ ~Outcome_welcomed\n" in run
    assert run.endswith("====\n")
    assert run.index("NotOutcome_welcomed") < run.rindex("====")


def test_the_run_module_has_no_negation_while_the_agent_s_file_names_no_outcome() -> None:
    assert "NotOutcome" not in text_of(generated_files(DESK, FACTS, (), {}), "Shop/Desk/Desk.tla")


async def test_a_composition_states_again_each_tagged_property_of_its_leaves() -> None:
    desk = filled_desk()
    tagged = text_of(desk, "Shop/Desk/DeskFill.tla").replace(
        "\n====",
        "\n\\* @model EveryVisitWelcomed Desk::Greet\n"
        '\\* @unstated EveryVisitWelcomed "No file says it."\n'
        '\\* @says EveryVisitWelcomed "Every visitor is welcomed once."\n'
        "EveryVisitWelcomed == TRUE\n====",
    )
    desk = with_fill(desk, "Shop/Desk/DeskFill.tla", tagged)
    till = generated_files(SHOP, FACTS, (), {})
    readings = await read_all((*desk, *till))

    written = generated_files(SHOP, FACTS, (*desk, *till), readings)

    run = text_of(written, "Shop/Shop.tla")
    assert "Desk_EveryVisitWelcomed == Desk!EveryVisitWelcomed" in run
    assert '\\* @unstated Desk_EveryVisitWelcomed "No file says it."' in run


# --- forms code cannot follow --------------------------------------------------------------------


def test_two_parts_to_specify_with_one_short_name_are_not_specified_and_get_no_files() -> None:
    # the turn's agent writes only its `Fill` files and cannot rename a definition, so this is a
    # reason for a finding (rulings R30, R32), never a problem the turn is sent back for
    twin_file = "Shop/Twin.sysml"
    twin = leaf("Twin::Desk", "Twin::Greet", "Twin::VisitPort", "visits", twin_file, "Visit")
    facts = replace(
        FACTS,
        elements=(*FACTS.elements, *twin.elements),
        ports=(*FACTS.ports, *twin.ports),
        directed=(*FACTS.directed, *twin.directed),
        performs=(*FACTS.performs, *twin.performs),
        steps=(*FACTS.steps, *twin.steps),
        successions=(*FACTS.successions, *twin.successions),
    )

    (reason,) = not_specified(DESK, facts)

    assert reason.where == DESK
    assert "Twin::Desk" in reason.reason
    assert "not specified" in reason.reason
    assert "@nothing" not in reason.reason
    assert generated_files(DESK, facts, (), {}) == ()


def test_a_form_the_skeleton_does_not_follow_is_not_specified_and_gets_no_files() -> None:
    split = Step(GREET, "split", "fork", None, None)
    facts = replace(
        FACTS,
        steps=(*FACTS.steps, split),
        successions=(*FACTS.successions, Succession(GREET, "start", "split", False)),
    )

    (reason,) = not_specified(DESK, facts)

    assert reason.where == DESK  # the definition not specified
    assert reason.reason.startswith(f"{GREET}::split is a fork")
    assert "@nothing" not in reason.reason
    assert generated_files(DESK, facts, (), {}) == ()


BELL = "Shop::Bell"
CHIME = "Shop::Chime"


def with_a_bell(*, forked: bool) -> ModelFacts:
    """The shop with a second leaf modelled in place in the system's file, `Bell`; `forked`: its
    action has a fork, which the skeleton does not follow."""
    bell = leaf(BELL, CHIME, "Shop::RingPort", "rings", SHOP_FILE, "Ring")
    steps = (*bell.steps, Step(CHIME, "split", "fork", None, None)) if forked else bell.steps
    successions = (
        (*bell.successions, Succession(CHIME, "take", "split", False))
        if forked
        else bell.successions
    )
    return replace(
        FACTS,
        elements=(*FACTS.elements, element("Shop::Shop::bell", "part", SHOP_FILE), *bell.elements),
        references=(*FACTS.references, ("Shop::Shop::bell", BELL)),
        ports=(*FACTS.ports, *bell.ports),
        directed=(*FACTS.directed, *bell.directed),
        performs=(*FACTS.performs, *bell.performs),
        steps=(*FACTS.steps, *steps),
        successions=(*FACTS.successions, *successions),
    )


def test_not_specified_is_per_leaf_and_each_composition_that_holds_it() -> None:
    # rulings R30: the leaf that cannot be followed, and the composition it is a piece of, get no
    # files and a reason; the other leaf of the same turn still gets its files
    facts = with_a_bell(forked=True)
    assert specified_here(SHOP, facts) == (BELL, TILL, SHOP)

    reasons = not_specified(SHOP, facts)

    assert [r.where for r in reasons] == [BELL, SHOP]
    assert reasons[0].reason.startswith(f"{CHIME}::split is a fork")
    assert reasons[1].reason.startswith(f"its piece {BELL} is not specified")
    written = paths(generated_files(SHOP, facts, (), {}))
    assert "Shop/Till.tla" in written
    assert "Shop/TillState.tla" in written
    assert not any("Bell" in p for p in written)
    assert not any(p.startswith("Shop/Shop") for p in written)


def test_a_composition_whose_piece_in_a_file_of_its_own_is_not_specified_is_not_either() -> None:
    split = Step(GREET, "split", "fork", None, None)
    facts = replace(
        FACTS,
        steps=(*FACTS.steps, split),
        successions=(*FACTS.successions, Succession(GREET, "take", "split", False)),
    )

    assert [r.where for r in not_specified(DESK, facts)] == [DESK]
    (shop,) = not_specified(SHOP, facts)
    assert (shop.where, shop.reason.startswith(f"its piece {DESK} is not specified")) == (
        SHOP,
        True,
    )
    written = paths(generated_files(SHOP, facts, (), {}))
    assert "Shop/Till.tla" in written
    assert not any(p.startswith("Shop/Shop") for p in written)


def test_a_turn_whose_leaves_are_all_followed_writes_them_all() -> None:
    facts = with_a_bell(forked=False)
    assert not_specified(SHOP, facts) == ()
    written = paths(generated_files(SHOP, facts, (), {}))
    assert {"Shop/Bell.tla", "Shop/Till.tla"} <= set(written)


def test_a_well_formed_part_has_every_form_followed() -> None:
    assert not_specified(DESK, FACTS) == ()
    assert not_specified(SHOP, FACTS) == ()


def test_a_part_that_performs_nothing_and_has_no_pieces_is_specified_nowhere() -> None:
    lonely = replace(
        FACTS, elements=(*FACTS.elements, element("Shop::Sign", "part def", SHOP_FILE))
    )
    assert specified_here("Shop::Sign", lonely) == ()
    assert generated_files("Shop::Sign", lonely, (), {}) == ()
    assert not_specified("Shop::Sign", lonely) == ()


def test_the_leaves_not_specified_are_plain_pairs_of_the_model_for_the_findings() -> None:
    pairs = unspecified(with_a_bell(forked=True))

    assert pairs
    assert all(isinstance(where, str) and "not specified" in reason for where, reason in pairs)
    assert list(pairs) == sorted(pairs)
    assert unspecified(with_a_bell(forked=False)) == ()
    assert unspecified(with_a_bell(forked=True)) == pairs  # recomputed, never stored


def test_the_pairs_reach_the_findings_as_the_leaves_not_specified() -> None:
    facts = with_a_bell(forked=True)

    found = findings(facts, frozenset(), {}, not_specified=unspecified(facts))

    assert [leaf.leaf for leaf in found.not_specified] == [BELL, SHOP]
    assert "Leaves not specified (2):" in render_findings(found)


def test_two_definitions_with_one_short_name_are_not_specified_so_a_module_names_one_part() -> None:
    twin_file = "Shop/Twin.sysml"
    twin = leaf("Twin::Desk", "Twin::Greet", "Twin::VisitPort", "visits", twin_file, "Visit")
    facts = replace(
        FACTS,
        elements=(*FACTS.elements, *twin.elements),
        ports=(*FACTS.ports, *twin.ports),
        directed=(*FACTS.directed, *twin.directed),
        performs=(*FACTS.performs, *twin.performs),
        steps=(*FACTS.steps, *twin.steps),
        successions=(*FACTS.successions, *twin.successions),
    )

    named = {where for where, _ in unspecified(facts)}

    assert {DESK, "Twin::Desk"} <= named  # both are set aside, so neither gets a module
    assert generated_files(DESK, facts, (), {}) == ()
    # and the name `Desk` is never ambiguous for what is specified: a module names one definition
    one = (SysmlDocument("Shop/Desk/DeskFill.tla", ""),)
    assert spec_parts(one, FACTS) == (("Desk::Desk", "Desk", "Shop/Desk/DeskFill.tla"),)


# --- a leaf with nothing to specify (rulings R36) ------------------------------------------------

TILL_FILL = "Shop/TillFill.tla"
DESK_FILL = "Shop/Desk/DeskFill.tla"
NOTHING = '\\* @nothing "The till only rings up what the desk sends it."\n'


def saying(files: Sequence[SpecFile], path: str, line: str) -> tuple[SpecFile, ...]:
    """`files` with the stub at `path` saying `line` after its `EXTENDS`."""
    stub = text_of(files, path)
    head, extends, rest = stub.partition("\nEXTENDS ")
    first, _, tail = rest.partition("\n")
    return with_fill(files, path, f"{head}{extends}{first}\n{line}{tail}")


async def leaves_with(till_line: str, desk_line: str = "") -> tuple[SpecFile, ...]:
    """Both leaves' files as code writes them, with each stub saying its line, read."""
    files = (*generated_files(DESK, FACTS, (), {}), *generated_files(SHOP, FACTS, (), {}))
    files = saying(files, TILL_FILL, till_line)
    return saying(files, DESK_FILL, desk_line) if desk_line else files


async def test_a_composition_leaves_out_a_leaf_whose_fill_says_nothing_with_a_reason() -> None:
    files = await leaves_with(NOTHING)

    written = generated_files(SHOP, FACTS, files, await read_all(files))

    system = text_of(written, "Shop/ShopSystem.tla")
    assert "INSTANCE Desk" in system
    assert "INSTANCE Till" not in system  # its ports are the composition's open environment
    assert "Till_" not in system
    assert not_specified(SHOP, FACTS, fills={f.path: f.text for f in files}) == ()


async def test_a_leaf_that_says_nothing_with_an_empty_reason_is_still_composed() -> None:
    files = await leaves_with('\\* @nothing ""\n')

    written = generated_files(SHOP, FACTS, files, await read_all(files))

    assert "INSTANCE Till" in text_of(written, "Shop/ShopSystem.tla")


async def test_a_composition_none_of_whose_pieces_is_specified_is_not_specified() -> None:
    files = await leaves_with(NOTHING, NOTHING.replace("till", "desk"))
    fills = {f.path: f.text for f in files}

    written = generated_files(SHOP, FACTS, files, await read_all(files))

    assert not any(p.startswith("Shop/Shop") for p in paths(written))
    assert not_specified(SHOP, FACTS, fills=fills) == (
        NotFollowed(SHOP, "none of its pieces is specified"),
    )
    assert not_specified(SHOP, FACTS) == ()  # without the Fills, nothing is known of them


# --- what code writes no module for (rulings R39, point 3) ---------------------------------------


def forked(facts: ModelFacts, action: str) -> ModelFacts:
    """`facts` with a fork in `action`, which the skeleton does not follow."""
    return replace(
        facts,
        steps=(*facts.steps, Step(action, "split", "fork", None, None)),
        successions=(*facts.successions, Succession(action, "take", "split", False)),
    )


def test_a_definition_code_writes_a_module_for_has_no_reason_to_be_unwritten() -> None:
    assert unwritten(DESK, FACTS) == ()
    assert unwritten(TILL, FACTS) == ()
    assert unwritten(SHOP, FACTS) == ()  # a composition of leaves that perform


def test_a_definition_code_does_not_follow_is_unwritten_with_the_generators_reason() -> None:
    facts = forked(FACTS, GREET)

    (desk,) = unwritten(DESK, facts)
    (shop,) = unwritten(SHOP, facts)

    assert desk.where == DESK
    assert desk.reason.startswith(f"{GREET}::split is a fork")
    assert shop.where == SHOP
    assert shop.reason.startswith(f"its piece {DESK} is not specified")
    assert unwritten(TILL, facts) == ()  # the other leaf is still written


def test_a_part_with_nothing_to_specify_is_unwritten_with_why() -> None:
    lonely = replace(
        FACTS, elements=(*FACTS.elements, element("Shop::Sign", "part def", SHOP_FILE))
    )
    assert unwritten("Shop::Sign", lonely) == (
        NotFollowed("Shop::Sign", "it performs no action and has no pieces"),
    )
    assert unwritten(SHOP, replace(FACTS, performs=())) == (
        NotFollowed(SHOP, "none of its pieces performs an action"),
    )
    assert unwritten("Shop::Nowhere", FACTS) == (
        NotFollowed("Shop::Nowhere", "it is no part definition of the model"),
    )


async def test_a_composition_none_of_whose_pieces_is_specified_is_unwritten() -> None:
    files = await leaves_with(NOTHING, NOTHING.replace("till", "desk"))

    (shop,) = unwritten(SHOP, FACTS, fills={f.path: f.text for f in files})

    assert shop == NotFollowed(SHOP, "none of its pieces is specified")


def test_a_turn_generates_nothing_only_when_every_definition_it_holds_is_unwritten() -> None:
    assert generates_nothing(SHOP, FACTS) == ()
    assert generates_nothing(SHOP, forked(FACTS, GREET)) == ()  # Till is still written
    both = forked(forked(FACTS, GREET), RING)

    reasons = generates_nothing(SHOP, both)

    assert [r.where for r in reasons] == [TILL, SHOP, SHOP]  # Shop: each piece it holds
    assert reasons[0].reason.startswith(f"{RING}::split is a fork")
    assert [r.where for r in generates_nothing(DESK, both)] == [DESK]


def test_a_turn_whose_part_has_nothing_to_specify_generates_nothing() -> None:
    lonely = replace(
        FACTS, elements=(*FACTS.elements, element("Shop::Sign", "part def", SHOP_FILE))
    )
    assert generates_nothing("Shop::Sign", lonely) == (
        NotFollowed("Shop::Sign", "it performs no action and has no pieces"),
    )


# A part with pieces that performs an action itself (rulings R40): its own actions are a module
# of their own (`<N>Own`), written as a leaf's is, and one more instance in its composition

OPEN = "Shop::Open"
OWN_FILES = ["Shop/ShopOwn.tla", "Shop/ShopOwnFill.tla", "Shop/ShopOwnState.tla"]


def with_the_shop_opening(facts: ModelFacts = FACTS) -> ModelFacts:
    """`facts` with the Shop, a part with pieces, performing `Open` itself at its own `door`."""
    own = leaf(SHOP, OPEN, "Shop::DoorPort", "door", SHOP_FILE, "Visitor")
    return replace(
        facts,
        elements=(*facts.elements, *(e for e in own.elements if e.qualified_name != SHOP)),
        ports=(*facts.ports, *own.ports),
        directed=(*facts.directed, *own.directed),
        performs=(*facts.performs, *own.performs),
        steps=(*facts.steps, *own.steps),
        successions=(*facts.successions, *own.successions),
    )


def opening_forked(facts: ModelFacts) -> ModelFacts:
    return replace(facts, steps=(*facts.steps, Step(OPEN, "together", "fork", None, None)))


def test_a_part_with_pieces_that_performs_writes_its_own_module_beside_its_composition() -> None:
    facts = with_the_shop_opening()

    assert (
        sorted(p for p in paths(generated_files(SHOP, facts, (), {})) if "ShopOwn" in p)
        == OWN_FILES
    )
    assert not_specified(SHOP, facts) == ()
    assert left_out(SHOP, facts) == ()
    assert unwritten(SHOP, facts) == ()


def test_the_leaves_under_a_part_that_performs_are_specified_as_before() -> None:
    facts = with_the_shop_opening()

    assert not_specified(DESK, facts) == ()
    assert left_out(DESK, facts) == ()
    assert paths(generated_files(DESK, facts, (), {})) == paths(
        generated_files(DESK, FACTS, (), {})
    )


def test_own_actions_of_a_form_not_followed_are_left_out_of_the_composition_with_why() -> None:
    facts = opening_forked(with_the_shop_opening())

    (found,) = left_out(SHOP, facts)

    assert found.where == SHOP
    assert found.reason.startswith(
        f"{SHOP}'s own actions ({OPEN}) are not specified: {OPEN}::together is a fork"
    )
    assert "ShopOwn" not in " ".join(paths(generated_files(SHOP, facts, (), {})))
    assert (SHOP, found.reason) in unspecified(facts)


def test_a_part_with_pieces_none_of_which_performs_is_written_from_its_own_actions() -> None:
    lone = model(
        elements=(
            element("Shop", "package", SHOP_FILE),
            element(SHOP, "part def", SHOP_FILE),
            element("Shop::Shop::till", "part", SHOP_FILE),
            element(TILL, "part def", SHOP_FILE),
        ),
    )
    facts = with_the_shop_opening(lone)

    assert unwritten(SHOP, facts) == ()
    assert generates_nothing(SHOP, facts) == ()
    assert (
        sorted(p for p in paths(generated_files(SHOP, facts, (), {})) if "ShopOwn" in p)
        == OWN_FILES
    )


def test_a_part_with_pieces_none_of_which_performs_and_whose_own_actions_are_not_followed() -> None:
    lone = model(
        elements=(
            element("Shop", "package", SHOP_FILE),
            element(SHOP, "part def", SHOP_FILE),
            element("Shop::Shop::till", "part", SHOP_FILE),
            element(TILL, "part def", SHOP_FILE),
        ),
    )
    facts = opening_forked(with_the_shop_opening(lone))

    reasons = [r.reason for r in unwritten(SHOP, facts)]

    assert reasons[0] == "none of its pieces performs an action"
    assert reasons[1].startswith(f"{SHOP}'s own actions ({OPEN}) are not specified")
    assert generates_nothing(SHOP, facts) == unwritten(SHOP, facts)
