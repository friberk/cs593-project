"""The names a derivation gives its flows, parts and turns, a part flow's argument, and the
readers of the JSON values its tasks keep. These names are what DBOS records: the flows by
name, each child by its id, each task by its key; a change of one is a change of
`WORKFLOW_REVISION`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from mage_core.json import JsonValue
from mage_core.modelstore import ModelVersionId
from mage_core.repositories import RepositoryId
from mage_core.runs import DeriveRequest

from mage_modeling.recipe import PartRef
from mage_modeling.requests import Asked

ROOT_FLOW = "derive"
PART_FLOW = "derive.part"

ROOT = "@root"
"""How the root part shows in names before the model gives it one."""

SUFFIX = ".sysml"

SPEC_FILES = (".tla", ".cfg")
"""The suffixes of a specification's files in a checkout or a draft."""


type TurnKind = Literal["before", "after"]


def derive_request_to_json(request: DeriveRequest) -> JsonValue:
    """Serialize `request` as a JSON object carried in flow job arguments."""
    return {
        "until": request.until,
        "include_views": request.include_views,
        "no_resume": request.no_resume,
        "no_cache": request.no_cache,
        "scope": request.scope,
        "parts": list(request.parts),
    }


def derive_request_from_json(value: JsonValue) -> DeriveRequest:
    """Deserialize a `DeriveRequest` from a flow job argument object."""
    assert isinstance(value, dict), "a derive request is an object"
    until = value.get("until", "views")
    include_views = value.get("include_views", True)
    no_resume = value.get("no_resume", False)
    no_cache = value.get("no_cache", False)
    scope = value.get("scope", "full")
    raw_parts = value.get("parts", ())
    assert isinstance(until, str), f"expected a string for until, got {until!r}"
    assert isinstance(include_views, bool), (
        f"expected a bool for include_views, got {include_views!r}"
    )
    assert isinstance(no_resume, bool), f"expected a bool for no_resume, got {no_resume!r}"
    assert isinstance(no_cache, bool), f"expected a bool for no_cache, got {no_cache!r}"
    assert scope in ("full", "drifted"), f"expected 'full' or 'drifted' for scope, got {scope!r}"
    assert isinstance(raw_parts, (list, tuple)), f"expected a list for parts, got {raw_parts!r}"
    parts = tuple(text(item) for item in raw_parts)
    return DeriveRequest(
        until=until,
        include_views=include_views,
        no_resume=no_resume,
        no_cache=no_cache,
        scope=scope,
        parts=parts,
    )


@dataclass(frozen=True)
class RootCall:
    """The root flow's argument: which repository and which derivation options."""

    repository_id: RepositoryId
    request: DeriveRequest = field(default_factory=DeriveRequest)

    def to_json(self) -> JsonValue:
        return {
            "repository_id": self.repository_id,
            "request": derive_request_to_json(self.request),
        }

    @classmethod
    def from_json(cls, value: JsonValue) -> RootCall:
        assert isinstance(value, dict), "a derivation's argument is an object"
        raw_request = value.get("request")
        return cls(
            repository_id=text(value["repository_id"]),
            request=(
                DeriveRequest() if raw_request is None else derive_request_from_json(raw_request)
            ),
        )


@dataclass(frozen=True)
class PartCall:
    """A part flow's argument: which part, in which pass, with what instruction, the requests
    carried to it, the run's derive request, and its seed version if inherited."""

    repository_id: RepositoryId
    pass_name: str
    instance: str  # the child id this flow runs under
    path: str | None  # None for the root, whose path the model gives
    instruction: str
    label: str  # the round of this part's turns
    requests: tuple[Asked, ...] = ()  # for the part or for its pieces, or passing up through it
    request: DeriveRequest = field(default_factory=DeriveRequest)
    seed_version: ModelVersionId | None = None
    invalidated: Mapping[str, tuple[str, ...]] | None = None
    seed_parts: tuple[str, ...] = ()
    filter_parts: bool = True
    test_only_parts: tuple[str, ...] = ()

    def to_json(self) -> JsonValue:
        return {
            "repository_id": self.repository_id,
            "pass": self.pass_name,
            "instance": self.instance,
            "path": self.path,
            "instruction": self.instruction,
            "label": self.label,
            "requests": [request.to_json() for request in self.requests],
            "request": derive_request_to_json(self.request),
            "seed_version": self.seed_version,
            "invalidated": (
                None
                if self.invalidated is None
                else {k: list(v) for k, v in self.invalidated.items()}
            ),
            "seed_parts": list(self.seed_parts),
            "filter_parts": self.filter_parts,
            "test_only_parts": list(self.test_only_parts),
        }

    @classmethod
    def from_json(cls, value: JsonValue) -> PartCall:
        assert isinstance(value, dict), "a part flow's argument is an object"
        path = value["path"]
        raw_request = value.get("request")
        raw_seed = value.get("seed_version")
        raw_inv = value.get("invalidated")
        invalidated: dict[str, tuple[str, ...]] | None = None
        if raw_inv is not None:
            assert isinstance(raw_inv, dict), f"expected an object for invalidated, got {raw_inv!r}"
            invalidated = {key: texts(items) for key, items in raw_inv.items()}
        raw_seed_parts = value.get("seed_parts", [])
        raw_filter = value.get("filter_parts", True)
        assert isinstance(raw_filter, bool), f"expected a bool for filter_parts, got {raw_filter!r}"
        raw_test_only = value.get("test_only_parts", [])
        return cls(
            repository_id=text(value["repository_id"]),
            pass_name=text(value["pass"]),
            instance=text(value["instance"]),
            path=None if path is None else text(path),
            instruction=text(value["instruction"]),
            label=text(value["label"]),
            requests=asked(value["requests"]),
            request=(
                DeriveRequest() if raw_request is None else derive_request_from_json(raw_request)
            ),
            seed_version=None if raw_seed is None else ModelVersionId(text(raw_seed)),
            invalidated=invalidated,
            seed_parts=texts(raw_seed_parts),
            filter_parts=raw_filter,
            test_only_parts=texts(raw_test_only),
        )


def text(value: JsonValue) -> str:
    assert isinstance(value, str), f"expected a string, got {value!r}"
    return value


def texts(value: JsonValue) -> tuple[str, ...]:
    assert isinstance(value, list), f"expected a list, got {value!r}"
    return tuple(text(item) for item in value)


def turn_name(
    call: PartCall, part: PartRef, stage: str, label: str | None, *, kind: TurnKind = "after"
) -> str:
    """A turn's name (its task key, message id and model-store turn): `<pass>/<part>/<stage>.
    <kind>.<round>`, the round the call's label unless `label` names one."""
    return f"{call.pass_name}/{shown_part(part.path)}/{stage}.{kind}.{label or call.label}"


def asked(value: JsonValue) -> tuple[Asked, ...]:
    assert isinstance(value, list), f"expected a list of requests, got {value!r}"
    return tuple(Asked.from_json(_object(request)) for request in value)


def _object(value: JsonValue) -> Mapping[str, JsonValue]:
    assert isinstance(value, dict), f"expected an object, got {value!r}"
    return value


def requests_up(result: JsonValue) -> tuple[Asked, ...]:
    """The requests a part flow's result sends up to the part above."""
    return asked(_object(result)["requests"])


def pulled_up(result: JsonValue) -> Mapping[str, tuple[str, ...]]:
    """Runtime-pulled parts (per pass) returned from a child part flow."""
    raw = _object(result).get("pulled")
    if raw is None:
        return {}
    assert isinstance(raw, dict), f"expected an object for pulled, got {raw!r}"
    return {key: texts(items) for key, items in raw.items()}


def shown_part(path: str) -> str:
    return path or ROOT


def part_ref(path: str, *, is_root: bool) -> PartRef:
    return PartRef(path=path, file=f"{path}{SUFFIX}" if path else "", is_root=is_root)


def definition_of(part: PartRef) -> str:
    """The qualified name of the part's `part def`: `Payments::Payments`."""
    name = part.path.rsplit("/", 1)[-1]
    return f"{name}::{name}"
