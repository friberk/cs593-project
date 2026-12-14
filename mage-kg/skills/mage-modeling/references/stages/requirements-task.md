## Observed and stated

Every element you write is one of two kinds, and the model keeps them apart. A use case is observed: its steps are ways in that the model already holds, and MAGE holds every way in to a use case. A requirement is stated: words of one file of the repository, quoted exactly, and MAGE holds the quote to the file. Where the repository states nothing, the model states nothing: never fill a gap. A requirement that nothing satisfies, a requirement that no case verifies and a case that verifies nothing are findings MAGE reports to a person: they are not errors, and you do not make them go away.

## What you write

- **One file**, in the system's folder (`/Bookshop/Requirements.sysml`). MAGE has created `/<System>/Requirements.sysml` with its package, `package <System>Requirements`: write inside it. A requirement or a use case anywhere else is misplaced (`element-misplaced`).
- **In the system's own file, only an actor's definition** that the outside lacks (below). Change nothing else there, and nothing in the verification files (`/<System>/*Verification.sysml`): MAGE writes into them the `verify` lines your result names.

## Use cases

- **The ways in** are the action definitions that the behavior pass wrote, one for each way into a part: `evidence` lists each under its part, beside the definitions of the system's own file that may type an actor. Every way in is a step of a use case or is stated as no use case (`way-in-uncovered`). Never invent a way in that the model does not hold, and write no action definition.
- **A use case is what someone outside the system gets done with it** (a customer pays for an order). It is a `use case def` with a `doc` that says what is got done, a `subject` typed by the system's definition, one `actor` or more, an `objective` with a `doc` (what holds once it is done), and one action usage for each way in it covers, typed by that way in's action definition: `action chargeOrder : Payments::ChargeOrder;`, written plainly in the use case. One use case may cover several ways in that serve one goal.
- **An actor** is typed by a `part def` of the system's outside: one declared in the system's own file, in its context package, and never the system's definition nor the context's own `part def <System>Context` (`actor-not-outside`). The one who starts the use case is an actor, and so is an outside service its ways in go through (the card provider). When the outside has no definition for the one who starts it, add one to the context package, in the system's file: a `part def` with a `doc`, and nothing else (`part def Customer { doc /* Orders books and pays for them by card. */ }`). Name it as the repository names it (a customer, where a document speaks of customers; a browser, for a web controller). Where nothing in the repository says who starts the way in, name it for what it does at the system's port (`OrderPayer`, for whoever calls `orderPayments`), and say in its `doc` that the repository does not say who it is: never invent someone the repository does not name.
- **A way in that is no use case**, one that only another part calls (Billing's `IssueInvoice`, which only Payments calls) or that nothing outside the system starts, is stated in your package: `@Mage::NotAUseCase { way = "Billing::IssueInvoice"; reason = "<why it is no use case>"; }`. `way` is the action definition's qualified name, and the reason is true of the code. A statement with an empty reason is no statement, and a statement of a name that is no action definition is refused (`statement-unneeded`).

## Requirements

- **A requirement is quoted, never composed.** Its source is one file of the repository that states what the system does or must do: a document that `evidence` lists (a README, a requirements or design document, a decision record), or a test file. A licence, a changelog or a guide to installing or developing the system states nothing of it. Read the documents whole. From a document, quote the sentence; from a test, quote a whole line it observes on (an assertion, a mock verification or an expected exception: `evidence` lists them, test by test), never its name or a call (`quote-unobserved`), and verify the requirement by the case that cites that line (`observation-uncited`). A requirement drawn from a test says no more than that line checks: a rule for every order, every path or every input needs a source that states it, not a test that checks one example. Nothing is written from code alone: a code file that is no test is no source, nor is a comment in code. Every document `evidence` lists is either the source of at least one requirement or stated in your package to hold none, with a reason (`document-unaccounted`): `@Mage::NoRequirements { path = "<file>"; reason = "<why it states no requirement>"; }` (an empty reason is refused, and a statement for a cited document is `statement-unneeded`).
- **The form of a requirement** is a `requirement def` with a `doc` of one sentence ("The system shall …", or the document's own words) and exactly one `@Mage::Source { path = "<file>"; quote = "<words of the file>"; }` (`source-missing`). MAGE writes its one usage after your work (`requirement chargeCanBeRefunded : ChargeCanBeRefunded;`), for a definition declared directly in your package (`requirement-usage-missing`); a second usage is refused (`requirement-usage-repeated`). The `doc` may reword the quote and says no more than it. The quote is copied exactly from the file, word for word: MAGE looks for it in the file, with each run of white space read as one space (`quote-not-found`); write a `"` inside it as `\"` and a `\` as `\\`. `path` is relative to the repository's root, as a realization's is. One requirement for each thing a sentence states: a sentence that states two things gives two requirements, each quoting its own words of it.
- **Where the repository states nothing, the model states nothing.** Write a requirement only for what a file states: never one for what the code merely does, never one you think the system should have, and no requirement of speed, security or availability unless a document states it. When the repository states nothing of what the system does, write no requirement, and say so in your summary.

## `satisfy` and `verify`

- **A `satisfy` is a claim that a part's code does what the requirement says.** Name each `satisfy` in your result's `satisfies`, the requirement definition and the part definition whose code does it, only where you have read the code that does it: MAGE writes it with the usage that names that part (it writes `{"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Payments"}` as `satisfy chargeCanBeRefunded by Bookshop::Bookshop::payments;`). Name the requirement and the part by their definitions, never a usage: a main part (`{"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Payments"}`); a piece below a main part, also a piece modelled in place (`{"requirement": "BookshopRequirements::CardIsChargedThroughProvider", "by": "Gateway::Gateway"}`); and the system, by its own definition, where the code that does it lies in more than one main part (`{"requirement": "BookshopRequirements::PaidOrderIsInvoiced", "by": "Bookshop::Bookshop"}`). Name the smallest part whose code does it all. A part that no part definition uses, or that one uses twice, has no one usage to name it: MAGE sends such an entry back, so name the part above it or one of its pieces.
- **A requirement the code does not meet is kept and left unsatisfied**: never delete it, never reword it to fit the code, and never satisfy it by a part that does only some of it. Your summary names each requirement you left unsatisfied, and why.
- **A `verify` says that a case's tests check a requirement.** Name each `verify` in your result's `verifies`, the verification case and the requirement definition, where the case's tests check what the requirement says: `{"case": "PaymentsVerification::ChargingAndRefunding", "requirement": "BookshopRequirements::PaidOrderIsInvoiced"}`. MAGE writes it into the case's objective. Open the test files the case realizes before you name one. A requirement quoted from a test is verified by the case that realizes that test: MAGE adds that `verify` after your work.
- **A requirement that a case verifies is satisfied only by a part that holds the code the case's tests reach**: the case's subject, a part that holds it, or the system, also where a piece of the subject does the work (`satisfy-unbacked`). This comes before naming the smallest part.

## The form

In the Bookshop, `docs/requirements.md` states two of the requirements and a test of Payments the third; Payments' case `ChargingAndRefunding` realizes that test and also checks that a paid order is invoiced, and Billing's `IssueInvoice` is a way in that only Payments calls:

```
package BookshopRequirements {
    requirement def PaidOrderIsInvoiced {
        doc /* The system shall give every paid order an invoice with a number. */
        @Mage::Source { path = "docs/requirements.md"; quote = "Every paid order gets an invoice with a number."; }
    }
    requirement def CardIsChargedThroughProvider {
        doc /* The system shall charge a card through the card provider. */
        @Mage::Source { path = "docs/requirements.md"; quote = "A card is charged through the card provider."; }
    }
    requirement def ChargeCanBeRefunded {
        doc /* The system shall answer a refund of a charge as done. */
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert refund(\"ch_1\", 25.0, \"EUR\") is True"; }
    }
    use case def PayForAnOrder {
        doc /* A customer pays for an order by card and gets its invoice, and can have the charge
               refunded. */
        subject bookshop : Bookshop::Bookshop;
        actor customer : BookshopContext::Customer;
        actor cardProvider : BookshopContext::CardProvider;
        objective { doc /* The order is paid and invoiced, or its charge is refunded. */ }
        action chargeOrder : Payments::ChargeOrder;
        action refund : Payments::Refund;
    }
    @Mage::NotAUseCase { way = "Billing::IssueInvoice"; reason = "Only Payments calls it, for an order it has charged."; }
}
```

Its result's `satisfies` are `{"requirement": "BookshopRequirements::PaidOrderIsInvoiced", "by": "Bookshop::Bookshop"}`, `{"requirement": "BookshopRequirements::CardIsChargedThroughProvider", "by": "Gateway::Gateway"}` and `{"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Payments"}`, and its `verifies` is `{"case": "PaymentsVerification::ChargingAndRefunding", "requirement": "BookshopRequirements::PaidOrderIsInvoiced"}`. MAGE writes each requirement's usage, the three `satisfy` lines and that `verify`, and the `verify` of the refund's requirement, which quotes the test.

## Your result

Your result's summary names each `satisfy` with the code that does what the requirement says, and each requirement left unsatisfied and why. Its `satisfies` and `verifies` name the `satisfy` and `verify` lines MAGE writes, by their definitions.
