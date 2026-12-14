"""What the bridge answers when MAGE's engine is not running and none could be started."""

import re

from mage_infra.mcp.bridge import not_running


def test_with_no_engine_started_a_tool_says_how_to_start_one_and_where_its_log_is() -> None:
    text = not_running("mage daemon --profile dev", "/data/logs/engine.log")

    assert "`mage daemon --profile dev`" in text
    assert "/data/logs/engine.log" in text
    assert not re.search(r"\b(turn|grader|direct)\b", text.lower())
