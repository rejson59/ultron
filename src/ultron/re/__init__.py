"""Reverse engineering: the REA MCP client + the investigation playbook."""

from .mcp_client import MCPClient, MCPError, REAUnavailable
from .playbook import (
    REA_TOOLS,
    InvestigationBrief,
    build_investigation_prompt,
    render_playbook,
)

__all__ = [
    "MCPClient",
    "MCPError",
    "REAUnavailable",
    "REA_TOOLS",
    "InvestigationBrief",
    "build_investigation_prompt",
    "render_playbook",
]
