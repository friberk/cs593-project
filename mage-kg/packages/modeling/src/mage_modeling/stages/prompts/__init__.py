"""The stages' Jinja2 prompt templates (`*.md.j2`) and verbatim worked forms (`*-form.md`).

Reading packaged text in `mage_modeling` is allowed by ADR 0063 and ADR 0066; this package is
the one place that does it.
"""

from mage_modeling.stages.prompts._render import (
    ENVIRONMENT,
    FORM_NAMES,
    NAMES,
    TEMPLATE_NAMES,
    read_raw,
    render,
)
from mage_modeling.stages.prompts.catalog import prompt, rendered

__all__ = [
    "ENVIRONMENT",
    "FORM_NAMES",
    "NAMES",
    "TEMPLATE_NAMES",
    "prompt",
    "read_raw",
    "render",
    "rendered",
]
