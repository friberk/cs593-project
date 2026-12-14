"""The toy's finished model and its Fills are what they were before the toy became a script for
the scripted agent (`mtk-r1u.16`): the SHA-256 of every file, taken on the commit before that work
changed any fixture (`0e0cfaf1`). `the_toys_finished_model()` and `the_toys_fills()` are computed
from the very fixture the work changes, so neither can be its own witness: these literals are."""

import hashlib
from collections.abc import Mapping

from mage_infra.testing.toy_model import the_toys_fills, the_toys_finished_model

FINISHED_MODEL = {
    "Bookshop.sysml": "1971750e808275862d031553cfcdfb7c66b19da0ccd3a0873ac36191c6aad06b",
    "Bookshop/Billing.sysml": "b7dc2d0615af86dad41b137bf32a7887a5fb12737e8c029798e83252e3837498",
    "Bookshop/BillingVerification.sysml": (
        "7f2b3dff55e8c18cd04e23a09329b3526c27f1d8f93f9b82b47d854161148390"
    ),
    "Bookshop/Payments.sysml": "cd0c44d8ac9fb056ff9ee878a6f9e45ccc429666ae85ab80855bcd049bca51a3",
    "Bookshop/Payments/Gateway.sysml": (
        "97d9313148581555d11bee309b46d31de28122ab0f281b5dce558d25f720b44d"
    ),
    "Bookshop/PaymentsVerification.sysml": (
        "f81cd2bc0bc5e3bcfcbb9d268a302b665b87c7179a3c22c6eed66b45f4e20ea6"
    ),
    "Bookshop/Requirements.sysml": (
        "c0fe26d8e250bf09fb124f29bb3754681c2542a1a5066cac9fb6f922ac2cdcaf"
    ),
    "Mage.sysml": "afe76695610d216b383a347e04c50a16ce6debb2a89b9c21a81e74d2761be78c",
}

FILLS = {
    "Bookshop/Billing/BillingFill.tla": (
        "2f02b336a2ca67105ff16988e65d536d89e482ac94f58dd44cb144ab227f5b59"
    ),
    "Bookshop/BookshopFill.tla": "c61f3bd1a8fa12766921ccc4b4fad210a164d085baa9984bc7664789b1132db5",
    "Bookshop/Payments/CheckoutFill.tla": (
        "19c4622daecf693166dfa4d4416f4dd21a794b11dba55c11b918ca7ec0fa681a"
    ),
    "Bookshop/Payments/Gateway/GatewayFill.tla": (
        "d3b16e665afcc9fada59a4e0b88475f82cbfc80265e9c914842d9fd2a61121f2"
    ),
    "Bookshop/Payments/PaymentsFill.tla": (
        "a3ff220286babf2f88d20d942767bbfe9cf0b81afbf99ffc3784f8773a23446d"
    ),
}


def digests(files: Mapping[str, str]) -> dict[str, str]:
    return {path: hashlib.sha256(text.encode("utf-8")).hexdigest() for path, text in files.items()}


def test_the_toys_finished_model_is_what_it_was() -> None:
    assert digests(the_toys_finished_model()) == FINISHED_MODEL


def test_the_toys_fills_are_what_they_were() -> None:
    assert digests(the_toys_fills()) == FILLS
