"""The ways in of a part's code and their AST exits (`mage_modeling.specs.exits`)."""

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeExit
from mage_modeling.evidence import render_exits
from mage_modeling.specs.exits import way_in_exits

PETS_FILE = "src/main/java/org/springframework/samples/petclinic/owner/PetController.java"
PETS_TEXT = "// PetController\n"

CREATE_EXITS = (
    NodeExit(121, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
    NodeExit(128, "catch", "catch (DataIntegrityViolationException ex) {"),
    NodeExit(130, "throw", "throw ex;"),
    NodeExit(133, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
    NodeExit(136, "return", 'return "redirect:/owners/{ownerId}";'),
)
INIT_EXITS = (NodeExit(141, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),)
UPDATE_EXITS = (
    NodeExit(164, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
    NodeExit(170, "catch", "catch (DataIntegrityViolationException ex) {"),
    NodeExit(172, "throw", "throw ex;"),
    NodeExit(175, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
    NodeExit(178, "return", 'return "redirect:/owners/{ownerId}";'),
)
DETAILS_EXITS = (NodeExit(199, "end", "this.owners.saveAndFlush(owner);"),)
DUPLICATE_EXITS = (
    NodeExit(
        204,
        "return",
        'return message != null && message.toLowerCase().contains("unique_owner_pet_name");',
    ),
)


def node(
    id_: str,
    label: str,
    line: int | None,
    *,
    file: str = PETS_FILE,
    end_line: int | None = None,
    exits: tuple[NodeExit, ...] = (),
) -> GraphNode:
    kind = "file" if line is None else "function"
    return GraphNode(id_, label, kind, "java", file, line, end_line=end_line, exits=exits)


GRAPH = CodeGraph(
    (
        node("pets", "PetController.java", None),
        node("create", ".processCreationForm()", 108, end_line=137, exits=CREATE_EXITS),
        node("initEdit", ".initUpdateForm()", 140, end_line=142, exits=INIT_EXITS),
        node("update", ".processUpdateForm()", 145, end_line=179, exits=UPDATE_EXITS),
        node("details", ".updatePetDetails()", 186, end_line=200, exits=DETAILS_EXITS),
        node(
            "duplicate", ".isDuplicatePetNameViolation()", 202, end_line=205, exits=DUPLICATE_EXITS
        ),
        GraphNode("web", "OwnerController", "class", "java", "web/Other.java", 1, end_line=10),
    ),
    (
        GraphRelation("pets", "create", "contains"),
        GraphRelation("update", "details", "calls"),
        GraphRelation("create", "duplicate", "calls"),
        GraphRelation("update", "duplicate", "calls"),
        GraphRelation("web", "initEdit", "calls"),
    ),
)


def test_the_ways_in_are_the_functions_called_from_outside_or_by_nothing_with_their_exits() -> None:
    found = way_in_exits(GRAPH, frozenset({PETS_FILE}), {PETS_FILE: PETS_TEXT})

    assert [(f.symbol, f.line) for f in found] == [
        ("processCreationForm", 108),
        ("initUpdateForm", 140),
        ("processUpdateForm", 145),
    ]
    assert [(e.line, e.kind) for e in found[0].exits] == [
        (121, "return"),
        (128, "catch"),
        (130, "throw"),
        (133, "return"),
        (136, "return"),
    ]


def test_a_file_with_no_text_gives_no_exits() -> None:
    assert way_in_exits(GRAPH, frozenset({PETS_FILE}), {}) == ()


def test_way_in_exits_reads_graph_exits_when_texts_omitted() -> None:
    found = way_in_exits(GRAPH, frozenset({PETS_FILE}))
    assert [f.symbol for f in found] == [
        "processCreationForm",
        "initUpdateForm",
        "processUpdateForm",
    ]


def test_the_evidence_lists_each_way_in_with_more_than_one_exit_and_counts_the_rest() -> None:
    found = way_in_exits(GRAPH, frozenset({PETS_FILE}), {PETS_FILE: PETS_TEXT})

    text = render_exits(found)

    assert text.startswith(
        "Each way into your part's code (a function another part calls, or that nothing in the "
        "graph calls), with every line where it leaves: a return, a throw, a catch, or its end. "
        "Each is a path the code can take, which the model answers or states as not modelled.\n"
        f"- `{PETS_FILE}` `processCreationForm` (line 108):\n"
        "  - line 121, return: `return VIEWS_PETS_CREATE_OR_UPDATE_FORM;`\n"
        "  - line 128, catch: `catch (DataIntegrityViolationException ex) {` (a catch: never "
        "owed)\n"
        "  - line 130, throw: `throw ex;`\n"
    )
    assert f"- `{PETS_FILE}` `processUpdateForm` (line 145):\n" in text
    assert "`initUpdateForm`" not in text
    assert text.endswith("1 more way in has one exit only, and is not listed.")


def test_the_evidence_marks_each_exit_the_behavior_answers_and_each_catch_as_never_owed() -> None:
    """`mtk-dq6.55`: what the specification still owes is the rest."""
    found = way_in_exits(GRAPH, frozenset({PETS_FILE}), {PETS_FILE: PETS_TEXT})

    text = render_exits(found, answered=frozenset({(PETS_FILE, "processCreationForm", 121)}))

    assert (
        "  - line 121, return: `return VIEWS_PETS_CREATE_OR_UPDATE_FORM;` (answered by the "
        "behavior)\n"
        "  - line 128, catch: `catch (DataIntegrityViolationException ex) {` (a catch: never "
        "owed)\n"
        "  - line 130, throw: `throw ex;`\n"
    ) in text


def test_the_evidence_says_when_the_part_has_no_way_in_with_its_exits() -> None:
    assert render_exits(()) == (
        "The code graph shows no way into your part's code whose exits can be read."
    )


# --- a constructor is a way in only when another part is shown calling it -----------------------

VAULT_FILE = "src/main/java/org/example/vault/Vault.java"
SHELF_FILE = "shelves/shelf.py"
CONSTRUCTED = CodeGraph(
    (
        GraphNode("vault_file", "Vault.java", "file", "java", VAULT_FILE, None),
        GraphNode("vault", "Vault", "class", "java", VAULT_FILE, 3, end_line=17),
        GraphNode(
            "vault_new",
            ".Vault()",
            "function",
            "java",
            VAULT_FILE,
            5,
            end_line=10,
            exits=(
                NodeExit(7, "throw", 'throw new IllegalArgumentException("size");'),
                NodeExit(9, "end", "this.size = size;"),
            ),
        ),
        GraphNode(
            "vault_open",
            ".open()",
            "function",
            "java",
            VAULT_FILE,
            12,
            end_line=16,
            exits=(
                NodeExit(14, "throw", 'throw new IllegalStateException("locked");'),
                NodeExit(16, "return", "return this.size;"),
            ),
        ),
        GraphNode("shelf_file", "shelf.py", "file", "python", SHELF_FILE, None),
        GraphNode("shelf", "Shelf", "class", "python", SHELF_FILE, 1, end_line=10),
        GraphNode(
            "shelf_new",
            ".__init__()",
            "function",
            "python",
            SHELF_FILE,
            2,
            end_line=5,
            exits=(
                NodeExit(4, "throw", 'raise ValueError("size")'),
                NodeExit(5, "end", "self.size = size"),
            ),
        ),
        GraphNode(
            "shelf_put",
            ".put()",
            "function",
            "python",
            SHELF_FILE,
            7,
            end_line=10,
            exits=(
                NodeExit(9, "throw", 'raise ValueError("full")'),
                NodeExit(10, "end", "self.books.append(book)"),
            ),
        ),
        GraphNode("library", "lend()", "function", "python", "library/lend.py", 1, end_line=2),
    ),
    (
        GraphRelation("vault_file", "vault", "contains"),
        GraphRelation("vault", "vault_new", "method"),
        GraphRelation("vault", "vault_open", "method"),
        GraphRelation("shelf_file", "shelf", "contains"),
        GraphRelation("shelf", "shelf_new", "method"),
        GraphRelation("shelf", "shelf_put", "method"),
    ),
)
TEXTS = {VAULT_FILE: "", SHELF_FILE: ""}


def test_a_constructor_nothing_is_shown_calling_is_no_way_in_though_it_throws() -> None:
    found = way_in_exits(CONSTRUCTED, frozenset(TEXTS), TEXTS)

    assert [(f.path, f.symbol) for f in found] == [
        (SHELF_FILE, "put"),
        (VAULT_FILE, "open"),
    ]


def test_a_constructor_another_part_is_shown_calling_is_a_way_in() -> None:
    called = CodeGraph(
        CONSTRUCTED.nodes, (*CONSTRUCTED.relations, GraphRelation("library", "shelf_new", "calls"))
    )

    found = way_in_exits(called, frozenset(TEXTS), TEXTS)

    assert (SHELF_FILE, "__init__") in [(f.path, f.symbol) for f in found]
    assert (VAULT_FILE, "Vault") not in [(f.path, f.symbol) for f in found]
