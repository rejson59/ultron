"""Ultron — a self-evolving personal AI.

The package is organised as a small organism:

- :mod:`ultron.config`       — settings and provider wiring
- :mod:`ultron.paths`        — where Ultron keeps its state (never in git)
- :mod:`ultron.llm`          — multi-provider chat with automatic fallback
- :mod:`ultron.skills`       — the Forge: synthesis → Crucible → hot registry
- :mod:`ultron.selfheal`     — the Healer: traceback → patch → verify → rollback
- :mod:`ultron.re`           — the reverse-engineering arm (REA MCP + playbook)
- :mod:`ultron.memory`       — long-term memory + learned behavioural rules
- :mod:`ultron.agent`        — the agent loop that ties everything together
- :mod:`ultron.gui`          — PyQt6 desktop shell (optional)
- :mod:`ultron.mcp`          — MCP hub: any server, allow-listed
- :mod:`ultron.api`          — local HTTP + WebSocket API for the phone PWA
- :mod:`ultron.documents`    — .docx/.xlsx/.pptx/.pdf writers
- :mod:`ultron.voice`        — TTS backends + faster-whisper transcription
- :mod:`ultron.system`       — machine introspection with guarded mutations
- :mod:`ultron.patterns`     — habit detection and scheduled routines
- :mod:`ultron.updater`      — self-update: verify, swap, restart
- :mod:`ultron.shortcut`     — app-list entry for the desktop
"""

__version__ = "0.4.0"
__codename__ = "PROJECT ULTRON"
