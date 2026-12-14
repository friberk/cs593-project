---- MODULE BookshopFill ----
EXTENDS BookshopSystem

\* The toy's Bookshop, with the properties the spike's agent stated across its pieces (spike v2,
\* agent/Bookshop.block4) and the scenarios of the spike's cfgs.
\* @model BookshopFill Bookshop::Bookshop

\* @assumption lostReply "one reply of the card provider may be lost"
Scenario_lostReply_Gateway_LostLimit == 1

\* @assumption twoOrders "two orders at once, with no fault of the card provider"
Scenario_twoOrders_Req == {"r1", "r2"}
Scenario_twoOrders_Checkout_ChargeOrderInst == {"chargeOrder1", "chargeOrder2"}
Scenario_twoOrders_Checkout_RefundInst == {}
Scenario_twoOrders_Gateway_HandleChargeInst == {"handleCharge1", "handleCharge2"}
Scenario_twoOrders_Gateway_ErrorLimit == 0
Scenario_twoOrders_Billing_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}

\* @model PaidOrderIsInvoiced Bookshop::Bookshop
\* @requirement PaidOrderIsInvoiced BookshopRequirements::paidOrderIsInvoiced
PaidOrderIsInvoiced ==
    \A a \in Checkout_answered :
        Gateway_ledger[a[1]] >= 1 => \E i \in Billing_invoices : i[1] = a[1]

\* @model InvoiceOnlyAfterTake Payments::ChargeOrder::askInvoice
\* @unstated InvoiceOnlyAfterTake "No document states it; charge_order asks billing only after a charge that succeeded."
\* @says InvoiceOnlyAfterTake "An order is invoiced only once the card provider has taken its charge."
InvoiceOnlyAfterTake == \A i \in Billing_invoices : Gateway_ledger[i[1]] >= 1
====
