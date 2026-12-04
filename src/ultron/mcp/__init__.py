"""MCP managers: session pooling for arbitrary MCP servers, plus ecosystem recipes."""

from .manager import MCPServerConfig, MCPManager, MCPToolDescriptor
from .recipes import RECIPES, recipe_markdown

__all__ = ["MCPServerConfig", "MCPManager", "MCPToolDescriptor", "RECIPES", "recipe_markdown"]
