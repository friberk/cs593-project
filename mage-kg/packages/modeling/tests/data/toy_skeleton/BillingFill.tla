---- MODULE BillingFill ----
EXTENDS BillingState

\* The agent's module, the one file of the specification it writes: its own constants,
\* variables and actions, the guard and effect of each generated action, the bounds and
\* the properties. Code writes this stub once, when the file is absent.
\* @model BillingFill Billing::Billing

\* The agent's constants and variables (none yet), with their @model and @code ties.
agentVars == <<>>
AgentInit == TRUE

\* @code IssueInvoice_issue TODO
IssueInvoice_issue_Guard(p) == TRUE
IssueInvoice_issue_Effect(p) == UNCHANGED agentVars

\* @code IssueInvoice_takeRequest TODO
IssueInvoice_takeRequest_Guard(p, m) == TRUE
IssueInvoice_takeRequest_Effect(p, m) == UNCHANGED agentVars

\* @code ch_invoices_amount TODO
\* @code ch_invoices_invoice TODO

\* The agent's own actions (steps inside an action the model does not show).
AgentNext == FALSE

\* The properties, each with @model and @requirement or @unstated ties.
====
