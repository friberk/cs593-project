# Verification Cases, Use Cases, and Requirements in MAGE

While OpenSysML allows general `requirement def` bodies with `subject`, `require constraint`, and
hand-written `satisfy` usages (`Demo::LightEnough` in `SKILL.md`), MAGE separates test observations
(`verification` pass) from verbatim requirement extraction and traceability (`requirements` pass),
and MAGE itself writes the requirement usages, `satisfy` lines, and `verify` lines.

## Verification Cases (`verification` Pass Only)

```sysml
package Payments {
    part def Checkout {
        doc /* Takes payment for an order. */
    }
}

package Bookshop {
    part def Bookshop {
        doc /* Sells books. */
        part payments : Payments::Checkout;
    }
}

package PaymentsVerification {
    verification def ChargingAndRefunding {
        doc /* Charging an order through the card provider asks billing for its invoice, and a
               charge can be refunded. */
        @Mage::Realization { path = "tests/test_payments.py"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert asked == [(\"ord-1\", 92.0, \"EUR\")]"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert refund(\"ch_1\", 25.0, \"EUR\") is True"; }
        subject checkout : Payments::Checkout;
    }
    @Mage::NotVerifying { path = "tests/payments_stubs.py"; reason = "It holds the stand-in for the card provider that the tests of Payments use, and checks nothing."; }
}

package BookshopVerification {
    verification def FrontPageIsServed {
        doc /* A request for the shop's front page is answered with the page. */
        @Mage::Realization { path = "tests/test_http.py"; }
        @Mage::Source { path = "tests/test_http.py"; quote = "assert response.status_code == 200"; }
        @Mage::NotInGraph { reason = "The test sends its request through the web framework's dispatch, which calls the page's handler: the code graph does not see that call."; }
        subject bookshop : Bookshop::Bookshop;
    }
}
```

- **Cases only before requirements:** During `verification`, write NO `objective`, NO `verify`, NO
  `requirement def`, and NO `return verdict` (needs `VerificationCases`, which MAGE's library
  allowlist refuses).
- **Quote exact assertions (`@Mage::Source`):** Quote the actual line where the test asserts,
  verifies a mock, or checks a raised error (`\"` for inner quotes) — never quote setup lines or
  test function names.
- **Stubs and indirect web/framework dispatch:** State test helpers/fixtures that assert nothing
  with `@Mage::NotVerifying { path = "..."; reason = "..."; }` (never list the same file in both
  `@Mage::Realization` and `@Mage::NotVerifying`), and explain a test file that the code graph
  relates to no code at all with `@Mage::NotInGraph { reason = "..."; }` — allowed **only** in the
  system's own verification case (`<System>/<System>Verification.sysml`), never in a part's
  verification case (`statement-unneeded`).

## Use Cases and Requirements (`requirements` Pass)

```sysml
package Billing {
    action def IssueInvoice {
        doc /* Way in: billing request. */
    }
}

package Payments {
    action def ChargeOrder {
        doc /* Way in: an order to pay. */
    }
    action def Refund {
        doc /* Way in: a charge to refund. */
    }
}

package Bookshop {
    part def Bookshop {
        doc /* Sells books. */
    }
}

package BookshopContext {
    part def Customer {
        doc /* Buys books. */
    }
    part def CardProvider {
        doc /* Charges cards. */
    }
}

package BookshopRequirements {
    requirement def PaidOrderIsInvoiced {
        doc /* The system shall give every paid order an invoice with a number. */
        @Mage::Source { path = "docs/requirements.md"; quote = "Every paid order gets an invoice with a number."; }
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
    @Mage::NoRequirements { path = "docs/changelog.md"; reason = "Release notes only; states no system requirements."; }
}
```

- **No members inside a MAGE `requirement def` (`requirement-has-members`):** Write **only** one
  `doc /* ... */` sentence and one `@Mage::Source` inside a MAGE `requirement def`. Never write
  `subject`, `require constraint`, or `attribute` inside it (contrast with general OpenSysML
  `Demo::LightEnough` in `SKILL.md`). Split a sentence stating two requirements into two
  `requirement def` definitions.
- **Verbatim sources only:** Every `@Mage::Source` quote comes verbatim from a kept document
  (prose, specification, or README) or a kept test assertion — never paraphrase, and never cite a
  non-test code file or a comment inside code. Mark kept documents without requirements using
  `@Mage::NoRequirements`.
- **Use cases cover external actors only:** Every external actor's way in becomes an `action` usage
  inside a `use case def` (or is shared across one); internal ways in invoked only by another part
  of the system take `@Mage::NotAUseCase`.
- **MAGE writes usages, `satisfy`, and `verify`:** Do not hand-write requirement usages, `satisfy`
  lines, or edit `*Verification.sysml` during `requirements`. Instead, report `satisfies`
  (naming the part whose code fulfills the requirement) and `verifies` (naming the
  `verification def` whose test assertions confirm it) in your submission result, and MAGE adds
  the usages, `satisfy <usage> by <part>;`, and `objective { verify <usage>; }`. Unsatisfied or
  unverified requirements stay visible as findings.

Sourced/adapted from: <https://github.com/Open-MBEE/OpenSysML>
