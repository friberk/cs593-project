"""MAGE's MCP server and the stdio bridge to it (spec section 9). It serves two sets of tools: the
work tools of a piece of work (to the session that does it or reviews it) and the model tools (to
the user's own agent).

`tools` holds the types and the table of the work tools, `model_tools` the model tools, `server`
the server (an ASGI app that holds each caller to its audience), `bridge` the stdio server a
session starts and `mage mcp` serves the user's agent with. Nothing under `mage_infra.agents`
imports this package.
"""
