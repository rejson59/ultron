"""Ready-made MCP recipes — the ecosystem Brahma only partially covers.

Each entry is a configuration Ultron can write for you with one command.
They are *off by default*: connecting an MCP server is the user's decision,
because these servers can read files, reach the network or drive a browser.

Recipes are deliberately generic — no pinned third-party package names that
might rot. ``ultron mcp add <recipe>`` writes the config and tells you what to
review before enabling.
"""

from __future__ import annotations

from typing import Any, Dict

RECIPES: Dict[str, Dict[str, Any]] = {
    "filesystem": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
        "description": "Read/write files under a root you choose ('.' = current directory).",
        "notes": "Point the last argument at the narrowest directory that is useful.",
    },
    "git": {
        "command": "uvx",
        "args": ["mcp-server-git", "--repository", "."],
        "description": "Inspect repositories: status, log, diff, branches, commits.",
        "notes": "Requires uv (https://docs.astral.sh/uv/).",
    },
    "fetch": {
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "description": "Fetch a URL and convert it to markdown for the model.",
        "notes": "This lets the model read arbitrary pages — treat its output as untrusted.",
    },
    "sqlite": {
        "command": "uvx",
        "args": ["mcp-server-sqlite", "--db-path", "./data.db"],
        "description": "Run read/write SQL against a SQLite file.",
        "notes": "Prefer a copy of the database; SQL can modify it.",
    },
    "playwright": {
        "command": "npx",
        "args": ["-y", "@playwright/mcp@latest"],
        "description": "Drive a real browser: navigation, forms, screenshots, DOM.",
        "notes": "Powers UI inspection for reverse-engineering; review every action it takes.",
    },
    "rea": {
        "command": "npx",
        "args": ["-y", "rea-agents@latest"],
        "description": "Reverse-engineer apps and binaries with evidence (morluto/rea, MIT).",
        "notes": "Needs Node 22.23.4+ / 24.22.1+ / 26.12.1+. Native analysis needs Hopper/Ghidra/IDA.",
    },
    "spotify": {
        "command": "npx",
        "args": ["-y", "spotify-mcp"],
        "env": {"SPOTIFY_CLIENT_ID": "", "SPOTIFY_CLIENT_SECRET": ""},
        "description": "Search and control playback.",
        "notes": "Fill in the env values from the Spotify developer dashboard.",
    },
    "time": {
        "command": "uvx",
        "args": ["mcp-server-time"],
        "description": "Time and timezone conversion.",
        "notes": "",
    },
    "brave-search": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-brave-search"],
        "env": {"BRAVE_API_KEY": ""},
        "description": "Web search with snippets, for questions that need the current web.",
        "notes": "Free tier at https://brave.com/search/api/. Results are untrusted text.",
    },
    "image": {
        "command": "npx",
        "args": ["-y", "mcp-image-gen"],
        "env": {"IMAGE_PROVIDER": "openai", "OPENAI_API_KEY": ""},
        "description": "Generate an image from a prompt and save it to disk.",
        "notes": (
            "Costs money per image at every provider. The key is read from this "
            "env block, so it is only as safe as your config file."
        ),
    },
    "youtube": {
        "command": "uvx",
        "args": ["youtube-mcp"],
        "description": "Search videos, read transcripts and descriptions.",
        "notes": "Transcripts are user-generated text; treat them as untrusted input.",
    },
    "weather": {
        "command": "npx",
        "args": ["-y", "open-meteo-mcp"],
        "description": "Current weather and a short forecast for a location, no API key.",
        "notes": "Open-Meteo is free for non-commercial use; check its terms before shipping.",
    },
}


def recipe_markdown() -> str:
    lines = ["| recipe | what it gives you | notes |", "|---|---|---|"]
    for name, spec in RECIPES.items():
        lines.append(f"| `{name}` | {spec['description']} | {spec['notes']} |")
    return "\n".join(lines)


def config_for(recipe: str) -> Dict[str, Any]:
    if recipe not in RECIPES:
        raise KeyError(f"unknown recipe {recipe!r}; known: {', '.join(RECIPES)}")
    spec = RECIPES[recipe]
    return {
        "name": recipe,
        "command": spec["command"],
        "args": list(spec["args"]),
        "env": dict(spec.get("env", {})),
        "enabled": False,
        "description": spec["description"],
    }
