---- MODULE BillingFill ----
EXTENDS BillingState

\* @model BillingFill Billing::Billing

\* The invoice counter, and the invoices issued.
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

\* @assumption concurrent "Nothing in billing.py keeps two calls of issue_invoice apart."
Scenario_concurrent_Req == {"r1", "r2"}
Scenario_concurrent_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}
\* A scenario runs only the actions it names: one that meant an invoice and a refund at once
\* would name both, Scenario_<s>_IssueInvoiceInst and Scenario_<s>_RefundInst.

\* @code IssueInvoice_takeRequest services/billing.py issue_invoice "def issue_invoice("
IssueInvoice_takeRequest_Guard(p, m) == phase[p] = "idle"
IssueInvoice_takeRequest_Effect(p, m) ==
    /\ phase' = [phase EXCEPT ![p] = "toLoad"]
    /\ UNCHANGED <<counter, loaded, invoices>>

\* The number is read from _counter again, after the store.
\* @code IssueInvoice_issue services/billing.py issue_invoice "number=f\"INV-{_counter:05d}\""
IssueInvoice_issue_Guard(p) == phase[p] = "stored"
IssueInvoice_issue_Effect(p) ==
    /\ invoices' = invoices \cup {<<cur_IssueInvoice[p], counter>>}
    /\ phase' = [phase EXCEPT ![p] = "idle"]
    /\ UNCHANGED <<counter, loaded>>

\* @code ch_invoices_amount services/billing.py issue_invoice "total: float"
\* @code ch_invoices_invoice services/billing.py issue_invoice "return Invoice(order_id=order_id"

\* `_counter += 1` is a load and a store: another request can come between them.
\* @model IssueInvoice_Load Billing::IssueInvoice
\* @code IssueInvoice_Load services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Load(p) ==
    /\ phase[p] = "toLoad"
    /\ loaded' = [loaded EXCEPT ![p] = counter]
    /\ phase' = [phase EXCEPT ![p] = "toStore"]
    /\ UNCHANGED <<counter, invoices>>
    /\ UNCHANGED genVars

\* @model IssueInvoice_Store Billing::IssueInvoice
\* @code IssueInvoice_Store services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Store(p) ==
    /\ phase[p] = "toStore"
    /\ counter' = loaded[p] + 1
    /\ phase' = [phase EXCEPT ![p] = "stored"]
    /\ UNCHANGED <<loaded, invoices>>
    /\ UNCHANGED genVars

AgentNext == \E p \in IssueInvoiceInst : IssueInvoice_Load(p) \/ IssueInvoice_Store(p)

\* @model InvoicesHaveANumber Billing::Invoice
\* @requirement InvoicesHaveANumber BookshopRequirements::paidOrderIsInvoiced
InvoicesHaveANumber == \A i \in invoices : i[2] >= 1

\* @model InvoiceNumbersUnique Billing::Invoice
\* @unstated InvoiceNumbersUnique "No file says that an invoice's number is its own."
\* @says InvoiceNumbersUnique "No two invoices have one number."
InvoiceNumbersUnique == \A a, b \in invoices : a[2] = b[2] => a = b

\* @test numbered tests/test_billing.py test_issue_invoice_assigns_an_invoice_number "INV-"
Outcome_numbered == \E i \in invoices : i[2] = 1
====
