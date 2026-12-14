---- MODULE BillingFill ----
EXTENDS BillingState

\* The toy's Billing, as the spike's agent filled it (spike v2, agent/Billing.block2 and .block4).
\* @model BillingFill Billing::Billing

\* The invoice counter, split where another request can come between (`_counter += 1` is a
\* load and a store), and the invoices issued. `_counter` is no node of the graph, so each
\* variable is tied to the symbol that reads or writes it.
VARIABLES counter, loaded, phase, invoices
\* @model counter Billing::IssueInvoice
\* @code counter services/billing.py issue_invoice "_counter += 1"
\* @model loaded Billing::IssueInvoice
\* @code loaded services/billing.py issue_invoice "_counter += 1"
\* @model phase Billing::IssueInvoice
\* @code phase services/billing.py issue_invoice "global _counter"
\* @model invoices Billing::Invoice
\* @code invoices services/billing.py Invoice "number: str"
agentVars == <<counter, loaded, phase, invoices>>
AgentInit ==
    /\ counter = 0
    /\ loaded = [p \in IssueInvoiceInst |-> 0]
    /\ phase = [p \in IssueInvoiceInst |-> "idle"]
    /\ invoices = {}

\* @code IssueInvoice_takeRequest services/billing.py issue_invoice "def issue_invoice(order_id: str, total: float, currency: str) -> Invoice:"
IssueInvoice_takeRequest_Guard(p, m) == TRUE
IssueInvoice_takeRequest_Effect(p, m) ==
    /\ phase' = [phase EXCEPT ![p] = "toLoad"]
    /\ UNCHANGED <<counter, loaded, invoices>>

\* The number is read from _counter again, after the store, not from the value stored.
\* @code IssueInvoice_issue services/billing.py issue_invoice "number=f\"INV-{_counter:05d}\""
IssueInvoice_issue_Guard(p) == phase[p] = "stored"
IssueInvoice_issue_Effect(p) ==
    /\ invoices' = invoices \cup {<<cur_IssueInvoice[p], counter>>}
    /\ phase' = [phase EXCEPT ![p] = "idle"]
    /\ UNCHANGED <<counter, loaded>>

\* @code ch_invoices_amount services/billing.py issue_invoice "def issue_invoice(order_id: str, total: float, currency: str) -> Invoice:"
\* @code ch_invoices_invoice services/billing.py issue_invoice "return Invoice(order_id=order_id, total=total, currency=currency"

\* @model IssueInvoice_Load Billing::IssueInvoice
\* @code IssueInvoice_Load services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Load(p) ==
    /\ step_IssueInvoice[p] = "takeRequest" /\ phase[p] = "toLoad"
    /\ loaded' = [loaded EXCEPT ![p] = counter]
    /\ phase' = [phase EXCEPT ![p] = "toStore"]
    /\ UNCHANGED <<counter, invoices>> /\ UNCHANGED genVars

\* @model IssueInvoice_Store Billing::IssueInvoice
\* @code IssueInvoice_Store services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Store(p) ==
    /\ phase[p] = "toStore"
    /\ counter' = loaded[p] + 1
    /\ phase' = [phase EXCEPT ![p] = "stored"]
    /\ UNCHANGED <<loaded, invoices>> /\ UNCHANGED genVars

AgentNext == \E p \in IssueInvoiceInst : IssueInvoice_Load(p) \/ IssueInvoice_Store(p)


\* @assumption concurrent "Nothing in billing.py keeps two calls of issue_invoice apart."
Scenario_concurrent_Req == {"r1", "r2"}
Scenario_concurrent_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}

\* @model InvoicesHaveANumber Billing::Invoice
\* @requirement InvoicesHaveANumber BookshopRequirements::paidOrderIsInvoiced
InvoicesHaveANumber == \A i \in invoices : i[2] >= 1

\* @model InvoiceNumbersUnique Billing::Invoice
\* @unstated InvoiceNumbersUnique "No file says an invoice's number is its own; the counter in issue_invoice suggests it is meant to be."
\* @says InvoiceNumbersUnique "No two invoices have one number."
InvoiceNumbersUnique == \A a, b \in invoices : a[2] = b[2] => a = b

\* The test issues one invoice and checks that it is numbered.
\* @test numbered tests/test_billing.py test_issue_invoice_assigns_an_invoice_number "assert invoice.number.startswith(\"INV-\")"
Outcome_numbered == \E i \in invoices : i[2] = 1
====
