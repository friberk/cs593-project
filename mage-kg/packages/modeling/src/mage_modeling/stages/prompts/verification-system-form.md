package BookshopVerification {
    verification def FrontPageIsServed {
        doc /* A request for the shop's front page is answered with the page. */
        @Mage::Realization { path = "tests/test_http.py"; }
        @Mage::Source { path = "tests/test_http.py"; quote = "assert response.status_code == 200"; }
        @Mage::NotInGraph { reason = "The test sends its request through the web framework's dispatch, which calls the page's handler: the code graph does not see that call."; }
        subject bookshop : Bookshop::Bookshop;
    }
}
