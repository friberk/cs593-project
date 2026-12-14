---- MODULE Checkout ----
EXTENDS CheckoutFill

\* Written by code from the model: one action per accept and send of each performed
\* action definition. The module every check of the specification runs.
\* @model Checkout Payments::Checkout
\* @files Checkout services/payments/*.py

\* @model ChargeOrder_answer Payments::ChargeOrder::answer
\* action answer send takeOutcome.ok via paymentRequests
ChargeOrder_answer(p) ==
    /\ ((step_ChargeOrder[p] = "takeOutcome" /\ ~got_ChargeOrder_takeOutcome[p]) \/ (step_ChargeOrder[p] = "takeInvoice"))
    /\ ch_paymentRequests_done' = ch_paymentRequests_done \cup {[req |-> cur_ChargeOrder[p], val |-> got_ChargeOrder_takeOutcome[p]]}
    /\ step_ChargeOrder' = [step_ChargeOrder EXCEPT ![p] = "answer"]
    /\ UNCHANGED <<cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ ChargeOrder_answer_Guard(p)
    /\ ChargeOrder_answer_Effect(p)

\* @model ChargeOrder_askCharge Payments::ChargeOrder::askCharge
\* action askCharge send new Gateway::Charge via gateway
ChargeOrder_askCharge(p) ==
    /\ ((step_ChargeOrder[p] = "takeOrder"))
    /\ ch_gateway_charge' = ch_gateway_charge \cup {[req |-> cur_ChargeOrder[p]]}
    /\ step_ChargeOrder' = [step_ChargeOrder EXCEPT ![p] = "askCharge"]
    /\ UNCHANGED <<cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ ChargeOrder_askCharge_Guard(p)
    /\ ChargeOrder_askCharge_Effect(p)

\* @model ChargeOrder_askInvoice Payments::ChargeOrder::askInvoice
\* action askInvoice send takeOrder.order.total via invoices
ChargeOrder_askInvoice(p) ==
    /\ ((step_ChargeOrder[p] = "takeOutcome" /\ got_ChargeOrder_takeOutcome[p]))
    /\ ch_invoices_amount' = ch_invoices_amount \cup {[req |-> cur_ChargeOrder[p]]}
    /\ step_ChargeOrder' = [step_ChargeOrder EXCEPT ![p] = "askInvoice"]
    /\ UNCHANGED <<cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ ChargeOrder_askInvoice_Guard(p)
    /\ ChargeOrder_askInvoice_Effect(p)

\* @model ChargeOrder_takeInvoice Payments::ChargeOrder::takeInvoice
\* action takeInvoice accept invoice : Billing::Invoice via invoices
ChargeOrder_takeInvoice(p) ==
    /\ ((step_ChargeOrder[p] = "askInvoice"))
    /\ step_ChargeOrder' = [step_ChargeOrder EXCEPT ![p] = "takeInvoice"]
    /\ UNCHANGED <<cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ \E m \in ch_invoices_invoice :
        /\ m.req = cur_ChargeOrder[p]
        /\ ch_invoices_invoice' = ch_invoices_invoice \ {m}
        /\ ChargeOrder_takeInvoice_Guard(p, m)
        /\ ChargeOrder_takeInvoice_Effect(p, m)

\* @model ChargeOrder_takeOrder Payments::ChargeOrder::takeOrder
\* action takeOrder accept order : Payments::OrderToPay via paymentRequests
ChargeOrder_takeOrder(p) ==
    /\ ((step_ChargeOrder[p] = "answer") \/ (step_ChargeOrder[p] = "start"))
    /\ step_ChargeOrder' = [step_ChargeOrder EXCEPT ![p] = "takeOrder"]
    /\ UNCHANGED <<got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ \E m \in ch_paymentRequests_order :
        /\ m.req \notin {cur_ChargeOrder[q] : q \in ChargeOrderInst}
        /\ ch_paymentRequests_order' = ch_paymentRequests_order \ {m}
        /\ cur_ChargeOrder' = [cur_ChargeOrder EXCEPT ![p] = m.req]
        /\ ChargeOrder_takeOrder_Guard(p, m)
        /\ ChargeOrder_takeOrder_Effect(p, m)

\* @model ChargeOrder_takeOutcome Payments::ChargeOrder::takeOutcome
\* action takeOutcome accept ok : ScalarValues::Boolean via gateway
ChargeOrder_takeOutcome(p) ==
    /\ ((step_ChargeOrder[p] = "askCharge"))
    /\ step_ChargeOrder' = [step_ChargeOrder EXCEPT ![p] = "takeOutcome"]
    /\ UNCHANGED <<cur_ChargeOrder, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ \E m \in ch_gateway_ok :
        /\ m.req = cur_ChargeOrder[p]
        /\ ch_gateway_ok' = ch_gateway_ok \ {m}
        /\ got_ChargeOrder_takeOutcome' = [got_ChargeOrder_takeOutcome EXCEPT ![p] = m.val]
        /\ ChargeOrder_takeOutcome_Guard(p, m)
        /\ ChargeOrder_takeOutcome_Effect(p, m)

\* @model Refund_answer Payments::Refund::answer
\* action answer send takeOutcome.ok via paymentRequests
Refund_answer(p) ==
    /\ ((step_Refund[p] = "takeOutcome"))
    /\ ch_paymentRequests_done' = ch_paymentRequests_done \cup {[req |-> cur_Refund[p], val |-> got_Refund_takeOutcome[p]]}
    /\ step_Refund' = [step_Refund EXCEPT ![p] = "answer"]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ Refund_answer_Guard(p)
    /\ Refund_answer_Effect(p)

\* @model Refund_askRefund Payments::Refund::askRefund
\* action askRefund send new Gateway::Charge via gateway
Refund_askRefund(p) ==
    /\ ((step_Refund[p] = "takeRequest"))
    /\ ch_gateway_charge' = ch_gateway_charge \cup {[req |-> cur_Refund[p]]}
    /\ step_Refund' = [step_Refund EXCEPT ![p] = "askRefund"]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, cur_Refund, got_Refund_takeOutcome, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ Refund_askRefund_Guard(p)
    /\ Refund_askRefund_Effect(p)

\* @model Refund_takeOutcome Payments::Refund::takeOutcome
\* action takeOutcome accept ok : ScalarValues::Boolean via gateway
Refund_takeOutcome(p) ==
    /\ ((step_Refund[p] = "askRefund"))
    /\ step_Refund' = [step_Refund EXCEPT ![p] = "takeOutcome"]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, cur_Refund, ch_gateway_charge, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ \E m \in ch_gateway_ok :
        /\ m.req = cur_Refund[p]
        /\ ch_gateway_ok' = ch_gateway_ok \ {m}
        /\ got_Refund_takeOutcome' = [got_Refund_takeOutcome EXCEPT ![p] = m.val]
        /\ Refund_takeOutcome_Guard(p, m)
        /\ Refund_takeOutcome_Effect(p, m)

\* @model Refund_takeRequest Payments::Refund::takeRequest
\* action takeRequest accept request : Payments::RefundRequest via paymentRequests
Refund_takeRequest(p) ==
    /\ ((step_Refund[p] = "answer") \/ (step_Refund[p] = "start"))
    /\ step_Refund' = [step_Refund EXCEPT ![p] = "takeRequest"]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
    /\ \E m \in ch_paymentRequests_refundRequest :
        /\ m.req \notin {cur_Refund[q] : q \in RefundInst}
        /\ ch_paymentRequests_refundRequest' = ch_paymentRequests_refundRequest \ {m}
        /\ cur_Refund' = [cur_Refund EXCEPT ![p] = m.req]
        /\ Refund_takeRequest_Guard(p, m)
        /\ Refund_takeRequest_Effect(p, m)

\* The most messages of one request the environment sends into each element coming
\* in: one for each accept of it along one run of an action, MaxRepeats for one in a
\* loop of the run.
Budget_gateway_ok == 1
Budget_invoices_invoice == 1
Budget_paymentRequests_order == 1
Budget_paymentRequests_refundRequest == 1

EnvTake_gateway_charge == \E m \in ch_gateway_charge : ch_gateway_charge' = ch_gateway_charge \ {m}
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>> /\ UNCHANGED agentVars
Env_gateway_ok == \E r \in Req : \E v \in BOOLEAN :
    /\ (ChargeOrderInst /= {} \/ RefundInst /= {})
    /\ env_gateway_ok[r] < Budget_gateway_ok
    /\ [req |-> r, val |-> v] \notin ch_gateway_ok
    /\ ch_gateway_ok' = ch_gateway_ok \cup {[req |-> r, val |-> v]}
    /\ env_gateway_ok' = [env_gateway_ok EXCEPT ![r] = @ + 1]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>> /\ UNCHANGED agentVars
EnvTake_invoices_amount == \E m \in ch_invoices_amount : ch_invoices_amount' = ch_invoices_amount \ {m}
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>> /\ UNCHANGED agentVars
Env_invoices_invoice == \E r \in Req :
    /\ ChargeOrderInst /= {}
    /\ env_invoices_invoice[r] < Budget_invoices_invoice
    /\ [req |-> r] \notin ch_invoices_invoice
    /\ ch_invoices_invoice' = ch_invoices_invoice \cup {[req |-> r]}
    /\ env_invoices_invoice' = [env_invoices_invoice EXCEPT ![r] = @ + 1]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_paymentRequests_order, env_paymentRequests_refundRequest>> /\ UNCHANGED agentVars
EnvTake_paymentRequests_done == \E m \in ch_paymentRequests_done : ch_paymentRequests_done' = ch_paymentRequests_done \ {m}
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>> /\ UNCHANGED agentVars
Env_paymentRequests_order == \E r \in Req :
    /\ ChargeOrderInst /= {}
    /\ env_paymentRequests_order[r] < Budget_paymentRequests_order
    /\ env_paymentRequests_refundRequest[r] = 0
    /\ [req |-> r] \notin ch_paymentRequests_order
    /\ ch_paymentRequests_order' = ch_paymentRequests_order \cup {[req |-> r]}
    /\ env_paymentRequests_order' = [env_paymentRequests_order EXCEPT ![r] = @ + 1]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_refundRequest>> /\ UNCHANGED agentVars
Env_paymentRequests_refundRequest == \E r \in Req :
    /\ RefundInst /= {}
    /\ env_paymentRequests_refundRequest[r] < Budget_paymentRequests_refundRequest
    /\ env_paymentRequests_order[r] = 0
    /\ [req |-> r] \notin ch_paymentRequests_refundRequest
    /\ ch_paymentRequests_refundRequest' = ch_paymentRequests_refundRequest \cup {[req |-> r]}
    /\ env_paymentRequests_refundRequest' = [env_paymentRequests_refundRequest EXCEPT ![r] = @ + 1]
    /\ UNCHANGED <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order>> /\ UNCHANGED agentVars

GenInit ==
    /\ step_ChargeOrder = [p \in ChargeOrderInst |-> "start"]
    /\ cur_ChargeOrder = [p \in ChargeOrderInst |-> NoReq]
    /\ got_ChargeOrder_takeOutcome = [p \in ChargeOrderInst |-> FALSE]
    /\ step_Refund = [p \in RefundInst |-> "start"]
    /\ cur_Refund = [p \in RefundInst |-> NoReq]
    /\ got_Refund_takeOutcome = [p \in RefundInst |-> FALSE]
    /\ ch_gateway_charge = {}
    /\ ch_gateway_ok = {}
    /\ ch_invoices_amount = {}
    /\ ch_invoices_invoice = {}
    /\ ch_paymentRequests_done = {}
    /\ ch_paymentRequests_order = {}
    /\ ch_paymentRequests_refundRequest = {}
    /\ env_gateway_ok = [r \in Req |-> 0]
    /\ env_invoices_invoice = [r \in Req |-> 0]
    /\ env_paymentRequests_order = [r \in Req |-> 0]
    /\ env_paymentRequests_refundRequest = [r \in Req |-> 0]
Init == GenInit /\ AgentInit

ModelNext ==
    \/ \E p \in ChargeOrderInst : ChargeOrder_answer(p) \/ ChargeOrder_askCharge(p) \/ ChargeOrder_askInvoice(p) \/ ChargeOrder_takeInvoice(p) \/ ChargeOrder_takeOrder(p) \/ ChargeOrder_takeOutcome(p)
    \/ \E p \in RefundInst : Refund_answer(p) \/ Refund_askRefund(p) \/ Refund_takeOutcome(p) \/ Refund_takeRequest(p)
PartNext == ModelNext \/ AgentNext
EnvNext ==
    \/ EnvTake_gateway_charge
    \/ Env_gateway_ok
    \/ EnvTake_invoices_amount
    \/ Env_invoices_invoice
    \/ EnvTake_paymentRequests_done
    \/ Env_paymentRequests_order
    \/ Env_paymentRequests_refundRequest
vars == <<genVars, agentVars>>
Spec == Init /\ [][PartNext \/ EnvNext]_vars

\* The hold: the agent's own actions change none of structVars.
AgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars
====
