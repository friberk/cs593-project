---- MODULE CheckoutState ----
EXTENDS Naturals, FiniteSets

\* Written by code from the model: the constants and the generated variables.
\* @model CheckoutState Payments::Checkout
\* @files CheckoutState services/payments/*.py
CONSTANTS Req, ChargeOrderInst, RefundInst
NoReq == "none"

\* The base cfg's bounds of the constants code generates, code's (mtk-dq6.49): one
\* request and one instance of each action, the fewest that run every action. More is an
\* assumption: a scenario of the Fill sets more (`Scenario_<s>_Req`).
Bound_Req == {"r1"}
Bound_ChargeOrderInst == {"chargeOrder1"}
Bound_RefundInst == {"refund1"}

\* @model step_ChargeOrder Payments::ChargeOrder
\* @model cur_ChargeOrder Payments::ChargeOrder
\* @files step_ChargeOrder services/payments/api.py
\* @files cur_ChargeOrder services/payments/api.py
\* @files step_ChargeOrder services/payments/currency.py
\* @files cur_ChargeOrder services/payments/currency.py
\* @model got_ChargeOrder_takeOutcome Payments::ChargeOrder::takeOutcome
\* @model step_Refund Payments::Refund
\* @model cur_Refund Payments::Refund
\* @files step_Refund services/payments/refunds.py
\* @files cur_Refund services/payments/refunds.py
\* @model got_Refund_takeOutcome Payments::Refund::takeOutcome
\* @model ch_gateway_charge Payments::Checkout::gateway
\* @model ch_gateway_charge Gateway::ChargePort::charge
\* @model ch_gateway_ok Payments::Checkout::gateway
\* @model ch_gateway_ok Gateway::ChargePort::ok
\* @model ch_invoices_amount Payments::Checkout::invoices
\* @model ch_invoices_amount Billing::InvoicePort::amount
\* @model ch_invoices_invoice Payments::Checkout::invoices
\* @model ch_invoices_invoice Billing::InvoicePort::invoice
\* @model ch_paymentRequests_done Payments::Checkout::paymentRequests
\* @model ch_paymentRequests_done Payments::PaymentRequestsPort::done
\* @model ch_paymentRequests_order Payments::Checkout::paymentRequests
\* @model ch_paymentRequests_order Payments::PaymentRequestsPort::order
\* @model ch_paymentRequests_refundRequest Payments::Checkout::paymentRequests
\* @model ch_paymentRequests_refundRequest Payments::PaymentRequestsPort::refundRequest
\* @model env_gateway_ok Payments::Checkout::gateway
\* @model env_gateway_ok Gateway::ChargePort::ok
\* @model env_invoices_invoice Payments::Checkout::invoices
\* @model env_invoices_invoice Billing::InvoicePort::invoice
\* @model env_paymentRequests_order Payments::Checkout::paymentRequests
\* @model env_paymentRequests_order Payments::PaymentRequestsPort::order
\* @model env_paymentRequests_refundRequest Payments::Checkout::paymentRequests
\* @model env_paymentRequests_refundRequest Payments::PaymentRequestsPort::refundRequest
VARIABLES step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest
genVars == <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
\* What the agent's own actions may not change: every generated variable but the action
\* definitions' own attributes (attr_), whose values the model leaves to the inside.
structVars == <<step_ChargeOrder, cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, ch_invoices_amount, ch_invoices_invoice, ch_paymentRequests_done, ch_paymentRequests_order, ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, env_paymentRequests_order, env_paymentRequests_refundRequest>>
====
