---- MODULE CheckoutFill ----
EXTENDS CheckoutState

\* The toy's Checkout, as the spike's agent filled it (spike v2, agent/Checkout.block2 and .block4).
\* @model CheckoutFill Payments::Checkout

\* The model's behavior covers what Checkout does; the agent adds only a record of the answers,
\* which the system's properties read once the answer has left through the boundary.
VARIABLES answered
\* @model answered Payments::ChargeOrder::answer
\* @code answered services/payments/api.py charge_order "raise RuntimeError(f\"payment declined: {result.reason}\")"
agentVars == <<answered>>
AgentInit == answered = {}

\* @code ChargeOrder_takeOrder services/payments/api.py charge_order "def charge_order(order: Order, settle_in: str"
ChargeOrder_takeOrder_Guard(p, m) == TRUE
ChargeOrder_takeOrder_Effect(p, m) == UNCHANGED agentVars

\* @code ChargeOrder_askCharge services/payments/api.py charge_order "result = client.charge(order.card_token, amount, settle_in)"
ChargeOrder_askCharge_Guard(p) == TRUE
ChargeOrder_askCharge_Effect(p) == UNCHANGED agentVars

\* @code ChargeOrder_takeOutcome services/payments/api.py charge_order "if not result.ok:"
ChargeOrder_takeOutcome_Guard(p, m) == TRUE
ChargeOrder_takeOutcome_Effect(p, m) == UNCHANGED agentVars

\* @code ChargeOrder_askInvoice services/payments/api.py charge_order "return billing.issue_invoice(order.order_id, amount, settle_in)"
ChargeOrder_askInvoice_Guard(p) == TRUE
ChargeOrder_askInvoice_Effect(p) == UNCHANGED agentVars

\* @code ChargeOrder_takeInvoice services/payments/api.py charge_order "return billing.issue_invoice(order.order_id, amount, settle_in)"
ChargeOrder_takeInvoice_Guard(p, m) == TRUE
ChargeOrder_takeInvoice_Effect(p, m) == UNCHANGED agentVars

\* @code ChargeOrder_answer services/payments/api.py charge_order "raise RuntimeError(f\"payment declined: {result.reason}\")"
\* @code ChargeOrder_answer services/payments/api.py charge_order "return billing.issue_invoice(order.order_id, amount, settle_in)"
ChargeOrder_answer_Guard(p) == TRUE
ChargeOrder_answer_Effect(p) ==
    answered' = answered \cup {<<cur_ChargeOrder[p], got_ChargeOrder_takeOutcome[p]>>}

\* @code Refund_takeRequest services/payments/refunds.py refund "def refund(charge_id: str, amount: float, currency: str) -> bool:"
Refund_takeRequest_Guard(p, m) == TRUE
Refund_takeRequest_Effect(p, m) == UNCHANGED agentVars

\* @code Refund_askRefund services/payments/refunds.py refund "result = CardProviderClient().refund(charge_id, amount, currency)"
Refund_askRefund_Guard(p) == TRUE
Refund_askRefund_Effect(p) == UNCHANGED agentVars

\* @code Refund_takeOutcome services/payments/refunds.py refund "result = CardProviderClient().refund(charge_id, amount, currency)"
Refund_takeOutcome_Guard(p, m) == TRUE
Refund_takeOutcome_Effect(p, m) == UNCHANGED agentVars

\* @code Refund_answer services/payments/refunds.py refund "return result.ok"
Refund_answer_Guard(p) == TRUE
Refund_answer_Effect(p) == UNCHANGED agentVars

\* @code ch_invoices_amount services/payments/api.py charge_order "return billing.issue_invoice(order.order_id, amount, settle_in)"
\* @code ch_invoices_invoice services/payments/api.py charge_order "return billing.issue_invoice(order.order_id, amount, settle_in)"
\* @code ch_paymentRequests_order services/payments/api.py charge_order "def charge_order(order: Order, settle_in: str"
\* @code ch_paymentRequests_refundRequest services/payments/refunds.py refund "def refund(charge_id: str, amount: float, currency: str) -> bool:"
\* @code ch_paymentRequests_done services/payments/api.py charge_order "raise RuntimeError(f\"payment declined: {result.reason}\")"
\* @code ch_gateway_charge services/payments/api.py charge_order "result = client.charge(order.card_token, amount, settle_in)"
\* @code ch_gateway_charge services/payments/refunds.py refund "result = CardProviderClient().refund(charge_id, amount, currency)"
\* @code ch_gateway_ok services/payments/api.py charge_order "if not result.ok:"
\* @code ch_gateway_ok services/payments/refunds.py refund "return result.ok"

AgentNext == FALSE

\* @assumption twoOrders "nothing in api.py keeps two calls of charge_order apart"
Scenario_twoOrders_Req == {"r1", "r2"}
Scenario_twoOrders_ChargeOrderInst == {"chargeOrder1", "chargeOrder2"}

\* @model DeclinedIsAnsweredNotDone Payments::ChargeOrder::answer
\* @requirement DeclinedIsAnsweredNotDone BookshopRequirements::paidOrderIsInvoiced
DeclinedIsAnsweredNotDone ==
    \A m \in ch_paymentRequests_done : (\E a \in answered : a[1] = m.req /\ ~a[2]) => ~m.val

\* The first test charges an order through a stand-in card provider that takes it, and checks
\* that billing was asked for the invoice: an order answered after a charge that was taken.
\* @test charged tests/test_payments.py test_charge_order_charges_through_the_provider_and_asks_billing_for_an_invoice "assert asked == [(\"ord-1\", 92.0, \"EUR\")]"
Outcome_charged == \E a \in answered : a[2]

\* The second test refunds a charge and checks that the refund is answered as done.
\* @test refunded tests/test_payments.py test_refund_accepts_a_charge_refund "assert refund(\"ch_1\", 25.0, \"EUR\") is True"
Outcome_refunded == \E p \in RefundInst : step_Refund[p] = "answer" /\ got_Refund_takeOutcome[p]
====
