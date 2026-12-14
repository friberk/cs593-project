package Payments {
    item def OrderToPay {
        attribute amount : ScalarValues::Real;
    }
    port def PaymentRequestPort {
        doc /* Takes an order to pay, and answers whether it was paid. */
        in item order : OrderToPay;
        out attribute paid : ScalarValues::Boolean;
    }
    part def Checkout {
        doc /* Charges an order's card, and asks billing for the invoice of a paid order. */
        port paymentRequests : PaymentRequestPort;
        port gateway : ~Gateway::ChargePort;
        port invoices : ~Billing::InvoicePort;
        perform action payOrder : PayOrder {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
            in port invoices = Checkout::invoices;
        }
    }
    action def PayOrder {
        doc /* Way in: an order to pay arriving at paymentRequests. Converts its amount to the
               settling currency, charges the card through the gateway and, only when the
               charge succeeded, asks billing for the invoice; answers whether it was paid. */
        @Mage::Realization { path = "services/payments/api.py"; }
        @Mage::WayIn { path = "services/payments/api.py"; symbol = "charge_order"; }
        @Mage::Exit { line = 24; symbol = "charge_order"; step = "answer"; }
        @Mage::Exit { line = 25; symbol = "charge_order"; step = "askInvoice"; }
        in port paymentRequests : PaymentRequestPort;
        in port gateway : ~Gateway::ChargePort;
        in port invoices : ~Billing::InvoicePort;
        action takeOrder accept order : OrderToPay via paymentRequests;
        action convertAmount;
        action askCharge send new Gateway::Charge(amount = takeOrder.order.amount) via gateway;
        action takeOutcome accept ok : ScalarValues::Boolean via gateway;
        decide charged;
        action askInvoice send takeOrder.order.amount via invoices;
        action takeInvoice accept invoice : Billing::Invoice via invoices;
        action answer send takeOutcome.ok via paymentRequests;
        first start then takeOrder;
        first takeOrder then convertAmount;
        first convertAmount then askCharge;
        first askCharge then takeOutcome;
        first takeOutcome then charged;
        first charged if takeOutcome.ok then askInvoice;
        first charged if not takeOutcome.ok then answer;
        first askInvoice then takeInvoice;
        first takeInvoice then answer;
        first answer then takeOrder;
    }
    part def Payments {
        doc /* Takes payment for orders through the card provider, and refunds charges. */
        port paymentRequests : PaymentRequestPort;
        port invoices : ~Billing::InvoicePort;
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
        bind checkout.paymentRequests = paymentRequests;
        bind checkout.invoices = invoices;
        connection charging connect checkout.gateway to gateway.charges;
    }
}
