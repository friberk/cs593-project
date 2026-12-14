---- MODULE PaymentsFill ----
EXTENDS PaymentsSystem

\* The toy's Payments: Checkout and Gateway composed through `charging`. What each piece does
\* is in its own module; across the two, no property holds that the bookshop's do not state.
\* @model PaymentsFill Payments::Payments

\* A refund is asked of Gateway as a charge is; what the card provider does with it is outside.
\* @no-property BookshopRequirements::chargeCanBeRefunded "Refund asks Gateway's HandleCharge as a charge does, and answers what it is told; that the provider takes the refund is outside the system, and the order of Refund's steps is the model's own, which every check holds already."
\* @no-property BookshopRequirements::refundIsAnsweredDone "Refund answers what Gateway's HandleCharge tells it; that a refund the provider takes is answered as done is what its test observes, and the verification case that verifies it cites that line."
====
