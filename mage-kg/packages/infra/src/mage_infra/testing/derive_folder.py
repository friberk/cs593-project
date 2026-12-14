"""What the engine's derivation tests and their engine process (`derive_harness.py`) share: the
folder of the scripted agent, where the test writes its script and the engine's hold, and where
the harness keeps what the agent was told and answered.

In the folder:
- `script.json`, the scripted agent's script (`mage_infra.testing.agent_script`), with
  `calls.jsonl`, what the agent recorded of every request (`mage_infra.testing.acp_harness`);
- `hold.json`, where the engine itself holds, if it does: around a piece of work's merge
  (`{"before merge": turn}`, `{"after merge": turn}`) or before a durable task of a flow
  (`{"before task": key}`); a hold inside a piece of work is a step of the script (`held_at`);
- `flags.json`, the scripted agent's own flags (`mage_infra.testing.acp_agent`), such as
  `--deaf-to-sigterm` (`FLAGS`);
- `held`, written by the hold that holds first, the engine's or the agent's (`HELD`);
- `prompts.jsonl`, every prompt the sessions were sent, `{"engine", "text"}`, by the engine's
  process id (`PROMPTS`), and `answers.jsonl`, every answer of a work tool, `{"tool", "text"}`
  (`ANSWERS`);
- `merged.jsonl`, what each call of the model store's `close_turn` answered (`MERGED`).
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from mage_infra.testing.agent_script import Script, Step, hold

FOLDER_VARIABLE = "MAGE_TEST_DERIVE_FOLDER"
"""Names the folder to the harness's engine process."""
SCRIPT = "script.json"
HOLD = "hold.json"
FLAGS = "flags.json"
HELD = "held"
PROMPTS = "prompts.jsonl"
ANSWERS = "answers.jsonl"
MERGED = "merged.jsonl"

PIECE_LINE = "Piece of work: "
REVIEW_LINE = "Review of the piece of work: "
"""How the first line of a prompt names its piece of work, or the piece its review is of
(`mage_infra.agents.packet.piece_line` and `review_line`)."""


def write_folder(
    folder: Path,
    script: Script,
    hold_at: Mapping[str, Any] | None = None,
    flags: Sequence[str] = (),
) -> None:
    """The folder of an engine whose agent plays `script` with its own `flags`, and that holds
    at `hold_at`."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / SCRIPT).write_text(json.dumps(script), encoding="utf-8")
    (folder / HOLD).write_text(json.dumps(hold_at), encoding="utf-8")
    (folder / FLAGS).write_text(json.dumps(list(flags)), encoding="utf-8")


def repeated(script: Script, times: int) -> Script:
    """`script` played `times` over by one agent process (one derivation after another in one
    engine): each entry's prompts, `times` over."""
    return {key: [*prompts] * times for key, prompts in script.items()}


def with_step(script: Script, message_id: str, before: int, step: Step) -> Script:
    """`script` with `step` in the first prompt of `message_id`, before its step `before`."""
    first, *rest = script[message_id]
    return {**script, message_id: [[*first[:before], step, *first[before:]], *rest]}


def held_at(script: Script, message_id: str, before: int, folder: Path) -> Script:
    """`script` with a hold in the first prompt of `message_id`, before its step `before`: the
    agent waits there, once over every engine on `folder`, until the prompt is cancelled or the
    agent killed (`HELD`)."""
    return with_step(script, message_id, before, hold(str(folder / HELD)))


def lines(file: Path) -> list[dict[str, Any]]:
    if not file.exists():
        return []
    return [json.loads(line) for line in file.read_text("utf-8").splitlines()]


def _named(text: str, line: str) -> str | None:
    first = text.split("\n", 1)[0]
    return first.removeprefix(line).strip() if first.startswith(line) else None


def piece_of(text: str) -> str | None:
    """The piece of work a prompt of the piece is of; None for a prompt of a review."""
    return _named(text, PIECE_LINE)


def review_of(text: str) -> str | None:
    """The piece of work a prompt of a review is of; None for any other prompt."""
    return _named(text, REVIEW_LINE)


def prompts(folder: Path) -> list[dict[str, Any]]:
    """Every prompt the engines on the folder sent, in order: `{"engine", "text"}`."""
    return lines(folder / PROMPTS)


def first_prompts(folder: Path) -> dict[str, str]:
    """The first prompt of each piece of work, by its message id, in the order they were sent."""
    found: dict[str, str] = {}
    for sent in prompts(folder):
        piece = piece_of(sent["text"])
        if piece is not None:
            found.setdefault(piece, sent["text"])
    return found


RESULT_SECTION = "## Your result\n\n"
OWN_FILES_SECTION = "\n\n## Your files, as they are now"
"""Where a piece of work's first prompt (`mage_infra.agents.packet`: its `header`, then what
`assemble` built) ends its header, and where its message and the evidence end."""


def message_of(prompt: str) -> str:
    """The message of a piece of work and the graph's evidence, out of its first prompt: what
    follows the header (whose last section, the result, is a line and the schema's line) and comes
    before the piece's own files, the code and its instructions."""
    after_header = prompt.split(RESULT_SECTION, 1)[1].split("\n", 2)[2]
    return after_header.split(OWN_FILES_SECTION, 1)[0].strip("\n")
