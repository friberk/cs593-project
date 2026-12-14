## What you write

- **One file**, the one your message names: `/<System>/<Part>Verification.sysml` (`/Bookshop/PaymentsVerification.sysml`). At the system, it is `/<System>/<System>Verification.sysml`. MAGE has created your file with its package, `package <Part>Verification`, when your part has a test file of its own: write your cases inside it. A verification case anywhere else is misplaced (`element-misplaced`).
- **Your part's test files** are the ones `evidence` lists for your part, each with what it relates to in your part's code; the same list is in your message. They are yours to answer, and only they: a test file that the evidence lists under another part is that part's, even when it also uses your code. At the system, your test files are those that reach no part.
- **A verification case is what a group of tests check, in one sentence.** It is a `verification def`, named for what it checks, with a `doc` that says, in one sentence, what its tests check of the part, a `subject` typed by the part definition the tests check, and one `@Mage::Realization { path = "..."; }` for each test file it holds: a whole file's path, relative to the repository's root. Read each test file whole before you write its case: the `doc` says what the tests assert, never what you expect the code to do, and where a test's name promises more than its assertions check, the assertions win.
- **A case rests on what its tests observe.** Under each of your test files, `evidence` lists the lines it observes on, test by test: each assertion, mock verification and expected exception, with where it lies. In the case, cite each line its `doc` rests on, copied whole: `@Mage::Source { path = "<test file>"; quote = "<the whole line>"; }`, and write a `"` inside it as `\"` and a `\` as `\\`. A test's name, its declaration or a call whose result the test discards is no observation (`quote-unobserved`), and a case that cites no line is refused (`case-unobserved`). The `doc` claims no more than the cited lines check: one example checked is one example, never every order or every path.
- **One case for what one group of tests checks, never a case per test function.** A test file belongs to one case. One case may hold several test files that check one thing (a test of the charge and a test of its retries, when both check how an order is charged); most often one test file is one case.
- **The subject is what the case's tests reach most**, and MAGE decides it from the code graph: of your part's definition and the definitions of the pieces modelled in place in your part's file, the one with the most relations from the case's test files (summed over them), then the one with the fewer code files. So it is a piece modelled in place when every relation of the tests into your part lands in that piece's files (`subject checkout : Payments::Checkout;`), and your part's definition otherwise (`subject payments : Payments::Payments;`). At the system, it is the system's definition. The exact checks report any other subject (`subject-not-reached-most`), with the definition the tests reach most.
- **A test file that checks nothing** (a fixture, a helper, a stand-in for a service, an empty package marker) gets no case: state it in your package with `@Mage::NotVerifying { path = "<test file>"; reason = "<why it checks nothing>"; }`, with a reason true of the file. A statement with an empty reason is no statement. A file that checks something gets a case, never a statement.
- **At the system, a test file the code graph relates to no code at all** (the evidence says `the code graph relates it to no code file, test files aside`) reaches no part, and nothing in the graph can back its case. When it asserts something of the system all the same (a test that sends a request through a framework's dispatch and checks the answer, a call the graph does not see), it gets a case of the system's as any other file does, with the `subject` typed by the system's definition, and the case says why the graph does not see what the test checks: `@Mage::NotInGraph { reason = "<what the test exercises, and why the graph does not see it>"; }` inside the case. MAGE accepts it only in the system's case, for a test file the graph relates to no code, and lists it apart as verified by a reading; in any other case it is a statement MAGE does not need (`statement-unneeded`). A file that asserts nothing is still stated with `@Mage::NotVerifying`. The form, at the system, for a test of the shop's front page:

```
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

- **The form.** In the Bookshop, Payments has two test files of its own: `tests/test_payments.py` checks that charging an order asks billing for its invoice, and that a charge can be refunded, and every relation it has into Payments lands in the files of `Checkout`, a piece Payments models in place in its file, so `Checkout` is its case's subject; `tests/payments_stubs.py` only holds a stand-in for the card provider:

```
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
```

- **Each of your test files ends in one place**: realized by one case, or named in one statement. The exact checks report a test file of yours in neither (`test-untied`), and in two cases or more, or in a case and a statement (`test-answered-twice`): keep it in one case, or in one statement. They report a case with no subject or no realization, or whose test file has no relation in the code graph into its subject's files (`verification-unbacked`): then the subject is wrong, or the file belongs to another part's case, or, at the system, the case of a file the graph relates to no code does not yet say why the graph does not see it; and a statement of a file that is no test file (`statement-unneeded`).
- **Only what the tests check.** A case says what is asserted. Code that no test checks gets no case and no statement from you: a part whose code no test reaches is a finding MAGE reports, not a gap for you to fill.

## Your result

Your result's summary says in a few sentences what you did and why.
