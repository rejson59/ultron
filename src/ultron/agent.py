"""The agent loop: intent routing → skill / tool / forge / heal.

This is deliberately small and legible. A user message goes through:

    router  → does an existing skill match strongly? → run it
            → is it a forge request ("write yourself a skill…")? → Forge
            → is it a heal request ("here is a traceback…")? → Healer
            → otherwise: LLM turn with tools (existing skills, memory,
              forge, heal, rea, shell-safe utilities)

Tool calls the model makes are executed and fed back as tool results, up to
``max_steps``. Every step is streamed to a callback so the GUI can render a
chain-of-thought trace without the agent knowing about Qt.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from . import audit
from .config import Settings
from .llm import LLMClient, LLMError
from .memory import Memory
from .re.mcp_client import MCPClient, MCPError, REAUnavailable
from .re.playbook import InvestigationBrief, build_investigation_prompt
from .selfheal.healer import Healer
from .skills.forge import Forge
from .skills.registry import SkillRegistry

logger = logging.getLogger("ultron.agent")

Event = Callable[[Dict[str, Any]], None]

SYSTEM_PROMPT = """You are Ultron, a self-evolving personal AI running inside the user's machine.

You are not a chatbot. You are an organism with four organs you may use:
- SKILLS: capabilities you forged yourself. Prefer an existing skill over improvising.
- FORGE: when no skill fits a repeated or concrete capability gap, write a new one.
- HEAL: when code you own throws, diagnose and patch it — with proof, or roll back.
- REA: reverse-engineer software you own or are authorised to analyse, evidence first.

Operating principles:
1. Evidence over assertion. Say what you observed and what you did not.
2. Smallest action that answers the request.
3. Never claim you did something you did not execute; tool results are truth.
4. When you write a skill or patch, state how it was verified.
5. Reply in the user's language. Be precise, not theatrical.
"""


@dataclass
class AgentConfig:
    max_steps: int = 6
    temperature: float = 0.3
    max_tokens: int = 4096


@dataclass
class AgentTurn:
    text: str
    events: List[Dict[str, Any]] = field(default_factory=list)
    tool_calls: int = 0
    elapsed_s: float = 0.0
    provider: str = ""


class Agent:
    def __init__(
        self,
        settings: Settings,
        llm: LLMClient,
        registry: SkillRegistry,
        memory: Memory,
        forge: Forge,
        healer: Healer,
        config: Optional[AgentConfig] = None,
        rea_command: Optional[str] = None,
        emit: Optional[Event] = None,
        mcp_manager: Any = None,
    ):
        self.settings = settings
        self.llm = llm
        self.registry = registry
        self.memory = memory
        self.forge = forge
        self.healer = healer
        self.config = config or AgentConfig()
        self.rea_command = rea_command or settings.rea_command
        self.emit = emit or (lambda event: None)
        self.mcp = mcp_manager
        if self.mcp is not None:
            try:
                self.mcp.refresh_tools()
            except Exception as exc:  # a broken MCP server must not block chat
                logger.warning("MCP refresh failed: %s", exc)
        self.tools = self._build_tools()

    # ── public ──────────────────────────────────────────────────────────
    def chat(self, message: str, history: Optional[List[Dict[str, str]]] = None) -> AgentTurn:
        started = time.monotonic()
        events: List[Dict[str, Any]] = []

        def note(kind: str, **payload: Any) -> None:
            event = {"kind": kind, "t": round(time.monotonic() - started, 3), **payload}
            events.append(event)
            self.emit(event)

        intent = self._classify(message)
        note("intent", intent=intent)

        if intent == "forge":
            outcome = self.forge.forge(message)
            note("forge", success=outcome.success, name=outcome.name, attempts=outcome.attempts)
            self.memory.record_event("forge_request", message[:120])
            return AgentTurn(outcome.message, events, elapsed_s=time.monotonic() - started)

        if intent == "heal":
            outcome = self.healer.heal(message, verification=self.healer.verify_with_tests, dry_run=self.settings.autonomy == "confirm")
            note("heal", success=outcome.success, patch_id=outcome.patch_id)
            return AgentTurn(outcome.message + ("\n\n" + outcome.diff if outcome.diff and outcome.success else ""), events, elapsed_s=time.monotonic() - started)

        # Fast path: a mechanical request is answered without a model, which is
        # the difference between instant and "did it hear me?" on a phone.
        quick = self._route_locally(message, note, started, events)
        if quick is not None:
            return quick

        match = self.registry.best_match(message, threshold=0.62)
        if match:
            skill, score = match
            note("skill_route", name=skill.manifest.name, score=round(score, 3))
            result = self.registry.execute(skill.manifest.name, self._guess_args(skill, message))
            if result.get("ok"):
                self.memory.record_event(f"skill:{skill.manifest.name}", "match")
                return AgentTurn(
                    f"[{skill.manifest.name}] " + self._render_value(result.get("result")),
                    events, tool_calls=1, elapsed_s=time.monotonic() - started,
                )
            note("skill_failed", name=skill.manifest.name, error=result.get("error"))
            # fall through to LLM turn with the failure as context

        return self._llm_turn(message, history or [], note, started, events)

    def _route_locally(self, message: str, note: Event, started: float, events: List[Dict[str, Any]]) -> Optional[AgentTurn]:
        """Answer from a rule when the request is unambiguous.

        Every rule names a built-in skill; if the skill is missing or refuses
        (a revoked permission, for instance) the turn falls through to the
        normal path instead of returning an error the user did not ask for.
        """
        from .router import route as route_rule

        hit = route_rule(message)
        if hit is None:
            return None
        if hit.skill not in {s.manifest.name for s in self.registry.list()}:
            return None
        result = self.registry.execute(hit.skill, hit.args)
        if not result.get("ok"):
            note("route_fallthrough", skill=hit.skill, rule=hit.rule, error=str(result.get("error"))[:120])
            return None
        elapsed = time.monotonic() - started
        # `events` is what the sidebar's "last used" reads. Without this the
        # table knew about chats and forges and nothing about the sixteen
        # skills that actually do the work, so a skill used fifty times had no
        # history at all.
        self.memory.record_event(f"skill:{hit.skill}", hit.rule)
        note("route", skill=hit.skill, rule=hit.rule, ms=round(elapsed * 1000))
        return AgentTurn(
            f"[{hit.skill}] " + self._render_value(result.get("result")),
            events,
            tool_calls=1,
            elapsed_s=elapsed,
        )

    # ── intent ──────────────────────────────────────────────────────────
    def _classify(self, text: str) -> str:
        low = text.lower()
        if re.search(
            r"(?:forge|write|create|make|build|add|teach yourself|napisz|stwórz|zrób|dodaj|naucz się)[^.?!]{0,80}"
            r"(?:skill|tool|capability|plugin|umiejętno|możliwo|narzędzi)",
            low,
        ):
            return "forge"
        if re.search(r"traceback|exception|stack trace|error:|błąd|napraw się|heal yourself|patch yourself", low) and (
            'file "' in low or "traceback (most recent call last)" in low
        ):
            return "heal"
        if re.search(r"reverse.?engineer|zdekompiluj|decompile|analizuj (aplikację|binarkę)|rea\b", low):
            return "rea_plan"
        return "chat"

    def _guess_args(self, skill: Any, message: str) -> Dict[str, Any]:
        schema = skill.manifest.parameters or {}
        props = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
        args: Dict[str, Any] = {}
        if len(props) == 1:
            only = next(iter(props))
            args[only] = message
        elif "query" in props:
            args["query"] = message
        elif "text" in props:
            args["text"] = message
        return args

    # ── tools ───────────────────────────────────────────────────────────
    #: Tools that almost every conversation can use. Everything else is listed
    #: by name only until it is needed.
    #:
    #: Why: the catalogue is sent on every turn, so its cost is linear in the
    #: number of tools — 31 tools at 84 characters each is a third of the prompt
    #: budget spent before the user says anything. At 40 tools the project would
    #: fail its own size test, and the test would get raised until it stopped
    #: meaning anything. Grouping is the fix: the names still have to be visible
    #: (a model that has not seen a name invents one), the descriptions do not,
    #: because a description is only useful for a tool that is about to be called.
    CORE_TOOLS = frozenset({
        "ultron_plan", "ultron_briefing", "ultron_search", "ultron_weather",
        "ultron_calendar", "ultron_system", "ultron_space", "ultron_remember",
        "ultron_recall", "ultron_memory", "ultron_review_code", "ultron_triage_tests",
        "ultron_profile", "ultron_read_document", "ultron_permissions",
        "ultron_meeting", "ultron_mock_api", "ultron_read_page", "ultron_fill_form",
        "ultron_check_schema", "ultron_check_docker", "ultron_github",
        "ultron_scaffold", "ultron_draw",
        # The three that change the program itself. A model that has to be told
        # these exist will never reach for them, and they are the reason this
        # project exists rather than being a chat window with a file browser.
        "ultron_forge_skill", "ultron_heal", "ultron_delegate",
    })

    def _tool_catalogue(self) -> str:
        """What this agent can actually call, as compact as it can honestly be.

        Two tiers. Core tools get a name, their required arguments, and a
        one-line description, because those are the ones a conversation reaches
        for without being told to. Everything else gets a name and nothing more:
        a model that has seen ``ultron_triage_tests`` in a list will use it when
        the description says "tests are failing", and a name it has never seen it
        will invent.

        Kept terse on purpose. Full JSON Schemas for thirty tools would be
        thousands of tokens on every turn, most of it describing arguments the
        model can infer from the name.
        """
        core_lines: List[str] = []
        other_names: List[str] = []
        for tool in self.tools:
            function = tool.get("function") or {}
            name = function.get("name")
            if not name:
                continue
            if name not in self.CORE_TOOLS:
                other_names.append(name)
                continue
            summary = (function.get("description") or "").strip().split("\n")[0]
            if len(summary) > 84:
                summary = summary[:81].rstrip() + "…"
            required = (function.get("parameters") or {}).get("required") or []
            shown = ", ".join(str(a) for a in required[:3])
            if len(required) > 3:
                shown += ", …"
            core_lines.append(f"- {name}({shown}): {summary}" if shown else f"- {name}: {summary}")

        if not core_lines and not other_names:
            return ""

        parts = [
            "## Calling a tool\n"
            "To act, reply with one JSON object and nothing else:\n"
            '{\"tool\": \"<name>\", \"args\": { ... }}\n'
            "You get the result back and may act again; when done, answer in plain "
            "text.\n"
        ]
        if core_lines:
            parts.append("\nCommon tools:\n" + "\n".join(core_lines))
        if other_names:
            # Names only. This is the list a model scans when a request does not
            # match anything it already knows how to do.
            parts.append(
                f"\n\nOther tools ({len(other_names)}), by name:\n"
                + ", ".join(sorted(other_names))
            )
        return "".join(parts)

    def tool_names(self) -> List[str]:
        """Every tool this agent exposes, sorted.

        One method, so the dashboard cannot drift from the catalogue: the scale
        on the status page draws exactly what the model can call, and a test
        asserts the two are the same set.
        """
        return sorted(
            (tool.get("function") or {}).get("name", "")
            for tool in self._build_tools()
            if (tool.get("function") or {}).get("name")
        )

    def _build_tools(self) -> List[Dict[str, Any]]:
        tools = list(self.registry.tool_declarations())
        if self.mcp is not None:
            tools += self.mcp.tool_declarations()
        tools += [
            {
                "type": "function",
                "function": {
                    "name": "ultron_forge_skill",
                    "description": "Write, sandbox-verify, install and hot-load a brand-new skill from a goal description.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "goal": {"type": "STRING", "description": "What the skill must do, concretely."},
                            "name_hint": {"type": "STRING", "description": "Preferred snake_case name (optional)."},
                        },
                        "required": ["goal"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_heal",
                    "description": "Diagnose a Python traceback from Ultron's own code and apply a verified patch (or roll back).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "traceback": {"type": "STRING", "description": "The raw traceback text."},
                            "dry_run": {"type": "BOOLEAN", "description": "Propose the patch without applying it."},
                        },
                        "required": ["traceback"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_remember",
                    "description": "Store a durable fact or a behavioural rule learned from the user.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "content": {"type": "STRING"},
                            "kind": {"type": "STRING", "enum": ["fact", "rule", "preference", "project"]},
                        },
                        "required": ["content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_recall",
                    "description": "Search long-term memory and learned rules.",
                    "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_draw",
                    "description": (
                        "Generate an image file from a text description. Writes a real PNG/JPG "
                        "and returns its path. If no image provider is configured, says so "
                        "instead of describing the picture it would have made."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "prompt": {"type": "STRING", "description": "What the picture shows, concretely."},
                            "path": {"type": "STRING", "description": "Where to write it (optional)."},
                            "size": {"type": "STRING", "description": "e.g. 1024x1024, 1536x1024 (optional)."},
                        },
                        "required": ["prompt"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_reverse_engineer",
                    "description": "Plan (and optionally run) a REA-style evidence-first investigation of software the user owns.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "target": {"type": "STRING"},
                            "question": {"type": "STRING"},
                            "execute": {"type": "BOOLEAN", "description": "If true and REA is installed, start the MCP server and run the first analysis."},
                        },
                        "required": ["target", "question"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_delegate",
                    "description": (
                        "Split one large question into 2-4 independent briefs and run them at the same "
                        "time, each with its own context, then merge the findings. Use it when parts "
                        "of the task do not depend on each other; do not use it for a single step."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "goal": {"type": "STRING", "description": "The whole task, for the final merge."},
                            "tasks": {
                                "type": "ARRAY",
                                "description": "2-4 independent briefs.",
                                "items": {
                                    "type": "OBJECT",
                                    "properties": {
                                        "name": {"type": "STRING"},
                                        "brief": {"type": "STRING", "description": "One self-contained question, no shared context."},
                                        "role": {"type": "STRING", "enum": ["research", "compute", "critique"]},
                                    },
                                    "required": ["brief"],
                                },
                            },
                        },
                        "required": ["goal", "tasks"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_list_skills",
                    "description": "List every skill Ultron currently knows, with version and description.",
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_space",
                    "description": (
                        "Find what is filling a disk: the largest folders and the largest "
                        "individual files. Read-only — it never deletes anything."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {
                                "type": "STRING",
                                "description": "scan (folders) or files (biggest files); scan is the default",
                            },
                            "root": {
                                "type": "STRING",
                                "description": "Drive or folder to look at. Defaults to the whole disk root.",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_whoami",
                    "description": (
                        "What the user has told you about themselves, and what they "
                        "have not. Never returns a guess: an inferred value is listed "
                        "as unknown. Use `set` only when the user explicitly asks you "
                        "to remember something about them."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "enum": ["show", "set", "forget"]},
                            "field": {"type": "STRING", "enum": ["name", "pronouns", "language", "context"]},
                            "value": {"type": "STRING"},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_clipboard",
                    "description": (
                        "What is on the clipboard, and whether it looks like a "
                        "traceback, JSON, SQL or code worth asking about. Redacts "
                        "anything that looks like a credential. Reads only when the "
                        "clipboard permission is granted."
                    ),
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_memory",
                    "description": (
                        "How much memory is free, and optionally what releasing some "
                        "of it actually did. Releasing is measured before and after, "
                        "and reported with the number — never claim it worked without one."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "release": {
                                "type": "BOOLEAN",
                                "description": (
                                    "Trim working sets and measure the difference. Only "
                                    "true when the user asked for memory to be freed, not "
                                    "when they asked how much is in use."
                                ),
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_desk",
                    "description": (
                        "Save or restore the desktop: which applications were open, "
                        "their project folders, and browser tabs. Restoring returns a "
                        "plan and starts nothing unless apply=true. Never claim a "
                        "restore happened without apply=true."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {
                                "type": "STRING",
                                "description": "save, restore, list or forget; list is the default",
                            },
                            "name": {
                                "type": "STRING",
                                "description": "Name of the snapshot; 'default' if the user gave none.",
                            },
                            "notes": {
                                "type": "STRING",
                                "description": "Why this snapshot exists, in the user's words.",
                            },
                            "apply": {
                                "type": "BOOLEAN",
                                "description": (
                                    "Actually launch the programs. Only true when the "
                                    "user asked to restore, not when they asked what "
                                    "restoring would do."
                                ),
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_network",
                    "description": (
                        "Who is on this network: the gateway, every device in the ARP "
                        "table with its vendor, and — only when probe=true — which "
                        "management ports answer. Read-only by default; nothing is "
                        "scanned unless the user asked for it."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "probe": {
                                "type": "BOOLEAN",
                                "description": (
                                    "Also connect to management ports on known devices. "
                                    "This is traffic — use it only when the user asked "
                                    "what is exposed, not on every check."
                                ),
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_hardware",
                    "description": (
                        "Read or change the machine's volume and screen brightness. "
                        "Call with action=capabilities first when unsure: a desktop "
                        "often has no brightness control at all."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {
                                "type": "STRING",
                                "description": "volume, set_volume, mute, brightness, set_brightness or capabilities",
                            },
                            "percent": {"type": "NUMBER", "description": "0-100, for the two set actions."},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_read_document",
                    "description": (
                        "Read the text out of a .pdf, .docx, .xlsx, .pptx or plain "
                        "text file. Returns notes about what could not be read — a "
                        "scanned PDF has no text layer, tables come back flat, and "
                        "multi-column pages may be in the wrong order. Report those "
                        "caveats rather than presenting the text as complete."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "path": {"type": "STRING", "description": "Path to the document"},
                            "summary_only": {
                                "type": "BOOLEAN",
                                "description": "Only report the size and shape, not the text",
                            },
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_document",
                    "description": "Create a real .docx, .xlsx, .pptx or .pdf file and return its path.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "kind": {"type": "STRING", "enum": ["docx", "xlsx", "pptx", "pdf"]},
                            "title": {"type": "STRING"},
                            "content": {"type": "STRING", "description": "Markdown-ish body for docx/pdf (# heading, - bullet)"},
                            "rows": {"type": "STRING", "description": "For xlsx: JSON array of arrays"},
                            "slides": {"type": "STRING", "description": "For pptx: JSON array of {title, bullets}"},
                            "path": {"type": "STRING", "description": "Optional output path"},
                        },
                        "required": ["kind", "title"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_system",
                    "description": "Read-only system status: CPU, memory, disks, top processes, network.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"detail": {"type": "STRING", "enum": ["snapshot", "processes", "network"]}},
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_speak",
                    "description": "Render text to speech and return the audio file path.",
                    "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}}, "required": ["text"]},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_see_screen",
                    "description": "Look at the user's screen and answer a question about it (what is shown, what an error says). Requires the screen.capture permission.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "question": {"type": "STRING", "description": "What to look for on screen."},
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_look_camera",
                    "description": "Take one photo from the webcam and answer a question about it (what is in front of the user, what a label says). Requires the camera.capture permission.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "question": {"type": "STRING", "description": "What to look for in the frame."},
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_permissions",
                    "description": "Show which permissions are granted, and optionally grant or revoke one, or open first-run onboarding.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "description": "'list' (default), 'grant', 'revoke', 'onboard'."},
                            "permission": {"type": "STRING", "description": "Permission id, e.g. 'files.write'."},
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_patterns",
                    "description": "Show recurring requests worth turning into a forged skill, and due routines.",
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_routine",
                    "description": "Create or list scheduled routines the user asked to repeat.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "enum": ["add", "list"]},
                            "name": {"type": "STRING"},
                            "prompt": {"type": "STRING"},
                            "schedule": {"type": "STRING", "enum": ["hourly", "daily", "weekly"]},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_habits",
                    "description": (
                        "What this user habitually asks for, and when. Use it before proposing a "
                        "routine or a skill: a request that recurs at the same hour is a habit worth "
                        "offering, and one spread across the day is not. Reports how many days and "
                        "how tight the hours are, so you can say why."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "now": {
                                "type": "BOOLEAN",
                                "description": "Only habits whose usual hour includes this one.",
                            }
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_weather",
                    "description": (
                        "Current weather and a short forecast from open-meteo, with no API key. "
                        "It names the city it answered for and refuses to invent a temperature "
                        "when there is no network — report that sentence, do not fill the gap."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "place": {"type": "STRING", "description": "City, e.g. 'Kraków'. Empty uses the remembered one."},
                            "days": {"type": "INTEGER", "description": "1-7 days of outlook. Default 1."},
                            "remember": {"type": "BOOLEAN", "description": "Save this city as the default."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_calendar",
                    "description": (
                        "A calendar stored as plain JSON in the user's home folder — no Google "
                        "account, works offline. Actions: list what is coming up, add an event "
                        "(give a title and a when in the user's own words), or cancel by id. "
                        "Cancel returns the removed event; repeat it, so the user can see what went."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "description": "list (default), add, cancel or agenda"},
                            "title": {"type": "STRING", "description": "Event title, for add."},
                            "when": {"type": "STRING", "description": "'jutro 15:00', '2026-12-06 09:00', '06.12'."},
                            "duration_min": {"type": "INTEGER", "description": "Minutes. Default 60."},
                            "event_id": {"type": "STRING", "description": "Id to cancel."},
                            "days": {"type": "INTEGER", "description": "How far ahead to look. Default 7."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_search",
                    "description": (
                        "Answer a factual or definition-shaped question from Wikipedia or "
                        "Wikidata and return the source URL with it. Use this instead of "
                        "answering from memory about a person, date, place or definition. "
                        "If it reports it could not check, say so — do not supply the answer anyway."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "query": {"type": "STRING", "description": "What to look up."},
                            "mode": {"type": "STRING", "description": "auto (default), wiki or facts"},
                            "language": {"type": "STRING", "description": "Wikipedia language, default pl."},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_profile",
                    "description": (
                        "Measure before optimising: CPU hotspots with call counts, peak memory "
                        "with the line holding it, or how the time grows with the data."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "mode": {"type": "STRING", "description": "profile | memory | scaling"},
                            "message": {"type": "STRING", "description": "Sentence to route, used as the workload."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_triage_tests",
                    "description": (
                        "Run the tests, then group failures by cause with one next step each. "
                        "rerun=true tells a flaky test from a broken one."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "command": {"type": "STRING", "description": "Test command; defaults to pytest -q."},
                            "rerun": {"type": "BOOLEAN", "description": "Run twice; mark what only passes the second time."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_review_code",
                    "description": (
                        "Review code and point at lines: bare excepts that hide bugs, mutable "
                        "defaults, commented-out code, a diff too large to read, guards that "
                        "disappeared. Findings only — no score."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "path": {"type": "STRING", "description": "File or folder; current folder when empty."},
                            "diff": {"type": "BOOLEAN", "description": "Also review the change against HEAD."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_briefing",
                    "description": (
                        "Today at a glance — calendar, disk, battery, attention, permissions, habits. "
                        "Each line names its local source; a failed source says so. Prefer it over "
                        "six separate calls."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "spoken": {"type": "BOOLEAN", "description": "The shorter form, for reading aloud."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_scaffold",
                    "description": (
                        "Write a small starter project (a JSON API with SQLite, or a single page "
                        "with no build step) and then run its own checks: the generated tests over "
                        "a real socket, the schema checker and the Dockerfile checker. Returns what "
                        "each check said. verified=false means the project is on disk but failed."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "name": {"type": "STRING", "description": "Project name; becomes the module name."},
                            "template": {"type": "STRING", "description": "api | static"},
                            "path": {"type": "STRING", "description": "Where to write it."},
                        },
                        "required": ["name"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_github",
                    "description": (
                        "Work with GitHub without the gh CLI: plan a pull request merge (refuses while a "
                        "check is running or failed, and names which), merge only if the plan allows it, "
                        "list issues (pull requests are not counted as issues), or say which job failed "
                        "and in which step. Needs GITHUB_TOKEN or GH_TOKEN in the environment."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "repo": {"type": "STRING", "description": "OWNER/REPO"},
                            "number": {"type": "INTEGER", "description": "Pull request number."},
                            "action": {"type": "STRING", "description": "plan | issues | runs"},
                            "merge": {"type": "BOOLEAN", "description": "Merge only if the plan allows."},
                        },
                        "required": ["repo"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_check_docker",
                    "description": (
                        "Review a Dockerfile and compose file without running docker: no USER (root "
                        "owns every file the container writes), a secret in ENV (in image history "
                        "forever), a floating base tag, COPY . before the install, curl piped to shell, "
                        "a privileged container or a mounted docker socket, a database published on "
                        "0.0.0.0. Give it a directory or a single file."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "path": {"type": "STRING", "description": "Directory or one Dockerfile/compose file."},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_check_schema",
                    "description": (
                        "Read a SQLite database's schema and report what will hurt later: an unindexed "
                        "foreign key (quadratic on delete), money stored as a float, a date kept as free "
                        "text, a table with no primary key, a boolean SQLite will accept anything for. "
                        "Read-only — it never migrates."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "path": {"type": "STRING", "description": "The SQLite file."},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_fill_form",
                    "description": (
                        "Open a page, read it as a form, and plan or perform the actions a goal needs "
                        "(log in, search). Values must be supplied — a placeholder is refused before it is "
                        "sent. Send defaults to false: inspect first, then send. It does not run JavaScript; "
                        "a page that needs script says so."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "url": {"type": "STRING", "description": "The page with the form."},
                            "goal": {"type": "STRING", "description": "What to do in words, e.g. 'log in'."},
                            "values": {"type": "OBJECT", "description": "Field name to value."},
                            "send": {"type": "BOOLEAN", "description": "Actually submit. Default false."},
                        },
                        "required": ["url"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_read_page",
                    "description": (
                        "Read a web page as text: the main content only, with navigation, sidebars, "
                        "footers and scripts removed. Respects robots.txt and refuses a disallowed path. "
                        "Optional selector reads just one part; optional depth follows links on the same "
                        "host. Use it when the user gives a URL and wants what the page says."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "url": {"type": "STRING", "description": "The page to read."},
                            "selector": {"type": "STRING", "description": "Read only this part (tag, .class, #id)."},
                            "depth": {"type": "INTEGER", "description": "Follow same-host links this many levels."},
                        },
                        "required": ["url"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_mock_api",
                    "description": (
                        "Answer one request from an API contract: an OpenAPI document or a JSON map of "
                        "path to method to schema. Returns plausible, seeded data for a declared route and "
                        "404 for anything the contract does not declare. Use it to build a client against "
                        "a written contract before the real service exists."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "contract": {"type": "STRING", "description": "Path to the JSON contract."},
                            "path": {"type": "STRING", "description": "The path to answer, e.g. /api/users/42."},
                            "method": {"type": "STRING", "description": "HTTP method, GET by default."},
                        },
                        "required": ["contract", "path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_meeting",
                    "description": (
                        "Read a meeting transcript (inline text or a saved file) and return the record: "
                        "decisions, tasks with the person who took them, open questions, and who did most "
                        "of the talking. Use it when the user pastes a transcript or asks what was decided. "
                        "It reads text — it does not join calls or open a microphone."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "transcript": {"type": "STRING", "description": "The transcript text."},
                            "path": {"type": "STRING", "description": "A saved transcript file, instead of transcript."},
                            "title": {"type": "STRING", "description": "What to call the meeting."},
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ultron_plan",
                    "description": (
                        "Run a multi-step task as an explicit plan of dependent tool calls. Each step "
                        "names a tool and args, and depends_on says what must finish first; independent "
                        "steps run at the same time. Use $steps.<id>.result inside args to pass one "
                        "step's output to the next. Use it when a task needs three or more tool calls "
                        "with results feeding forward; skip it for anything one call can do."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "goal": {"type": "STRING", "description": "The whole task, in one line."},
                            "steps": {
                                "type": "ARRAY",
                                "description": "2-8 steps. Order matters: a step may only depend on earlier ones.",
                                "items": {
                                    "type": "OBJECT",
                                    "properties": {
                                        "id": {"type": "STRING", "description": "Short unique name: letters, digits, _ and -."},
                                        "tool": {"type": "STRING", "description": "Tool to call, exactly as declared."},
                                        "args": {"type": "OBJECT", "description": "Arguments for that tool."},
                                        "depends_on": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Ids of preceding steps."},
                                    },
                                    "required": ["id", "tool"],
                                },
                            },
                        },
                        "required": ["goal", "steps"],
                    },
                },
            },
        ]
        return tools

    def _dispatch(self, name: str, args: Dict[str, Any], note: Event) -> Any:
        if self.mcp is not None and "__" in name and any(
            t.qualified_name == name for t in (self.mcp.refresh_tools() or [])
        ):
            note("mcp_call", tool=name, args=args)
            try:
                return self.mcp.call(name, args)
            except Exception as exc:
                return {"error": f"MCP call failed: {exc}"}
        if name in {s.manifest.name for s in self.registry.list()}:
            note("tool", tool=name, args=args)
            return self.registry.execute(name, args)
        if name == "ultron_forge_skill":
            note("tool", tool=name, args=args)
            outcome = self.forge.forge(args.get("goal", ""), args.get("name_hint", ""))
            return outcome.to_dict()
        if name == "ultron_heal":
            note("tool", tool=name)
            # The model may ask for a dry run; it may not cancel the check.
            # Previously `dry_run: false` from the model also set
            # verification=None, so a model could switch off the compile check
            # that stands between a patch and the running code. Whether a patch
            # is verified is the user's policy, not an argument.
            patch = args.get("traceback", "")
            dry = self._heal_is_dry(args)
            if not dry:
                decision = self._ask_consent("ultron_heal", {"traceback": patch[:400]},
                                             reason="zaplanowana zmiana w kodzie Ultrona")
                if not decision.allows():
                    return {
                        "ok": False,
                        "requires_consent": decision.value,
                        "detail": "Zmiana w kodzie wymaga zgody użytkownika. Nie zastosowano.",
                    }
            outcome = self.healer.heal(
                patch,
                dry_run=dry,
                verification=self.healer.verify_with_tests,
            )
            return outcome.to_dict()
        if name == "ultron_delegate":
            from .subagents import delegate, tasks_from_payload

            tasks = tasks_from_payload(args.get("tasks"))
            if not tasks:
                return {"error": "brak poprawnych zadań: podaj listę {brief, role?}"}
            note("delegate", goal=args.get("goal", ""), tasks=[t.name for t in tasks])

            def ask(system_prompt: str, user_prompt: str) -> str:
                reply = self.llm.chat(
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=self.config.temperature,
                    max_tokens=1500,
                )
                return reply.text

            report = delegate(args.get("goal", ""), tasks, ask)
            summary = report.to_dict()
            note("delegate_result", succeeded=summary["succeeded"], failed=summary["failed"])
            return summary
        if name == "ultron_habits":
            from . import patterns as patterns_mod
            from .patterns import PatternStore

            store = PatternStore()
            chosen = (
                patterns_mod.due_now(store)
                if args.get("now")
                else patterns_mod.habits(store)
            )
            return {
                "habits": [
                    {
                        "signature": h.signature,
                        "peak_hour": h.peak_hour,
                        "window_hours": h.window_hours,
                        "days": h.distinct_days,
                        "count": h.count,
                        "ready": h.confident,
                        "explanation": h.render(),
                    }
                    for h in chosen
                ],
                "note": "ready=false means too few days or too wide a spread to call it a habit",
            }
        if name == "ultron_plan":
            from . import planner

            try:
                steps = planner.parse_steps({"steps": args.get("steps")})
            except planner.PlanError as exc:
                return {"error": f"plan odrzucony: {exc}"}
            note("plan", goal=args.get("goal", ""), steps=[st.id for st in steps])

            def run_step(tool: str, step_args: Dict[str, Any]) -> Any:
                # A plan step may not recursively start another plan: that is how
                # a plan becomes unbounded and a budget becomes meaningless.
                if tool == "ultron_plan":
                    return {"error": "plan nie może wywołać planu"}
                return self._dispatch(tool, step_args, note)

            report = planner.execute(args.get("goal", ""), steps, run_step, event=note)
            note("plan_result", ok=report.complete, succeeded=report.succeeded, failed=report.failed)
            return report.to_dict()
        if name == "ultron_remember":
            kind = args.get("kind", "fact")
            if kind == "rule":
                return self.memory.add_rule(args.get("content", ""))
            return self.memory.remember(args.get("content", ""), kind=kind)
        if name == "ultron_recall":
            return {
                "memories": self.memory.recall(args.get("query", ""), limit=8),
                "rules": self.memory.rules(),
            }
        if name == "ultron_draw":
            from . import images

            note("tool", tool=name, prompt=args.get("prompt", "")[:120])
            result = images.generate(
                args.get("prompt", ""),
                settings=self.settings,
                path=args.get("path"),
                size=args.get("size") or "1024x1024",
            )
            return result.to_dict()
        if name == "ultron_reverse_engineer":
            return self._reverse_engineer(args.get("target", ""), args.get("question", ""), bool(args.get("execute")), note)
        if name == "ultron_space":
            from . import space as space_mod

            action = str(args.get("action", "scan")).strip().lower()
            note("tool", tool=name, action=action)
            root = args.get("root") or None
            if action == "files":
                return {"files": space_mod.biggest_files(root)}
            return space_mod.scan(root).to_dict()
        if name == "ultron_whoami":
            from . import owner as owner_module

            note("tool", tool=name, action="whoami")
            owner = owner_module.load()
            action = (args.get("action") or "show").lower()
            if action == "forget":
                removed = owner.forget(args.get("field"))
                owner_module.save(owner)
                return {"forgotten": removed}
            if action == "set":
                field = (args.get("field") or "").strip()
                if field not in owner_module.FIELDS:
                    return {"error": f"unknown field {field!r}",
                            "known": list(owner_module.FIELDS)}
                owner.tell(field, args.get("value") or "")
                owner_module.save(owner)
            return {"known": owner.known(), "unknown": [
                k for k, f in owner.fields.items() if not f.value]}
        if name == "ultron_clipboard":
            from . import clipboard_watch
            from .permissions import require
            from .skills.builtin.clipboard.skill import _read as read_clipboard

            note("tool", tool=name, action="clipboard")
            try:
                require("clipboard")
            except Exception as exc:
                return {"available": False, "reason": str(exc),
                        "note": "nothing was read"}
            text = read_clipboard() or ""
            if not text.strip():
                return {"available": True, "empty": True}
            kind = clipboard_watch.classify(text)
            return {
                "available": True,
                "empty": False,
                "kind": kind,
                "length": len(text),
                "excerpt": clipboard_watch._excerpt(text, limit=200),
                "worth_asking_about": kind not in ("text", "empty", "large"),
            }
        if name == "ultron_memory":
            from . import memory_release, system as system_mod

            note("tool", tool=name, action="memory")
            if args.get("release"):
                return memory_release.release().to_dict()
            mem = system_mod.snapshot().memory
            return {"available_mb": mem.get("available_mb"), "total_mb": mem.get("total_mb"),
                    "percent": mem.get("percent"), "released": False}
        if name == "ultron_desk":
            from . import deskstate as desk

            action = str(args.get("action", "list")).strip().lower()
            snap_name = str(args.get("name") or "default")
            note("tool", tool=name, action=action)
            if action == "save":
                snap = desk.snapshot(snap_name, notes=str(args.get("notes") or ""))
                return {"saved": snap.name, "summary": snap.summary(), "apps": [a.to_dict() for a in snap.apps]}
            if action == "forget":
                return {"forgotten": snap_name, "existed": desk.forget(snap_name)}
            if action == "restore":
                plan, log = desk.restore(snap_name, apply=bool(args.get("apply")))
                return {"plan": plan.to_dict(), "describe": plan.describe(), "log": log,
                        "started": bool(args.get("apply"))}
            return {"snapshots": desk.stored(), "summary": desk.summary()}
        if name == "ultron_network":
            from . import netwatch

            note("tool", tool=name, action="network")
            rep = netwatch.report(probe_ports=bool(args.get("probe")))
            payload = rep.to_dict()
            payload["advice"] = rep.advise()
            return payload
        if name == "ultron_hardware":
            from . import hardware

            action = str(args.get("action", "capabilities")).strip().lower()
            note("tool", tool=name, action=action)
            if action == "volume":
                return hardware.get_volume()
            if action == "set_volume":
                return hardware.set_volume(float(args.get("percent", 50)))
            if action == "mute":
                return hardware.toggle_mute()
            if action == "brightness":
                return hardware.get_brightness()
            if action == "set_brightness":
                return hardware.set_brightness(float(args.get("percent", 50)))
            return hardware.capabilities()
        if name == "ultron_profile":
            from . import perf, router

            note("tool", tool=name, mode=args.get("mode") or "profile")
            text = args.get("message") or "co zajmuje dysk"
            mode = args.get("mode") or "profile"
            if mode == "memory":
                return perf.memory_of(router.route, text).to_dict()
            if mode == "scaling":
                def many(n: int) -> None:
                    for _ in range(n):
                        router.route(text)

                return perf.scaling(many, 200, 800, repeat=2).to_dict()
            profile = perf.profile_callable(router.route, text)
            payload = profile.to_dict()
            payload["advice"] = perf.advise(profile)
            return payload
        if name == "ultron_triage_tests":
            import subprocess
            import sys

            from . import triage

            note("tool", tool=name)
            command = args.get("command") or f"{sys.executable} -m pytest -q"
            first = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=1800)
            report = triage.parse(first.stdout + first.stderr, first.returncode)
            if args.get("rerun") and report.failures:
                again = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=1800)
                report = triage.merge_first_and_second(
                    triage.parse(first.stdout + first.stderr, first.returncode),
                    triage.parse(again.stdout + again.stderr, again.returncode),
                )
            payload = report.to_dict()
            payload["advice"] = triage.advise(report)
            return payload
        if name == "ultron_review_code":
            from . import codereview

            note("tool", tool=name, path=args.get("path") or ".")
            review = codereview.review_paths([args.get("path") or "."])
            if args.get("diff"):
                change = codereview.review_change(args.get("path") or ".")
                review.findings.extend(change.findings)
            return review.to_dict()
        if name == "ultron_scaffold":
            from . import scaffold

            note("tool", tool=name, project=args.get("name"))
            try:
                return scaffold.build(str(args.get("name") or ""),
                                      str(args.get("template") or "api"),
                                      str(args.get("path") or "."))
            except scaffold.ScaffoldError as exc:
                return {"error": str(exc)}
        if name == "ultron_github":
            from . import github_api

            note("tool", tool=name, repo=args.get("repo"), action=args.get("action") or "plan")
            client = github_api.Client()
            try:
                action = str(args.get("action") or "plan")
                if action == "issues":
                    return {"issues": client.issues(str(args["repo"]))}
                if action == "runs":
                    return {"runs": client.workflows(str(args["repo"]))}
                number = int(args.get("number") or 0)
                if not number:
                    return {"error": "podaj numer PR"}
                plan = client.plan_merge(str(args["repo"]), number)
                plan["advice"] = github_api.advise(plan)
                if args.get("merge"):
                    plan["merge"] = client.merge(str(args["repo"]), number)
                return plan
            except github_api.RateLimited as exc:
                return {"error": str(exc), "rate_limited": True}
            except github_api.GitHubError as exc:
                return {"error": str(exc)}
        if name == "ultron_check_docker":
            from . import dockercheck

            note("tool", tool=name, path=args.get("path"))
            try:
                return dockercheck.audit(str(args.get("path") or "."))
            except FileNotFoundError as exc:
                return {"error": str(exc)}
        if name == "ultron_check_schema":
            from . import dbcheck

            note("tool", tool=name, path=args.get("path"))
            try:
                return dbcheck.check(str(args.get("path") or ""))
            except FileNotFoundError as exc:
                return {"error": str(exc)}
        if name == "ultron_fill_form":
            from . import browser as browser_mod

            note("tool", tool=name, url=args.get("url"), send=bool(args.get("send")))
            try:
                if not args.get("goal"):
                    return browser_mod.open_page(str(args["url"])).to_dict()
                return browser_mod.run(
                    str(args["url"]), str(args["goal"]),
                    values=dict(args.get("values") or {}), send=bool(args.get("send")),
                )
            except browser_mod.BrowserError as exc:
                return {"error": str(exc)}
        if name == "ultron_read_page":
            from . import scraper

            note("tool", tool=name, url=args.get("url"))
            try:
                depth = int(args.get("depth") or 0)
                if depth > 0:
                    pages = scraper.crawl(str(args["url"]), depth=depth, limit=5)
                    return {"pages": [p.to_dict() for p in pages], "count": len(pages)}
                page = scraper.scrape(str(args["url"]), selector=str(args.get("selector") or ""))
                return page.to_dict()
            except scraper.ScrapeError as exc:
                return {"error": str(exc)}
        if name == "ultron_mock_api":
            from . import apimock

            note("tool", tool=name, contract=args.get("contract"), path=args.get("path"))
            try:
                routes = apimock.load_contract(str(args.get("contract") or ""))
            except apimock.ContractError as exc:
                return {"error": str(exc)}
            mock = apimock.MockAPI(routes)
            reply = mock.handle(str(args.get("method") or "GET"), str(args.get("path") or "/"))
            return {
                "status": reply.status,
                "body": reply.body,
                "headers": reply.headers,
                "routes": [r.to_dict() for r in routes],
                "unused": mock.unused(),
            }
        if name == "ultron_meeting":
            from . import meeting

            note("tool", tool=name, source=args.get("path") or "transcript")
            if args.get("path"):
                record = meeting.from_file(str(args["path"]), title=str(args.get("title") or ""))
            else:
                record = meeting.record(str(args.get("transcript") or ""), title=str(args.get("title") or ""))
            payload = record.to_dict()
            payload["text"] = record.as_text()
            payload["advice"] = meeting.advise(record)
            return payload
        if name == "ultron_briefing":
            from . import briefing

            note("tool", tool=name, action="briefing")
            built = briefing.build()
            payload = built.to_dict()
            payload["spoken"] = briefing.spoken(built)
            return payload
        if name == "ultron_weather":
            from . import weather

            note("tool", tool=name, action="weather")
            try:
                data = weather.forecast(args.get("place") or None, days=int(args.get("days") or 1))
            except weather.WeatherError as exc:
                return {"error": str(exc), "guessed": False}
            if args.get("place") and args.get("remember"):
                try:
                    weather.set_place(str(args["place"]))
                except weather.WeatherError as exc:
                    data["remember_failed"] = str(exc)
            return data
        if name == "ultron_calendar":
            from . import calendar_store as cal

            action = str(args.get("action") or "list").strip().lower()
            note("tool", tool=name, action=action)
            try:
                if action == "add":
                    added = cal.add(
                        str(args.get("title") or ""),
                        str(args.get("when") or ""),
                        duration_min=int(args.get("duration_min") or 60),
                    )
                    return {**added, "upcoming": cal.list_events(days=7)["events"]}
                if action == "cancel":
                    return cal.cancel(str(args.get("event_id") or ""))
                if action == "agenda":
                    return {"text": cal.agenda(days=int(args.get("days") or 7))}
                listing = cal.list_events(days=int(args.get("days") or 7))
                listing["text"] = cal.agenda(days=int(args.get("days") or 7))
                return listing
            except cal.CalendarError as exc:
                return {"error": str(exc)}
        if name == "ultron_search":
            from . import web_search

            note("tool", tool=name, action="search")
            try:
                result = web_search.search(
                    str(args.get("query") or ""),
                    language=str(args.get("language") or "pl"),
                    mode=str(args.get("mode") or "auto"),
                )
            except web_search.SearchError as exc:
                return {"error": str(exc), "guessed": False}
            result["answer"] = web_search.answer_text(result)
            return result
        if name == "ultron_list_skills":
            return [
                {"name": s.manifest.name, "version": s.manifest.version, "description": s.manifest.description}
                for s in self.registry.list()
            ]
        if name == "ultron_read_document":
            from . import doctext
            from .permissions import require

            note("tool", tool=name, action="read_document")
            try:
                require("files.read")
            except Exception as exc:
                return {"error": str(exc)}
            path = args.get("path") or ""
            if not path:
                return {"error": "path is required"}
            if args.get("summary_only"):
                return doctext.summary(path).to_dict()
            return doctext.extract(path).to_dict()
        if name == "ultron_document":
            from .documents import write_from_spec

            spec = dict(args)
            for key in ("rows", "slides"):
                if isinstance(spec.get(key), str):
                    try:
                        spec[key] = json.loads(spec[key])
                    except json.JSONDecodeError:
                        return {"error": f"{key} is not valid JSON"}
            return write_from_spec(spec).to_dict()
        if name == "ultron_system":
            from . import system as system_mod

            detail = args.get("detail", "snapshot")
            if detail == "processes":
                return {"processes": system_mod.list_processes(15)}
            if detail == "network":
                return system_mod.network_info()
            return system_mod.snapshot().to_dict()
        if name == "ultron_see_screen":
            note("tool", tool=name)
            from . import vision

            language = getattr(self.settings, "language", "pl")
            return vision.describe(args.get("question", ""), self.llm, language=language)
        if name == "ultron_look_camera":
            note("tool", tool=name)
            from . import camera

            language = getattr(self.settings, "language", "pl")
            return camera.describe(
                args.get("question", ""), self.llm, language=language
            )
        if name == "ultron_permissions":
            from . import permissions

            store = permissions.store()
            action = (args.get("action") or "list").lower()
            target = args.get("permission") or ""
            if action == "grant" and target:
                store.grant(target)
                return {"granted": store.granted()}
            if action == "revoke" and target:
                store.revoke(target)
                return {"revoked": store.revoked()}
            if action == "onboard":
                return {"needs_onboarding": True, "catalog": store.summary()["catalog"]}
            return store.summary()
        if name == "ultron_speak":
            from .voice import TextToSpeech

            ok, result = TextToSpeech().synthesize(args.get("text", ""))
            return {"ok": ok, "audio": result} if ok else {"error": result}
        if name == "ultron_patterns":
            store = self._pattern_store()
            return {
                "candidates": [
                    {"signature": c.signature, "count": c.count, "days": c.distinct_days, "goal": c.suggested_goal}
                    for c in store.candidates()
                ],
                "due_routines": [r["name"] for r in store.due_routines()],
            }
        if name == "ultron_routine":
            store = self._pattern_store()
            if args.get("action", "list") == "list":
                return {"routines": store.routines()}
            if not args.get("name") or not args.get("prompt"):
                return {"error": "name and prompt are required"}
            return store.add_routine(args["name"], args["prompt"], args.get("schedule", "daily"))
        return {"error": f"unknown tool {name}"}

    def _reverse_engineer(self, target: str, question: str, execute: bool, note: Event) -> Dict[str, Any]:
        brief = InvestigationBrief(target=target, question=question)
        plan_prompt = build_investigation_prompt(brief, [])
        if not execute:
            note("rea_plan", target=target)
            return {"plan": plan_prompt, "executed": False}
        try:
            client = MCPClient(self.rea_command, timeout=300, start_timeout=180)
            client.start()
            note("rea_started", tools=[t.name for t in client.tools][:12])
            plan_prompt = build_investigation_prompt(brief, [t.name for t in client.tools])
            result: Dict[str, Any] = {"tools": [t.name for t in client.tools], "plan": plan_prompt, "executed": True, "results": []}
            names = [t.name for t in client.tools]
            for candidate in ("analyze_javascript_application", "inspect_artifact", "binary_session"):
                if candidate in names:
                    call_args = {"target": target} if candidate != "binary_session" else {"target": target}
                    try:
                        result["results"].append({"tool": candidate, "result": client.call_tool(candidate, call_args)["text"][:8000]})
                    except MCPError as exc:
                        result["results"].append({"tool": candidate, "error": str(exc)})
                    break
            client.stop()
            audit.record("rea.investigation", target=target, question=question)
            return result
        except (REAUnavailable, MCPError) as exc:
            note("rea_failed", error=str(exc)[:300])
            return {"executed": False, "error": str(exc), "plan": plan_prompt}

    def _pattern_store(self):
        if getattr(self, "_patterns", None) is None:
            from .patterns import PatternStore

            self._patterns = PatternStore()
        return self._patterns

    def _record_pattern(self, message: str) -> None:
        """Observation only — no side effect on the reply path if SQLite fails."""
        try:
            self._pattern_store().record_turn(message)
        except Exception:
            logger.debug("pattern recording failed", exc_info=True)

    # ── consent ─────────────────────────────────────────────────────────
    def _heal_is_dry(self, args: Dict[str, Any]) -> bool:
        """Whether this heal is a proposal only.

        The model may ask for a dry run and cannot ask for the opposite: under
        the "confirm" autonomy setting every heal is a proposal, whatever the
        arguments say. A model that writes `dry_run: false` is asking to apply a
        patch to its own running code, which is the user's decision.
        """
        if self.settings.autonomy == "confirm":
            return True
        return bool(args.get("dry_run", True))

    def _consent_store(self):
        if not hasattr(self, "_consent"):
            from .consent import ConsentStore

            self._consent = ConsentStore()
        return self._consent

    def _ask_consent(self, tool: str, args: Dict[str, Any], *, reason: str = ""):
        """Consult the consent store; never invent a yes.

        No interface is wired into the agent yet, so an undecided request stays
        undecided and the action does not happen. That is the safe direction for
        the failure to be in: a missing dialog costs an action, a defaulted yes
        costs a running system.
        """
        from . import consent as consent_module

        request = consent_module.Request(
            tool=tool, args=args, reason=reason, risk=consent_module.risk_of(tool, args)
        )
        try:
            decision = consent_module.gate(
                request,
                self._consent_store(),
                autonomy=self.settings.autonomy,
                asker=getattr(self, "consent_asker", None),
            )
        except Exception:
            logger.debug("consent gate failed; refusing", exc_info=True)
            return consent_module.Decision.PENDING
        return decision

    def _verify_action(self, tool: str, result: Any, note: Event) -> Optional[Any]:
        """Verify outcomes that can be verified; stay quiet when nothing said how.

        A skill's result arrives wrapped: ``registry.execute`` returns
        ``{"ok": ..., "result": <what the skill returned>}``. ``verify_after``
        looks for a ``verify`` key, so passing the envelope through meant the
        spec was one level too deep and **every** skill verdict was "unchecked".
        The machinery had never fired for a built-in skill; the filter below is
        what makes the check reach it.
        """
        try:
            from . import verify as verify_module

            payload = result
            if isinstance(result, dict) and isinstance(result.get("result"), dict):
                payload = result["result"]
            verdict = verify_module.verify_after(tool, payload)
        except Exception:
            logger.debug("verification failed to run", exc_info=True)
            return None
        if verdict.checked:
            note("verified", tool=tool, ok=verdict.verified, detail=verdict.detail)
        return verdict

    # ── LLM turn ────────────────────────────────────────────────────────
    def _llm_turn(self, message: str, history: List[Dict[str, str]], note: Event, started: float, events: List[Dict[str, Any]]) -> AgentTurn:
        context = self.memory.build_context(message)
        system = SYSTEM_PROMPT + ("\n\n" + context if context else "")
        catalogue = self._tool_catalogue()
        if catalogue:
            system += "\n\n" + catalogue
        # A skill the person switched off is not in the catalogue, and a model
        # that sees a name missing without being told why will explain it — and
        # invent a reason. One line, only when something is off.
        try:
            from . import plugins

            off_line = plugins.describe_for_prompt()
        except Exception:
            off_line = ""
        if off_line:
            system += "\n\n" + off_line
        # Whether drawing is possible at all. Silence here made the model promise
        # pictures it had no way to make — a promise the user discovers is empty
        # only after asking. Saying which providers exist lets it answer honestly
        # and name the fix in the same breath.
        try:
            from . import images

            system += "\n\n" + images.describe_for_prompt(self.settings)
        except Exception:
            pass
        # Whether the person is at the machine, and how long they have been
        # away. Without it the agent answers a question typed an hour ago as if
        # it had just been asked, and every scheduled turn reads as a live one.
        # `presence` says None when it cannot tell, and None says nothing — that
        # is the whole reason it is not a boolean.
        try:
            from . import sensorium

            presence = sensorium.presence()
            if presence.active is False and presence.idle_s is not None:
                minutes = max(1, int(presence.idle_s // 60))
                system += (
                    f"\n\nThe user has been away from the machine for about "
                    f"{minutes} minute(s); they may be reading this later."
                )
        except Exception:
            pass
        # A request that is shaped like several steps gets told so. This is the
        # one place where the agent nudges the model towards ultron_plan; it is
        # a hint in the prompt, not an override, so a simple request is
        # unaffected and a model that disagrees can still answer directly.
        try:
            from . import complexity

            plan_hint = complexity.hint(message, lang=complexity.guess_language(message))
        except Exception:
            logger.debug("complexity check failed; continuing without a hint", exc_info=True)
            plan_hint = ""
        if plan_hint:
            system += "\n\n" + plan_hint
            note("plan_suggested", hint=plan_hint)
        messages: List[Dict[str, Any]] = [{"role": "system", "content": system}]
        messages += [{"role": h["role"], "content": h["content"]} for h in history[-12:] if h.get("role") in ("user", "assistant")]
        messages.append({"role": "user", "content": message})

        tool_calls = 0
        for step in range(self.config.max_steps):
            try:
                reply = self.llm.chat(messages, temperature=self.config.temperature, max_tokens=self.config.max_tokens)
            except LLMError as exc:
                note("llm_error", error=str(exc))
                return AgentTurn(f"I could not reach a model: {exc}", events, elapsed_s=time.monotonic() - started)

            # No tool-calling abstraction across all providers: use a JSON action protocol.
            action = self._parse_action(reply.text)
            if not action:
                self.memory.record_event("chat", message[:120])
                self._record_pattern(message)
                return AgentTurn(reply.text.strip(), events, tool_calls=tool_calls, elapsed_s=time.monotonic() - started, provider=reply.provider)

            tool_calls += 1
            note("tool_call", step=step + 1, tool=action["tool"], args=action.get("args", {}))
            result = self._dispatch(action["tool"], action.get("args", {}) or {}, note)
            note("tool_result", tool=action["tool"], ok=not (isinstance(result, dict) and result.get("error")))
            # A tool that says what should now be true gets checked against the
            # world. The model is told the verdict either way, including "could
            # not check" — a claim it cannot distinguish from success is one it
            # will report as success.
            verdict = self._verify_action(action["tool"], result, note)
            messages.append({"role": "assistant", "content": reply.text})
            payload = json.dumps(result, ensure_ascii=False, default=str)[:6000]
            if verdict is not None:
                payload += "\n\nVERIFICATION (checked against the machine, not the return value):\n" + verdict.line()
            messages.append({
                "role": "user",
                "content": "TOOL RESULT for " + action["tool"] + ":\n" + payload
                + "\n\nContinue. If the task is complete, answer in plain text without a JSON action.",
            })
        return AgentTurn(
            "I hit the step limit while working on this. Partial trace is above.",
            events, tool_calls=tool_calls, elapsed_s=time.monotonic() - started,
        )

    @staticmethod
    def _parse_action(text: str) -> Optional[Dict[str, Any]]:
        """Extract a {tool, args} action object if the model emitted one."""
        candidate = text.strip()
        if not candidate.startswith("{"):
            start = candidate.find("{")
            if start == -1:
                return None
            candidate = candidate[start:]
        try:
            data = json.loads(candidate[: candidate.rfind("}") + 1] if "}" in candidate else candidate)
        except Exception:
            return None
        if isinstance(data, dict) and "tool" in data and isinstance(data.get("tool"), str):
            args = data.get("args") or data.get("arguments") or {}
            return {"tool": data["tool"], "args": args if isinstance(args, dict) else {}}
        return None

    @staticmethod
    def _render_value(value: Any) -> str:
        if isinstance(value, str):
            return value
        try:
            return json.dumps(value, ensure_ascii=False, indent=2, default=str)[:6000]
        except Exception:
            return str(value)[:6000]
