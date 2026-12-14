"""How a request from one part to another travels, and the requests a turn may not make. No IO.

A behavior turn that needs an item another part's port definition lacks puts a request in its
result (`stages.results.Request`). MAGE carries it as an `Asked`: up from the asker to the lowest
part that holds both the asker and the owner (the part whose file declares the element), down to
the owner, whose turn takes it up or declines it, and, once answered, back the same way to the
asker. `route` gives, at one part, which requests are its own, which go down to each of its pieces
and which go up; `asked_in` reads a turn's requests as MAGE carries them, and `reason_declined` the
reason an owner gave for declining one, and `answer_refusal` holds a turn to the requests it was
given as its own; the runner does the rest.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, cast

from mage_core.json import JsonValue
from mage_core.sysml import ModelElement, ModelFacts, Step

from mage_modeling.cases import is_step_file
from mage_modeling.library import MAGE_FILE
from mage_modeling.recipe import PartRef, ScaffoldInput

_SUFFIX = ".sysml"
_FIELDS = ("element", "direction", "item", "item_type", "asked_by")
"""The fields of a request in a turn's result, as `stages.results.Request` names them."""

type Direction = Literal["in", "out"]


@dataclass(frozen=True)
class Asked:
    """A request as MAGE carries it between parts."""

    asker: str  # the part path whose turn asked, "Bookshop/Payments"
    owner: str  # the part path whose file declares `element`, "Bookshop/Billing"
    element: str  # the port definition, "Billing::InvoicePort"
    direction: Direction
    item: str  # the feature's name, "settled"
    item_type: str  # its type, by qualified name, "Billing::SettledAmount"
    asked_by: str  # the action definition that needs it, "Payments::ChargeOrder"
    answered: bool = False
    declined: str = ""  # the owner's reason, when its turn declined the request

    def done(self, *, declined: str = "") -> Asked:
        """This request, answered (declined for the owner's reason, when it gave one): it goes
        back to its asker."""
        return replace(self, answered=True, declined=declined)

    def to_json(self) -> dict[str, JsonValue]:
        return {
            "asker": self.asker,
            "owner": self.owner,
            "element": self.element,
            "direction": self.direction,
            "item": self.item,
            "item_type": self.item_type,
            "asked_by": self.asked_by,
            "answered": self.answered,
            "declined": self.declined,
        }

    @classmethod
    def from_json(cls, value: Mapping[str, object]) -> Asked:
        direction = value["direction"]
        assert direction in ("in", "out"), "a request's direction is `in` or `out`"
        answered = value["answered"]
        assert isinstance(answered, bool), "a request's `answered` is a boolean"
        return cls(
            asker=_text(value["asker"]),
            owner=_text(value["owner"]),
            element=_text(value["element"]),
            direction=direction,
            item=_text(value["item"]),
            item_type=_text(value["item_type"]),
            asked_by=_text(value["asked_by"]),
            answered=answered,
            declined=_text(value["declined"]),
        )


def _text(value: object) -> str:
    assert isinstance(value, str), "a request's field is text"
    return value


def owner_of(element: str, facts: ModelFacts) -> str | None:
    """The part path whose file declares `element`: its document without `.sysml`. None when no
    element has that name, or when it is declared in MAGE's library or in a step file, which is
    no part's."""
    found = _element(element, facts)
    if found is None or not _is_part_file(found.document):
        return None
    return found.document.removesuffix(_SUFFIX)


def _element(name: str, facts: ModelFacts) -> ModelElement | None:
    return next((e for e in facts.elements if e.qualified_name == name), None)


def _is_part_file(document: str) -> bool:
    system = document.split("/", 1)[0].removesuffix(_SUFFIX)
    return document != MAGE_FILE and not is_step_file(document, system)


@dataclass(frozen=True)
class Routing:
    """The requests at one part: its own, those for each of its pieces (by the piece's name), and
    those for the part above."""

    own: tuple[Asked, ...]
    down: Mapping[str, tuple[Asked, ...]]
    up: tuple[Asked, ...]


def route(asked: Iterable[Asked], path: str) -> Routing:
    """Where each request goes from the part at `path`. A request goes to its owner while it is
    unanswered, to its asker once it is answered: to `own` when that is this part, to `down` under
    the piece that holds it when it lies under this part, else `up`. Each group keeps the order of
    the input."""
    own: list[Asked] = []
    down: dict[str, list[Asked]] = {}
    up: list[Asked] = []
    below = f"{path}/"
    for request in asked:
        target = request.asker if request.answered else request.owner
        if target == path:
            own.append(request)
        elif target.startswith(below):
            piece = target.removeprefix(below).split("/", 1)[0]
            down.setdefault(piece, []).append(request)
        else:
            up.append(request)
    return Routing(
        own=tuple(own),
        down={piece: tuple(requests) for piece, requests in down.items()},
        up=tuple(up),
    )


def _feature(request: Asked) -> str:
    return f"`{request.direction} item {request.item} : {request.item_type};`"


def render_own(asked: Sequence[Asked]) -> str:
    """What a turn is told of the requests that are its own, one paragraph each; "" for none."""
    return "\n\n".join(_render_own(request) for request in asked)


def _render_own(request: Asked) -> str:
    if request.declined:
        return (
            f"Your request is declined: `{request.owner}` did not add {_feature(request)} to "
            f"`{request.element}`, for `{request.asked_by}`. Keep `{request.asked_by}` written "
            f"against what `{request.element}` has. The reason it gave: {request.declined}"
        )
    if request.answered:
        return (
            f"Your request is answered: `{request.owner}` has had its piece of work for "
            f"`{request.element}` ({_feature(request)}, for `{request.asked_by}`). Use it in "
            f"`{request.asked_by}`, or decline it in your result's `declined` with a reason."
        )
    return (
        f"A request for your own file, from `{request.asker}`: `{request.element}` needs "
        f"{_feature(request)}, for `{request.asked_by}`. Make that change in your file, or "
        "decline it in your result's `declined` with a reason."
    )


def render_carried(asked: Sequence[Asked]) -> str:
    """What a turn is told of the requests that only pass through its part; "" for none."""
    if not asked:
        return ""
    head = "MAGE carries these requests through your part. None asks anything of your own file:"
    return "\n".join((head, *(_render_carried(request) for request in asked)))


def _render_carried(request: Asked) -> str:
    what = f"`{request.element}` needs {_feature(request)}, for `{request.asked_by}`"
    if request.answered:
        return f"- the answer from `{request.owner}` back to `{request.asker}`: {what}"
    return f"- from `{request.asker}` to `{request.owner}`: {what}"


def request_refusal(given: ScaffoldInput) -> tuple[str, ...]:
    """One sentence for each request of the round's result that MAGE cannot carry."""
    requests = given.result.get("requests")
    if not isinstance(requests, list):
        return ()
    sentences = (_refused(entry, given) for entry in cast(list[object], requests))
    return tuple(sentence for sentence in sentences if sentence)


def _refused(entry: object, given: ScaffoldInput) -> str:
    """Why MAGE cannot carry one request, or "" when it can."""
    uncarried = _uncarried(entry, given.facts)
    if uncarried:
        return uncarried
    request = cast(Mapping[str, object], entry)
    element = _text(request["element"])
    asked_by, item_type = _text(request["asked_by"]), _text(request["item_type"])
    facts = given.facts
    found = _element(element, facts)
    assert found is not None, "a request MAGE can carry names an element"
    if found.document == given.part.file:
        return (
            f"The request names `{element}`: change it yourself: it is in your own file, and "
            "take the request out of `requests`."
        )
    if found.kind != "port def":
        return (
            f"The request names `{element}`, which is no `port def`: a request asks for an item "
            "on another part's port definition. Name that port definition, or take the request "
            "out of `requests`."
        )
    action = _element(asked_by, facts)
    if action is None or action.kind != "action def" or action.document != given.part.file:
        return (
            f"The request is asked by `{asked_by}`, which is no `action def` of your file "
            f"`{given.part.file}`: name the action of your file that needs the item."
        )
    if not _type_known(item_type, found.document, facts):
        return (
            f"The request's item type `{item_type}` is one no element of the model declares, "
            "nor a name in the owner's package: name a type the model declares, or one the "
            "owner's package is to declare."
        )
    return ""


def _uncarried(entry: object, facts: ModelFacts) -> str:
    """Why MAGE cannot carry one entry of `requests` at all (it is no request with its five
    fields, or no part's file declares its element), or "" when it can."""
    if not isinstance(entry, Mapping):
        return "A request in `requests` is not an object: give each request its five fields."
    request = cast(Mapping[str, object], entry)
    for field in _FIELDS:
        value = request.get(field)
        if not isinstance(value, str) or not value:
            return f"A request in `requests` has no `{field}`: give each request its five fields."
    element, direction = _text(request["element"]), _text(request["direction"])
    if direction not in ("in", "out"):
        return (
            f"The request for `{element}` has the direction `{direction}`: a direction is `in` or "
            "`out`, as seen from the port definition."
        )
    if owner_of(element, facts) is None:
        return (
            f"The request names `{element}`, which no part's file declares: name the port "
            "definition of another part's file that lacks the item."
        )
    return ""


def asked_in(result: Mapping[str, object], part: PartRef, facts: ModelFacts) -> tuple[Asked, ...]:
    """The requests of a turn's result as MAGE carries them: asked by the turn's `part`, each to
    the part whose file declares its element in `facts`. One MAGE cannot carry (no request with
    its five fields, or an element no part's file declares) raises `ValueError` with the sentence
    `request_refusal` gives for it."""
    entries = result.get("requests", [])
    if not isinstance(entries, list):
        raise ValueError(f"`requests` is {entries!r}, not a list of requests.")
    carried: list[Asked] = []
    for entry in cast(list[object], entries):
        uncarried = _uncarried(entry, facts)
        if uncarried:
            raise ValueError(uncarried)
        request = cast(Mapping[str, str], entry)
        owner = owner_of(request["element"], facts)
        assert owner is not None, "a request MAGE can carry has an owner"
        carried.append(
            Asked(
                asker=part.path,
                owner=owner,
                element=request["element"],
                direction="in" if request["direction"] == "in" else "out",
                item=request["item"],
                item_type=request["item_type"],
                asked_by=request["asked_by"],
            )
        )
    return tuple(carried)


def reason_declined(request: Asked, result: Mapping[str, object]) -> str:
    """The reason the owner's turn gave for declining `request` in its result's `declined` (an
    entry for its element and item whose reason is not blank), stripped; "" when it gave none."""
    entries = result.get("declined", [])
    for entry in cast(list[object], entries) if isinstance(entries, list) else []:
        if not isinstance(entry, Mapping):
            continue
        declined = cast(Mapping[str, object], entry)
        reason = declined.get("reason")
        if (
            declined.get("element") == request.element
            and declined.get("item") == request.item
            and isinstance(reason, str)
            and reason.strip()
        ):
            return reason.strip()
    return ""


def _type_known(item_type: str, owner_document: str, facts: ModelFacts) -> bool:
    """Whether the model declares `item_type`, or it is a name of a package of the owner's file,
    which the owner declares when it takes the request up."""
    if _element(item_type, facts) is not None:
        return True
    package, _, _ = item_type.rpartition("::")
    container = _element(package, facts)
    return container is not None and container.document == owner_document


def answer_refusal(given: ScaffoldInput) -> tuple[str, ...]:
    """One sentence for each request the round was given as its own and has not answered.

    The owner's turn, given a request unanswered, answers it when the port definition has a
    feature of the request's name and type, of its direction or `inout` (rulings R33; its kind is
    not judged), or when its result declines the request with a reason. The asker's turn, given
    the answer, answers it when the action that asked accepts or sends something of the item
    type, through any port (Gateway uses the item through its own `charges`), or when its result
    declines it with a reason. A request the owner declined comes back with its reason, and
    nothing more is asked of it. An action whose steps the tool did not read (the fake SysML tool
    reads none) is not judged: a missing fact, not a wrong one."""
    sentences = (_unanswered(Asked.from_json(entry), given) for entry in given.own_requests)
    return tuple(sentence for sentence in sentences if sentence)


def _unanswered(request: Asked, given: ScaffoldInput) -> str:
    if request.declined or reason_declined(request, given.result):
        return ""
    if not request.answered:
        if _has_item(request, given.facts):
            return ""
        return (
            f"MAGE gave you the request from `{request.asker}` for `{request.element}`, for "
            f"`{request.asked_by}`; `{request.element}` still lacks {_feature(request)}: add it, "
            "or decline the request in `declined` with a reason."
        )
    steps = [step for step in given.facts.steps if step.action == request.asked_by]
    if not steps or any(request.item_type in _types(step, steps) for step in steps):
        return ""
    return (
        f"Your request for `{request.element}` is answered ({_feature(request)}), but your action "
        f"`{request.asked_by}` does not yet accept or send `{request.item_type}`: use it, or "
        "decline it in `declined` with a reason."
    )


def _has_item(request: Asked, facts: ModelFacts) -> bool:
    return any(
        feature.owner == request.element
        and feature.name == request.item
        and feature.direction in (request.direction, "inout")
        and feature.type == request.item_type
        for feature in facts.directed
    )


def _types(step: Step, steps: Sequence[Step]) -> tuple[str, ...]:
    """The types an accept or a send of one action carries: an accept's payload type; a send's
    constructed type (`new T`), or the payload type of the accept whose payload it sends on
    (`settled`, or `take.settled` by the accept's name)."""
    if step.kind == "accept":
        return () if step.payload is None else (step.payload,)
    if step.kind != "send" or step.sends is None:
        return ()
    if step.sends.startswith("new "):
        return (step.sends.removeprefix("new "),)
    return tuple(
        accept.payload
        for accept in steps
        if accept.kind == "accept"
        and accept.payload is not None
        and accept.payload_name is not None
        and step.sends in (accept.payload_name, f"{accept.name}.{accept.payload_name}")
    )
