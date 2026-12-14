"""The one reading of a qualified name and of a graph symbol token that the specification code
shares. No IO."""


def short_name(qualified: str) -> str:
    """The last segment of a qualified name (`Payments::ChargeOrder::invoices` gives `invoices`;
    a bare name is its own). The real tool reads a step's `via` qualified by its action, while a
    perform binds a port by the parameter's bare name, so a lookup of one by the other goes
    through this."""
    return qualified.rsplit("::", 1)[-1]


OWN = "Own"
"""The suffix of the module of a part's own actions when the part has pieces (rulings R40)."""


def own_module(definition: str) -> str:
    """The module of the actions a part with pieces performs itself, beside its composition's
    (`PaymentsOwn` for `Payments::Payments`): the part's own actions run as one more instance in
    its composition, written and checked as a leaf's are."""
    return f"{short_name(definition)}{OWN}"


def symbol_token(label: str) -> str:
    """The symbol token `@code`, `@test` and `@not-specified` accept for a graph node whose raw
    label is `label` (`.charge()` gives `charge`; `issue_invoice()` gives `issue_invoice`)."""
    return label.removesuffix("()").removeprefix(".")
