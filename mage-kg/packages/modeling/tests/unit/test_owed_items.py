"""Pure pre-TLC owed_items projection, staging, status tagging, cursor expiry, and witnesses."""

import json

from mage_core.runfiles import MAX_EXAMPLES, RelationExample
from mage_core.sysml import ModelElement, ModelFacts, NotConnected, SysmlDocument
from mage_modeling.problems import Problem
from mage_modeling.specs.opened import open_statements

from mage_modeling.owed_items import (  # isort: skip
    OwedItem,
    OwedItemsPage,
    build_owed_items,
    checkout_digest,
    render_owed_items,
)

BOOKSHOP = "Bookshop"
BOOKSHOP_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_PATH = "Bookshop/Payments"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"
CHECKOUT_FILE = "Bookshop/Payments/Checkout.sysml"
FILL_FILE = "Bookshop/Payments/PaymentsFill.tla"

DOC_PAYMENTS = SysmlDocument(
    PAYMENTS_FILE,
    "package Payments {\n"
    "    part def Payments {\n"
    "        doc /* Takes payments. */\n"
    '        @Mage::Realization { path = "services/payments/**"; }\n'
    "    }\n"
    "}\n",
)
DOC_BILLING = SysmlDocument(
    BILLING_FILE,
    "package Billing {\n"
    "    part def Billing {\n"
    "        doc /* Bills orders. */\n"
    '        @Mage::Realization { path = "services/billing.py"; }\n'
    "    }\n"
    "}\n",
)
DOC_GATEWAY = SysmlDocument(
    GATEWAY_FILE,
    "package Gateway {\n"
    "    part def Gateway {\n"
    "        doc /* Calls provider. */\n"
    '        @Mage::Realization { path = "services/payments/gateway.py"; }\n'
    "    }\n"
    "}\n",
)
DOC_CHECKOUT = SysmlDocument(
    CHECKOUT_FILE,
    "package Checkout {\n"
    "    part def Checkout {\n"
    "        doc /* Checks out orders. */\n"
    '        @Mage::Realization { path = "services/payments/checkout.py"; }\n'
    "    }\n"
    "}\n",
)

FACTS = ModelFacts(
    elements=(
        ModelElement("Payments", "package", PAYMENTS_FILE, None, None, (), ()),
        ModelElement(
            "Payments::Payments",
            "part def",
            PAYMENTS_FILE,
            "Takes payments.",
            None,
            ("services/payments/**",),
            (),
        ),
        ModelElement("Billing", "package", BILLING_FILE, None, None, (), ()),
        ModelElement(
            "Billing::Billing",
            "part def",
            BILLING_FILE,
            "Bills orders.",
            None,
            ("services/billing.py",),
            (),
        ),
        ModelElement("Gateway", "package", GATEWAY_FILE, None, None, (), ()),
        ModelElement(
            "Gateway::Gateway",
            "part def",
            GATEWAY_FILE,
            "Calls provider.",
            None,
            ("services/payments/gateway.py",),
            (),
        ),
        ModelElement("Checkout", "package", CHECKOUT_FILE, None, None, (), ()),
        ModelElement(
            "Checkout::Checkout",
            "part def",
            CHECKOUT_FILE,
            "Checks out orders.",
            None,
            ("services/payments/checkout.py",),
            (),
        ),
    ),
    libraries=frozenset(),
)

PAYMENTS_WRITABLE = (f"/{PAYMENTS_FILE}",)
CHECKOUT_DOCS = (DOC_PAYMENTS, DOC_BILLING, DOC_GATEWAY, DOC_CHECKOUT)


def test_build_owed_items_matches_gate_split_and_sets_aside_foreign_problems() -> None:
    mine = Problem("doc-missing", "Payments::Payments", "Payments::Payments has no doc.")
    theirs = Problem("doc-missing", "Billing::Billing", "Billing::Billing has no doc.")
    no_file = Problem("not-covered", "services/other.py", "Not covered.")

    page = build_owed_items(
        (mine, theirs, no_file),
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
    )

    assert isinstance(page, OwedItemsPage)
    assert page.status == "ok"
    assert page.computed_without == ("tlc",)
    assert page.total_count == 2
    assert [(i.code, i.where, i.status) for i in page.items] == [
        ("doc-missing", "Payments::Payments", "owed"),
        ("not-covered", "services/other.py", "owed"),
    ]


def test_unreadable_checkout_never_returns_zero_items_when_facts_is_none() -> None:
    foreign_syntax = Problem("invalid", f"{BILLING_FILE}:2", "syntax error in another file")

    page = build_owed_items(
        (foreign_syntax,),
        facts=None,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
    )

    assert page.status == "unreadable_checkout"
    assert page.total_count >= 1
    assert len(page.items) >= 1
    assert page.items[0].code == "invalid"
    assert page.items[0].status == "owed"

    empty_fallback = build_owed_items(
        (),
        facts=None,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
    )
    assert empty_fallback.status == "unreadable_checkout"
    assert empty_fallback.total_count == 1
    assert len(empty_fallback.items) == 1


def test_build_owed_items_tags_pending_result_open_and_owed_distinctly() -> None:
    mine = Problem("doc-missing", "Payments::Payments", "Missing doc.")
    in_piece = Problem("doc-missing", "Gateway::Gateway", "Piece missing doc.")
    open_problem = Problem("spec-tie-missing", FILL_FILE, "step foo has no @code tie")
    fill_base = SysmlDocument(
        FILL_FILE,
        "---- MODULE PaymentsFill ----\nEXTENDS PaymentsState\nagentVars == <<>>\n====\n",
    )
    opened = open_statements((open_problem,), (fill_base,))
    assert opened is not None
    fill_with_open = opened[0]

    page = build_owed_items(
        (mine, in_piece),
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=(*CHECKOUT_DOCS, fill_with_open),
        generates=True,
        has_again=True,
        refusal_sentences=("Your crossing definition is wrong.",),
    )

    assert [(i.code, i.where, i.status) for i in page.items] == [
        ("doc-missing", "Payments::Payments", "owed"),
        ("doc-missing", "Gateway::Gateway", "pending_result"),
        ("result-refusal", PAYMENTS_PATH, "pending_result"),
        ("spec-tie-missing", FILL_FILE, "open"),
    ]


def test_build_owed_items_respects_opened_staging_while_spec_blocking_exists() -> None:
    blocking = Problem("spec-invalid", f"{FILL_FILE}:3", "Parse error")
    openable = Problem("spec-tie-missing", f"{FILL_FILE}:4", "Missing @code tie")
    non_spec = Problem("doc-missing", "Payments::Payments", "Missing doc.")

    page = build_owed_items(
        (blocking, openable, non_spec),
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=CHECKOUT_DOCS,
        generates=True,
    )

    assert [(i.code, i.status) for i in page.items] == [
        ("spec-invalid", "owed"),
        ("doc-missing", "owed"),
    ]
    assert page.held_back_count == 1
    assert page.held_back_codes == ("spec-tie-missing",)


def test_build_owed_items_preserves_open_json_records_for_current_part_only() -> None:
    own_record = SysmlDocument(
        f"{PAYMENTS_PATH}.behavior.after.0.open.json",
        '{"stage": "behavior", "open": ['
        '{"code": "exit-unanswered", "where": "Payments::Pay", "message": "Unhandled raise."}'
        "]}\n",
    )
    other_record = SysmlDocument(
        "Bookshop/Billing.behavior.after.0.open.json",
        '{"stage": "behavior", "open": ['
        '{"code": "exit-unanswered", "where": "Billing::Bill", "message": "Other part."}'
        "]}\n",
    )

    page = build_owed_items(
        (),
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
        record_files=(own_record, other_record),
    )

    assert [(i.code, i.where, i.status) for i in page.items] == [
        ("exit-unanswered", "Payments::Pay", "open"),
    ]


def test_build_owed_items_category_filter_pagination_and_cursor_expiry_on_checkout_edit() -> None:
    problems = (
        Problem("id-removed", "id_1", "Removed id."),
        Problem("identifier-reserved", "Payments::Payments", "Reserved identifier."),
        Problem("spec-tie-missing", f"{FILL_FILE}:1", "Missing tie."),
        Problem("spec-property-untied", f"{FILL_FILE}:2", "Untied property."),
    )

    spec_page = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=CHECKOUT_DOCS,
        category="spec",
        limit=1,
    )
    assert spec_page.total_count == 2
    assert spec_page.omitted_count == 1
    assert spec_page.next_cursor is not None
    assert [i.code for i in spec_page.items] == ["spec-tie-missing"]

    page2 = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=CHECKOUT_DOCS,
        category="spec",
        limit=1,
        cursor=spec_page.next_cursor,
    )
    assert page2.status == "ok"
    assert page2.omitted_count == 0
    assert page2.next_cursor is None
    assert [i.code for i in page2.items] == ["spec-property-untied"]

    id_page = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=CHECKOUT_DOCS,
        category="id",
    )
    assert [i.code for i in id_page.items] == ["id-removed"]

    edited_checkout = (
        SysmlDocument(PAYMENTS_FILE, DOC_PAYMENTS.text + "\n// edited\n"),
        DOC_BILLING,
        DOC_GATEWAY,
        DOC_CHECKOUT,
    )
    expired = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=edited_checkout,
        category="spec",
        limit=1,
        cursor=spec_page.next_cursor,
    )
    assert expired.status == "cursor_expired"
    assert expired.items == ()
    assert expired.checkout_digest == checkout_digest(edited_checkout)
    assert expired.checkout_digest != spec_page.checkout_digest


def test_build_owed_items_paginates_witness_examples_past_max_examples_per_duty() -> None:
    relations = tuple(
        RelationExample(
            "services/payments/checkout.py",
            f"pay_{n:02d}()",
            "calls",
            "services/payments/gateway.py",
            f"charge_{n:02d}()",
        )
        for n in range(1, 9)
    )
    untied = Problem(
        "relation-untied",
        "Payments::Payments",
        "Unparsed custom message without regex-matching prose.",
        witness_key=("pair", "Checkout::Checkout", "Gateway::Gateway"),
    )
    code = frozenset({"services/payments/checkout.py", "services/payments/gateway.py"})

    first = build_owed_items(
        (untied,),
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
        frozen_code=code,
        graph_relations=relations,
        example_offset=0,
        example_limit=MAX_EXAMPLES,
    )
    second = build_owed_items(
        (untied,),
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
        frozen_code=code,
        graph_relations=relations,
        example_offset=MAX_EXAMPLES,
        example_limit=MAX_EXAMPLES,
    )

    assert first.total_count == 1
    assert isinstance(first.items[0], OwedItem)
    assert len(first.items[0].examples) == MAX_EXAMPLES == 5
    assert first.items[0].examples_total == 8
    assert first.items[0].examples_omitted == 3
    assert first.items[0].examples_next_offset == 5

    assert second.total_count == 1
    assert len(second.items[0].examples) == 3
    assert second.items[0].examples_total == 8
    assert second.items[0].examples_omitted == 0
    assert second.items[0].examples_next_offset is None
    assert (*first.items[0].examples, *second.items[0].examples) == relations


def test_build_owed_items_paginates_crossing_and_separation_witnesses_past_max_examples() -> None:
    crossing_rels = tuple(
        RelationExample(
            "services/payments/checkout.py",
            f"pay_{n:02d}()",
            "calls",
            "services/billing.py",
            f"bill_{n:02d}()",
        )
        for n in range(1, 8)
    )
    inward_no_part_rels = tuple(
        RelationExample(
            "scripts/cli.py",
            f"cli_{n:02d}()",
            "calls",
            "services/payments/checkout.py",
            f"pay_{n:02d}()",
        )
        for n in range(1, 7)
    )
    sep_rels = tuple(
        RelationExample(
            "services/payments/checkout.py",
            f"chk_{n:02d}()",
            "calls",
            "services/payments/gateway.py",
            f"gw_{n:02d}()",
        )
        for n in range(1, 8)
    )
    facts_with_bookshop = ModelFacts(
        elements=(
            *FACTS.elements,
            ModelElement("Bookshop", "package", BOOKSHOP_FILE, None, None, (), ()),
            ModelElement(
                "Bookshop::Bookshop",
                "part def",
                BOOKSHOP_FILE,
                "Root.",
                None,
                (),
                (),
            ),
        ),
        libraries=frozenset(),
    )
    docs = (
        SysmlDocument(
            BOOKSHOP_FILE,
            "package Bookshop {\n    part def Bookshop {\n        doc /* Root. */\n"
            "        part billing : Billing::Billing;\n"
            "        part payments : Payments::Payments;\n"
            "    }\n}\n",
        ),
        *CHECKOUT_DOCS,
    )
    outward_problem = Problem(
        "crossing-unanswered",
        "Payments::Payments",
        "Unparsed outward crossing message.",
        witness_key=("crossing", "Payments::Payments", "Billing::Billing", "out"),
    )
    inward_problem = Problem(
        "crossing-unanswered",
        "Payments::Payments",
        "Unparsed inward crossing message.",
        witness_key=("crossing", "Payments::Payments", "code in no part", "in"),
    )
    sep_problem = Problem(
        "separation-unstated",
        "Payments::Payments",
        "Unparsed separation message.",
        witness_key=("pair", "Checkout::Checkout", "Gateway::Gateway"),
    )
    code = frozenset(
        {
            "services/payments/checkout.py",
            "services/payments/gateway.py",
            "services/billing.py",
            "scripts/cli.py",
        }
    )

    page = build_owed_items(
        (outward_problem, inward_problem, sep_problem),
        facts=facts_with_bookshop,
        documents=docs,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=docs,
        frozen_code=code,
        graph_relations=(*crossing_rels, *inward_no_part_rels, *sep_rels),
        example_offset=MAX_EXAMPLES,
        example_limit=MAX_EXAMPLES,
    )

    assert len(page.items) == 3
    assert page.items[0].examples == crossing_rels[MAX_EXAMPLES:]
    assert page.items[0].examples_total == 7
    assert page.items[1].examples == inward_no_part_rels[MAX_EXAMPLES:]
    assert page.items[1].examples_total == 6
    assert page.items[2].examples == sep_rels[MAX_EXAMPLES:]
    assert page.items[2].examples_total == 7


def test_build_owed_items_tags_wait_unnamed_and_repeats_only_when_has_again() -> None:
    facts_with_wait = ModelFacts(
        elements=FACTS.elements,
        libraries=frozenset(),
        not_connected=(
            NotConnected("Payments::Payments", "Checkout", "Gateway", "waits for Gateway"),
        ),
    )
    repeat = Problem(
        "invalid",
        f"{GATEWAY_FILE}:1",
        "repeated name",
        also=PAYMENTS_FILE,
    )

    with_again = build_owed_items(
        (repeat,),
        facts=facts_with_wait,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
        has_again=True,
    )
    assert [(i.code, i.where, i.status) for i in with_again.items] == [
        ("invalid", f"{GATEWAY_FILE}:1", "pending_result"),
        ("wait-unnamed", "Payments::Payments", "pending_result"),
    ]

    without_again = build_owed_items(
        (repeat,),
        facts=facts_with_wait,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=PAYMENTS_WRITABLE,
        checkout_files=CHECKOUT_DOCS,
        has_again=False,
    )
    assert without_again.items == ()
    assert without_again.total_count == 0


def test_checkout_digest_changes_on_tla_and_cfg_edits_and_expires_cursor() -> None:
    tla_doc = SysmlDocument(FILL_FILE, "---- MODULE PaymentsFill ----\n====\n")
    cfg_doc = SysmlDocument("Bookshop/Payments/Payments.cfg", "SPECIFICATION Spec\n")
    base_files = (*CHECKOUT_DOCS, tla_doc, cfg_doc)
    problems = (
        Problem("spec-tie-missing", f"{FILL_FILE}:1", "Missing tie 1."),
        Problem("spec-tie-missing", f"{FILL_FILE}:2", "Missing tie 2."),
    )

    page1 = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=base_files,
        limit=1,
    )
    assert page1.next_cursor is not None

    edited_tla = (
        *CHECKOUT_DOCS,
        SysmlDocument(FILL_FILE, tla_doc.text + "\n\\* comment\n"),
        cfg_doc,
    )
    expired_tla = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=edited_tla,
        limit=1,
        cursor=page1.next_cursor,
    )
    assert expired_tla.status == "cursor_expired"

    edited_cfg = (
        *CHECKOUT_DOCS,
        tla_doc,
        SysmlDocument(cfg_doc.path, cfg_doc.text + "CHECK_DEADLOCK FALSE\n"),
    )
    expired_cfg = build_owed_items(
        problems,
        facts=FACTS,
        documents=CHECKOUT_DOCS,
        part_path=PAYMENTS_PATH,
        writable=(f"/{PAYMENTS_FILE}", f"/{FILL_FILE}"),
        checkout_files=edited_cfg,
        limit=1,
        cursor=page1.next_cursor,
    )
    assert expired_cfg.status == "cursor_expired"


def test_render_owed_items_emits_deterministic_json_preserving_all_page_and_item_fields() -> None:
    rel = RelationExample(
        "services/payments/checkout.py",
        "pay_01()",
        "calls",
        "services/payments/gateway.py",
        "charge_01()",
        "function",
    )
    page = OwedItemsPage(
        status="ok",
        items=(
            OwedItem(
                code="relation-untied",
                where="Payments::Payments",
                message="Checkout and Gateway are related.",
                category="relation",
                status="owed",
                also="Bookshop/Payments.sysml",
                examples=(rel,),
                examples_total=3,
                examples_omitted=2,
                examples_next_offset=1,
            ),
        ),
        total_count=2,
        omitted_count=1,
        next_cursor="oi1.abc",
        checkout_digest="deadbeef",
        computed_without=("tlc",),
        held_back_count=1,
        held_back_codes=("spec-tie-missing",),
    )

    first = render_owed_items(page)
    second = render_owed_items(page)

    assert first == second
    parsed = json.loads(first)
    assert parsed == {
        "status": "ok",
        "computed_without": ["tlc"],
        "total_count": 2,
        "omitted_count": 1,
        "next_cursor": "oi1.abc",
        "checkout_digest": "deadbeef",
        "held_back_count": 1,
        "held_back_codes": ["spec-tie-missing"],
        "items": [
            {
                "code": "relation-untied",
                "where": "Payments::Payments",
                "message": "Checkout and Gateway are related.",
                "category": "relation",
                "status": "owed",
                "also": "Bookshop/Payments.sysml",
                "examples": [
                    {
                        "source_file": "services/payments/checkout.py",
                        "source": "pay_01()",
                        "relation": "calls",
                        "target_file": "services/payments/gateway.py",
                        "target": "charge_01()",
                        "target_kind": "function",
                        "confidence": None,
                        "confidence_score": None,
                        "source_location": None,
                    }
                ],
                "examples_total": 3,
                "examples_omitted": 2,
                "examples_next_offset": 1,
            }
        ],
    }
