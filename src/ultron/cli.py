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
# CLI commands construct everything through bootstrap.build_ultron; importing
# the pieces individually would duplicate the wiring (and drift from it).
from .config import Settings
from .llm import LLMClient, LLMError
from .paths import ultron_home, user_skills_dir
from .re.mcp_client import MCPClient, MCPError, REAUnavailable
from .re.playbook import InvestigationBrief, build_investigation_prompt
from .skills.crucible import Crucible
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
    """Compatibility shim: the CLI still receives the 7-tuple it always used."""
    from .bootstrap import build_ultron

    bundle = build_ultron(settings)
    return (
        bundle.settings,
        bundle.llm,
        bundle.memory,
        bundle.registry,
        bundle.forge,
        bundle.healer,
        bundle.agent,
    )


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


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp import recipes
    from .mcp.manager import MCPServerConfig, MCPManager

    manager = MCPManager()
    if args.mcp_command == "list":
        servers = manager.servers()
        if not servers:
            print("no MCP servers configured. Add one:")
            print("  ultron mcp add --recipe filesystem")
            print("  ultron mcp recipes")
            return 0
        for server in servers:
            state = "running" if server.get("running") else ("on" if server.get("enabled") else "off")
            argv = server["command"] if isinstance(server["command"], list) else [str(server["command"])]
            print(f"{server['name']:<16} {state:<8} {' '.join(argv)}")
        print(f"\nconfig: {manager.config_path}")
        return 0
    if args.mcp_command == "recipes":
        print(recipes.recipe_markdown())
        return 0
    if args.mcp_command == "add":
        if args.recipe:
            config = recipes.config_for(args.recipe)
            config["enabled"] = True
            manager.add(MCPServerConfig(**config))
            print(f"added MCP server '{config['name']}' from the {args.recipe} recipe")
        else:
            if not args.command:
                print("need --command (or --recipe)")
                return 1
            manager.add(
                MCPServerConfig(
                    name=args.name or args.command,
                    command=args.command,
                    args=args.passthrough or [],
                    enabled=True,
                )
            )
            print(f"added MCP server '{args.name or args.command}'")
        return 0
    if args.mcp_command == "enable":
        ok = manager.set_enabled(args.name, True)
        print("enabled" if ok else f"no server named {args.name!r}")
        return 0 if ok else 1
    if args.mcp_command == "disable":
        ok = manager.set_enabled(args.name, False)
        print("disabled" if ok else f"no server named {args.name!r}")
        return 0 if ok else 1
    if args.mcp_command == "tools":
        tools = manager.refresh_tools()
        for tool in tools:
            print(f"{tool.qualified_name:<28} {tool.description[:80]}")
        if not tools:
            print("no tools discovered (check that the servers start)")
        return 0
    print("unknown mcp subcommand")
    return 1


def cmd_speak(args: argparse.Namespace) -> int:
    from .voice import TextToSpeech

    tts = TextToSpeech(language=args.language, prefer=args.backend)
    ok, result = tts.speak(args.text) if args.play else tts.synthesize(args.text)
    print(result if ok else f"error: {result}")
    if ok and args.play:
        print(f"(backend: {tts.last_backend})")
    return 0 if ok else 1


def cmd_system(args: argparse.Namespace) -> int:
    from . import system

    if args.system_command == "snapshot":
        snap = system.snapshot().to_dict()
        print(f"host      {snap['hostname']} ({snap['platform']})")
        print(f"cpu       {snap['cpu_percent']}%")
        memory = snap["memory"]
        print(f"memory    {memory['percent']}% of {memory['total_mb'] / 1024:.1f} GB")
        for disk in snap["disks"]:
            print(f"disk {disk['path']:<12} {disk['percent']}% used, {disk['free_gb']} GB free")
        if snap.get("battery"):
            print(f"battery   {snap['battery']['percent']}%")
        return 0
    if args.system_command == "processes":
        for proc in system.list_processes(limit=args.limit, sort_by=args.sort):
            print(f"{proc['pid']:>7}  {proc['cpu_percent']:>5.1f}%  {proc['rss_mb']:>8.1f} MB  {proc['name'][:40]}")
        return 0
    if args.system_command == "network":
        info = system.network_info()
        print(f"internet: {'yes' if info['internet'] else 'no'}")
        for name, addresses in info["interfaces"].items():
            print(f"  {name}: {', '.join(addresses)}")
        return 0
    if args.system_command == "kill":
        print(system.kill_process(args.pid, force=args.force))
        return 0
    if args.system_command == "open":
        print(system.open_path(args.path))
        return 0
    return 1


def cmd_routine(args: argparse.Namespace) -> int:
    from .patterns import PatternStore

    store = PatternStore()
    if args.routine_command == "add":
        routine = store.add_routine(args.name, args.prompt, args.schedule)
        print(f"routine '{routine['name']}' saved ({routine['schedule']})")
        return 0
    if args.routine_command == "remove" or args.routine_command == "disable":
        removed = store.remove_routine(args.name)
        print("removed" if removed else f"no routine named {args.name!r}")
        return 0 if removed else 1
    routines = store.routines()
    if not routines:
        print("no routines. Add one: ultron routine add --name newsy --prompt 'podsumuj wiadomości' --schedule daily")
        return 0
    due = {r["id"] for r in store.due_routines()}
    for routine in routines:
        mark = "DUE " if routine["id"] in due else "    "
        print(f"{mark}{routine['name']:<20} {routine['schedule']:<8} {routine['prompt'][:60]}")
    return 0


def cmd_patterns(args: argparse.Namespace) -> int:
    from .patterns import PatternStore

    store = PatternStore()
    candidates = store.candidates(min_occurrences=args.min_occurrences, min_days=args.min_days)
    if not candidates:
        print("not enough history yet — keep using Ultron and patterns will appear")
        return 0
    for candidate in candidates:
        print(candidate.render())
        print()
    return 0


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


def cmd_serve(args: argparse.Namespace) -> int:
    from .api import UltronService, make_server
    from .paths import ultron_home

    # Works both from source and from a PyInstaller one-file build, where the
    # package is unpacked into sys._MEIPASS rather than next to cli.py.
    static = Path(__file__).resolve().parent / "web"
    if not static.is_dir():
        bundled = getattr(sys, "_MEIPASS", None)
        if bundled:
            static = Path(bundled) / "ultron" / "web"
    service = UltronService()
    server = make_server(args.host, args.port, service, static)
    from .system import lan_endpoints

    print(BANNER)
    print(f"  API:    http://{args.host}:{args.port}/api/status")
    for url in lan_endpoints(args.port):
        print(f"  phone:  {url}")
    print(f"  token:  {service.token}   (saved in {ultron_home() / 'api_token'})")
    print("  Ctrl+C to stop\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping…")
    finally:
        server.server_close()
        service.close()
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    from . import shortcut

    if args.remove:
        removed = shortcut.uninstall_shortcuts()
        print(f"removed {removed} shortcut component(s)")
        return 0
    result = shortcut.install_shortcuts()
    if result.get("ok") != "true":
        print(f"could not install shortcuts: {result.get('error')}")
        return 1
    print("Ultron is now in your application list.")
    for key in ("path", "icon", "note"):
        if result.get(key):
            print(f"  {key}: {result[key]}")
    if not getattr(sys, "frozen", False):
        print("  note: source installs need this environment active to launch.")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    from . import updater

    if args.install:
        try:
            result = updater.run_update(restart=not args.no_restart)
        except updater.UpdateError as exc:
            print(f"update failed: {exc}")
            return 1
        if result.get("up_to_date"):
            print(f"already on the latest release ({result['current']})")
            return 0
        if result.get("restarting"):
            print(f"installed {result['tag']} — restarting…")
        else:
            print(f"staged {result['tag']} at {result.get('staged_at')}")
        return 0

    try:
        info = updater.check_for_update(include_prerelease=args.prerelease)
    except updater.UpdateError as exc:
        print(f"could not check for updates: {exc}")
        return 1

    print(f"current:  {info['current']}  (mode: {info['mode']})")
    if not info["can_self_update"]:
        print(f"latest:   {info.get('latest', 'unknown')}")
        print(f"note:     {info.get('hint', '')}")
        return 0
    if info.get("latest"):
        print(f"latest:   {info['latest']}  (asset: {info.get('asset') or 'none'})")
    if not info.get("available"):
        print("up to date.")
        return 0
    print()
    print(info.get("notes", "")[:1200])
    print()
    print("run `ultron update --install` to download, verify and restart into it.")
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

    # Optional capabilities: report them all, never crash because one is absent.
    from .documents import find_unicode_font
    from .mcp.manager import MCPManager
    from .voice import TextToSpeech

    def _have(module: str) -> str:
        try:
            __import__(module)
            return "yes"
        except Exception:
            return "missing"

    print(f"documents: docx={_have('docx')} xlsx={_have('openpyxl')} pptx={_have('pptx')} pdf={_have('fpdf')}")
    font = find_unicode_font()
    print(f"           unicode font: {font.name if font else 'NOT FOUND — PDFs will transliterate'}")

    backends = TextToSpeech().available_backends()
    print(f"voice:     tts={', '.join(backends) if backends else 'none'}  stt={_have('faster_whisper')}")

    try:
        from . import system as _system

        snap = _system.snapshot()
        print(f"system:    cpu {snap.cpu_percent}% · memory {snap.memory.get('percent')}%")
        endpoints = _system.lan_endpoints(8765)
        print(f"lan:       {endpoints[0] if endpoints else 'no non-loopback address'}")
    except Exception as exc:  # psutil absent
        print(f"system:    unavailable ({type(exc).__name__})")

    mcp = MCPManager()
    servers = mcp.servers()
    active = [s["name"] for s in servers if s["enabled"]]
    print(f"mcp:       {len(servers)} configured, {len(active)} enabled"
          + (f" ({', '.join(active)})" if active else " — 'ultron mcp add --recipe filesystem'"))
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

    mcp = sub.add_parser("mcp", help="manage MCP servers")
    mcp_sub = mcp.add_subparsers(dest="mcp_command")
    mcp_sub.add_parser("list", help="configured servers")
    mcp_sub.add_parser("recipes", help="ready-made server recipes")
    mcp_sub.add_parser("tools", help="discover tools from enabled servers")
    add = mcp_sub.add_parser("add", help="add a server (recipe or command)")
    add.add_argument("--recipe", help="one of: " + ", ".join(__import__("ultron.mcp.recipes", fromlist=["RECIPES"]).RECIPES))
    add.add_argument("--name")
    add.add_argument("--command")
    add.add_argument("passthrough", nargs="*")
    for verb in ("enable", "disable"):
        toggle = mcp_sub.add_parser(verb)
        toggle.add_argument("name")
    mcp.set_defaults(func=cmd_mcp, mcp_command="list")

    speak = sub.add_parser("speak", help="synthesize speech (TTS)")
    speak.add_argument("text")
    speak.add_argument("--language", default="pl-PL")
    speak.add_argument("--backend")
    speak.add_argument("--play", action="store_true", help="also play it")
    speak.set_defaults(func=cmd_speak)

    system_p = sub.add_parser("system", help="machine snapshot, processes, network")
    system_sub = system_p.add_subparsers(dest="system_command")
    system_sub.add_parser("snapshot", help="CPU / memory / disks / battery")
    processes = system_sub.add_parser("processes", help="top processes")
    processes.add_argument("--limit", type=int, default=15)
    processes.add_argument("--sort", default="cpu", choices=["cpu", "memory"])
    system_sub.add_parser("network", help="interfaces and connectivity")
    kill = system_sub.add_parser("kill", help="terminate a process (guarded)")
    kill.add_argument("pid", type=int)
    kill.add_argument("--force", action="store_true")
    open_p = system_sub.add_parser("open", help="open a file or folder")
    open_p.add_argument("path")
    system_p.set_defaults(func=cmd_system, system_command="snapshot")

    routine = sub.add_parser("routine", help="scheduled habits")
    routine_sub = routine.add_subparsers(dest="routine_command")
    routine_add = routine_sub.add_parser("add")
    routine_add.add_argument("--name", required=True)
    routine_add.add_argument("--prompt", required=True)
    routine_add.add_argument("--schedule", default="daily", choices=["hourly", "daily", "weekly"])
    routine_sub.add_parser("list")
    for verb in ("remove", "disable"):
        routine_rm = routine_sub.add_parser(verb)
        routine_rm.add_argument("name")
    routine.set_defaults(func=cmd_routine, routine_command="list")

    patterns = sub.add_parser("patterns", help="skill suggestions from your own habits")
    patterns.add_argument("--min-occurrences", type=int, default=3)
    patterns.add_argument("--min-days", type=int, default=2)
    patterns.set_defaults(func=cmd_patterns)

    serve = sub.add_parser("serve", help="run the local HTTP/WebSocket API and phone PWA")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8765)
    serve.set_defaults(func=cmd_serve)

    install = sub.add_parser("install", help="add Ultron to the OS application list")
    install.add_argument("--remove", action="store_true", help="remove the shortcuts")
    install.set_defaults(func=cmd_install)

    update = sub.add_parser("update", help="check for, or install, a newer release")
    update.add_argument("--install", action="store_true", help="download, verify and swap in place")
    update.add_argument("--no-restart", action="store_true", help="stage the update without restarting")
    update.add_argument("--prerelease", action="store_true", help="consider pre-releases")
    update.set_defaults(func=cmd_update)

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


def _first_run_install_shortcut() -> None:
    """A downloaded .exe should never be a file you have to hunt for.

    Runs once, silently, and only for a frozen build (a source checkout should
    not litter the user's application list).
    """
    if not getattr(sys, "frozen", False):
        return
    try:
        from . import shortcut
        from .paths import ultron_home

        marker = ultron_home() / ".shortcut_installed"
        if marker.exists() or shortcut.shortcuts_installed():
            return
        result = shortcut.install_shortcuts()
        if result.get("ok") == "true":
            ultron_home().mkdir(parents=True, exist_ok=True)
            marker.write_text(result.get("path", ""), encoding="utf-8")
    except Exception:
        pass  # never block startup on a convenience feature


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _first_run_install_shortcut()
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
