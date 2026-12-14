"""Lightweight `mage hook` runtime for Claude Code and Antigravity."""

from mage_engine.hooks.adapters import HookDecision, HookEvent, HookHost, HookInput, HookOutcome
from mage_engine.hooks.runner import run_hook, run_hook_stdio

__all__ = [
    "HookDecision",
    "HookEvent",
    "HookHost",
    "HookInput",
    "HookOutcome",
    "run_hook",
    "run_hook_stdio",
]
