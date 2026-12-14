package PaymentsVerification {
    verification def ChargingAndRefunding {
        doc /* Charging an order through the card provider asks billing for its invoice, and a
               charge can be refunded. */
        @Mage::Realization { path = "tests/test_payments.py"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert asked == [(\"ord-1\", 92.0, \"EUR\")]"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert refund(\"ch_1\", 25.0, \"EUR\") is True"; }
        subject checkout : Payments::Checkout;
    }
    @Mage::NotVerifying { path = "tests/payments_stubs.py"; reason = "It holds the stand-in for the card provider that the tests of Payments use, and checks nothing."; }
}
