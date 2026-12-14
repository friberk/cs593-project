import pytest
from mage_core.sysml import AddPartDef, SysmlDocument, SysmlInvalid, SysmlTool
from mage_core.testing.sysml import DOCUMENTS, FakeSysmlTool, SysmlToolContract, step_5, ties


class TestFakeSysmlToolContract(SysmlToolContract):
    @pytest.fixture
    def tool(self) -> SysmlTool:
        return FakeSysmlTool()


async def test_a_shape_the_fake_cannot_read_is_a_problem_not_a_silent_pass() -> None:
    problems = await FakeSysmlTool().check(
        [*DOCUMENTS, SysmlDocument("Odd.sysml", "package Odd {\n    state def Run;\n}\n")]
    )

    assert [(p.path, p.line) for p in problems] == [("Odd.sysml", 2)]
    assert "FakeSysmlTool" in problems[0].message


IN_BOOKSHOP = {
    "an unnamed connection": "connection connect payments.invoices to billing.invoices;",
    "a usage's subsetting": "part extra :> payments;",
    "connect on a part usage": "part extra : Checks::Checks connect checks to payments;",
    "an end it cannot follow": "connection asking connect payments.missing to billing;",
    "an end from no feature of its own": "connection asking connect elsewhere to billing;",
}
"""Ties written in `Bookshop::Bookshop` that the fake cannot read (all at line 8)."""


@pytest.mark.parametrize("case", sorted(IN_BOOKSHOP))
async def test_a_tie_the_fake_cannot_read_is_a_problem_not_a_wrong_fact(case: str) -> None:
    problems = await FakeSysmlTool().check(ties(f"        {IN_BOOKSHOP[case]}\n"))

    assert [(p.path, p.line) for p in problems] == [("Bookshop.sysml", 8)]
    assert "FakeSysmlTool cannot read" in problems[0].message


AT_THE_END_OF_THE_REQUIREMENTS = {
    "an objective outside a case": "requirement def Odd { objective { doc /* Odd. */ } }",
    "a verify outside an objective": "verification def Odd { verify noDoubleCharge; }",
    "a negated satisfy": "not satisfy noDoubleCharge by Bookshop::Bookshop::payments;",
    "a by through a chain of features": "satisfy noDoubleCharge by Bookshop::Bookshop.payments;",
}
"""Forms of steps 5 and 6 the fake cannot read, written at the end of the requirements' package
(line 34)."""


@pytest.mark.parametrize("case", sorted(AT_THE_END_OF_THE_REQUIREMENTS))
async def test_a_form_of_step_5_the_fake_cannot_read_is_a_problem_not_a_wrong_fact(
    case: str,
) -> None:
    problems = await FakeSysmlTool().check(step_5(f"    {AT_THE_END_OF_THE_REQUIREMENTS[case]}\n"))

    assert [(p.path, p.line) for p in problems] == [("Bookshop/Requirements.sysml", 34)]
    assert "FakeSysmlTool cannot read" in problems[0].message


async def test_a_satisfy_outside_every_element_is_a_problem_of_the_fake() -> None:
    stray = SysmlDocument("Stray.sysml", "satisfy BookshopRequirements::noDoubleCharge;\n")

    problems = await FakeSysmlTool().check([*step_5(), stray])

    assert [(p.path, p.line) for p in problems] == [("Stray.sysml", 1)]
    assert "FakeSysmlTool cannot read" in problems[0].message


async def test_an_end_the_fake_cannot_read_is_named_as_such() -> None:
    typed_ends = (
        "        connection invoicing {\n"
        "            end part payer ::> payments;\n"
        "            end part payee ::> billing;\n"
        "        }\n"
    )

    problems = await FakeSysmlTool().check(ties(typed_ends))

    assert [(p.path, p.line, p.message) for p in problems] == [
        ("Bookshop.sysml", 9, "FakeSysmlTool cannot read: end part payer ::> payments;")
    ]


async def test_an_unnamed_dependency_is_a_problem_of_the_fake() -> None:
    unnamed = "    dependency from Checks::Checks to Payments::Payments;\n"

    problems = await FakeSysmlTool().check(ties(in_package=unnamed))

    assert [(p.path, p.line) for p in problems] == [("Bookshop.sysml", 9)]
    assert "FakeSysmlTool cannot read" in problems[0].message


async def test_a_statement_outside_every_element_is_a_problem_of_the_fake() -> None:
    stray = SysmlDocument(
        "Stray.sysml", '@Mage::NotConnected { one = "Checks"; other = "Billing"; reason = "r"; }\n'
    )

    problems = await FakeSysmlTool().check([*ties(), stray])

    assert [(p.path, p.line) for p in problems] == [("Stray.sysml", 1)]
    assert "FakeSysmlTool cannot read" in problems[0].message


@pytest.mark.parametrize("doc", ["", "   ", "one\ntwo"])
async def test_a_doc_the_fake_cannot_write_as_the_editor_does_is_a_problem_not_a_wrong_text(
    doc: str,
) -> None:
    edit = AddPartDef("Bookshop/Checks.sysml", "Checks", "Helper", doc)

    with pytest.raises(SysmlInvalid) as raised:
        await FakeSysmlTool().edit(ties(), [edit])

    (problem,) = raised.value.problems
    assert problem.path == "Bookshop/Checks.sysml"
    assert "FakeSysmlTool cannot write" in problem.message
