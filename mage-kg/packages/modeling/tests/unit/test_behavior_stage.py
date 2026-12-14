from dataclasses import replace

import pytest
from mage_modeling.checks import ALLOWED_LIBRARIES
from mage_modeling.evidence import BOUNDARY_TITLE
from mage_modeling.recipe import PartRef, Turn, TurnFacts
from mage_modeling.requests import answer_refusal, request_refusal
from mage_modeling.stages import BEHAVIOR, STAGES
from mage_modeling.stages.behavior import FORM
from mage_modeling.stages.results import Again, BehaviorResult, Declined, Request

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
NO_BOUNDARY = "Your part is the system itself: it has no boundary in the code."
FACTS = TurnFacts(
    ("services/payments/api.py",),
    ("Bookshop.sysml", "Bookshop/Billing.sysml", "Bookshop/Payments.sysml", "Mage.sysml"),
    (),
)


def _turn() -> Turn:
    assert BEHAVIOR.after is not None
    return BEHAVIOR.after


def test_the_behavior_stage_has_one_turn_after_the_pieces_and_needs_the_structure():
    assert BEHAVIOR.name == "behavior"
    assert BEHAVIOR.before is None
    assert BEHAVIOR.after is not None
    assert BEHAVIOR.needs == frozenset({"structure"})
    assert BEHAVIOR.gives == frozenset({"behavior"})
    assert STAGES["behavior"] is BEHAVIOR


def test_the_behavior_turn_is_given_its_boundary_its_pieces_and_its_exits_and_holds_ties():
    turn = BEHAVIOR.after
    assert turn is not None
    assert turn.evidence == ("boundary", "pieces", "owed exits")
    assert turn.ties is True


def test_a_behavior_turn_is_sent_back_for_a_request_mage_cannot_carry():
    assert request_refusal in _turn().refusals


def test_a_behavior_turn_is_sent_back_for_a_request_of_its_own_it_has_not_answered():
    assert answer_refusal in _turn().refusals


def test_a_behavior_turn_may_write_only_its_own_file():
    part = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
    assert BEHAVIOR.after is not None
    assert BEHAVIOR.after.writable(part) == ("/Bookshop/Payments.sysml",)


def test_the_behavior_result_has_a_summary_the_pieces_again_and_the_requests():
    assert list(BehaviorResult.model_fields) == ["summary", "again", "requests", "declined"]
    assert BehaviorResult.__module__ == Again.__module__  # saved conversations allow this module


def test_the_roots_message_says_the_system_has_no_boundary_in_the_code():
    assert NO_BOUNDARY in _turn().message(ROOT, FACTS, "")
    assert NO_BOUNDARY not in _turn().message(PAYMENTS, FACTS, "")


def test_the_message_names_the_parts_file_and_lists_its_pieces_with_agents_of_their_own():
    text = _turn().message(PAYMENTS, replace(FACTS, pieces=("Gateway",)), "")
    assert "/Bookshop/Payments.sysml" in text
    assert "The pieces with agents of their own:\n- Gateway\n" in text


def test_the_message_names_the_parts_own_notes_file():
    assert "`Bookshop/Payments.md`" in _turn().message(PAYMENTS, FACTS, "")
    assert "`AGENTS.md`" in _turn().message(ROOT, FACTS, "")


# The texts (spec 6.2 to 6.6). Each test holds one rule in the words the texts use for it.

INSTRUCTIONS = _turn().instructions
RUBRIC = _turn().rubric
BOTH = [pytest.param(INSTRUCTIONS, id="instructions"), pytest.param(RUBRIC, id="rubric")]


@pytest.mark.parametrize("text", BOTH)
def test_one_action_definition_per_way_in(text: str):
    assert "one action definition per way in" in text.lower()


def test_what_passes_between_parts_is_accept_and_send_through_ports():
    # the rubric no longer says it (MAGE's checks hold it); the instructions still do
    assert "`accept` and `send` through ports" in INSTRUCTIONS
    assert "no flow or message line between" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_a_step_exists_only_for_the_four_reasons(text: str):
    assert "A step exists only" in text
    assert "accepts or sends through a port, decides which way things go" in text
    assert "changes a state the code names, or waits and repeats" in text


# The first real run (2026-11-25): with 0 problems, a grader sent Gateway's turn back 18 times for
# the way a stand-in function makes an id, and the agent wrote an action definition per helper.


def test_the_grader_never_asks_for_a_computation_inside_the_part():
    assert (
        "never ask for a computation, a call inside the part, a helper, a format, a conversion or "
        "how a value is derived to be modelled"
    ) in RUBRIC
    assert "never hold it against an action that a value it sends is not computed in the model" in (
        RUBRIC
    )


# The direct runs of 2026-11-30 (toy-3, toy-4, toy-5): the review faulted a send that carries the
# order's amount where the code converts it, and a send with no invoice number, on every run; the
# instructions tell the agent to write exactly that, and the rubric excused only "not computed".


def test_the_rubric_excuses_both_sends_the_instructions_prescribe_for_a_computed_value():
    assert "send what it is made from, or leave that field out of the `new`" in INSTRUCTIONS
    assert "sends what the value is made from" in RUBRIC
    assert "leaves that field out of the `new`" in RUBRIC
    assert "neither is a fault" in RUBRIC


def test_the_agent_sums_up_work_inside_the_part_and_never_models_it():
    assert "is your part's own work" in INSTRUCTIONS
    assert "Sum it up, never model it" in INSTRUCTIONS
    assert "never an action definition, a calculation or an attribute for it" in INSTRUCTIONS
    assert "a value the code computes on the way (an id, a formatted number" in INSTRUCTIONS


def test_the_grader_holds_only_the_four_kinds_of_step_to_the_code():
    assert "Hold a step to the code only as one of these four kinds" in RUBRIC
    assert "where the ways differ in what is sent or accepted" in RUBRIC
    assert "Each step of these four kinds is one the code it cites has" in RUBRIC
    assert "Each action's steps are what the code it cites does" not in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_an_action_definition_is_only_for_a_way_in(text: str):
    assert (
        "(building a payload, hashing, formatting, sleeping between attempts, classifying an "
        "error), gets no action definition of its own"
    ) in text
    assert "a file with more action definitions than ways in does not pass" in text
    assert "which to fold into a step" in text


def test_an_accept_takes_an_item_whole():
    assert "An accept takes one item the port definition has, whole" in INSTRUCTIONS
    assert "field by field" in INSTRUCTIONS


def test_the_rubric_holds_an_accept_to_the_checks_and_never_asks_for_a_merge():
    assert (
        "Never ask for a port definition's items to be merged or split: MAGE's checks hold an "
        "accept to an item the port definition has."
    ) in RUBRIC
    assert "An accept takes one item the port definition has, whole" not in RUBRIC
    assert "field by field" not in RUBRIC


def test_no_port_definition_is_reshaped_for_an_accept():
    # the pass runs a part's pieces at once: another part is written against the port definition
    assert "leave the port definition as it is" in INSTRUCTIONS
    assert "accept each as it is, one after the other" not in INSTRUCTIONS
    assert "Never ask for a port definition's items to be merged or split" in RUBRIC


def test_an_item_is_one_calls_arrival_accepted_in_one_step():
    # rulings R39: a call's several values are the attributes of one item definition, so the
    # specification's generator can tell which element of the port each accept takes
    assert "An item is one call's arrival" in INSTRUCTIONS
    assert (
        "item def InvoiceRequest { attribute orderId : String; attribute total : Real; "
        "attribute currency : String; }"
    ) in INSTRUCTIONS
    assert "action takeRequest accept request : InvoiceRequest via invoices;" in INSTRUCTIONS
    assert "never one accept for each argument" in INSTRUCTIONS
    assert "an item is one call's arrival" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_a_retry_is_one_step_that_waits_and_repeats(text: str):
    assert "A retry is one step that waits and repeats, with a succession back" in text


def test_the_example_sums_up_work_inside_the_part_in_one_step_with_no_body():
    assert "        action convertAmount;\n" in FORM
    assert "first takeOrder then convertAmount;" in FORM
    assert "first convertAmount then askCharge;" in FORM
    assert "`convertAmount` is how work inside your part is written" in INSTRUCTIONS


def test_a_grader_in_doubt_asks_only_for_the_four_kinds():
    doubt = (
        "Where you think an action leaves out something the code does, ask for it only when it is "
        "one of these four kinds"
    )
    assert doubt in RUBRIC
    # it decides every later criterion on actions, so it comes before them
    assert RUBRIC.index(doubt) < RUBRIC.index("The part has one action definition per way in")


def test_the_way_back_to_the_accept_is_the_form_and_not_a_step():
    assert (
        "The succession from an action's answer back to its accept is the form MAGE's checks "
        "hold, not a step: never hold it against the agent as one the code does not have."
    ) in RUBRIC
    assert "The way back from an action's answer to its accept is the form" not in RUBRIC
    assert "The way back from the answer to the accept is the form, not a step" in INSTRUCTIONS


def test_the_rubric_drops_the_sentences_the_checks_now_hold():
    assert "What passes between two parts is written as" not in RUBRIC
    assert "models behavior with what SysML itself has" not in RUBRIC
    assert "Each connection has a name." not in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_a_piece_that_only_holds_data_gets_no_action(text: str):
    assert "only holds data (an entity, a record, a value) gets no action for its getters" in text


def test_no_package_is_named_as_a_standard_library():
    assert (
        "Never declare a package named as a standard library (`package Actions { }`)"
        in INSTRUCTIONS
    )
    assert (
        "a package of that name hides the library from MAGE's checks and can stop MAGE from "
        "adding the model's ids"
    ) in INSTRUCTIONS
    assert "stops MAGE" not in INSTRUCTIONS


def test_the_language_names_the_behavior_library_the_checks_allow():
    assert (
        "Use only the standard libraries (`ScalarValues`, `ISQ`, `SI`, `Collections`, `Base`, "
        "`Actions`)"
    ) in INSTRUCTIONS


def test_the_language_lists_every_library_an_agent_may_import():
    # `Mage` and `IdentityMetadata` are MAGE's own: the text names `Mage` apart and tells an agent
    # not to write ids
    listed = INSTRUCTIONS.split("Use only the standard libraries (")[1].split(")")[0]
    names = {name.strip("` ") for name in listed.split(",")}
    assert names == ALLOWED_LIBRARIES - {"Mage", "IdentityMetadata"}


def test_the_language_promises_no_library_beyond_the_list():
    assert "the standard libraries that SysML's own forms of behavior bring in" not in INSTRUCTIONS
    assert "The exact checks allow these and refuse any other library." in INSTRUCTIONS
    assert "Model structure" not in INSTRUCTIONS
    assert "do not write behaviour" not in INSTRUCTIONS


def test_a_missing_port_is_added_on_the_agents_own_side_and_not_named_in_the_result():
    assert "a function your part exports that nothing in the repository calls" in INSTRUCTIONS
    assert "add the port definition, its items and the port usage in your own file." in INSTRUCTIONS
    assert "bind it to a port on your own part def (add that port; MAGE" in INSTRUCTIONS
    assert "with `bind payments.paymentRequests = paymentRequests;`)." in INSTRUCTIONS
    assert "Name a part outside that uses the port" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_the_part_above_connects_binds_or_explains_each_open_port_of_a_piece(text: str):
    assert "each port of a piece that nothing in" in text.lower()
    assert "connects or binds" in text
    assert "why it stays open" in text


@pytest.mark.parametrize("text", BOTH)
def test_the_root_names_a_caller_only_where_the_code_names_one(text: str):
    assert "only where the code or its documents name one (a browser for a web controller)" in text
    assert "caller is not known" in text


def test_the_root_never_invents_a_caller():
    assert "never invent a caller" in INSTRUCTIONS
    assert "An invented caller does not pass" in RUBRIC


def test_a_request_goes_in_the_result_and_the_action_is_written_against_what_is_there():
    assert "put the request in `requests`" in INSTRUCTIONS
    assert "write the action against what is there" in INSTRUCTIONS
    assert "MAGE carries each request to the part that owns" in INSTRUCTIONS


def test_a_request_given_to_the_agent_is_taken_up_or_declined_with_a_reason_and_mage_checks_it():
    assert "make the change, or decline it in `declined`, with a reason" in INSTRUCTIONS
    assert "use it in your action, or decline it in `declined` with a reason" in INSTRUCTIONS
    assert "MAGE checks both" in INSTRUCTIONS


def test_a_request_the_owner_declined_leaves_the_action_written_against_what_is_there():
    assert "When MAGE tells you the owner declined your request" in INSTRUCTIONS
    assert "keep your action written against what the port definition has" in INSTRUCTIONS


def test_no_request_is_kept_in_the_notes_or_routed_or_copied_by_the_agent():
    for text in (INSTRUCTIONS, RUBRIC):
        assert "## Open requests" not in text
        assert "/memory/<part path>/<Piece>.md" not in text
        assert "request out of its notes" not in text
        assert "request out of your notes" not in text
        assert "in your own notes" not in text


def test_the_rubric_holds_the_action_to_what_is_there_and_the_request_to_the_result():
    assert (
        "Where an action needs an item that another part's port definition lacks, the action is "
        "written against what is there and `requests` names it"
    ) in RUBRIC
    assert "The notes files of its pieces are theirs" not in RUBRIC


def test_the_result_names_requests_and_declined_and_no_open_request_in_the_notes():
    assert "`requests`" in INSTRUCTIONS
    assert "`declined`" in INSTRUCTIONS
    assert "each request you leave open in your notes" not in INSTRUCTIONS


def test_a_request_has_the_element_the_direction_the_item_its_type_and_the_action_that_asked():
    assert list(Request.model_fields) == [
        "element",
        "direction",
        "item",
        "item_type",
        "asked_by",
    ]
    assert all(field.description for field in Request.model_fields.values())
    assert Request.__module__ == Again.__module__  # saved conversations allow this module


def test_a_request_reads_back_from_what_the_agent_answered():
    answer = {
        "element": "Billing::InvoicePort",
        "direction": "in",
        "item": "settled",
        "item_type": "Billing::SettledAmount",
        "asked_by": "Payments::ChargeOrder",
    }
    assert Request.model_validate(answer).model_dump() == answer


def test_a_declined_request_names_the_element_the_item_and_the_reason():
    assert list(Declined.model_fields) == ["element", "item", "reason"]
    assert all(field.description for field in Declined.model_fields.values())


def test_again_is_for_a_piece_whose_file_must_change_and_a_named_piece_stays_named():
    description = BehaviorResult.model_fields["again"].description or ""
    assert "a request for an item goes in `requests`" in description
    assert "stays named" in description


def test_the_grader_goes_through_each_crossing_of_the_boundary():
    assert (
        f'Go through what the evidence you are given lists under "{BOUNDARY_TITLE}"'
    ) in " ".join(RUBRIC.split())
    assert (
        "For each crossing answered by a port, the summary names the action whose `accept` or "
        "`send` on that port accounts for it"
    ) in RUBRIC
    assert "A crossing with no answer does not pass." not in RUBRIC


def test_the_agent_answers_each_crossing_the_structure_answered_by_a_port():
    assert f'under "{BOUNDARY_TITLE}"' in INSTRUCTIONS
    assert (
        "For each crossing answered by a port, your summary names the action whose `accept` or "
        "`send` on that port accounts for it."
    ) in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_a_crossing_the_structure_answered_with_a_stated_reason_needs_nothing_more(text: str):
    assert (
        "A crossing the structure answered with a stated reason is answered: nothing more is "
        "owed for it."
    ) in text
    assert "a sentence, true of the code, on why no exchange belongs in the model" not in text
    assert "the action or the sentence that answers each crossing" not in text


def test_the_behavior_summary_names_the_action_of_each_crossing_answered_by_a_port_only():
    description = BehaviorResult.model_fields["summary"].description or ""
    assert "for each crossing answered by a port, the action whose `accept` or `send` on that" in (
        description
    )
    assert "a sentence true of the code on why no exchange belongs in the model" not in description


def test_the_grader_reads_at_most_five_examples_of_a_crossing():
    assert ("read both files of each example listed for that crossing, at most five") in " ".join(
        RUBRIC.split()
    )


@pytest.mark.parametrize("text", BOTH)
def test_the_grader_holds_a_send_to_the_way_of_the_decision_the_code_sends_on(text: str):
    assert "a send the code makes only on one way of a decision is on that way in the model" in (
        text.lower()
    )
    assert "the invoice is asked for only after a charge that succeeded" in text


def test_the_rubric_does_not_ask_for_zero_problems_of_the_exact_checks():
    assert "MAGE's exact checks report 0 problems" not in RUBRIC


def test_the_grader_is_not_told_twice_about_a_section_that_cannot_be_listed():
    assert "Where the evidence says a section cannot be listed" not in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_the_system_has_no_crossing_to_answer(text: str):
    assert "the system itself has no boundary in the code" in text


def test_a_connection_the_behavior_turn_writes_between_pieces_is_named_and_backed():
    assert "connection <name> connect <a> to <b>;" in INSTRUCTIONS
    assert "gets no id from MAGE" in INSTRUCTIONS
    assert '{ @Mage::NotInGraph { reason = "<why>"; } }' in INSTRUCTIONS


def test_again_names_only_the_parts_own_pieces():
    assert (
        "`again` names only your part's own pieces, the ones your message lists under "
        '"The pieces with agents of their own"'
    ) in INSTRUCTIONS


def test_the_rubric_names_the_agents_own_file_and_its_notes_file():
    assert "its part's own file, which the message names" in RUBRIC
    assert "its notes file, which the message names too" in RUBRIC


def test_the_graders_check_of_the_ports_added_leaves_with_the_result_that_named_them():
    assert "The result's `added`" not in RUBRIC
    assert "each port usage the agent added to its own" not in RUBRIC


def test_the_behavior_instructions_point_to_the_listed_ports_of_the_pieces():
    text = " ".join(INSTRUCTIONS.split())
    assert (
        "Your pieces' ports are listed in your message under \"How the code graph "
        "relates your pieces:\", each with the definition that types it; read a piece's file "
        "for what that list does not show."
    ) in text
    assert "all of them and whole" not in text


def test_the_instructions_say_what_the_structure_published_is_fixed_and_a_fault_in_it_is_said():
    assert (
        "What the structure pass published in your own file is fixed in this piece of work: "
        "keep every "
        "element it holds as it is (an enumeration's values, a doc, a type), and add beside it; "
        "the exact checks refuse a change (`published-changed`). A fault you find in it goes in "
        "your summary, with the element and why."
    ) in _turn().instructions


def test_an_action_is_performed_where_the_code_receives_the_request_pieces_or_not():
    # rulings R40
    assert (
        "perform the action on the part whose code receives the request, whether or not it has "
        "pieces"
    ) in INSTRUCTIONS
    assert "only when the cited code forwards the entry to that piece" in INSTRUCTIONS
    assert "only when the cited code forwards the entry to that piece" in RUBRIC
    assert "perform-by-part-with-pieces" not in INSTRUCTIONS
    assert "A part with pieces performs no action of its own" not in INSTRUCTIONS


def test_the_systems_open_ports_are_graded_in_the_systems_turn_alone():
    # a part's turn below the system is graded on its own bindings; the system's turn on the
    # system's ports and their callers (the grader's text says which turn it is)
    assert "In the system's own piece of work only" in RUBRIC
    assert "never hold the system's ports" in RUBRIC


def test_the_behavior_instructions_forbid_fixing_a_boolean_or_enum_send_field_to_one_literal():
    assert "(`send-constant-field`)" in INSTRUCTIONS
    assert "Boolean or enumeration field" in INSTRUCTIONS


def test_the_instructions_say_that_every_way_in_and_every_exit_is_owed():
    text = _turn().instructions
    for rule in (
        "**Every way in and every exit is owed.**",
        '`@Mage::WayIn { path = "<path>"; symbol = "<function>"; }`',
        '`@Mage::NotAWayIn { path = "<path>"; symbol = "<function>"; reason = "<why>"; }`',
        '`@Mage::Exit { line = <line>; symbol = "<function>"; step = "<step>"; }`',
        '`@Mage::ExitNotModelled { line = <line>; symbol = "<function>"; reason = "<why>"; }`',
        "An action may be several ways in, one `WayIn` each",
        "only for a function that is truly no way in",
        "`way-in-unmodelled`",
        "`exit-unanswered`",
        "Two exits with the same text are two exits",
        "Copy no code",
    ):
        assert rule in text, rule


def test_the_form_ties_its_way_in_and_its_two_exits():
    assert '@Mage::WayIn { path = "services/payments/api.py"; symbol = "charge_order"; }' in FORM
    assert '@Mage::Exit { line = 24; symbol = "charge_order"; step = "answer"; }' in FORM
    assert '@Mage::Exit { line = 25; symbol = "charge_order"; step = "askInvoice"; }' in FORM
