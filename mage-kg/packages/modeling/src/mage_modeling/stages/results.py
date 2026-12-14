"""What an agent answers at the end of a piece of work (spec section 11.3).

Each piece of work's result is structured: the agent hands it to `submit`, which validates it
against the stage's result type. The field descriptions reach the agent with the schema, so they
are written for it.
"""

from pydantic import BaseModel, ConfigDict, Field


class _Result(BaseModel):
    """What every result type is: its own fields only. What the model already says is no field of
    a result, so an answer that adds one is refused, and the schema the agent is sent says so."""

    model_config = ConfigDict(extra="forbid")


class SystemResult(_Result):
    summary: str = Field(
        description=(
            "What you wrote and why. Your answers to the evidence are statements in your file. "
            "Do not paste your files: the review is handed them."
        )
    )


class CutResult(_Result):
    summary: str = Field(
        description=(
            "What you modelled and why, and, for each piece you cut, one sentence on why it gets "
            "an agent of its own or why it does not. Your answers to the evidence are statements "
            "in your file. Do not paste your files: the review is handed them."
        )
    )


class Again(_Result):
    piece: str = Field(
        description="The name of the piece to do again, as its file is named (`Gateway`)."
    )
    instruction: str = Field(
        description=(
            "What the piece's agent must change in its own file, precisely enough to act on "
            "without asking: which element, what is wrong, and what it must become."
        )
    )


class ConnectResult(_Result):
    summary: str = Field(
        description=("A few sentences on what you did and why. Do not paste your files.")
    )
    again: list[Again] = Field(
        description=(
            "The pieces whose own file must change for them to fit together, each with its "
            "instruction. Empty when every piece fits. A piece you named in an earlier round of "
            "this piece of work stays named; name it again only to change its instruction."
        )
    )


class Request(_Result):
    element: str = Field(
        description=(
            "The port definition of another part's file that lacks what you need, by its "
            "qualified name (`Billing::InvoicePort`)."
        )
    )
    direction: str = Field(description="`in` or `out`, as seen from the port definition.")
    item: str = Field(description="The item's name (`settled`).")
    item_type: str = Field(
        description="The item's type, by its qualified name (`Billing::SettledAmount`)."
    )
    asked_by: str = Field(
        description=(
            "The action definition of your file that needs the item, by its qualified name "
            "(`Payments::ChargeOrder`)."
        )
    )


class Declined(_Result):
    element: str = Field(
        description="The port definition of the request, as MAGE gave it (`Billing::InvoicePort`)."
    )
    item: str = Field(description="The item's name, as MAGE gave it (`settled`).")
    reason: str = Field(
        description="Why you do not take the request up, a sentence true of the code."
    )


class BehaviorResult(_Result):
    summary: str = Field(
        description=(
            "The ways into your part and the action of each; for each crossing answered by a "
            "port, the action whose `accept` or `send` on that port accounts for it; and each "
            "port of a piece that you leave open, and why. Do not paste your files: the review "
            "is handed them."
        )
    )
    again: list[Again] = Field(
        description=(
            "Your part's own pieces with agents of their own whose file must change for your "
            "part's ports to fit, each with its instruction (a request for an item goes in "
            "`requests`). A piece you named in an earlier round of this piece of work stays "
            "named. Empty "
            "when no piece must change."
        )
    )
    requests: list[Request] = Field(
        description=(
            "Each port definition of another part that lacks what an action of yours needs. MAGE "
            "carries each to the part that owns it and then runs your part again with the "
            "answer. Empty when you need nothing of another part."
        )
    )
    declined: list[Declined] = Field(
        description=(
            "Each request MAGE carried to you that you do not take up, with the reason, true of "
            "the code. Empty when you took up every request."
        )
    )


class VerificationResult(_Result):
    summary: str = Field(
        description=(
            "A few sentences on what you did and why. Do not paste your files: the review is "
            "handed them."
        )
    )


class Satisfy(_Result):
    requirement: str = Field(
        description=(
            "The requirement definition, by its qualified name "
            "(`BookshopRequirements::PaidOrderIsInvoiced`), never its usage."
        )
    )
    by: str = Field(
        description=(
            "The part definition whose code does what it says, by its qualified name: a main "
            "part (`Payments::Payments`), a piece (`Payments::Checkout`), or the system's own "
            "definition (`Bookshop::Bookshop`) when the code lies in more than one main part. "
            "MAGE writes the `satisfy` with the usage that names that part."
        )
    )


class Verify(_Result):
    case: str = Field(
        description=(
            "The verification case, by its qualified name "
            "(`BillingVerification::InvoiceNumbering`)."
        )
    )
    requirement: str = Field(
        description=(
            "The requirement definition its tests check, by its qualified name "
            "(`BookshopRequirements::PaidOrderIsInvoiced`), never its usage."
        )
    )


class RequirementsResult(_Result):
    summary: str = Field(
        description=(
            "Each `satisfy`, with the code that does what the requirement says; each "
            "requirement left unsatisfied, and why. Do not paste your files: the review is "
            "handed them."
        )
    )
    satisfies: list[Satisfy] = Field(
        description=(
            "Each requirement a part's code does, with that part, only where you have read the "
            "code that does it: MAGE writes each `satisfy`. Empty when no code does what a "
            "requirement says."
        )
    )
    verifies: list[Verify] = Field(
        description=(
            "Each requirement a verification case's tests check, with that case, only where you "
            "have read its test files: MAGE writes each `verify` into the case's objective. A "
            "requirement quoted from a test needs none: MAGE verifies it by the case that "
            "realizes that test. Empty when no case's tests check a requirement."
        )
    )


class SpecificationResult(_Result):
    summary: str = Field(
        description=(
            "What you specified and why: each step you split and why, each assumption, and each "
            "property MAGE found violated, with what its trace shows. Do not paste your files: "
            "the review is handed them."
        )
    )
    again: list[Again] = Field(
        description=(
            "Your part's own pieces with agents of their own whose Fill must change, each with "
            "its instruction: where MAGE's checks find a problem in a file of a piece, which only "
            "that piece's agent writes. A piece you named in an earlier round of this piece of "
            "work stays named. Empty when no piece's Fill must change."
        )
    )
