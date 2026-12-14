package BookshopSpecifications {
    verification def BillingSpecification {
        doc /* The specification of Billing::Billing in TLA+, Bookshop/Billing/Billing.tla, checked by TLC under each of its configurations. */
        @Mage::Specification { path = "Bookshop/Billing/Billing.tla"; module = "Billing"; config = "Bookshop/Billing/Billing.cfg"; }
        @VerificationCases::VerificationMethod { kind = VerificationCases::VerificationMethodKind::analyze; }
        subject billing : Billing::Billing;
        objective {
            verify BookshopRequirements::paidOrderIsInvoiced;
            verify BookshopSpecifications::billingInvoiceNumbersUnique;
        }
    }
    @Mage::Specification about Billing::IssueInvoice { path = "Bookshop/Billing/Billing.tla"; module = "Billing"; config = "Bookshop/Billing/Billing.cfg"; }
    @Mage::Verdict about BillingSpecification { config = "Bookshop/Billing/Billing.cfg"; result = "holds"; property = "InvoiceNumbersUnique"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Verdict about BillingSpecification { config = "Bookshop/Billing/Billing.cfg"; result = "holds"; property = "InvoicesHaveANumber"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Property about BookshopRequirements::paidOrderIsInvoiced { module = "Billing"; operator = "InvoicesHaveANumber"; }
    requirement def BillingInvoiceNumbersUnique {
        doc /* No two invoices have one number. */
        @Mage::Property { module = "Billing"; operator = "InvoiceNumbersUnique"; unstated = "No file says an invoice's number is its own; the counter in issue_invoice suggests it is meant to be."; }
    }
    requirement billingInvoiceNumbersUnique : BillingInvoiceNumbersUnique;

    verification def BookshopSpecification {
        doc /* The specification of Bookshop::Bookshop in TLA+, Bookshop/Bookshop.tla, checked by TLC under each of its configurations. */
        @Mage::Specification { path = "Bookshop/Bookshop.tla"; module = "Bookshop"; config = "Bookshop/Bookshop.cfg"; }
        @VerificationCases::VerificationMethod { kind = VerificationCases::VerificationMethodKind::analyze; }
        subject bookshop : Bookshop::Bookshop;
        objective {
            verify BookshopRequirements::paidOrderIsInvoiced;
            verify BookshopSpecifications::bookshopInvoiceOnlyAfterTake;
        }
    }
    @Mage::Specification about Billing::IssueInvoice, Gateway::HandleCharge, Payments::ChargeOrder, Payments::Refund { path = "Bookshop/Bookshop.tla"; module = "Bookshop"; config = "Bookshop/Bookshop.cfg"; }
    @Mage::Verdict about BookshopSpecification { config = "Bookshop/Bookshop.cfg"; result = "holds"; property = "InvoiceOnlyAfterTake"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Verdict about BookshopSpecification { config = "Bookshop/Bookshop.cfg"; result = "holds"; property = "PaidOrderIsInvoiced"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Property about BookshopRequirements::paidOrderIsInvoiced { module = "Bookshop"; operator = "PaidOrderIsInvoiced"; }
    requirement def BookshopInvoiceOnlyAfterTake {
        doc /* An order is invoiced only once the card provider has taken its charge. */
        @Mage::Property { module = "Bookshop"; operator = "InvoiceOnlyAfterTake"; unstated = "No document states it; charge_order asks billing only after a charge that succeeded."; }
    }
    requirement bookshopInvoiceOnlyAfterTake : BookshopInvoiceOnlyAfterTake;

    verification def GatewaySpecification {
        doc /* The specification of Gateway::Gateway in TLA+, Bookshop/Payments/Gateway/Gateway.tla, checked by TLC under each of its configurations. */
        @Mage::Specification { path = "Bookshop/Payments/Gateway/Gateway.tla"; module = "Gateway"; config = "Bookshop/Payments/Gateway/Gateway.cfg"; }
        @VerificationCases::VerificationMethod { kind = VerificationCases::VerificationMethodKind::analyze; }
        subject gateway : Gateway::Gateway;
        objective {
            verify BookshopRequirements::cardIsChargedThroughProvider;
            verify BookshopSpecifications::gatewayAtMostOneTakePerRequest;
            verify BookshopSpecifications::gatewayLedgerNeverShrinks;
        }
    }
    @Mage::Specification about Gateway::HandleCharge { path = "Bookshop/Payments/Gateway/Gateway.tla"; module = "Gateway"; config = "Bookshop/Payments/Gateway/Gateway.cfg"; }
    @Mage::Verdict about GatewaySpecification { config = "Bookshop/Payments/Gateway/Gateway.cfg"; result = "holds"; property = "AtMostOneTakePerRequest"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Verdict about GatewaySpecification { config = "Bookshop/Payments/Gateway/Gateway.cfg"; result = "holds"; property = "LedgerNeverShrinks"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Verdict about GatewaySpecification { config = "Bookshop/Payments/Gateway/Gateway.cfg"; result = "holds"; property = "OkMeansTaken"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Verdict about GatewaySpecification { config = "Bookshop/Payments/Gateway/Gateway_lostReply.cfg"; result = "violated"; property = "AtMostOneTakePerRequest"; states = 42; trace = "Bookshop/Payments/Gateway/Gateway.Gateway_lostReply.trace.json"; assumptions = "one reply of the provider may be lost"; deadline = 120.0; }
    @Mage::Verdict about GatewaySpecification { config = "Bookshop/Payments/Gateway/Gateway_lostReply.cfg"; result = "unchecked"; property = "LedgerNeverShrinks"; states = 42; trace = ""; assumptions = "one reply of the provider may be lost"; deadline = 120.0; }
    @Mage::Verdict about GatewaySpecification { config = "Bookshop/Payments/Gateway/Gateway_lostReply.cfg"; result = "unchecked"; property = "OkMeansTaken"; states = 42; trace = ""; assumptions = "one reply of the provider may be lost"; deadline = 120.0; }
    @Mage::Property about BookshopRequirements::cardIsChargedThroughProvider { module = "Gateway"; operator = "OkMeansTaken"; }
    requirement def GatewayAtMostOneTakePerRequest {
        doc /* The card provider takes each charge at most once. */
        @Mage::Property { module = "Gateway"; operator = "AtMostOneTakePerRequest"; unstated = "No file says the provider takes a request once; the retry of a charge that may have been taken suggests it."; }
    }
    requirement gatewayAtMostOneTakePerRequest : GatewayAtMostOneTakePerRequest;
    requirement def GatewayLedgerNeverShrinks {
        doc /* The card provider never forgets a charge it took. */
        @Mage::Property { module = "Gateway"; operator = "LedgerNeverShrinks"; unstated = "No file says the provider forgets nothing it took; a take is a charge of the card."; }
    }
    requirement gatewayLedgerNeverShrinks : GatewayLedgerNeverShrinks;

    verification def CheckoutSpecification {
        doc /* The specification of Payments::Checkout in TLA+, Bookshop/Payments/Checkout.tla, checked by TLC under each of its configurations. */
        @Mage::Specification { path = "Bookshop/Payments/Checkout.tla"; module = "Checkout"; config = "Bookshop/Payments/Checkout.cfg"; }
        @VerificationCases::VerificationMethod { kind = VerificationCases::VerificationMethodKind::analyze; }
        subject checkout : Payments::Checkout;
        objective {
            verify BookshopRequirements::paidOrderIsInvoiced;
        }
    }
    @Mage::Specification about Payments::ChargeOrder, Payments::Refund { path = "Bookshop/Payments/Checkout.tla"; module = "Checkout"; config = "Bookshop/Payments/Checkout.cfg"; }
    @Mage::Verdict about CheckoutSpecification { config = "Bookshop/Payments/Checkout.cfg"; result = "holds"; property = "DeclinedIsAnsweredNotDone"; states = 42; trace = ""; assumptions = ""; deadline = 120.0; }
    @Mage::Property about BookshopRequirements::paidOrderIsInvoiced { module = "Checkout"; operator = "DeclinedIsAnsweredNotDone"; }

    verification def PaymentsSpecification {
        doc /* The specification of Payments::Payments in TLA+, Bookshop/Payments/Payments.tla, checked by TLC under each of its configurations. */
        @Mage::Specification { path = "Bookshop/Payments/Payments.tla"; module = "Payments"; config = "Bookshop/Payments/Payments.cfg"; }
        @VerificationCases::VerificationMethod { kind = VerificationCases::VerificationMethodKind::analyze; }
        subject payments : Payments::Payments;
    }
    @Mage::Specification about Gateway::HandleCharge, Payments::ChargeOrder, Payments::Refund { path = "Bookshop/Payments/Payments.tla"; module = "Payments"; config = "Bookshop/Payments/Payments.cfg"; }
}
