"""Low-level Jinja2 and raw-form loading for `mage_modeling.stages.prompts`.

Reading packaged text in `mage_modeling` is allowed only via this package (ADR 0063, ADR 0066);
it uses `importlib.resources` with `FunctionLoader` and performs zero filesystem IO.
"""

from __future__ import annotations

from functools import cache
from importlib import resources

from jinja2 import Environment, FunctionLoader, StrictUndefined, TemplateNotFound

_ROOT = resources.files(__name__)

FORM_NAMES: tuple[str, ...] = tuple(
    sorted(
        entry.name.removesuffix(".md")
        for entry in _ROOT.iterdir()
        if entry.is_file() and entry.name.endswith("-form.md")
    )
)

TEMPLATE_NAMES: tuple[str, ...] = tuple(
    sorted(
        entry.name.removesuffix(".md.j2")
        for entry in _ROOT.iterdir()
        if entry.is_file() and entry.name.endswith(".md.j2")
    )
)

NAMES: tuple[str, ...] = tuple(sorted((*FORM_NAMES, *TEMPLATE_NAMES)))

_FORM_SET = frozenset(FORM_NAMES)
_TEMPLATE_SET = frozenset(TEMPLATE_NAMES)


@cache
def read_raw(name: str) -> str:
    """Return the exact UTF-8 text of a static `*-form.md` file."""
    if name not in _FORM_SET:
        msg = f"unknown form file: {name!r}"
        raise FileNotFoundError(msg)
    return (_ROOT / f"{name}.md").read_text(encoding="utf-8")


def _load_template(name: str) -> str | None:
    """Load `*.md.j2` templates only (never `*-form.md`), preventing `{% include %}` of forms."""
    if name not in _TEMPLATE_SET:
        return None
    return (_ROOT / f"{name}.md.j2").read_text(encoding="utf-8")


ENVIRONMENT = Environment(
    loader=FunctionLoader(_load_template),
    undefined=StrictUndefined,
    keep_trailing_newline=True,
    autoescape=False,
)


def render(name: str, **values: str) -> str:
    """Render template `name` with `values`, or return static `*-form.md` verbatim."""
    if name in _FORM_SET:
        if values:
            msg = f"form {name!r} is verbatim static prose and accepts no template values"
            raise ValueError(msg)
        return read_raw(name)
    if name in _TEMPLATE_SET:
        try:
            template = ENVIRONMENT.get_template(name)
        except TemplateNotFound as exc:
            raise FileNotFoundError(name) from exc
        return template.render(**values)
    msg = f"unknown stage prompt: {name!r}"
    raise FileNotFoundError(msg)
