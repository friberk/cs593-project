"""The rules over pieces (`mage_modeling.pieces`): a piece file a turn creates holds only its
package and its part definition, and every piece has a usage in its parent's definition."""

from collections.abc import Mapping, Sequence

from mage_core.sysml import ModelFacts, SysmlDocument
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.pieces import piece_problems

SYSTEM_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"
VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"

SYSTEM = """\
package Bookshop {
    part def Bookshop {
        doc /* A bookshop. */
        part billing : Billing::Billing;
        part payments : Payments::Payments;
    }
}

package BookshopContext {
    part def CardProvider {
        doc /* The external card provider. */
    }
}
"""
BILLING = """\
package Billing {
    part def Billing {
        doc /* Issues invoices. */
    }
}
"""
PAYMENTS_AS_CREATED = """\
package Payments {
    part def Payments {
        doc /* Takes payment. */
    }
}
"""
PAYMENTS = """\
package Payments {
    part def Checkout {
        doc /* Charges cards. */
    }

    part def Payments {
        doc /* Takes payment. */
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
    }
}
"""
GATEWAY = """\
package Gateway {
    part def Gateway {
        doc /* Talks to the card provider. */
        @Mage::Realization { path = "services/payments/gateway/**"; }
    }
}
"""
VERIFICATION = """\
package BillingVerification {
    verification def InvoiceNumbering {
        doc /* Invoices are numbered. */
        subject billing : Billing::Billing;
    }
}
"""

AFTER_THE_SYSTEMS_TURN: Mapping[str, str] = {
    MAGE_FILE: MAGE_SYSML,
    SYSTEM_FILE: SYSTEM,
    BILLING_FILE: BILLING,
    PAYMENTS_FILE: PAYMENTS_AS_CREATED,
}
AFTER_PAYMENTS_CUTTING_TURN: Mapping[str, str] = {
    **AFTER_THE_SYSTEMS_TURN,
    PAYMENTS_FILE: PAYMENTS,
    GATEWAY_FILE: GATEWAY,
}
THE_SYSTEMS_TURN = ("/*.sysml", "/*/*.sysml")
PAYMENTS_CUTTING_TURN = (f"/{PAYMENTS_FILE}", "/Bookshop/Payments/*.sysml")
PAYMENTS_CONNECTING_TURN = (f"/{PAYMENTS_FILE}",)
VERIFICATION_TURN = (f"/{VERIFICATION_FILE}",)
PAYMENTS_DEFINITION = "Payments::Payments"


def edited(files: Mapping[str, str], file: str, old: str, new: str) -> dict[str, str]:
    assert files[file].count(old) == 1, f"{old!r} is not once in {file}"
    return {**files, file: files[file].replace(old, new)}


def with_a_port(files: Mapping[str, str], file: str, definition: str) -> dict[str, str]:
    """`files` with a port usage added to `definition`'s `doc` line in `file`."""
    return edited(
        files,
        file,
        f"part def {definition} {{\n        doc",
        f"part def {definition} {{\n        port wire;\n        doc",
    )


async def facts_of(files: Mapping[str, str]) -> ModelFacts:
    return await FakeSysmlTool().facts([SysmlDocument(path, files[path]) for path in sorted(files)])


async def problems(
    files: Mapping[str, str],
    *,
    part: str | None = None,
    writable: Sequence[str] | None = None,
) -> list[tuple[str, str]]:
    found = piece_problems(await facts_of(files), frozenset(files), part, writable)
    return [(p.code, p.where) for p in found]


async def test_each_model_as_its_turn_leaves_it_has_no_problem_of_pieces() -> None:
    assert await problems(AFTER_THE_SYSTEMS_TURN, writable=THE_SYSTEMS_TURN) == []
    assert await problems(AFTER_THE_SYSTEMS_TURN) == []
    assert (
        await problems(
            AFTER_PAYMENTS_CUTTING_TURN, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CUTTING_TURN
        )
        == []
    )
    assert (
        await problems(
            AFTER_PAYMENTS_CUTTING_TURN, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CONNECTING_TURN
        )
        == []
    )


async def test_the_system_turns_main_part_file_holding_a_port_is_refused() -> None:
    files = with_a_port(AFTER_THE_SYSTEMS_TURN, BILLING_FILE, "Billing")

    assert await problems(files, writable=THE_SYSTEMS_TURN) == [
        ("piece-file-filled", "Billing::Billing::wire")
    ]


async def test_a_piece_file_the_turn_creates_holding_an_item_def_is_refused() -> None:
    files = edited(
        AFTER_PAYMENTS_CUTTING_TURN,
        GATEWAY_FILE,
        "    part def Gateway {",
        "    item def Charge { doc /* A charge. */ }\n\n    part def Gateway {",
    )

    assert await problems(files, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CUTTING_TURN) == [
        ("piece-file-filled", "Gateway::Charge")
    ]


async def test_a_piece_file_the_turn_creates_holding_a_sub_part_is_refused() -> None:
    files = edited(
        AFTER_PAYMENTS_CUTTING_TURN,
        GATEWAY_FILE,
        "@Mage::Realization",
        "part inner : Billing::Billing;\n        @Mage::Realization",
    )

    assert await problems(files, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CUTTING_TURN) == [
        ("piece-file-filled", "Gateway::Gateway::inner")
    ]


async def test_a_piece_file_with_its_package_part_def_doc_and_realization_passes() -> None:
    assert GATEWAY.count("doc /*") == 1
    assert GATEWAY.count("@Mage::Realization") == 1

    assert (
        await problems(
            AFTER_PAYMENTS_CUTTING_TURN, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CUTTING_TURN
        )
        == []
    )


async def test_a_filled_piece_file_the_turn_may_not_write_passes_as_its_agent_wrote_it() -> None:
    files = with_a_port(AFTER_PAYMENTS_CUTTING_TURN, GATEWAY_FILE, "Gateway")

    assert await problems(files, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CONNECTING_TURN) == []


async def test_the_parts_own_file_holding_a_port_is_never_judged() -> None:
    files = with_a_port(AFTER_PAYMENTS_CUTTING_TURN, PAYMENTS_FILE, "Payments")

    assert await problems(files, part=PAYMENTS_DEFINITION, writable=PAYMENTS_CUTTING_TURN) == []


async def test_the_systems_own_file_holding_other_definitions_is_never_judged() -> None:
    assert "part def CardProvider" in SYSTEM

    assert await problems(AFTER_THE_SYSTEMS_TURN, writable=THE_SYSTEMS_TURN) == []


async def test_a_step_file_among_the_writable_patterns_is_never_judged() -> None:
    files = {**AFTER_THE_SYSTEMS_TURN, VERIFICATION_FILE: VERIFICATION}

    assert await problems(files, writable=VERIFICATION_TURN) == []
    assert await problems(files, writable=THE_SYSTEMS_TURN) == []


async def test_without_writable_no_piece_file_is_judged_filled() -> None:
    files = with_a_port(AFTER_THE_SYSTEMS_TURN, BILLING_FILE, "Billing")

    assert await problems(files) == []


async def test_only_the_outermost_element_of_a_filled_piece_file_is_reported() -> None:
    files = edited(
        AFTER_THE_SYSTEMS_TURN,
        BILLING_FILE,
        "doc /* Issues invoices. */",
        "doc /* Issues invoices. */\n"
        "        part inner : Payments::Payments {\n            port nested;\n        }",
    )

    assert await problems(files, writable=THE_SYSTEMS_TURN) == [
        ("piece-file-filled", "Billing::Billing::inner")
    ]


async def test_a_piece_in_the_parts_own_file_with_no_usage_in_its_part_def_is_refused() -> None:
    files = edited(
        AFTER_PAYMENTS_CUTTING_TURN, PAYMENTS_FILE, "        part checkout : Checkout;\n", ""
    )

    assert await problems(files) == [("piece-unused", PAYMENTS_DEFINITION)]


async def test_an_own_agent_piece_with_no_usage_in_its_parent_is_refused() -> None:
    files = edited(
        AFTER_PAYMENTS_CUTTING_TURN, PAYMENTS_FILE, "        part gateway : Gateway::Gateway;\n", ""
    )

    assert await problems(files) == [("piece-unused", PAYMENTS_DEFINITION)]


async def test_a_main_part_with_no_usage_in_the_systems_def_is_refused_at_the_system() -> None:
    files = edited(
        AFTER_THE_SYSTEMS_TURN, SYSTEM_FILE, "        part billing : Billing::Billing;\n", ""
    )

    assert await problems(files) == [("piece-unused", "Bookshop::Bookshop")]


async def test_the_message_of_an_unused_piece_names_the_piece_and_what_to_write() -> None:
    files = edited(
        AFTER_PAYMENTS_CUTTING_TURN, PAYMENTS_FILE, "        part checkout : Checkout;\n", ""
    )

    (found,) = piece_problems(await facts_of(files), frozenset(files), None, None)

    assert found.message == (
        "Payments::Checkout is a piece of Payments::Payments but Payments::Payments has no part "
        "typed by it: write `part checkout : Payments::Checkout;` in Payments::Payments."
    )


async def test_a_part_def_in_the_systems_file_other_than_the_systems_is_no_piece() -> None:
    assert "part def CardProvider" in SYSTEM

    assert await problems(AFTER_THE_SYSTEMS_TURN) == []


async def test_a_part_scoped_check_judges_only_that_parts_pieces() -> None:
    files = edited(
        AFTER_PAYMENTS_CUTTING_TURN, SYSTEM_FILE, "        part billing : Billing::Billing;\n", ""
    )
    files = edited(files, PAYMENTS_FILE, "        part checkout : Checkout;\n", "")

    assert await problems(files, part=PAYMENTS_DEFINITION) == [
        ("piece-unused", PAYMENTS_DEFINITION)
    ]
    assert await problems(files) == [
        ("piece-unused", "Bookshop::Bookshop"),
        ("piece-unused", PAYMENTS_DEFINITION),
    ]


async def test_exact_checks_reports_both_codes_with_the_writable_it_is_given() -> None:
    files = edited(
        with_a_port(AFTER_THE_SYSTEMS_TURN, BILLING_FILE, "Billing"),
        SYSTEM_FILE,
        "        part payments : Payments::Payments;\n",
        "",
    )
    facts = await facts_of(files)

    def checked(writable: tuple[str, ...] | None) -> list[str]:
        found = exact_checks(
            CheckInput(
                problems=(),
                facts=facts,
                kept=frozenset(),
                code=frozenset(),
                ids_before={},
                part=None,
                own_agent_pieces=frozenset(),
                model_files=frozenset(files),
                writable=writable,
            )
        )
        return [p.code for p in found if p.code.startswith("piece-")]

    assert checked(THE_SYSTEMS_TURN) == ["piece-file-filled", "piece-unused"]
    assert checked(None) == ["piece-unused"]
