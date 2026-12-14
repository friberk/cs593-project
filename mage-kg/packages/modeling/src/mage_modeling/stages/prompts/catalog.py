"""Single declarative binding table for all stage prompts and static worked forms."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache

from mage_modeling.evidence import GENERATED_TITLE
from mage_modeling.stages.common import (
    ENDING,
    NOTES,
    REVIEWER_HOLDS_OWN_FILES,
    REVIEWER_OPENS_FILES,
)
from mage_modeling.stages.prompts._render import (
    FORM_NAMES,
    NAMES,
    TEMPLATE_NAMES,
    read_raw,
    render,
)

STRUCTURE_NOTES = """\
The notes file `AGENTS.md` holds the notes of the system's agent, for every agent to read. Your \
own notes file is the one you write, with `notes`.
"""

SATISFY_BY_MAIN_PART = (
    '{"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Payments"}'
)
SATISFY_BY_PIECE = (
    '{"requirement": "BookshopRequirements::CardIsChargedThroughProvider", '
    '"by": "Gateway::Gateway"}'
)
SATISFY_BY_SYSTEM = (
    '{"requirement": "BookshopRequirements::PaidOrderIsInvoiced", "by": "Bookshop::Bookshop"}'
)
WRITTEN_SATISFY = "satisfy chargeCanBeRefunded by Bookshop::Bookshop::payments;"
VERIFY = (
    '{"case": "PaymentsVerification::ChargingAndRefunding", '
    '"requirement": "BookshopRequirements::PaidOrderIsInvoiced"}'
)
ACTOR = "part def Customer { doc /* Orders books and pays for them by card. */ }"

_RUBRIC_VARS: Mapping[str, str] = {
    "REVIEWER_OPENS_FILES": REVIEWER_OPENS_FILES,
    "REVIEWER_HOLDS_OWN_FILES": REVIEWER_HOLDS_OWN_FILES,
}

_BINDINGS: Mapping[str, Mapping[str, str]] = {
    "behavior-behavior-only": {},
    "behavior-intro": {},
    "behavior-libraries": {},
    "behavior-rubric": _RUBRIC_VARS,
    "behavior-task": {"FORM": read_raw("behavior-form")},
    "requirements-intro": {},
    "requirements-rubric": _RUBRIC_VARS,
    "requirements-task": {
        "ACTOR": ACTOR,
        "SATISFY_BY_MAIN_PART": SATISFY_BY_MAIN_PART,
        "WRITTEN_SATISFY": WRITTEN_SATISFY,
        "SATISFY_BY_PIECE": SATISFY_BY_PIECE,
        "SATISFY_BY_SYSTEM": SATISFY_BY_SYSTEM,
        "VERIFY": VERIFY,
        "FORM": read_raw("requirements-form"),
    },
    "requirements-what": {},
    "specification-intro": {},
    "specification-language": {},
    "specification-rubric": {
        **_RUBRIC_VARS,
        "GENERATED_TITLE": GENERATED_TITLE,
    },
    "specification-task": {
        "GENERATED_TITLE": GENERATED_TITLE,
        "DECISION_FORM": read_raw("specification-decision-form"),
        "FORM": read_raw("specification-form"),
    },
    "specification-working": {
        "NOTES": NOTES,
        "ENDING": ENDING,
    },
    "structure-connect-intro": {},
    "structure-connect-rubric": _RUBRIC_VARS,
    "structure-connect-task": {"_NOTES": STRUCTURE_NOTES},
    "structure-cut-intro": {},
    "structure-cut-rubric": _RUBRIC_VARS,
    "structure-cut-task": {"_NOTES": STRUCTURE_NOTES},
    "system-intro": {},
    "system-rubric": _RUBRIC_VARS,
    "system-task": {},
    "verification-cases-only": {},
    "verification-intro": {},
    "verification-rubric": _RUBRIC_VARS,
    "verification-task": {
        "SYSTEM_FORM": read_raw("verification-system-form"),
        "FORM": read_raw("verification-form"),
    },
}


@cache
def prompt(name: str) -> str:
    """Return rendered prompt or verbatim static form for stage prompt `name`."""
    if name in FORM_NAMES:
        return read_raw(name)
    if name in _BINDINGS:
        return render(name, **_BINDINGS[name])
    msg = f"unknown stage prompt: {name!r}"
    raise FileNotFoundError(msg)


@cache
def rendered() -> Mapping[str, str]:
    """Return `{f"{name}.md": text}` for every prompt template and static form, sorted by name."""
    missing = set(TEMPLATE_NAMES) - set(_BINDINGS)
    extra = set(_BINDINGS) - set(TEMPLATE_NAMES)
    assert not missing, f"templates missing from catalog._BINDINGS: {sorted(missing)}"
    assert not extra, f"catalog._BINDINGS names unknown templates: {sorted(extra)}"
    assert set(_BINDINGS).isdisjoint(FORM_NAMES)
    out: dict[str, str] = {}
    for name in NAMES:
        text = prompt(name)
        if name not in FORM_NAMES:
            assert "{{" not in text, f"unrendered placeholder in {name}"
        out[f"{name}.md"] = text
    return out
