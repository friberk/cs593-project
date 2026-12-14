"""What MAGE reads in a coding agent's answers over ACP, as pure functions: the stop reason of a
prompt, whether the agent closes a session, the values a session's config options offer and
hold, and whether an error the agent answered is a rate limit."""

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, cast

from acp import RequestError
from acp.schema import (
    InitializeResponse,
    SessionConfigOptionBoolean,
    SessionConfigOptionSelect,
    SessionConfigSelectGroup,
)

from mage_infra.agents.session_options import Offered

__all__ = [
    "STOPS",
    "Options",
    "additional_directories",
    "closes_sessions",
    "current",
    "described",
    "holds_a_mark",
    "offered",
]

STOPS: Mapping[str, Any] = {
    "end_turn": "ended",
    "cancelled": "cancelled",
    "refusal": "refused",
    "max_tokens": "limit",
    "max_turn_requests": "limit",
}
"""ACP's stop reasons, as `Prompted.stop` names them."""

Options = Sequence[SessionConfigOptionSelect | SessionConfigOptionBoolean] | None


WORDS_CUT = 500
"""How many characters of each of an agent's words the log keeps."""


def closes_sessions(initialized: InitializeResponse) -> bool:
    """Whether the agent offers `session/close`."""
    capabilities = initialized.agent_capabilities
    lifecycle = None if capabilities is None else capabilities.session_capabilities
    return lifecycle is not None and lifecycle.close is not None


def additional_directories(initialized: InitializeResponse) -> bool:
    """Whether the agent accepts `additionalDirectories` on `session/new`."""
    capabilities = initialized.agent_capabilities
    lifecycle = None if capabilities is None else capabilities.session_capabilities
    return lifecycle is not None and lifecycle.additional_directories is not None


def offered(options: Options) -> Offered:
    """The values the agent offers, by option id."""
    found: dict[str, tuple[str, ...]] = {}
    for option in options or ():
        values: list[str] = []
        if isinstance(option, SessionConfigOptionSelect):
            for choice in option.options:
                if isinstance(choice, SessionConfigSelectGroup):
                    values.extend(c.value for c in choice.options)
                else:
                    values.append(choice.value)
        found[option.id] = tuple(values)
    return found


def current(options: Options, option_id: str) -> str | None:
    """The value the option holds; None for an option that is not there or takes no value."""
    for option in options or ():
        if option.id == option_id and isinstance(option, SessionConfigOptionSelect):
            return option.current_value
    return None


def holds_a_mark(error: RequestError, marks: Sequence[str]) -> bool:
    """Whether the agent's error holds one of `marks`, in its message or its data, as whole words:
    in any case, with `_` and `-` read as spaces, and never inside a longer word or number (`429`
    is not in `142912`, nor `rate limit` in `accurate-limitless`). The data is read as its keys and
    leaves are written, never as JSON, whose escapes would join a mark to the word before it; and
    the message, each key and each leaf on its own, so that no mark is read across two of them
    (`{"usage": {"limit": 5}}` is no usage limit). A mark in camel case (`usageLimitExceeded`)
    is read as the one word it is, so it matches that leaf written so, in any case, and the
    words `usage limit` do not match it."""
    texts = [_words(text) for text in (str(error), *_texts(error.data))]
    found = [re.compile(rf"(?<!\w){re.escape(_words(mark))}(?!\w)") for mark in marks]
    return any(mark.search(text) for mark in found for text in texts)


def described(error: RequestError) -> str:
    """The error's code, its message and the keys and leaves of its data, each cut at
    `WORDS_CUT` characters, on one line: for the engine's own log, the one place the agent's
    words go."""
    parts = (str(error), *_texts(error.data))
    words = " | ".join(" ".join(part.split())[:WORDS_CUT] for part in parts)
    return f"code {error.code}: {words}"


def _texts(data: object) -> Iterator[str]:
    """The keys and the leaves of `data`, each as `str` writes it; None gives nothing."""
    if isinstance(data, Mapping):
        for key, value in cast(Mapping[object, object], data).items():
            yield str(key)
            yield from _texts(value)
    elif isinstance(data, list | tuple):
        for value in cast(Sequence[object], data):
            yield from _texts(value)
    elif data is not None:
        yield str(data)


def _words(text: str) -> str:
    """`text` in one case, with `_` and `-` as spaces and each run of white space as one."""
    return " ".join(re.sub(r"[_-]", " ", text.casefold()).split())
