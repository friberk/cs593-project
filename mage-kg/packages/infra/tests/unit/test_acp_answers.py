"""What MAGE reads in the agent's answers (`mage_infra.agents.acp_answers`): here, whether an
error the agent answered holds a mark of a rate limit, with the marks Codex's record holds."""

from typing import Any

import pytest
from acp import RequestError
from acp.schema import (
    AgentCapabilities,
    InitializeResponse,
    SessionAdditionalDirectoriesCapabilities,
    SessionCapabilities,
)
from mage_infra.agents.acp_answers import additional_directories, holds_a_mark
from mage_infra.agents.profiles import PROFILES

MARKS = PROFILES["codex"].rate_limit_marks


@pytest.mark.parametrize(
    ("message", "data"),
    [
        ("rate limit reached", None),
        ("stream error", {"code": "rate_limit_exceeded"}),
        ("Too Many Requests", None),
        ("upstream answered", {"status": 429}),
        ("HTTP 429: slow down", None),
        ("Usage-Limit reached", None),
        ("Rate limited", None),
        ("you are rate-limited", None),
    ],
    ids=[
        "words",
        "joined by underscores",
        "another case",
        "a status",
        "a code",
        "a hyphen",
        "limited",
        "limited with a hyphen",
    ],
)
def test_a_mark_as_whole_words_is_a_rate_limit(message: str, data: Any) -> None:
    assert holds_a_mark(RequestError(-32603, message, data), MARKS)


@pytest.mark.parametrize(
    ("message", "data"),
    [
        ("context window exceeded", {"tokens": 142912}),
        ("tool failed", {"request_id": "req_8f4290ab"}),
        ("bad model", {"name": "accurate-limitless"}),
        ("error 4290", None),
    ],
    ids=["digits inside a number", "digits inside an id", "letters inside words", "a longer code"],
)
def test_a_mark_inside_a_word_or_a_number_is_no_rate_limit(message: str, data: Any) -> None:
    assert not holds_a_mark(RequestError(-32603, message, data), MARKS)


@pytest.mark.parametrize(
    ("data", "limited"),
    [
        ({"body": "upstream said:\nrate limit exceeded"}, True),
        ({"body": "upstream said:\n429 slow down"}, True),
        ({"body": "status\t429"}, True),
        ({"body": "\u2013rate limit\u2013 reached"}, True),  # en dashes
        ({"body": "\u2026429"}, True),  # an ellipsis
        ({"tokens": 142912}, False),
        ({"request_id": "req_8f4290ab"}, False),
    ],
    ids=[
        "after a newline",
        "digits after a newline",
        "after a tab",
        "between dashes",
        "after an ellipsis",
        "digits inside a number",
        "digits inside an id",
    ],
)
def test_the_data_is_read_as_its_keys_and_leaves_are_written(data: Any, limited: bool) -> None:
    """Not as JSON, which writes a newline, a tab or a character outside ASCII as an escape whose
    last character is a letter or a digit, so that a mark after it is inside a word."""
    assert holds_a_mark(RequestError(-32603, "stream error", data), MARKS) is limited


@pytest.mark.parametrize(
    ("message", "data"),
    [
        ("stream error", {"usage": {"limit": 272000}}),
        ("stream error", {"sample_rate": {"limit": 5}}),
        ("could not read the sample rate", {"limit": 5}),
    ],
    ids=[
        "a key and the key inside it",
        "the end of a key and the key inside it",
        "the message and a key",
    ],
)
def test_a_mark_is_matched_within_one_text_never_across_two(message: str, data: Any) -> None:
    """The message, each key and each leaf are read on their own."""
    assert not holds_a_mark(RequestError(-32603, message, data), MARKS)


def test_a_camel_case_leaf_holds_its_mark_but_not_the_words_of_a_rate_limit() -> None:
    error = RequestError(-32603, "Internal error", {"codexErrorInfo": "usageLimitExceeded"})
    assert holds_a_mark(error, PROFILES["codex"].quota_marks)
    assert not holds_a_mark(error, MARKS)


@pytest.mark.parametrize(
    ("capabilities", "expected"),
    [
        (None, False),
        (AgentCapabilities(session_capabilities=None), False),
        (
            AgentCapabilities(
                session_capabilities=SessionCapabilities(additional_directories=None)
            ),
            False,
        ),
        (
            AgentCapabilities(
                session_capabilities=SessionCapabilities(
                    additional_directories=SessionAdditionalDirectoriesCapabilities()
                )
            ),
            True,
        ),
    ],
    ids=[
        "no agent capabilities",
        "no session capabilities",
        "additional_directories is None",
        "additional_directories advertised",
    ],
)
def test_additional_directories_reads_initialize_capabilities(
    capabilities: AgentCapabilities | None, expected: bool
) -> None:
    response = InitializeResponse(protocol_version=1, agent_capabilities=capabilities)
    assert additional_directories(response) is expected
