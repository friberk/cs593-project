"""A scripted agent's steps, as plain JSON, and the player that runs them."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

Step = Mapping[str, Any]
Script = Mapping[str, Sequence[Sequence[Step]]]  # message id -> its prompts' steps, in order
REVIEW_KEY = "#review"
"""A script's entry for the reviewer's prompts of a piece of work is its message id and this."""

LOGIN_FILE = "auth.json"
"""The file the scripted agent's sign-in writes in its settings folder (`acp_agent`)."""
LOGIN_SECRET = "scripted-login-secret-0000"
"""What that login file holds: nothing of MAGE's may read it or print it."""


class StepFailed(Exception):
    """A step did not do what the script said it would."""


class PromptFailed(Exception):
    """The prompt answers with this error (a `fail` step), with its `data`."""

    def __init__(self, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.data = data


class Deaf(Exception):
    """The agent stops reading its input and waits (a `deaf` step)."""


class Died(Exception):
    """The process exits with `code` (a `die` step)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"exit {code}")
        self.code = code


def edit(path: str, old: str, new: str) -> Step:
    return {"kind": "edit", "path": path, "old": old, "new": new}


def write(path: str, content: str) -> Step:
    return {"kind": "write", "path": path, "content": content}


def read(path: str) -> Step:
    return {"kind": "read", "path": path}


def tool(name: str, **arguments: Any) -> Step:
    step: dict[str, Any] = {"kind": "tool", "name": name, "arguments": {}}
    if "expect" in arguments:
        step["expect"] = arguments.pop("expect")
    step["arguments"] = arguments
    return step


def submit(result: Mapping[str, Any], *, expect: str = "accepted") -> Step:
    return {
        "kind": "tool",
        "name": "submit",
        "arguments": {"result": dict(result)},
        "expect": expect,
    }


def ask(
    kind: Literal["shell", "web", "agent", "read", "write", "tool"],
    target: str,
    *,
    expect: Literal["refused", "allowed"],
    announced: bool = True,
) -> Step:
    """A permission request: `tool` asks for an MCP tool call, its target `<server>/<tool>`;
    `announced=False` asks for a call whose start the agent never sent."""
    step: dict[str, Any] = {"kind": "ask", "ask": kind, "target": target, "expect": expect}
    if not announced:
        step["announced"] = False
    return step


def end(stop: str = "end_turn") -> Step:
    return {"kind": "end", "stop": stop}


def hang() -> Step:
    return {"kind": "hang"}


def hold(marker: str) -> Step:
    """Waits until the prompt is cancelled (or the process killed), once over every process that
    plays it: it writes the file `marker` (an absolute path) first, and a hold that finds the file
    there goes on at once, so the agent of an engine started again carries on."""
    return {"kind": "hold", "marker": marker}


def die(code: int = 1) -> Step:
    return {"kind": "die", "code": code}


def fail(message: str, *, data: Any = None) -> Step:
    """The prompt answers with an error of this message, and of this data when one is given."""
    step: dict[str, Any] = {"kind": "fail", "message": message}
    if data is not None:
        step["data"] = data
    return step


def deaf() -> Step:
    """The agent stops reading its input, its process and its output still open, and waits until
    it is killed: what a client sees as a broken connection."""
    return {"kind": "deaf"}


def _failed(index: int, step: Step, why: str) -> StepFailed:
    return StepFailed(f"step {index} ({step.get('kind')}): {why}")


def _held_first(marker: Path, index: int) -> bool:
    """Whether this hold is the first at `marker`: it writes the file when it is."""
    if marker.exists():
        return False
    marker.write_text(f"step {index}")
    return True


def _resolve(cwd: Path, path: str) -> Path:
    return Path(path) if Path(path).is_absolute() else cwd / path


async def play(
    steps: Sequence[Step],
    *,
    cwd: Path,
    call_tool: Callable[[str, Mapping[str, Any]], Awaitable[str]],
    ask_permission: Callable[[Step], Awaitable[bool]],
) -> str:
    """Plays the steps in order and returns the stop reason of an `end` step (`end_turn` when the
    steps run out)."""
    for index, step in enumerate(steps):
        match step.get("kind"):
            case "edit":
                target = _resolve(cwd, step["path"])
                try:
                    text = target.read_text()
                except OSError as error:
                    raise _failed(index, step, f"cannot read {step['path']}: {error}") from error
                if step["old"] not in text:
                    raise _failed(index, step, f"the text to replace is not in {step['path']}")
                target.write_text(text.replace(step["old"], step["new"], 1))
            case "write":
                target = _resolve(cwd, step["path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(step["content"])
            case "read":
                try:
                    _resolve(cwd, step["path"]).read_text()
                except OSError as error:
                    raise _failed(index, step, f"cannot read {step['path']}: {error}") from error
            case "tool":
                answer = await call_tool(step["name"], step.get("arguments", {}))
                expected = step.get("expect")
                if expected is not None and expected not in answer:
                    raise _failed(index, step, f"expected {expected!r} in the answer {answer!r}")
            case "ask":
                allowed = await ask_permission(step)
                expected = step["expect"]
                if (expected == "allowed") != allowed:
                    raise _failed(index, step, f"expected it {expected}")
            case "end":
                return step["stop"]
            case "hang":
                await asyncio.Event().wait()
            case "hold":
                if _held_first(Path(step["marker"]), index):
                    await asyncio.Event().wait()
            case "die":
                raise Died(step["code"])
            case "fail":
                raise PromptFailed(step["message"], step.get("data"))
            case "deaf":
                raise Deaf
            case _:
                raise _failed(index, step, "unknown step kind")
    return "end_turn"
