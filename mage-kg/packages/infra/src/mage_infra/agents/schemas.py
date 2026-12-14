"""The JSON schemas MAGE prints to an agent, inline: a tool's arguments as the MCP server lists
them, and a piece of work's result where its first prompt and `submit` print it. An agent may
not follow a reference, so none holds a `$ref` or `$defs`. No module of the agents imports
anything here but pydantic, so the packet, the submission and the tools can all import it."""

from typing import Any, cast

from pydantic import TypeAdapter


def inlined(schema: dict[str, Any]) -> dict[str, Any]:
    """A JSON schema with each `$ref` into its `$defs` replaced by what it names, and no `$defs`
    (a reference within itself is refused: no schema MAGE prints is recursive)."""
    defs = cast(dict[str, Any], schema.get("$defs", {}))
    rest = {key: value for key, value in schema.items() if key != "$defs"}
    return cast(dict[str, Any], _inlined(rest, defs, ()))


def _inlined(schema: Any, defs: dict[str, Any], within: tuple[str, ...]) -> Any:
    if isinstance(schema, list):
        return [_inlined(item, defs, within) for item in cast(list[Any], schema)]
    if not isinstance(schema, dict):
        return schema
    entries = cast(dict[str, Any], schema)
    ref = entries.get("$ref")
    if isinstance(ref, str):
        name = ref.removeprefix("#/$defs/")
        if name in within:
            raise ValueError(f"the schema refers to {name} within itself")
        named = _inlined(defs[name], defs, (*within, name))
        return {**named, **{k: v for k, v in entries.items() if k != "$ref"}}
    return {key: _inlined(value, defs, within) for key, value in entries.items()}


def result_schema(result_type: type) -> dict[str, Any]:
    """The JSON schema of a piece of work's result, inline (`inlined`)."""
    return inlined(TypeAdapter[object](result_type).json_schema())
