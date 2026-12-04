"""Ultron command line: chat, forge, heal, skills, rea, audit, doctor.

The CLI is the guaranteed-to-work surface (no Qt). The desktop app wraps the
same objects.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __codename__, __version__, audit
from .agent import Agent
from .config import Settings
from .llm import LLMClient, LLMError
from .memory import Memory
from .paths import ensure_state_dirs, ultron_home, user_skills_dir
from .re.mcp_client import MCPClient, MCPError, REAUnavailable
from .re.playbook import InvestigationBrief, build_investigation_prompt
from .selfheal.healer import Healer
from .skills.crucible import Crucible
from .skills.forge import Forge
from .skills.registry import SkillRegistry

BANNER = f"""
  ██╗   ██╗██╗  ████████╗██████╗  ██████╗ ███╗   ██╗
  ██║   ██║██║  ╚══██╔══╝██╔══██╗██╔═══██╗████╗  ██║
  ██║   ██║██║     ██║   ██████╔╝██║   ██║██╔██╗ ██║
  ██║   ██║██║     ██║   ██╔══██╗██║   ██║██║╚██╗██║
  ╚██████╔╝███████ ██║   ██║  ██║╚██████╔╝██║ ╚████║
   ╚═════╝ ╚══════╝╚═╝   ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═══╝
  {__codename__} v{__version__} — self-evolving intelligence
"""


def _boot(settings: Optional[Settings] = None):
    ensure_state_dirs()
    settings = settings or Settings.load()
    llm = LLMClient(settings)
    memory = Memory()
    registry = SkillRegistry([user_skills_dir()])
    registry.discover()
    forge = Forge(llm, memory=memory, registry=registry)
    healer = Healer(llm, memory=memory, settings=settings)
    agent = Agent(settings, llm, registry, memory, forge, healer)
    return settings, llm, memory, registry, forge, healer, agent


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


# ── commands ─────────────────────────────────────────────────────────────
def cmd_chat(args: argparse.Namespace) -> int:
    settings, llm, memory, registry, forge, healer, agent = _boot()
    print(BANNER)
    print(f"  providers: {', '.join(settings.available_providers()) or 'NONE — set a key in .env'}")
    print(f"  skills:    {len(registry.list())} loaded from {user_skills_dir()}")
    print("  /skills /forge <goal> /heal <tb-file> /rea <target> /quit\n")
    history: List[Dict[str, str]] = []
    if args.message:
        turn = agent.chat(" ".join(args.message), history)
        print(turn.text)
        return 0
    while True:
        try:
            line = input("you ▸ ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in ("/quit", "/exit", ":q"):
            break
        if line == "/skills":
            for skill in registry.list():
                print(f"  · {skill.manifest.name} v{skill.manifest.version} — {skill.manifest.description[:90]}")
            continue
        if line.startswith("/forge "):
            turn = agent.chat("forge skill: " + line[7:], history)
            print(turn.text)
            continue
        if line.startswith("/heal "):
            path = Path(line[6:].strip())
            tb = path.read_text(encoding="utf-8") if path.is_file() else line[6:]
            outcome = healer.heal(tb, verification=healer.verify_with_tests)
            print(outcome.message)
            if outcome.diff:
                print(outcome.diff)
            continue
        if line.startswith("/rea "):
            target = line[5:].strip()
            print(build_investigation_prompt(InvestigationBrief(target=target, question="What does it do?")))
            continue
        turn = agent.chat(line, history)
        print("\nultron ▸ " + turn.text + "\n")
        history.append({"role": "user", "content": line})
        history.append({"role": "assistant", "content": turn.text})
    llm.close()
    return 0


def cmd_forge(args: argparse.Namespace) -> int:
    settings, llm, memory, registry, forge, healer, agent = _boot()
    outcome = forge.forge(args.goal, name_hint=args.name or "", context=args.context or "")
    _print_json(outcome.to_dict())
    if outcome.crucible:
        print(outcome.crucible.report.render())
    return 0 if outcome.success else 1


def cmd_heal(args: argparse.Namespace) -> int:
    _settings, _llm, _memory, _registry, _forge, healer, _agent = _boot()
    tb_text = Path(args.traceback).read_text(encoding="utf-8") if Path(args.traceback).is_file() else args.traceback
    verification = None if args.no_verify else healer.verify_with_tests
    outcome = healer.heal(tb_text, context=args.context or "", verification=verification, dry_run=args.dry_run)
    _print_json(outcome.to_dict())
    return 0 if outcome.success else 1


def cmd_skills(args: argparse.Namespace) -> int:
    registry = SkillRegistry([user_skills_dir()])
    registry.discover()
    if args.action == "remove":
        ok = registry.remove(args.name)
        print("removed" if ok else "not found")
        return 0 if ok else 1
    if args.action == "show" and args.name:
        skill = registry.get(args.name)
        print((skill.directory / "manifest.json").read_text(encoding="utf-8"))
        print((skill.directory / skill.manifest.entrypoint).read_text(encoding="utf-8"))
        return 0
    for skill in registry.list():
        print(f"{skill.manifest.name:<28} v{skill.manifest.version:<8} {skill.manifest.description[:80]}")
    return 0


def cmd_crucible(args: argparse.Namespace) -> int:
    source = Path(args.file).read_text(encoding="utf-8")
    result = Crucible().run(source, [{"input": {}}])
    print(result.report.render())
    for case in result.test_results:
        status = "PASS" if case.get("passed") else "FAIL"
        print(f"  [{status}] case {case.get('index')} input={case.get('input')} → {case.get('output', case.get('error', ''))[:200]}")
    return 0 if result.passed else 1


def cmd_rea(args: argparse.Namespace) -> int:
    brief = InvestigationBrief(target=args.target, question=args.question or "What does it do and how?")
    try:
        client = MCPClient(args.command or "npx -y rea-agents@latest", timeout=300, start_timeout=180)
        client.start()
        print("connected to REA:")
        for tool in client.tools:
            print(f"  · {tool.name} — {tool.description[:100]}")
        if args.tool:
            payload = json.loads(args.arguments or "{}")
            result = client.call_tool(args.tool, payload)
            print(result["text"][:12000])
        else:
            print()
            print(build_investigation_prompt(brief, [t.name for t in client.tools]))
        client.stop()
        return 0
    except (REAUnavailable, MCPError) as exc:
        print(f"REA unavailable: {exc}")
        print("\nOffline fallback — investigation plan (no server needed):\n")
        print(build_investigation_prompt(brief))
        return 2


def cmd_audit(args: argparse.Namespace) -> int:
    entries = audit.tail(args.limit)
    for entry in entries:
        ts = entry.get("iso", "")
        extra = {k: v for k, v in entry.items() if k not in ("ts", "iso", "event")}
        print(f"{ts}  {entry.get('event')}  {json.dumps(extra, ensure_ascii=False, default=str)[:200]}")
    if not entries:
        print("audit log is empty")
    return 0


def cmd_patches(args: argparse.Namespace) -> int:
    _s, _l, _m, _r, _f, healer, _a = _boot()
    if args.rollback:
        print(healer.rollback(args.rollback).message)
        return 0
    for record in healer.history(args.limit):
        print(f"{record.get('patch_id')}  {record.get('status'):<12} {Path(record.get('target_file', '')).name}  {record.get('explanation', '')[:70]}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    settings = Settings.load()
    print(BANNER)
    print(f"home:      {ultron_home()}")
    print(f"skills:    {user_skills_dir()}")
    print(f"autonomy:  {settings.autonomy}")
    print(f"providers: {', '.join(settings.available_providers()) or 'NONE'}")
    if not settings.available_providers():
        print("  ⚠  add an API key to .env (see .env.example)")
    try:
        llm = LLMClient(settings)
        if settings.available_providers():
            reply = llm.chat([{"role": "user", "content": "Reply with the single word: online"}], max_tokens=10)
            print(f"llm:       OK via {reply.provider} ({reply.latency_ms} ms): {reply.text.strip()[:40]}")
        llm.close()
    except LLMError as exc:
        print(f"llm:       FAILED — {str(exc)[:300]}")
    import shutil as _shutil

    node = _shutil.which("node")
    npx = _shutil.which("npx")
    print(f"node:      {node or 'missing'}  (REA needs Node 22.23.4+/24.22.1+/26.12.1+)")
    if node:
        import subprocess as _sp

        try:
            version = _sp.run([node, "--version"], capture_output=True, text=True).stdout.strip()
            print(f"           {version}")
        except Exception:
            pass
    print(f"npx:       {npx or 'missing'}")
    registry = SkillRegistry([user_skills_dir()])
    registry.discover()
    print(f"skills:    {len(registry.list())} loaded")
    return 0


# ── argparse ─────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ultron", description="Ultron — self-evolving personal AI")
    parser.add_argument("--version", action="version", version=f"ultron {__version__}")
    sub = parser.add_subparsers(dest="command")

    chat = sub.add_parser("chat", help="interactive session")
    chat.add_argument("message", nargs="*", help="one-shot message")
    chat.set_defaults(func=cmd_chat)

    forge = sub.add_parser("forge", help="write, verify and hot-load a new skill")
    forge.add_argument("goal")
    forge.add_argument("--name")
    forge.add_argument("--context")
    forge.set_defaults(func=cmd_forge)

    heal = sub.add_parser("heal", help="diagnose a traceback and patch Ultron's own code")
    heal.add_argument("traceback")
    heal.add_argument("--context")
    heal.add_argument("--dry-run", action="store_true")
    heal.add_argument("--no-verify", action="store_true")
    heal.set_defaults(func=cmd_heal)

    skills = sub.add_parser("skills", help="list / inspect / remove skills")
    skills.add_argument("action", nargs="?", default="list", choices=["list", "show", "remove"])
    skills.add_argument("name", nargs="?")
    skills.set_defaults(func=cmd_skills)

    crucible = sub.add_parser("crucible", help="sandbox-verify a skill file before trusting it")
    crucible.add_argument("file")
    crucible.set_defaults(func=cmd_crucible)

    rea = sub.add_parser("rea", help="reverse-engineering investigation (REA MCP)")
    rea.add_argument("target")
    rea.add_argument("--question")
    rea.add_argument("--tool")
    rea.add_argument("--arguments")
    rea.add_argument("--command")
    rea.set_defaults(func=cmd_rea)

    audit_p = sub.add_parser("audit", help="tail the audit trail")
    audit_p.add_argument("--limit", type=int, default=40)
    audit_p.set_defaults(func=cmd_audit)

    patches = sub.add_parser("patches", help="list or roll back self-heal patches")
    patches.add_argument("--rollback", nargs="?", const="latest")
    patches.add_argument("--limit", type=int, default=20)
    patches.set_defaults(func=cmd_patches)

    doctor = sub.add_parser("doctor", help="check configuration and connectivity")
    doctor.set_defaults(func=cmd_doctor)

    gui = sub.add_parser("gui", help="launch the desktop app")
    gui.set_defaults(func=lambda args: _launch_gui())

    return parser


def _launch_gui() -> int:
    try:
        from .gui.app import run
    except ImportError as exc:
        print(f"PyQt6 is not installed ({exc}). Install with: pip install 'ultron[gui]'")
        return 1
    return run()


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        _launch_gui_or_help(parser)
        return 0
    return args.func(args)


def _launch_gui_or_help(parser: argparse.ArgumentParser) -> None:
    try:
        from .gui.app import run  # noqa: F401

        run()
    except ImportError:
        parser.print_help()


if __name__ == "__main__":
    sys.exit(main())
