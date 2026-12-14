package BookshopRequirements {
    requirement def PaidOrderIsInvoiced {
        doc /* The system shall give every paid order an invoice with a number. */
        @Mage::Source { path = "docs/requirements.md"; quote = "Every paid order gets an invoice with a number."; }
    }
    requirement def CardIsChargedThroughProvider {
        doc /* The system shall charge a card through the card provider. */
        @Mage::Source { path = "docs/requirements.md"; quote = "A card is charged through the card provider."; }
    }
    requirement def ChargeCanBeRefunded {
        doc /* The system shall answer a refund of a charge as done. */
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert refund(\"ch_1\", 25.0, \"EUR\") is True"; }
    }
    use case def PayForAnOrder {
        doc /* A customer pays for an order by card and gets its invoice, and can have the charge
               refunded. */
        subject bookshop : Bookshop::Bookshop;
        actor customer : BookshopContext::Customer;
        actor cardProvider : BookshopContext::CardProvider;
        objective { doc /* The order is paid and invoiced, or its charge is refunded. */ }
        action chargeOrder : Payments::ChargeOrder;
        action refund : Payments::Refund;
    }
    @Mage::NotAUseCase { way = "Billing::IssueInvoice"; reason = "Only Payments calls it, for an order it has charged."; }
}
