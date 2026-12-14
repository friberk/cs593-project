"""The JSON value type, for job arguments, step outputs and event payloads. No IO."""

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
