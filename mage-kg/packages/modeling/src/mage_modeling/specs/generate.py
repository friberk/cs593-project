"""What code writes of the specifications a part's turn holds, before each round and after it. No
IO, and no judgment: everything here follows from the model, the files and what was read of them.

A part's turn specifies its own definition (a leaf when it performs actions, a composition when it
has pieces) and each leaf piece it models in place in its own file (`specified_here`): a piece
with a file of its own has a turn of its own. For each of them `generated_files` gives:

- a leaf's `<N>State.tla` and `<N>.tla` (`skeleton.leaf_files`);
- a composition's `<N>System.tla` and `<N>.tla` (`compose.composed_files`), once at least one leaf
  under it has been read whole (its `<L>`, `<L>Fill` and `<L>State`): the leaves not read yet are
  left out, and their ports stay open, until a later call; a leaf whose Fill says `@nothing` with a
  reason is left out for good, its ports open as an outside part's (rulings R36);
- the stub `<N>Fill.tla`, only while the agent's file is absent;
- the cfgs (`configs.configs`), once the module has been read (with what was read of the modules
  it extends), from the tags of the agent's file (and, for a composition, of its run module,
  which states its leaves' properties again);
- appended to `<N>.tla`, the negations the test and premise cfgs check (`configs.negations`), from
  the tags of the agent's file, so that the run module holds every operator its cfgs name and the
  text is the same however often it is written.

A form the skeleton or the composition does not follow, or two definitions to specify with one
short name (their modules would be one module), is named by `not_specified` with its reason. None
is the turn's to change (it writes only its `Fill` files, and the names are the model's), so each
is a reason for a finding, never a problem (rulings R30, R32). It is per definition: such a leaf
and each composition that holds it get no file and are not specified; every other definition of
the turn is written and checked.
"""

import posixpath
from collections.abc import Iterable, Mapping, Sequence

from mage_core.specs import SpecFile, SpecReading
from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.specs import compose, skeleton
from mage_modeling.specs.compose import LeafProperty, composed_files, leaves_under, own_parts
from mage_modeling.specs.configs import configs, negations
from mage_modeling.specs.layout import fill_path
from mage_modeling.specs.names import own_module, short_name
from mage_modeling.specs.skeleton import NOT_SPECIFIED, NotFollowed, leaf_files
from mage_modeling.specs.tags import SpecTags, Tagged, read_tags

_END = "===="


def specified_here(definition: str, facts: ModelFacts) -> tuple[str, ...]:
    """The definitions whose specification the turn of `definition`'s part holds: the pieces it
    models in place in its own file that perform an action (a leaf, or a part with pieces that
    performs itself, whose own actions and composition code writes, rulings R40), by name, then
    the definition itself when it performs an action or has pieces. No other turn holds a piece
    modelled in place. Empty for a definition that is no part definition of the model."""
    model = _Model(facts)
    if not model.is_part(definition):
        return ()
    document = model.document(definition)
    performing = {
        *(leaf for leaf in leaves_under(definition, facts) if model.performs(leaf)),
        *own_parts(definition, facts),
    }
    in_place = sorted(
        piece for piece in performing if piece != definition and model.document(piece) == document
    )
    own = (definition,) if model.has_pieces(definition) or model.performs(definition) else ()
    return (*in_place, *own)


def not_specified(
    definition: str, facts: ModelFacts, *, fills: Mapping[str, str] | None = None
) -> tuple[NotFollowed, ...]:
    """The specifications `definition`'s turn holds that code does not write, each as
    `(where, reason)`: `where` is the definition not specified (a leaf, or a composition), and the
    reason names the element and why. Not specified is per definition (rulings R30): a leaf with a
    form code does not follow, and each composition that holds such a leaf (`its piece <X> is not
    specified`); with `fills` (the agents' `Fill` files by path), also each composition every
    leaf of which says in its Fill that it has nothing to specify (`NONE_SPECIFIED`, rulings
    R36). Every other definition of the turn is written and checked. Empty when `generated_files`
    writes them all. Sorted by `specified_here`'s order, then by reason."""
    model = _Model(facts)
    found: list[NotFollowed] = []
    for here in specified_here(definition, facts):
        reasons = _reasons(here, model, facts)
        if not reasons and fills is not None and _none_specified(here, model, fills):
            reasons = [NONE_SPECIFIED]
        found += [NotFollowed(here, reason) for reason in reasons]
    return tuple(found)


def left_out(definition: str, facts: ModelFacts) -> tuple[NotFollowed, ...]:
    """What the compositions `definition`'s turn holds leave out, each as `(composition,
    reason)`: the actions a part with pieces performs itself (`compose.left_out`, rulings R40).
    Unlike `not_specified`, a composition named here is still written, from its leaves; only the
    action is not specified. In the order of `specified_here`."""
    model = _Model(facts)
    return tuple(
        found
        for here in specified_here(definition, facts)
        if model.has_pieces(here)
        for found in compose.left_out(here, facts)
    )


NONE_SPECIFIED = "none of its pieces is specified"
"""The reason a composition is not specified when every leaf under it says `@nothing`."""


def _says_nothing(leaf: str, model: _Model, texts: Mapping[str, str]) -> bool:
    """Whether the leaf's Fill (among `texts`, by path) says, with a reason, that the leaf has
    nothing to specify: such a leaf is left out of every composition (rulings R36). A Fill not
    written yet, or `@nothing ""`, says nothing of the kind."""
    return _fill_says_nothing(fill_path(model.document(leaf), short_name(leaf)), texts)


def _own_says_nothing(part: str, model: _Model, texts: Mapping[str, str]) -> bool:
    """`_says_nothing` of the own module of a part with pieces (rulings R40)."""
    return _fill_says_nothing(fill_path(model.document(part), own_module(part)), texts)


def _fill_says_nothing(path: str, texts: Mapping[str, str]) -> bool:
    if path not in texts:
        return False
    reason = read_tags(texts[path], path).nothing
    return reason is not None and bool(reason.strip())


def _none_specified(here: str, model: _Model, texts: Mapping[str, str]) -> bool:
    """Whether `here` has pieces and every leaf under it that performs, and every part with
    pieces under it whose own actions are written, says `@nothing`."""
    if not model.has_pieces(here):
        return False
    leaves = [leaf for leaf in leaves_under(here, model.facts) if model.performs(leaf)]
    owns = own_written(here, model.facts)
    return (
        bool(leaves or owns)
        and all(_says_nothing(leaf, model, texts) for leaf in leaves)
        and all(_own_says_nothing(own, model, texts) for own in owns)
    )


def own_written(part: str, facts: ModelFacts) -> tuple[str, ...]:
    """The parts with pieces under `part`, `part` included, whose own actions code writes as a
    module of their own: those that are followed (`compose.own_not_followed`, rulings R40)."""
    return tuple(own for own in own_parts(part, facts) if not compose.own_not_followed(own, facts))


def own_unwritten(definition: str, facts: ModelFacts) -> tuple[NotFollowed, ...]:
    """Why code writes no module of `definition`'s own actions (`names.own_module`, rulings R40),
    as `(definition, reason)`: it is no part definition, it has no pieces (its actions are its
    module's, `<N>`), it performs no action itself, or its own actions are not followed
    (`compose.own_not_followed`). Empty when code writes it."""
    model = _Model(facts)
    if not model.is_part(definition):
        return (NotFollowed(definition, NO_PART),)
    if not model.has_pieces(definition):
        return (
            NotFollowed(
                definition,
                f"{definition} has no pieces: its actions are in its module, "
                f"{short_name(definition)}",
            ),
        )
    if definition not in own_parts(definition, facts):
        return (NotFollowed(definition, f"{definition} performs no action itself"),)
    return compose.left_out(definition, facts)


NO_BEHAVIOR = "it performs no action and has no pieces"
NO_LEAF = "none of its pieces performs an action"
NO_PART = "it is no part definition of the model"


def unwritten(
    definition: str, facts: ModelFacts, *, fills: Mapping[str, str] | None = None
) -> tuple[NotFollowed, ...]:
    """Why code writes no module for `definition` itself, as `(definition, reason)`: it is no part
    definition, it performs nothing and has no pieces, none of its pieces performs an action (no
    leaf to compose), or the generator does not follow it (`not_specified`, with `fills`). Empty
    when code writes its modules."""
    model = _Model(facts)
    if not model.is_part(definition):
        return (NotFollowed(definition, NO_PART),)
    if not model.has_pieces(definition) and not model.performs(definition):
        return (NotFollowed(definition, NO_BEHAVIOR),)
    if (
        model.has_pieces(definition)
        and not any(model.performs(leaf) for leaf in leaves_under(definition, facts))
        and not own_written(definition, facts)
    ):
        return (NotFollowed(definition, NO_LEAF), *compose.left_out(definition, facts))
    return tuple(r for r in not_specified(definition, facts, fills=fills) if r.where == definition)


def generates_nothing(
    definition: str, facts: ModelFacts, *, fills: Mapping[str, str] | None = None
) -> tuple[NotFollowed, ...]:
    """Why code writes no module for any definition the turn of `definition`'s part holds
    (`specified_here`, or the part itself when that holds none), each definition's reasons in
    turn: the turn has nothing for its agent to write. Empty when code writes a module for one of
    them."""
    held = specified_here(definition, facts) or (definition,)
    reasons = [unwritten(here, facts, fills=fills) for here in held]
    if not all(reasons):
        return ()
    return tuple(reason for found in reasons for reason in found)


def generated_files(
    definition: str,
    facts: ModelFacts,
    files: Sequence[SpecFile],
    readings: Mapping[str, SpecReading],
) -> tuple[SpecFile, ...]:
    """Every file code writes for the specifications `definition`'s turn holds, in the order of
    `specified_here`. `files` are the checkout's specification files (at least the agent's files
    of these modules, and the leaves' of a composition); `readings` is what the checker read of
    each module, by module name. Nothing for a definition `not_specified` names."""
    model = _Model(facts)
    texts = {f.path: f.text for f in files}
    written: list[SpecFile] = []
    for here in specified_here(definition, facts):
        if _reasons(here, model, facts):
            continue
        if model.has_pieces(here):
            if here in own_written(here, facts):  # its own actions, written as a leaf's
                written.extend(_leaf(here, facts, texts, readings))
            written.extend(_composition(here, model, texts, readings))
        else:
            written.extend(_leaf(here, facts, texts, readings))
    return tuple(written)


def _reasons(here: str, model: _Model, facts: ModelFacts) -> list[str]:
    """Why code does not write `here`'s specification, each reason once; empty: it does."""
    if model.has_pieces(here):
        own = [r.reason for r in compose.not_followed(here, facts)]
        pieces = [
            f"its piece {leaf} is not specified: {reasons[0]}"
            for leaf in leaves_under(here, facts)
            if leaf != here and (reasons := _leaf_reasons(leaf, model, facts))
        ]
        return sorted({*own, *pieces, *_named_twice(here, model)})
    return _leaf_reasons(here, model, facts)


def _leaf_reasons(leaf: str, model: _Model, facts: ModelFacts) -> list[str]:
    if not model.performs(leaf):
        return []  # a part that performs nothing is no leaf with a specification
    return sorted(
        {*(r.reason for r in skeleton.not_followed(leaf, facts)), *_named_twice(leaf, model)}
    )


def leaf_properties(tags: SpecTags) -> tuple[LeafProperty, ...]:
    """The properties a leaf's agent file states, with their ties, by name: what a composition
    states again under the leaf's name. A property is one the tags tie to a requirement or say no
    file states."""
    return tuple(
        LeafProperty(
            name,
            tuple(t.text for t in tags.model.get(name, ())),
            requirement=_first(tags.requirement, name),
            unstated=_first(tags.unstated, name),
            says=_first(tags.says, name),
        )
        for name in sorted({*tags.requirement, *tags.unstated})
    )


def chained(module: str, readings: Mapping[str, SpecReading]) -> SpecReading | None:
    """`module`'s reading with the constants, variables and operators of every module it extends
    that was read, as its cfgs need them (a standard module, `Naturals`, is never read); None
    until `module` has been read."""
    if module not in readings:
        return None
    chain: list[SpecReading] = []
    todo = [module]
    while todo:
        name = todo.pop()
        if name in readings and readings[name] not in chain:
            chain.append(readings[name])
            todo.extend(readings[name].extends)
    return SpecReading(
        module,
        readings[module].extends,
        tuple(c for r in chain for c in r.constants),
        tuple(v for r in chain for v in r.variables),
        tuple(o for r in chain for o in r.operators),
    )


# --- one module's files ------------------------------------------------------------------------


def _leaf(
    definition: str,
    facts: ModelFacts,
    texts: Mapping[str, str],
    readings: Mapping[str, SpecReading],
) -> list[SpecFile]:
    made = leaf_files(definition, facts)
    fill = texts.get(made.stub.path)
    tags = read_tags(fill if fill is not None else made.stub.text, made.stub.path)
    module = posixpath.basename(made.run.path).removesuffix(".tla")  # `<N>`, or `<N>Own`
    written = [made.state, _negated(made.run, tags)]
    if fill is None:
        written.append(made.stub)
    written.extend(_cfgs(module, posixpath.dirname(made.run.path), tags, readings))
    return written


def _composition(
    definition: str,
    model: _Model,
    texts: Mapping[str, str],
    readings: Mapping[str, SpecReading],
) -> list[SpecFile]:
    # each leaf, and each part with pieces' own actions (rulings R40), by its module's name, with
    # the definition whose file its Fill lies beside
    candidates = [(leaf, short_name(leaf)) for leaf in leaves_under(definition, model.facts)]
    candidates += [(own, own_module(own)) for own in own_written(definition, model.facts)]
    read_whole = [
        (leaf, module)
        for leaf, module in candidates
        if all(f"{module}{kind}" in readings for kind in ("", "Fill", "State"))
        # left out, its ports open (rulings R36)
        and not _fill_says_nothing(fill_path(model.document(leaf), module), texts)
    ]
    if not read_whole:
        return []
    modules = {f"{module}{kind}" for _, module in read_whole for kind in ("", "Fill", "State")}
    properties = {
        module: leaf_properties(read_tags(texts.get(fill, ""), fill))
        for leaf, module in read_whole
        if (fill := fill_path(model.document(leaf), module)) in texts
    }
    made = composed_files(definition, model.facts, {m: readings[m] for m in modules}, properties)
    fill = texts.get(made.stub.path)
    tags = read_tags(fill if fill is not None else made.stub.text, made.stub.path)
    run = _negated(made.run, tags)
    written = [made.system, run]
    if fill is None:
        written.append(made.stub)
    both = _merged(tags, read_tags(run.text, run.path))
    written.extend(_cfgs(short_name(definition), posixpath.dirname(run.path), both, readings))
    return written


def _negated(run: SpecFile, tags: SpecTags) -> SpecFile:
    """The run module with the negations its test and premise cfgs check, before its end."""
    text = negations(tags)
    if not text:
        return run
    head, _, _ = run.text.rpartition(_END)
    block = "\\* The negations the test and premise cfgs check: each must be violated.\n"
    return SysmlDocument(run.path, f"{head.rstrip()}\n\n{block}{text}{_END}\n")


def _cfgs(
    module: str, folder: str, tags: SpecTags, readings: Mapping[str, SpecReading]
) -> list[SpecFile]:
    reading = chained(module, readings)
    if reading is None:
        return []
    return [
        SysmlDocument(posixpath.join(folder, f"{config.name}.cfg"), config.text)
        for config in configs(module, reading, tags)
    ]


def _merged(*tags: SpecTags) -> SpecTags:
    """The tags the cfgs read, of several files together."""
    return SpecTags(
        requirement={k: v for t in tags for k, v in t.requirement.items()},
        unstated={k: v for t in tags for k, v in t.unstated.items()},
        assumptions={k: v for t in tags for k, v in t.assumptions.items()},
        premise={k: v for t in tags for k, v in t.premise.items()},
        tests=tuple(o for t in tags for o in t.tests),
    )


def _first(tagged: Mapping[str, tuple[Tagged, ...]], name: str) -> str | None:
    found = tagged.get(name, ())
    return found[0].text if found else None


def _named_twice(definition: str, model: _Model) -> list[str]:
    name = short_name(definition)
    others = sorted(d for d in model.specified() if d != definition and short_name(d) == name)
    if not others:
        return []
    return [
        f"{definition} and {', '.join(others)} have one short name, {name}, and a "
        f"specification's modules are named after it, so the two would be one module; "
        f"{NOT_SPECIFIED}"
    ]


class _Model:
    """What the facts say of the part definitions, read once."""

    def __init__(self, facts: ModelFacts) -> None:
        self.facts = facts
        self._elements = {e.qualified_name: e for e in facts.elements}
        self._performers = {p.performer for p in facts.performs}

    def is_part(self, definition: str) -> bool:
        found = self._elements.get(definition)
        return found is not None and found.kind == "part def"

    def document(self, definition: str) -> str:
        return self._elements[definition].document

    def performs(self, definition: str) -> bool:
        return definition in self._performers

    def has_pieces(self, definition: str) -> bool:
        return leaves_under(definition, self.facts) != (definition,)

    def specified(self) -> Iterable[str]:
        """Every part definition of the model that some turn specifies."""
        return (
            e.qualified_name
            for e in self.facts.elements
            if e.kind == "part def"
            and (self.performs(e.qualified_name) or self.has_pieces(e.qualified_name))
        )
