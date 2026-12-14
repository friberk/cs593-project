---- MODULE Billing ----
EXTENDS BillingFill

\* Written by code from the model: one action per accept and send of each performed
\* action definition. The module every check of the specification runs.
\* @model Billing Billing::Billing
\* @files Billing services/billing.py

\* @model IssueInvoice_issue Billing::IssueInvoice::issue
\* action issue send new Billing::Invoice via invoices
IssueInvoice_issue(p) ==
    /\ ((step_IssueInvoice[p] = "takeRequest"))
    /\ ch_invoices_invoice' = ch_invoices_invoice \cup {[req |-> cur_IssueInvoice[p]]}
    /\ step_IssueInvoice' = [step_IssueInvoice EXCEPT ![p] = "issue"]
    /\ UNCHANGED <<cur_IssueInvoice, ch_invoices_amount, env_invoices_amount>>
    /\ IssueInvoice_issue_Guard(p)
    /\ IssueInvoice_issue_Effect(p)

\* @model IssueInvoice_takeRequest Billing::IssueInvoice::takeRequest
\* action takeRequest accept amount : ScalarValues::Real via invoices
IssueInvoice_takeRequest(p) ==
    /\ ((step_IssueInvoice[p] = "issue") \/ (step_IssueInvoice[p] = "start"))
    /\ step_IssueInvoice' = [step_IssueInvoice EXCEPT ![p] = "takeRequest"]
    /\ UNCHANGED <<ch_invoices_invoice, env_invoices_amount>>
    /\ \E m \in ch_invoices_amount :
        /\ m.req \notin {cur_IssueInvoice[q] : q \in IssueInvoiceInst}
        /\ ch_invoices_amount' = ch_invoices_amount \ {m}
        /\ cur_IssueInvoice' = [cur_IssueInvoice EXCEPT ![p] = m.req]
        /\ IssueInvoice_takeRequest_Guard(p, m)
        /\ IssueInvoice_takeRequest_Effect(p, m)

\* The most messages of one request the environment sends into each element coming
\* in: one for each accept of it along one run of an action, MaxRepeats for one in a
\* loop of the run.
Budget_invoices_amount == 1

Env_invoices_amount == \E r \in Req :
    /\ IssueInvoiceInst /= {}
    /\ env_invoices_amount[r] < Budget_invoices_amount
    /\ [req |-> r] \notin ch_invoices_amount
    /\ ch_invoices_amount' = ch_invoices_amount \cup {[req |-> r]}
    /\ env_invoices_amount' = [env_invoices_amount EXCEPT ![r] = @ + 1]
    /\ UNCHANGED <<step_IssueInvoice, cur_IssueInvoice, ch_invoices_invoice>> /\ UNCHANGED agentVars
EnvTake_invoices_invoice == \E m \in ch_invoices_invoice : ch_invoices_invoice' = ch_invoices_invoice \ {m}
    /\ UNCHANGED <<step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount, env_invoices_amount>> /\ UNCHANGED agentVars

GenInit ==
    /\ step_IssueInvoice = [p \in IssueInvoiceInst |-> "start"]
    /\ cur_IssueInvoice = [p \in IssueInvoiceInst |-> NoReq]
    /\ ch_invoices_amount = {}
    /\ ch_invoices_invoice = {}
    /\ env_invoices_amount = [r \in Req |-> 0]
Init == GenInit /\ AgentInit

ModelNext ==
    \/ \E p \in IssueInvoiceInst : IssueInvoice_issue(p) \/ IssueInvoice_takeRequest(p)
PartNext == ModelNext \/ AgentNext
EnvNext ==
    \/ Env_invoices_amount
    \/ EnvTake_invoices_invoice
vars == <<genVars, agentVars>>
Spec == Init /\ [][PartNext \/ EnvNext]_vars

\* The hold: the agent's own actions change none of structVars.
AgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars
====
