import pytest
from mage_core.specs import SpecChecker, SpecConfig, SpecInvalid, SpecProblem, SpecRun
from mage_core.sysml import SysmlDocument
from mage_core.testing.specs import FakeSpecChecker, SpecCheckerContract, register_fixture_answers


class TestFakeSpecCheckerContract(SpecCheckerContract):
    @pytest.fixture
    def checker(self) -> SpecChecker:
        fake = FakeSpecChecker()
        register_fixture_answers(fake)
        return fake


CONFIG = SpecConfig("Base", "SPECIFICATION Spec\n")


def run_of(outcome: str = "holds") -> SpecRun:
    return SpecRun(
        config="Base",
        outcome="holds" if outcome == "holds" else "incomplete",
        violated=None,
        kind=None,
        trace=(),
        coverage={},
        states=7,
        distinct=7,
        depth=3,
        seconds=0.5,
        message="registered",
    )


PINGPONG = SysmlDocument(
    "Pingpong.tla",
    """---- MODULE Pingpong ----
EXTENDS Naturals
VARIABLES n
RECURSIVE Even(_), Odd(_)

Even(k) == IF k = 0 THEN TRUE ELSE Odd(k - 1)

Odd(k) == IF k = 0 THEN FALSE ELSE Even(k - 1)
====
""",
)


async def test_two_operators_that_call_each_other_each_call_the_other() -> None:
    reading = await FakeSpecChecker().read([PINGPONG], "Pingpong")

    calls = {op.name: (op.arity, op.line, op.calls) for op in reading.operators}
    assert calls == {"Even": (1, 6, frozenset({"Odd"})), "Odd": (1, 8, frozenset({"Even"}))}


async def test_a_comment_or_a_string_names_no_variable_and_no_operator() -> None:
    text = (
        "---- MODULE Quiet ----\n"
        "VARIABLES a, b\n"
        "\\* @model b Quiet::b\n"
        "Other == TRUE\n"
        'Say == a = "b Other" (* b Other *) \\* b Other\n'
        "====\n"
    )

    reading = await FakeSpecChecker().read([SysmlDocument("Quiet.tla", text)], "Quiet")

    say = next(op for op in reading.operators if op.name == "Say")
    assert (say.reads, say.writes, say.calls) == (frozenset({"a"}), frozenset(), frozenset())


async def test_a_file_with_no_module_header_is_refused_at_line_1() -> None:
    with pytest.raises(SpecInvalid) as refused:
        await FakeSpecChecker().read([SysmlDocument("Odd.tla", "VARIABLES x\n")], "Odd")

    assert [(p.path, p.line) for p in refused.value.problems] == [("Odd.tla", 1)]


async def test_a_module_not_among_the_files_is_refused() -> None:
    with pytest.raises(SpecInvalid) as refused:
        await FakeSpecChecker().read([PINGPONG], "Missing")

    assert [(p.path, p.line) for p in refused.value.problems] == [("Missing.tla", 1)]


async def test_a_registered_answer_is_given_back_for_its_module_and_configuration() -> None:
    fake = FakeSpecChecker()
    fake.answer("Pingpong", "Base", run_of())

    run = await fake.check([PINGPONG], "Pingpong", CONFIG, deadline_s=1.0)

    assert run.message == "registered"


async def test_with_no_answer_registered_a_module_holds_and_each_action_is_covered_once() -> None:
    text = (
        "---- MODULE Gen ----\n"
        "VARIABLES x\n\n"
        "Take(p) == x' = p\n\n"
        "Send(p) == x' = p\n\n"
        "Pull == x' = 0\n\n"
        "Idle == x' = 1\n\n"
        "ModelNext == \\E p \\in {1} : Take(p) \\/ Send(p)\n\n"
        "AgentNext == FALSE\n\n"
        "EnvNext == Pull\n"
        "====\n"
    )

    run = await FakeSpecChecker().check(
        [SysmlDocument("Gen.tla", text)], "Gen", CONFIG, deadline_s=1.0
    )

    assert (run.config, run.outcome, run.violated, run.trace) == ("Base", "holds", None, ())
    assert dict(run.coverage) == {"Take": 1, "Send": 1, "Pull": 1}


async def test_a_refused_module_raises_what_it_was_refused_with() -> None:
    fake = FakeSpecChecker()
    problem = SpecProblem("Pingpong.tla", 4, "nope")
    fake.refuse("Pingpong", problem)

    with pytest.raises(SpecInvalid) as refused:
        await fake.read([PINGPONG], "Pingpong")

    assert refused.value.problems == (problem,)
