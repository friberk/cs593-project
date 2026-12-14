---- MODULE BillingState ----
EXTENDS Naturals, FiniteSets

\* Written by code from the model: the constants and the generated variables.
\* @model BillingState Billing::Billing
\* @files BillingState services/billing.py
CONSTANTS Req, IssueInvoiceInst
NoReq == "none"

\* The base cfg's bounds of the constants code generates, code's (mtk-dq6.49): one
\* request and one instance of each action, the fewest that run every action. More is an
\* assumption: a scenario of the Fill sets more (`Scenario_<s>_Req`).
Bound_Req == {"r1"}
Bound_IssueInvoiceInst == {"issueInvoice1"}

\* @model step_IssueInvoice Billing::IssueInvoice
\* @model cur_IssueInvoice Billing::IssueInvoice
\* @files step_IssueInvoice services/billing.py
\* @files cur_IssueInvoice services/billing.py
\* @model ch_invoices_amount Billing::Billing::invoices
\* @model ch_invoices_amount Billing::InvoicePort::amount
\* @model ch_invoices_invoice Billing::Billing::invoices
\* @model ch_invoices_invoice Billing::InvoicePort::invoice
\* @model env_invoices_amount Billing::Billing::invoices
\* @model env_invoices_amount Billing::InvoicePort::amount
VARIABLES step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount, ch_invoices_invoice, env_invoices_amount
genVars == <<step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount, ch_invoices_invoice, env_invoices_amount>>
\* What the agent's own actions may not change: every generated variable but the action
\* definitions' own attributes (attr_), whose values the model leaves to the inside.
structVars == <<step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount, ch_invoices_invoice, env_invoices_amount>>
====
