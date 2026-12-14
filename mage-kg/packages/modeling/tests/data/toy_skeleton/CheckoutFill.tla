---- MODULE CheckoutFill ----
EXTENDS CheckoutState

\* The agent's module, the one file of the specification it writes: its own constants,
\* variables and actions, the guard and effect of each generated action, the bounds and
\* the properties. Code writes this stub once, when the file is absent.
\* @model CheckoutFill Payments::Checkout

\* The agent's constants and variables (none yet), with their @model and @code ties.
agentVars == <<>>
AgentInit == TRUE

\* @code ChargeOrder_answer TODO
ChargeOrder_answer_Guard(p) == TRUE
ChargeOrder_answer_Effect(p) == UNCHANGED agentVars

\* @code ChargeOrder_askCharge TODO
ChargeOrder_askCharge_Guard(p) == TRUE
ChargeOrder_askCharge_Effect(p) == UNCHANGED agentVars

\* @code ChargeOrder_askInvoice TODO
ChargeOrder_askInvoice_Guard(p) == TRUE
ChargeOrder_askInvoice_Effect(p) == UNCHANGED agentVars

\* @code ChargeOrder_takeInvoice TODO
ChargeOrder_takeInvoice_Guard(p, m) == TRUE
ChargeOrder_takeInvoice_Effect(p, m) == UNCHANGED agentVars

\* @code ChargeOrder_takeOrder TODO
ChargeOrder_takeOrder_Guard(p, m) == TRUE
ChargeOrder_takeOrder_Effect(p, m) == UNCHANGED agentVars

\* @code ChargeOrder_takeOutcome TODO
ChargeOrder_takeOutcome_Guard(p, m) == TRUE
ChargeOrder_takeOutcome_Effect(p, m) == UNCHANGED agentVars

\* @code Refund_answer TODO
Refund_answer_Guard(p) == TRUE
Refund_answer_Effect(p) == UNCHANGED agentVars

\* @code Refund_askRefund TODO
Refund_askRefund_Guard(p) == TRUE
Refund_askRefund_Effect(p) == UNCHANGED agentVars

\* @code Refund_takeOutcome TODO
Refund_takeOutcome_Guard(p, m) == TRUE
Refund_takeOutcome_Effect(p, m) == UNCHANGED agentVars

\* @code Refund_takeRequest TODO
Refund_takeRequest_Guard(p, m) == TRUE
Refund_takeRequest_Effect(p, m) == UNCHANGED agentVars

\* @code ch_gateway_charge TODO
\* @code ch_gateway_ok TODO
\* @code ch_invoices_amount TODO
\* @code ch_invoices_invoice TODO
\* @code ch_paymentRequests_done TODO
\* @code ch_paymentRequests_order TODO
\* @code ch_paymentRequests_refundRequest TODO

\* The agent's own actions (steps inside an action the model does not show).
AgentNext == FALSE

\* The properties, each with @model and @requirement or @unstated ties.
====
