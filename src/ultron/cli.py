"""Ultron command line: chat, forge, heal, skills, rea, audit, doctor.

The CLI is the guaranteed-to-work surface (no Qt). The desktop app wraps the
same objects.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __codename__, __version__, audit
# CLI commands construct everything through bootstrap.build_ultron; importing
# the pieces individually would duplicate the wiring (and drift from it).
from .config import Settings
from .llm import LLMClient, LLMError
from .paths import builtin_skills_dir, ultron_home, user_skills_dir
from .re.mcp_client import MCPClient, MCPError, REAUnavailable
from .re.playbook import InvestigationBrief, build_investigation_prompt
from .skills.crucible import Crucible
from . import plugins
from .plugins import PluginAwareRegistry
from .skills.registry import SkillRegistry

logger = logging.getLogger("ultron.cli")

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


def _has_display() -> bool:
    """Is there a screen for a window, regardless of whether we can type?

    A windowed PyInstaller build has ``sys.stdin`` set to ``None`` and a
    perfectly working desktop. Conflating the two is what made a downloaded
    ``.exe`` do nothing at all: the installer wizard and the error dialog were
    both skipped because nobody could type, so a build that could not start
    simply exited into a log file.
    """
    if os.name == "nt" or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _can_show_a_window() -> bool:
    """Whether opening a dialog is a way to *communicate*, not to hang.

    Under pytest a modal window waits for a click that never comes — that is
    the forty-minute CI hang, and it stays forbidden. Everywhere else the
    question is only whether a screen exists.
    """
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return _has_display()


def _interactive() -> bool:
    """Can we actually type at this process?

    A frozen windowed build has ``sys.stdin`` set to ``None``, not to a closed
    stream — so ``sys.stdin.isatty()`` is an AttributeError, and checking it
    crashed startup inside the error dialog it was meant to prevent. Treating
    "no stdin" as "not interactive" is the only correct reading: there is
    nobody there to answer.
    """
    if os.environ.get("ULTRON_NO_ONBOARDING") == "1":
        return False
    stream = sys.stdin
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError, OSError):
        return False


# ── commands ─────────────────────────────────────────────────────────────
def cmd_chat(args: argparse.Namespace) -> int:
    # Checked before booting: loading skills, memory and providers takes seconds,
    # and doing that only to discover there is no console is a slow failure.
    if not args.message and not _interactive():
        print("Brak konsoli do rozmowy. Użyj: ultron chat -m \"twoje pytanie\"")
        print("albo uruchom okno: ultron gui")
        return 2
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


def cmd_plugins(args: argparse.Namespace) -> int:
    """What is installed, and what is switched on."""
    from . import plugins

    action = args.action
    name = args.name

    if action in ("enable", "disable"):
        if not name:
            print("which plugin? give a name: ultron plugins disable weather")
            return 2
        result = plugins.set_enabled(name, action == "enable")
        if not result["ok"]:
            print(result["error"])
            return 1
        state = "on" if result["enabled"] else "off"
        print(f"{name}: {state}")
        return 0

    if action == "remove":
        if not name:
            print("which plugin? give a name: ultron plugins remove my_skill")
            return 2
        result = plugins.remove(name)
        if not result["ok"]:
            print(result["error"])
            return 1
        print(f"removed {name}")
        return 0

    data = plugins.summary()
    if action == "list" and args.off:
        data = {**data, "plugins": [p for p in data["plugins"] if not p["enabled"]]}
    if not data["plugins"]:
        print("no plugins")
        return 0
    for plugin in data["plugins"]:
        mark = " " if plugin["enabled"] else "-"
        kind = "built-in" if plugin["kind"] == "builtin" else "user"
        print(f"{mark} {plugin['name']:<28} v{plugin['version']:<8} {kind:<9} {plugin['description'][:60]}")
    print(f"\n{data['enabled']} on, {data['disabled']} off, {data['total']} total")
    return 0


def cmd_skills(args: argparse.Namespace) -> int:
    registry = SkillRegistry([builtin_skills_dir(), user_skills_dir()])
    registry.discover()
    if args.action == "remove":
        # Only user skills are removable: a bundled one would be back with the
        # next install, and pretending otherwise is a lie in the output.
        user_registry = SkillRegistry([user_skills_dir()])
        user_registry.discover()
        ok = user_registry.remove(args.name)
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


def cmd_routes(args: argparse.Namespace) -> int:
    """Show what is answered without a model — and prove it with a probe."""
    from .router import describe_rules, route

    print(BANNER)
    print("Zapytania, które Ultron obsługuje lokalnie, bez wywołania modelu.\n")
    for rule in describe_rules():
        print(f"  {rule['skill']:<16} {rule['rule']}")
    if args.try_:
        print()
        hit = route(args.try_)
        if hit:
            print(f"  „{args.try_}” -> {hit.skill} {hit.args}  (bez modelu)")
        else:
            print(f"  „{args.try_}” -> model (brak reguły)")
    return 0


def cmd_weather(args: argparse.Namespace) -> int:
    """Today's weather, without opening a browser and without a key."""
    from . import weather

    try:
        data = weather.forecast(args.place or None, days=args.days)
    except weather.WeatherError as exc:
        # A failure here is a sentence a person can act on, so it is printed as
        # one and the exit code carries the bad news.
        print(f"  {exc}")
        return 1
    current = data["current"]
    print(f"  {data['place']}: {current.get('temperature_c')}°C, {current.get('condition')}")
    print(f"  odczuwalna {current.get('feels_like_c')}°C · wiatr {current.get('wind_kmh')} km/h · wilgotność {current.get('humidity')}%")
    print(f"  {data['advice']}.")
    for day in data["days"][1:]:
        print(f"    {day['date']}  {day['low_c']}–{day['high_c']}°C  {day['condition']}  deszcz {day['rain_chance']}%")
    return 0


def cmd_calendar(args: argparse.Namespace) -> int:
    """Add, list or cancel — the three things a calendar is for."""
    from . import calendar_store as cal

    try:
        if args.add:
            title, _, when = args.add.partition("|")
            if not when:
                print("  podaj tytuł i czas rozdzielone pionową kreską, np. --add \"Dentysta|jutro 15:00\"")
                return 2
            added = cal.add(title.strip(), when.strip(), duration_min=args.duration)
            event = added["event"]
            print(f"  zapisane: {event['start']} — {event['title']} (id {event['id']})")
            print(f"  w kalendarzu jest {added['total']} wydarzeń")
            return 0
        if args.cancel:
            removed = cal.cancel(args.cancel)["removed"]
            print(f"  usunięte: {removed['start']} — {removed['title']}")
            return 0
        text = cal.agenda(days=args.days)
        print(text)
        return 0
    except cal.CalendarError as exc:
        print(f"  {exc}")
        return 1


def cmd_search(args: argparse.Namespace) -> int:
    """Look something up and print the answer with its source."""
    from . import web_search

    try:
        result = web_search.search(" ".join(args.query), language=args.language, mode=args.mode)
    except web_search.SearchError as exc:
        print(f"  {exc}")
        return 1
    print(web_search.answer_text(result))
    return 0


def cmd_briefing(args: argparse.Namespace) -> int:
    """One screen, assembled from this machine. No model required."""
    from . import briefing

    built = briefing.build()
    print(BANNER)
    if args.spoken:
        print(f"  {briefing.spoken(built)}\n")
    else:
        print(built.text())
        print()
    if not built.complete:
        failed = [s.title for s in built.sections if s.failed]
        print(f"  (niekompletny: {', '.join(failed)})")
    # A briefing with a failed source is a real answer with a hole in it, not a
    # crash — so the exit code stays 0 and the hole is named on screen.
    return 0


def cmd_gh(args: argparse.Namespace) -> int:
    """Plan a pull request merge, or list issues. Never merges by accident."""
    from . import github_api

    print(BANNER)
    client = github_api.Client(args.token or None)
    try:
        if args.action == "issues":
            items = client.issues(args.repo, state=args.state, limit=args.limit)
            if not items:
                print(f"  brak zgłoszeń ({args.state})")
            for item in items:
                labels = ", ".join(item["labels"])
                print(f"  #{item['number']:<5} {item['title'][:60]}" + (f"  [{labels}]" if labels else ""))
            return 0
        if args.action == "runs":
            runs = client.workflows(args.repo, limit=args.limit)
            for run in runs:
                print(f"  {run['status']:<10} {(run['conclusion'] or '-'):<10} {run['branch']:<20} {run['name']}")
            return 0
        if args.number is None:
            print("  podaj numer PR: ultron gh OWNER/REPO 42")
            return 2
        plan = client.plan_merge(args.repo, int(args.number))
    except github_api.RateLimited as exc:
        print(f"  {exc}")
        return 3
    except github_api.GitHubError as exc:
        print(f"  {exc}")
        return 2

    pr = plan["pr"]
    print(f"  #{pr['number']} {pr['title']}\n")
    checks = plan["checks"]
    print(f"  {checks['total']} testów: {len(checks['ok'])} ok, "
          f"{len(checks['pending'])} trwa, {len(checks['failed'])} padło")
    for name in checks["pending"]:
        print(f"    … {name}")
    for name in checks["failed"]:
        print(f"    ✗ {name}")
    print()
    print("  MERGE" if plan["would_merge"] else "  NIE MERGUJ")
    for blocker in plan["blockers"]:
        print(f"    {blocker}")
    for step in github_api.advise(plan):
        print(f"  → {step}")
    if args.merge:
        if not plan["would_merge"]:
            print("\n  --merge pominięty: plan mówi nie")
            return 1
        result = client.merge(args.repo, int(args.number), method=args.method)
        print(f"\n  zmergowano: {result['sha'][:8]}")
        return 0
    return 0 if plan["would_merge"] else 1


def cmd_docker(args: argparse.Namespace) -> int:
    """Read a Dockerfile or compose and name what will bite. Never runs docker."""
    from . import dockercheck

    print(BANNER)
    try:
        report = dockercheck.audit(args.path)
    except FileNotFoundError as exc:
        print(f"  {exc}")
        return 2

    if not report["files"]:
        print("  brak Dockerfile i compose w tym katalogu")
        return 0
    print(f"  {len(report['files'])} plik(ów): {', '.join(Path(f).name for f in report['files'])}\n")
    findings = report["findings"]
    if not findings:
        print("  brak ustaleń")
    for finding in findings:
        print(f"  [{finding['severity']:<7}] {finding['code']:<24} {finding['where']}")
        print(f"            {finding['message']}")
        if finding.get("fix") and args.verbose:
            print(f"            → {finding['fix']}")
    print()
    for step in report["advice"]:
        print(f"  → {step}")
    return 1 if any(f["severity"] == "error" for f in findings) else 0


def cmd_scaffold(args: argparse.Namespace) -> int:
    """Write a project, then run its own checks and say what they said."""
    from . import scaffold

    print(BANNER)
    try:
        report = scaffold.build(args.name, args.template, args.path,
                                run_tests=not args.no_test)
    except scaffold.ScaffoldError as exc:
        print(f"  {exc}")
        return 2

    print(f"  {report['name']} ({report['template']}) w {report['root']}\n")
    for path in report["files"]:
        print(f"    {path}")
    print()
    for check in report["checks"]:
        mark = "✓" if check["ok"] else "✗"
        detail = f"  {check['detail']}" if check["detail"] else ""
        print(f"  {mark} {check['name']}{detail}")
    print()
    for note in report["notes"]:
        print(f"  → {note}")
    if not report["verified"]:
        print("\n  Projekt zapisany, ale NIE przeszedł własnej weryfikacji — patrz ✗ wyżej.")
        return 1
    print("\n  Gotowe. Projekt przeszedł własne testy i audyty, zanim go dostałeś.")
    return 0


def cmd_db(args: argparse.Namespace) -> int:
    """Read a SQLite schema and name what will hurt later. Never migrates."""
    from . import dbcheck

    print(BANNER)
    try:
        report = dbcheck.check(args.path)
    except (FileNotFoundError, Exception) as exc:  # sqlite3 errors name the problem
        print(f"  {exc}")
        return 2

    schema = report["schema"]
    print(f"  {schema['count']} tabel, {sum(t['rows'] for t in schema['tables'])} wierszy\n")
    for table in schema["tables"]:
        print(f"  {table['name']:<20} {table['rows']:>7} wierszy  "
              f"{len(table['columns'])} kol., {len(table['indexes'])} indeksów")
    findings = report["findings"]
    print()
    if not findings:
        print("  brak ustaleń")
    for finding in findings:
        where = finding["table"] + ("." + finding["column"] if finding.get("column") else "")
        print(f"  [{finding['severity']:<7}] {finding['code']:<22} {where}")
        print(f"            {finding['message']}")
        if finding.get("fix") and args.verbose:
            print(f"            → {finding['fix']}")
    print()
    for step in report["advice"]:
        print(f"  → {step}")
    errors = [f for f in findings if f["severity"] == "error"]
    return 1 if errors else 0


def cmd_browse(args: argparse.Namespace) -> int:
    """Read a page as a form, plan a goal, and only send it if asked."""
    from . import browser

    print(BANNER)
    try:
        if not args.goal:
            state = browser.open_page(args.url)
            print(browser.describe(state))
            return 0
        values = {}
        for pair in args.set or []:
            key, _, value = pair.partition("=")
            values[key] = value
        result = browser.run(args.url, args.goal, values=values, send=args.send)
    except browser.BrowserError as exc:
        print(f"  {exc}")
        return 2

    for step in result["plan"]:
        detail = step.get("field") or step.get("button") or ""
        print(f"  {step['action']:<8} {detail:<16} {step.get('value', '')}")
    print()
    print(f"  {result['payload']['method']} {result['payload']['action']}")
    for key, value in result["payload"]["data"].items():
        shown = value if key != "password" else "***"
        print(f"    {key} = {shown}")
    if not args.send:
        print("\n  nic nie wysłano — dodaj --send, żeby wysłać")
    else:
        print(f"\n  odpowiedź: {result['response']['status']} {result['response']['url']}")
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    """Read a web page as text: main content, no navigation, robots respected."""
    from . import scraper

    print(BANNER)
    try:
        if args.depth is not None:
            pages = scraper.crawl(args.url, depth=args.depth, limit=args.limit, delay=args.delay)
        else:
            pages = [scraper.scrape(args.url, selector=args.selector,
                                    ignore_robots=args.ignore_robots)]
    except scraper.ScrapeError as exc:
        print(f"  {exc}")
        return 2

    for page in pages:
        print(f"  {page.status}  {page.url}  ({len(page.text)} znaków, {page.bytes_read} B)\n")
        print(page.text or "  (pusto)")
        print()
    return 0


def cmd_mock(args: argparse.Namespace) -> int:
    """Answer one request from a contract, or serve the whole thing."""
    import json

    from . import apimock

    try:
        routes = apimock.load_contract(args.contract)
    except apimock.ContractError as exc:
        print(f"  {exc}")
        return 2

    if args.serve:
        server = apimock.serve(routes, host=args.host, port=args.port,
                               seed=args.seed, delay_ms=args.delay)
        mock = server.mock
        print(BANNER)
        print(f"  {len(routes)} routes from {args.contract}")
        print(f"  http://{args.host}:{server.server_address[1]}/  (Ctrl+C to stop)")
        print("  catalogue: /_mock\n")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nstopping…")
        finally:
            server.server_close()
        unused = mock.unused()
        if unused:
            print(f"  never called: {', '.join(unused)}")
        return 0

    mock = apimock.MockAPI(routes, seed=args.seed)
    reply = mock.handle(args.method, args.path)
    print(BANNER)
    print(f"  {args.method} {args.path} → {reply.status}\n")
    print(json.dumps(reply.body, indent=2, ensure_ascii=False))
    for key, value in (reply.headers or {}).items():
        print(f"  {key}: {value}")
    return 0 if reply.status < 400 else 1


def cmd_meeting(args: argparse.Namespace) -> int:
    """Turn a transcript into decisions, tasks and open questions."""
    from . import meeting

    if args.path:
        record = meeting.from_file(args.path, title=args.title)
    else:
        import sys as _sys

        record = meeting.record(_sys.stdin.read(), title=args.title)

    print(BANNER)
    print(f"  {record.summary()}\n")
    body = record.as_text()
    if body:
        print(body)
        print()
    for step in meeting.advise(record):
        print(f"  → {step}")
    return 0


def cmd_git(args: argparse.Namespace) -> int:
    """Read the history: messages, sizes, and what was removed without a note."""
    from . import githistory

    if args.commit:
        history = githistory.check_commit(".", args.commit)
    else:
        history = githistory.read_history(".", count=args.count, rev_range=args.range or "")

    print(BANNER)
    print(f"  {history.summary()}\n")
    for note in history.notes:
        where = f"{note.sha[:8]}  " if note.sha else ""
        print(f"  [{note.severity}] {where}{note.rule}")
        print(f"     {note.message}")
    if history.notes:
        print()
        for step in githistory.advise(history):
            print(f"  → {step}")
    return 0 if not any(n.severity == "error" for n in history.notes) else 1


def cmd_perf(args: argparse.Namespace) -> int:
    """Measure a piece of this program. Offline, and it changes nothing."""
    from . import perf
    from . import router

    print(BANNER)
    text = args.message or "co zajmuje dysk"
    print(f'  mierzę: router.route("{text}")\n')

    profile = perf.profile_callable(router.route, text, top=args.top)
    print(f"  {profile.summary()}\n")
    for hot in profile.hotspots[: args.top]:
        print(f"    {hot.function:32s} {hot.own_time:8.5f}s  x{hot.calls}")
    print()

    if args.scaling:
        def many(n: int) -> None:
            for _ in range(n):
                router.route(text)

        result = perf.scaling(many, 200, 800, repeat=2)
        print(f"  {result.summary()}\n")

    memory = perf.memory_of(router.route, text)
    print(f"  pamięć: {memory.summary()}\n")
    for step in perf.advise(profile):
        print(f"  → {step}")
    return 0


def cmd_triage(args: argparse.Namespace) -> int:
    """Run the tests, then say what broke and why — grouped by cause."""
    import subprocess
    import sys as _sys

    from . import triage

    command = args.command or f"{_sys.executable} -m pytest -q"
    print(BANNER)
    print(f"  $ {command}\n")
    first = subprocess.run(command, shell=True, capture_output=True, text=True)
    report = triage.parse(first.stdout + first.stderr, first.returncode)
    if args.rerun and report.failures:
        # One rerun is the cheapest way to tell "broken" from "flaky", and the
        # two need completely different work.
        second = subprocess.run(command, shell=True, capture_output=True, text=True)
        report = triage.merge_first_and_second(
            triage.parse(first.stdout + first.stderr, first.returncode),
            triage.parse(second.stdout + second.stderr, second.returncode),
        )

    print(f"  {report.summary()}\n")
    for cause, failures in report.by_cause().items():
        print(f"  {cause} ({len(failures)})")
        for failure in failures[:5]:
            print(f"    • {failure.test}")
            if failure.detail:
                print(f"      {failure.detail}")
        if len(failures) > 5:
            print(f"    … i {len(failures) - 5} więcej")
        print()
    if report.flaky:
        print(f"  niestabilne ({len(report.flaky)}): {', '.join(report.flaky[:5])}\n")
    for step in triage.advise(report):
        print(f"  → {step}")
    return 0 if not report.failures and not report.flaky else 1


def cmd_review(args: argparse.Namespace) -> int:
    """Review code the way a careful reader does: point at lines, name the risk."""
    from . import codereview

    review = codereview.review_paths([args.path])
    if args.diff:
        change = codereview.review_change(args.path)
        review.findings.extend(change.findings)
        review.skipped.extend(change.skipped)

    print(BANNER)
    print(f"  {review.summary()}\n")
    for finding in review.sorted_findings():
        marker = {"error": "!!", "warning": "! ", "note": "· "}[finding.severity]
        where = f"{finding.path}:{finding.line}" if finding.line else finding.path
        print(f"  {marker} {where}")
        print(f"     {finding.message}")
        if finding.excerpt:
            print(f"     > {finding.excerpt}")
    if review.skipped:
        print(f"\n  pominięte: {', '.join(review.skipped[:5])}")
    # Errors fail the run so this can gate a commit; warnings and notes do not,
    # because a review that blocks on taste gets disabled within a week.
    return 1 if review.errors else 0


def cmd_secrets(args: argparse.Namespace) -> int:
    """Look for leaked credentials. Read-only, offline, and it never prints them."""
    from . import secretscan

    report = secretscan.scan(args.path, max_files=args.max_files)
    print(BANNER)
    print(f"  {report.summary()}\n")
    for finding in report.findings:
        marker = {"confirmed": "!!", "fixture": "test ", "suspected": "?  "}[finding.confidence]
        print(f"  {marker} {finding.path}:{finding.line}  {finding.kind}  {finding.excerpt}")
    if report.findings:
        print()
        for step in secretscan.advise(report):
            print(f"  {step}")
    if args.path != ".":
        print(f"\n  zeskanowane: {report.root}")
    # Exit code carries the verdict, so this can gate a commit or a CI job.
    return 1 if report.critical else 0


def cmd_pair(args: argparse.Namespace) -> int:
    """Pair this device with another so each can hand work to the other."""
    from . import companion

    trust = companion.TrustStore()
    action = "connect" if args.connect is not None else ("devices" if args.devices else ("remove" if args.remove else "show"))
    print(BANNER)
    if action == "devices":
        peers = trust.peers()
        print(f"this device: {trust.device_name()}  ({trust.device_id()})")
        if not peers:
            print("no paired devices yet — run `ultron pair` on one and `ultron pair --connect <code>` on the other")
            return 0
        for peer in peers:
            print(f"  ● {peer.name:<20} {peer.kind:<8} {peer.address or '—':<16} {peer.device_id}")
        return 0
    if action == "remove":
        ids = args.ids or [p.device_id for p in trust.peers()]
        removed = [i for i in ids if trust.remove(i)]
        print(f"removed {len(removed)} device(s).")
        return 0
    if action == "connect":
        if not args.code:
            print("podaj kod z drugiego urządzenia: ultron pair --connect 123456")
            return 1
        found = companion.listen_for_peers(timeout=args.wait)
        if not found:
            print("no device announcing itself on this network; check that both are on the same Wi-Fi")
            return 1
        target = found[0]
        import httpx

        secret = os.environ.get("ULTRON_PAIR_SECRET") or __import__("secrets").token_urlsafe(24)
        payload = {
            "code": args.code,
            "secret": secret,
            "device": {
                "id": trust.device_id(),
                "name": trust.device_name(),
                "kind": "phone" if os.environ.get("ANDROID_ROOT") else "desktop",
                "address": args.address or "",
                "port": companion.DEFAULT_PORT,
            },
        }
        try:
            response = httpx.post(f"http://{target['address']}:{target.get('port', companion.DEFAULT_PORT)}/api/pair",
                                  json=payload, timeout=10)
        except Exception as exc:
            print(f"could not reach {target.get('name')}: {exc}")
            return 1
        data = response.json()
        if not data.get("ok"):
            print(f"{target.get('name')} refused: {data.get('error')}")
            return 1
        peer = data["peer"]
        trust.add(companion.Peer(
            device_id=peer["device_id"], name=peer["name"], kind=peer["kind"],
            address=target["address"], port=peer["port"], secret_hash=companion._hash_secret(secret),
            paired_at=__import__("time").time(),
        ))
        print(f"paired with {peer['name']} at {target['address']}. Tasks can now go both ways.")
        return 0

    # default: show a code for the other device to type
    server = companion.CompanionServer(lambda task, ctx: {"error": "not started in this mode"})
    session = server.start_pairing()
    print(f"Kod parowania: {session['code']}   (ważny {session['expires_in']} s)")
    print(f"To urządzenie to {trust.device_name()} ({trust.device_id()}).")
    print("Na drugim urządzeniu: ultron pair --connect <kod>")
    print("Jeśli drugie urządzenie ma być sterowane, uruchom też: ultron serve")
    deadline = __import__("time").time() + args.wait
    while __import__("time").time() < deadline:
        if trust.peers():
            for peer in trust.peers():
                print(f"  ● paired: {peer.name} ({peer.kind})")
            return 0
        __import__("time").sleep(1)
    print("Czas minął — kod wygasł. Uruchom `ultron pair` jeszcze raz.")
    return 0


def cmd_permissions(args: argparse.Namespace) -> int:
    """Show, grant, revoke, or re-run the single consent screen."""
    from . import permissions as perms

    store = perms.store()
    action = args.action
    if action == "onboard":
        return _run_onboarding(store)
    if action == "grant":
        for pid in args.ids:
            store.grant(pid)
        print("granted:", ", ".join(store.granted()))
        return 0
    if action == "revoke":
        for pid in args.ids:
            store.revoke(pid)
        print("revoked:", ", ".join(store.revoked()))
        return 0
    summary = store.summary()
    print(BANNER)
    print(f"setup done: {'yes' if summary['asked'] else 'no — run `ultron permissions onboard`'}")
    print(f"home:       {ultron_home()}")
    print()
    for row in summary["catalog"]:
        mark = {"granted": "●", "revoked": "○", "pending": "·"}[row["state"]]
        print(f"  {mark} {row['id']:<14} {row['risk']:<6} {row['title_pl']}")
    print()
    print("● granted   ○ refused   · never asked")
    return 0


def _run_onboarding(store) -> int:
    """The one screen that means never being asked again."""
    from . import permissions as perms

    print(BANNER)
    print("Zanim zaczniemy — jedno okno zgód i koniec pytań.")
    print("Ultron potrzebuje dostępu do kilku rzeczy. Zaznaczone są potrzebne")
    print("od razu; resztę możesz włączyć teraz albo później w Ustawieniach.")
    print("Każdą zgodę można cofnąć komendą `ultron permissions revoke <id>`.\n")
    chosen = [p.id for p in perms.CATALOG if p.id in perms.PRESELECTED]
    for index, item in enumerate(perms.CATALOG, 1):
        flag = "x" if item.id in chosen else " "
        print(f"  [{flag}] {index:>2}. {item.title_pl}  ({item.risk})")
    print("\nWpisz 'wszystko', żeby włączyć wszystkie, numerki (np. 3 7),")
    print("albo Enter, żeby zostawić wybór domyślny i zacząć.")
    try:
        answer = input("> ").strip().lower()
    except EOFError:
        answer = ""
    if answer in ("wszystko", "all", "a"):
        chosen = [p.id for p in perms.CATALOG]
    elif answer:
        index_map = {str(i): item.id for i, item in enumerate(perms.CATALOG, 1)}
        picked = {part for part in answer.replace(",", " ").split() if part.isdigit()}
        chosen = sorted({chosen_set for chosen_set in chosen} | {index_map[p] for p in picked if p in index_map})
    result = store.apply(chosen)
    print(f"\nZapisano: {len(result['granted'])} włączonych, {len(result['revoked'])} wyłączonych.")
    print("To ustawienie obowiązuje już na stałe — Ultron nie będzie pytał ponownie.")
    print("Podgląd: ultron permissions   |   zmiana: ultron permissions grant <id>")
    return 0


def cmd_draw(args: argparse.Namespace) -> int:
    """Make a picture from a description, and say where it went."""
    from . import images
    from .config import Settings

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        print("Opisz, co narysować: ultron draw \"kot astronom\"")
        return 2
    result = images.generate(
        prompt,
        settings=Settings.load(),
        path=args.out,
        size=args.size,
    )
    if not result.ok:
        # The reason, not a status code. `generate` already names the fix when
        # nothing is configured, and names each provider's failure when some are.
        print(f"Nie udało się: {result.error}")
        return 1
    print(f"Zapisane: {result.path}")
    print(f"  {result.provider} / {result.model}, {result.size}, {result.seconds:.1f} s")
    return 0


def cmd_see(args: argparse.Namespace) -> int:
    """One screenshot, one question, one answer."""
    from . import vision
    from .config import Settings
    from .llm import LLMClient
    from .permissions import PermissionDenied

    settings = Settings.load()
    llm = LLMClient(settings)
    try:
        result = vision.describe(args.question, llm, language=getattr(settings, "language", "pl"))
    except PermissionDenied as exc:
        print(str(exc))
        return 1
    except vision.VisionUnavailable as exc:
        print(f"nie mogę zrobić zrzutu ekranu: {exc}")
        return 1
    if not result.get("ok"):
        print(f"błąd: {result.get('error')}")
        return 1
    print(result["answer"])
    return 0


def cmd_camera(args: argparse.Namespace) -> int:
    """One photo from the webcam, one question, one answer."""
    from . import camera
    from .config import Settings
    from .llm import LLMClient
    from .permissions import PermissionDenied

    settings = Settings.load()
    llm = LLMClient(settings)
    try:
        frame = camera.capture()
    except PermissionDenied as exc:
        print(str(exc))
        return 1
    except camera.CameraUnavailable as exc:
        print(f"nie mogę zrobić zdjęcia: {exc}")
        return 1
    if args.save:
        print(f"zdjęcie: {camera.save_frame(frame)}")
    result = camera.describe(args.question, llm, language=getattr(settings, "language", "pl"), frame=frame)
    if not result.get("ok"):
        print(f"błąd: {result.get('error')}")
        return 1
    print(result["answer"])
    return 0


def cmd_attention(args: argparse.Namespace) -> int:
    """What Ultron would say unprompted — and proof it knows when to stay quiet."""
    from . import system, watcher as watcher_module

    state = watcher_module.state_from_snapshot(system.snapshot())
    watcher = watcher_module.Watcher()

    if args.watch:
        import time as _time

        print("Obserwuję. Powiem tylko wtedy, gdy coś utrzyma się przez kilka odczytów.")
        print("Ctrl+C przerywa.\n")
        try:
            while True:
                for observation in watcher.observe(state):
                    print(f"  ⚠ {observation.message}")
                    if observation.action:
                        print(f"    → {observation.action}")
                _time.sleep(args.interval)
                state = watcher_module.state_from_snapshot(system.snapshot())
        except KeyboardInterrupt:
            print("\nKoniec.")
        return 0

    observations = []
    for _ in range(3):
        observations.extend(watcher.observe(state))

    print("Stan:")
    for key, value in state.items():
        if isinstance(value, float):
            print(f"  {key:22} {value:6.1f}")
        elif value is not None:
            print(f"  {key:22} {value}")

    print("\nReguły:")
    for rule in watcher.status()["rules"]:
        armed = "gotowa" if rule["confirmations"] <= 1 else f"po {rule['confirmations']} odczytach"
        print(f"  · {rule['name']:16} {armed:18} cooldown {int(rule['cooldown_s'])}s  {rule['description']}")

    if observations:
        print("\nPowiedziałbym:")
        for observation in observations:
            print(f"  ⚠ {observation.message}")
    else:
        print("\nNic do powiedzenia — i to jest poprawne zachowanie.")
    return 0


def cmd_brain(args: argparse.Namespace) -> int:
    """What local model would answer, and what to do if none can."""
    from . import local_brain

    report = local_brain.status()
    verdict = report["verdict"]

    if args.json:
        import json as _json

        print(_json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if verdict == "ready" else 1

    if verdict == "ready":
        chosen = report["chosen"]
        print(f"Lokalny model gotowy: {chosen['best']}")
        print(f"  runtime: {chosen['name']}  ({chosen['base_url']})")
        print(f"  dostępne: {', '.join(chosen['models'][:8])}")
        print("\nUltron użyje go automatycznie. Klucz API nie jest potrzebny.")
        return 0

    print("Brak lokalnego modelu.")
    print(f"  {report['advice']}")
    print("\nSprawdzone runtime'y:")
    for runtime in report["runtimes"]:
        mark = "✓" if runtime["reachable"] else "·"
        detail = f"{len(runtime['models'])} modeli" if runtime["reachable"] else runtime["error"][:60]
        print(f"  {mark} {runtime['name']:<9} {runtime['base_url']:<28} {detail}")
    return 1


def cmd_watch(args: argparse.Namespace) -> int:
    """Watch the screen and report changes as they happen.

    Deliberately quiet: prints one line per genuine change, plus the model's
    note when --describe is on. A still screen prints nothing at all, which is
    the whole point — otherwise this is a very expensive way to say "nothing".
    """
    import time

    from . import vision
    from .config import Settings
    from .llm import LLMClient
    from .permissions import PermissionDenied

    settings = Settings.load()
    llm = LLMClient(settings) if args.describe else None
    stream = vision.ScreenStream(interval_s=args.interval, describe=bool(args.describe), question=args.question, llm=llm)
    deadline = time.time() + args.for_seconds if args.for_seconds else None
    print(f"Obserwuję ekran co {stream.interval_s:g}s. Zmiany poniżej progu są pomijane.")
    if deadline:
        print(f"Zakończę po {args.for_seconds:g}s. Ctrl+C przerywa wcześniej.")
    try:
        while True:
            if deadline and time.time() >= deadline:
                break
            event = stream.tick()
            if event and event.get("type") == "frame":
                stamp = time.strftime("%H:%M:%S")
                print(f"[{stamp}] zmiana {event['changed'] * 100:.0f}%  ({event['changes']}/{event['frames']} klatek)")
                if event.get("note"):
                    print(f"          {event['note']}")
                if args.save:
                    from .paths import ultron_home

                    target = ultron_home() / "captures" / f"watch-{int(time.time())}.jpg"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    header, _, payload = event["image"].partition(",")
                    import base64

                    target.write_bytes(base64.b64decode(payload))
                    print(f"          zapisane: {target}")
            elif event and event.get("type") == "unavailable":
                print(f"nie mogę patrzeć: {event['error']}")
                return 1
            time.sleep(stream.interval_s)
    except KeyboardInterrupt:
        print()
    except PermissionDenied as exc:
        print(str(exc))
        return 1
    stats = stream.stats()
    print(f"Koniec: {stats['changes']} zmian na {stats['frames']} klatek, {stats['skipped']} pominiętych.")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    """Everything a fresh install needs, in one command."""
    from . import permissions as perms

    print(BANNER)
    print("Konfiguracja wstępna. Najpierw uprawnienia — potem sprawdzenie stanu.\n")
    if perms.store().asked:
        print("Uprawnienia są już ustawione (ultron permissions, żeby zmienić).\n")
    else:
        _run_onboarding(perms.store())
        print()
    return cmd_doctor(args)


def cmd_space(args: argparse.Namespace) -> int:
    """What is filling the disk. Prints; never removes, never offers to.

    A report is the part that makes deletion safe; the deletion itself is a
    separate, reversible command.
    """
    from . import space as space_mod

    if args.files:
        files = space_mod.biggest_files(args.path, limit=args.limit)
        if not files:
            print("nothing found", file=sys.stderr)
            return 1
        for f in files:
            print(f"{f['size_gb']:>7.2f} GB  {f['path']}")
        return 0

    report = space_mod.scan(args.path)
    if report.total_gb:
        print(f"disk: {report.free_gb:.1f} GB free of {report.total_gb:.1f} GB")
    print(f"looked at {report.entries_scanned} entries in {report.elapsed_s:.1f}s"
          + ("" if report.complete else f" (partial: {report.stop_reason})"))
    if not report.entries:
        print("no folders to report", file=sys.stderr)
        return 1
    for entry in report.entries[: args.limit]:
        print(f"{entry.size_gb:>8.2f} GB  {str(entry.files):>7} files  {entry.path}")
        if entry.kind != "user":
            print(f"{'':>8}      {entry.kind}")
    return 0


def cmd_desk(args: argparse.Namespace) -> int:
    """Save or put back the desktop. A restore prints a plan unless --apply."""
    from . import deskstate

    action = args.desk_action
    if action == "save":
        snap = deskstate.snapshot(args.name, notes=args.notes or "")
        print(f"saved '{snap.name}' — {snap.summary()}")
        return 0
    if action == "list":
        print(deskstate.summary())
        return 0
    if action == "forget":
        if not deskstate.forget(args.name):
            print(f"no snapshot called '{args.name}'", file=sys.stderr)
            return 1
        print(f"forgotten '{args.name}'")
        return 0
    # restore
    plan, log = deskstate.restore(args.name, apply=args.apply)
    if plan.snapshot and not deskstate.load(args.name):
        print(f"no snapshot called '{args.name}'", file=sys.stderr)
        return 1
    if args.apply:
        print(plan.describe())
        print()
        for line in log:
            print(f"  {line}")
    else:
        print(plan.describe())
        if plan.runnable:
            print()
            print("Nothing has been started. Add --apply to do it.")
    return 0


def cmd_document(args: argparse.Namespace) -> int:
    """Read the text out of a document, or say why it cannot be read."""
    from . import doctext

    if args.doc_action == "summary":
        result = doctext.summary(args.path)
    else:
        result = doctext.extract(args.path)

    print(result.describe())
    if result.error:
        return 1
    for note in result.notes:
        print(f"  note: {note}")
    if args.doc_action == "read" and result.text:
        print()
        print(result.text)
    return 0


def cmd_whoami(args: argparse.Namespace) -> int:
    """What the assistant knows about you — and what it has promised not to guess."""
    from . import owner as owner_module

    owner = owner_module.load()

    if args.whoami_action == "set":
        if not args.key:
            print("whoami set needs a field: " + ", ".join(owner_module.FIELDS))
            return 2
        if args.key not in owner_module.FIELDS:
            print(f"whoami: unknown field {args.key!r}. Known: {', '.join(owner_module.FIELDS)}")
            return 2
        owner.tell(args.key, " ".join(args.value or []))
        owner_module.save(owner)
        print(f"remembered: {args.key} = {owner.get(args.key) or '(cleared)'}")
        return 0

    if args.whoami_action == "forget":
        removed = owner.forget(args.key)
        owner_module.save(owner)
        if removed:
            print("forgotten: " + ", ".join(removed))
        else:
            print("nothing to forget")
        return 0

    if owner.is_empty():
        print("I do not know anything about you yet, and I will not guess.")
        for key, purpose in owner_module.FIELDS.items():
            print(f"  {key:10} {purpose}")
        print("\nTell me with: ultron whoami set name '...'")
        return 0

    print(owner.describe())
    for key, value in owner.fields.items():
        if value.value:
            print(f"  {key:10} {value.value}   [{value.source}]")
    unknown = [k for k, f in owner.fields.items() if not f.value]
    if unknown:
        print(f"  not said:  {', '.join(unknown)}")
    print("\nThis block, and only this block, goes into the prompt. `ultron whoami forget` clears it.")
    return 0


def cmd_clipboard(args: argparse.Namespace) -> int:
    """What is on the clipboard — and, with --watch, when it becomes askable."""
    from . import clipboard_watch

    try:
        from .permissions import require

        require("clipboard")
    except Exception as exc:
        print(f"clipboard: {exc}")
        print("Run `ultron permissions` to grant it. Nothing was read.")
        return 1

    from .skills.builtin.clipboard.skill import _read as read_clipboard

    if not args.watch:
        text = read_clipboard() or ""
        if not text.strip():
            print("clipboard: empty")
            return 0
        kind = clipboard_watch.classify(text)
        line = clipboard_watch._excerpt(text, limit=200)
        print(f"clipboard: {len(text)} characters, looks like {kind}")
        print(f"  {line}")
        print("Add --watch to be told when you copy something worth asking about.")
        return 0

    import time as _time

    print("Watching the clipboard. Ctrl+C stops it.")
    for reason in clipboard_watch.reasons_to_decline():
        print(f"  · {reason}")
    watcher = clipboard_watch.Watcher()
    print()
    try:
        while True:
            notice = watcher.observe(read_clipboard())
            if notice is not None:
                print(f"  ⚠ {notice.describe()}")
                print("    → ultron chat 'wyjaśnij, co skopiowałem'")
            _time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped. Nothing was written to disk.")
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    """How much memory is free, and optionally what releasing some of it did."""
    from . import memory_release, system

    if not args.release:
        mem = system.snapshot().memory
        total = float(mem.get("total_mb") or 0)
        available = float(mem.get("available_mb") or 0)
        percent = mem.get("percent")
        print(f"memory: {available:.0f} MB free of {total:.0f} MB"
              + (f" ({percent:.0f}% used)" if isinstance(percent, (int, float)) else ""))
        print("Add --release to trim what can be trimmed, and measure the difference.")
        return 0

    result = memory_release.release()
    print(memory_release.summary(result))
    return 0


def cmd_network(args: argparse.Namespace) -> int:
    """Who is on this network — and, with --watch, what changed since last time."""
    from . import netsentinel, netwatch

    report = netwatch.report(probe_ports=args.probe)
    print(netwatch.summary(report))

    # getattr with defaults: this function is called by tests and by the agent
    # with a hand-built namespace, and a new flag must not be a breaking change
    # for callers that predate it.
    if getattr(args, "watch", False):
        comparison = netsentinel.scan_and_compare(report)
        print(f"\n  {comparison.summary()}\n")
        for change in comparison.changes:
            print(f"  • {change.sentence()}")
        if comparison.changes:
            print()
        for step in netsentinel.advise(comparison):
            print(f"  → {step}")
    elif getattr(args, "forget", False):
        removed = netsentinel.forget_baseline()
        print("  zapomniany obraz sieci" if removed else "  nie było czego zapomnieć")
    return 0


def cmd_hardware(args: argparse.Namespace) -> int:
    """Volume, brightness and mute — the CLI face of :mod:`ultron.hardware`.

    The module has had these on three platforms since it was written and only
    the agent could reach them. Someone at a terminal should not have to open a
    chat window to turn the sound down.
    """
    from . import hardware

    action = getattr(args, "hardware_action", "volume")
    if action == "mute":
        result = hardware.toggle_mute()
        # Same contract as the other two: 0 means it happened. A script that
        # checks the exit code must not be told a mute succeeded on a machine
        # with no mixer.
        if result.get("ok"):
            print(result.get("muted", True))
            return 0
        print(result.get("error") or result, file=sys.stderr)
        return 1

    read = hardware.get_volume if action == "volume" else hardware.get_brightness
    write = hardware.set_volume if action == "volume" else hardware.set_brightness
    percent = getattr(args, "percent", None)

    result = read() if percent is None else write(percent)
    if result.get("ok"):
        print(f"{result.get('percent')}%")
        return 0
    # Never print False and leave the user guessing why: a machine with no
    # mixer or no backlight has a reason, and it is worth reading.
    print(result.get("error") or result, file=sys.stderr)
    return 1


def _gui_window_probe() -> List[str]:
    """Lines describing whether Qt can actually open a window *here*.

    The import alone cannot answer that: a frozen build can import PyQt6 and
    still die at "could not find or load the Qt platform plugin" — which the
    user experiences as clicking the app and seeing nothing at all. Skipped
    under pytest (a QApplication here would race the GUI suite) and on a
    machine with no display to draw on.
    """
    import os

    if os.environ.get("PYTEST_CURRENT_TEST"):
        return []
    if os.name != "nt" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return ["gui:       okno: pominięte (brak ekranu w tej sesji)"]
    try:
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(["ultron-doctor"])
        return [f"gui:       okno: działa (platforma Qt: {app.platformName()})"]
    except Exception as exc:
        return [
            f"gui:       okno: OSTRZEŻENIE — okno mogłoby nie wystartować: {type(exc).__name__}: {str(exc)[:120]}",
            "           to jest dokładnie przypadek „klikam i nic nie ma”; log: ultron logs --reveal",
        ]


def cmd_probe_tk(args: argparse.Namespace) -> int:
    """Create and destroy a real Tk window; exit 0 when the toolkit works.

    A hidden command so `doctor` can ask the question in a child process and
    kill it if it wedges: `import tkinter` passing proves nothing about Tk()
    surviving, and a wizard hanging inside Tk() is exactly the silent failure
    this exists to name.
    """
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        print("tk-window-ok")
        return 0
    except Exception as exc:
        # No traceback may escape: a windowed build's crash reporter writes
        # uncaught exceptions to the log, and the release smoke insists the
        # log is clean. A failed probe is a verdict, not a crash.
        print(f"tk-window-failed: {type(exc).__name__}: {str(exc)[:100]}")
        return 2


def _tk_wizard_probe() -> List[str]:
    """Whether the wizard can really open a window here — asked, not assumed.

    `import tkinter` passing proves nothing: a frozen build on a real machine
    showed alive processes with no window at all, wedged inside Tk(). The
    question is asked in a child process so a wedge can be killed and named
    instead of taking the doctor down with it.
    """
    import os
    import subprocess

    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ["gui:       kreator (tkinter): pominięte w teście"]
    launcher = (
        [sys.executable, "probe-tk"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "ultron", "probe-tk"]
    )
    try:
        result = subprocess.run(
            launcher,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return [
            "gui:       kreator (tkinter): WIESZA SIĘ — Tk() nie odpowiada",
            "           to jest dokładnie przypadek „klikam i nic nie ma”",
        ]
    except Exception as exc:
        return [f"gui:       kreator (tkinter): BRAK — {type(exc).__name__}: {str(exc)[:80]}"]
    if result.returncode == 0 and "tk-window-ok" in (result.stdout or ""):
        return ["gui:       kreator (tkinter): OK — okno daje się utworzyć"]
    detail = ((result.stderr or result.stdout) or "").strip()[:120]
    return [f"gui:       kreator (tkinter): BRAK — {detail}"]


def cmd_doctor(args: argparse.Namespace) -> int:
    settings = Settings.load()
    print(BANNER)
    # Which version this is, first. A bug report that starts with "it crashes on
    # start" cannot be answered until that is known, and a fixed bug in an old
    # release is the most common answer.
    from . import __version__

    frozen = " (gotowa aplikacja)" if getattr(sys, "frozen", False) else " (ze źródeł)"
    print(f"version:   {__version__}{frozen}")
    print(f"home:      {ultron_home()}")
    print(f"skills:    {user_skills_dir()}")
    print(f"autonomy:  {settings.autonomy}")
    print(f"providers: {', '.join(settings.available_providers()) or 'NONE'}")
    from . import local_brain

    brain = local_brain.status()
    chosen = brain.get("chosen")
    if chosen:
        print(f"local:     {chosen['best']} via {chosen['name']} ({chosen['base_url']})")
    else:
        print(f"local:     none ({brain['verdict']})")
        if brain.get("advice"):
            print(f"           {brain['advice']}")
    if not settings.available_providers() and not chosen:
        print("  ⚠  add an API key to .env (see .env.example), or install a local model")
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

    # What the plan detector looks for, so "why did it plan that?" has an answer
    # that does not require reading the source.
    from . import complexity

    groups = complexity.describe()
    print("planning:  "
          + " ".join(f"{name}={len(items)}" for name, items in groups)
          + f" threshold={complexity.PLAN_THRESHOLD}")
    registry = PluginAwareRegistry([builtin_skills_dir(), user_skills_dir()])
    registry.discover()
    summary = plugins.summary()
    forged = summary["user"]
    switched_off = summary["disabled"]
    print(
        f"skills:    {len(registry.list())} available ({len(registry.list()) - forged} built-in, {forged} forged)"
        + (f", {switched_off} switched off" if switched_off else "")
    )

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

    # The window, checked as two questions. `import PyQt6` succeeding while
    # QtWidgets fails is a real state — a Linux box without libxkbcommon — and
    # it looks identical to "no GUI at all" from outside: the app starts and
    # nothing appears. `ultron doctor` is the first thing a stuck user runs,
    # so it is the place that has to tell the difference.
    #
    # QtCore first, because a missing *package* and a missing *system library*
    # need different fixes and the two are indistinguishable from the inside
    # of a failed QtWidgets import.
    # The wizard first: it is the thing a stuck user most needs to work.
    for line in _tk_wizard_probe():
        print(line)
    try:
        import PyQt6.QtCore  # noqa: F401
    except Exception:
        print("gui:       NO — PyQt6 nie jest w tym buildzie")
        if getattr(sys, "frozen", False):
            print("           pobierz najnowszy instalator; ten build nie ma okna aplikacji")
        else:
            print("           zainstaluj: pip install 'ultron[gui]'")
    else:
        try:
            import PyQt6.QtWidgets  # noqa: F401

            print("gui:       yes (PyQt6.QtWidgets imports)")
            for line in _gui_window_probe():
                print(line)
        except Exception as exc:
            print(f"gui:       NO — PyQt6 jest, ale okna nie da się otworzyć: {type(exc).__name__}: {str(exc)[:100]}")
            if isinstance(exc, ImportError) and "libxkbcommon" in str(exc):
                print("           brakuje biblioteki systemowej: apt install libxkbcommon-x11-0")
            print("           do tego czasu działa wersja przeglądarkowa: ultron serve")

    # Hardware: probed, not assumed. A desktop with no backlight should say so
    # here rather than when someone asks the agent to dim the screen. Wrapped,
    # because `doctor` exists to survive a broken machine — a probe that throws
    # must appear in the report, not end it. `hardware` guards its own
    # subprocesses, but probing a missing mixer path is exactly the kind of
    # thing that can still raise on a platform nobody tested.
    try:
        from . import hardware

        caps = hardware.capabilities()
    except Exception as exc:
        print(f"hardware:  unknown ({type(exc).__name__}: {str(exc)[:80]})")
        caps = {}
    else:
        parts = []
        for name in ("volume", "brightness"):
            entry = caps.get(name, {})
            parts.append(f"{name}={'yes' if entry.get('available') else 'no'}")
        print(f"hardware:  {' '.join(parts)}")
        for name in ("volume", "brightness"):
            entry = caps.get(name, {})
            if not entry.get("available") and entry.get("reason"):
                print(f"           {name}: {entry['reason'][:110]}")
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

    # The three newest readers, each answering one cheap question. A module
    # that imports fine but blows up the first time it looks at the machine is
    # the failure this line exists to catch, and it costs a few milliseconds.
    from . import deskstate, netwatch, space as _space

    try:
        disk = _space.scan(None, max_entries=2_000, budget_s=1.0)
        net = netwatch.report()
        print(f"sentinels: disk={len(disk.entries)} folder(s) · "
              f"network={len(net.neighbours)} device(s) · "
              f"deskstates={len(deskstate.stored())}")
    except Exception as exc:
        print(f"sentinels: unavailable ({type(exc).__name__}: {exc})")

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

    plug = sub.add_parser("plugins", help="list plugins (skills) and switch them on or off")
    plug.add_argument("action", nargs="?", default="list",
                      choices=["list", "enable", "disable", "remove"])
    plug.add_argument("name", nargs="?")
    plug.add_argument("--off", action="store_true", help="list only the ones switched off")
    plug.set_defaults(func=cmd_plugins)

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

    sp = sub.add_parser("space", help="what is filling the disk (read-only)")
    sp.add_argument("path", nargs="?", help="drive or folder; defaults to the disk root")
    sp.add_argument("--files", action="store_true", help="list the largest individual files")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(func=cmd_space)

    np = sub.add_parser("network", help="who is on this network (read-only)")
    np.add_argument("--probe", action="store_true",
                    help="also check which management ports answer (sends traffic)")
    np.add_argument("--watch", action="store_true",
                    help="compare with the last scan and report what changed")
    np.add_argument("--forget", action="store_true",
                    help="drop the remembered network and start over")
    np.set_defaults(func=cmd_network)

    mp = sub.add_parser("memory", help="free memory, or report how much is free")
    mp.add_argument("--release", action="store_true",
                    help="trim working sets and measure the difference")
    mp.set_defaults(func=cmd_memory)

    dp2 = sub.add_parser("document", help="read the text out of a PDF, .docx, .xlsx or .pptx")
    dp2.add_argument("doc_action", choices=["read", "summary"], nargs="?", default="read")
    dp2.add_argument("path", nargs="?", default="")
    dp2.set_defaults(func=cmd_document)

    wp = sub.add_parser("whoami", help="what the assistant knows about you, and what it will not guess")
    wp.add_argument("whoami_action", choices=["show", "set", "forget"], nargs="?", default="show")
    wp.add_argument("key", nargs="?", default=None)
    wp.add_argument("value", nargs="*")
    wp.set_defaults(func=cmd_whoami)

    cp = sub.add_parser("clipboard", help="what is on the clipboard, or watch it")
    cp.add_argument("--watch", action="store_true",
                    help="notice when you copy a traceback, JSON, SQL or code")
    cp.add_argument("--interval", type=float, default=1.5,
                    help="seconds between polls in --watch mode (default: 1.5)")
    cp.set_defaults(func=cmd_clipboard)

    dp = sub.add_parser("desk", help="save or restore the desktop (restore is a plan first)")
    dp.add_argument("desk_action", choices=["save", "restore", "list", "forget"], nargs="?", default="list")
    dp.add_argument("name", nargs="?", default="default")
    dp.add_argument("--notes", help="why this snapshot exists")
    dp.add_argument("--apply", action="store_true",
                    help="actually start the programs; without it, only the plan is printed")
    dp.set_defaults(func=cmd_desk)

    vol = sub.add_parser("volume", help="read or set the output volume")
    vol.add_argument("percent", nargs="?", type=float, help="0-100; omit to read the current level")
    vol.set_defaults(func=cmd_hardware, hardware_action="volume")
    bright = sub.add_parser("brightness", help="read or set the screen brightness")
    bright.add_argument("percent", nargs="?", type=float, help="0-100; omit to read the current level")
    bright.set_defaults(func=cmd_hardware, hardware_action="brightness")
    mute = sub.add_parser("mute", help="toggle the output mute")
    mute.set_defaults(func=cmd_hardware, hardware_action="mute")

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

    perms = sub.add_parser("permissions", help="show or change what Ultron is allowed to touch")
    perms.add_argument("action", nargs="?", default="list", choices=["list", "onboard", "grant", "revoke"])
    perms.add_argument("ids", nargs="*", help="permission ids, e.g. files.write")
    perms.set_defaults(func=cmd_permissions)

    attention = sub.add_parser("attention", help="what Ultron would say unprompted, and why it stays quiet")
    attention.add_argument("--watch", action="store_true", help="keep watching instead of a single report")
    attention.add_argument("--interval", type=float, default=30.0, help="seconds between readings when watching")
    attention.set_defaults(func=cmd_attention)

    brain = sub.add_parser("brain", help="which local model will answer, and how to get one")
    brain.add_argument("--json", action="store_true", help="machine-readable report")
    brain.set_defaults(func=cmd_brain)

    watch = sub.add_parser("watch", help="report screen changes as they happen (no model unless --describe)")
    watch.add_argument("--interval", type=float, default=1.0, help="seconds between polls (default 1.0)")
    watch.add_argument("--for", dest="for_seconds", type=float, default=30.0, help="stop after N seconds, 0 = forever")
    watch.add_argument("--describe", action="store_true", help="also ask the model what changed (costs tokens)")
    watch.add_argument("--question", default="Co istotnego się zmieniło?", help="what to ask when describing")
    watch.add_argument("--save", action="store_true", help="write each reported frame to ~/.ultron/captures")
    watch.set_defaults(func=cmd_watch)

    cam = sub.add_parser("camera", help="one photo from the webcam and an answer about it")
    cam.add_argument("question", nargs="?", default="Co jest na tym zdjęciu?")
    cam.add_argument("--save", action="store_true", help="keep the JPEG and print its path")
    cam.set_defaults(func=cmd_camera)

    draw = sub.add_parser("draw", help="generate an image from a description")
    draw.add_argument("prompt", nargs="+", help="what the picture shows")
    draw.add_argument("--out", help="where to write it (default: the artifacts folder)")
    draw.add_argument("--size", default="1024x1024", help="e.g. 1024x1024 or 1536x1024")
    draw.set_defaults(func=cmd_draw)

    see = sub.add_parser("see", help="look at the screen and answer a question about it")
    see.add_argument("question", nargs="?", default="Co jest na ekranie?")
    see.set_defaults(func=cmd_see)

    init = sub.add_parser("init", help="first-run setup: permissions and a health check")
    init.set_defaults(func=cmd_init)

    routes = sub.add_parser("routes", help="what is answered locally, without a model")
    routes.add_argument("--try", dest="try_", default="", metavar="TEXT", help="show how one sentence would be routed")
    routes.set_defaults(func=cmd_routes)

    weather_parser = sub.add_parser("weather", help="today's weather and a short forecast (no API key)")
    weather_parser.add_argument("place", nargs="?", default="", help="city; the remembered one if omitted")
    weather_parser.add_argument("--days", type=int, default=3, help="1-7 days of outlook (default 3)")
    weather_parser.set_defaults(func=cmd_weather)

    cal_parser = sub.add_parser("calendar", help="local calendar in a plain JSON file")
    cal_parser.add_argument("--add", default="", metavar="TITLE|WHEN", help='e.g. --add "Dentysta|jutro 15:00"')
    cal_parser.add_argument("--cancel", default="", metavar="ID", help="remove one event by id")
    cal_parser.add_argument("--days", type=int, default=7, help="how far ahead to list (default 7)")
    cal_parser.add_argument("--duration", type=int, default=60, help="minutes, for --add (default 60)")
    cal_parser.set_defaults(func=cmd_calendar)

    search_parser = sub.add_parser("search", help="look something up and print the source with the answer")
    search_parser.add_argument("query", nargs="+", help="what to look up")
    search_parser.add_argument("--mode", default="auto", choices=["auto", "wiki", "facts"])
    search_parser.add_argument("--language", default="pl", help="Wikipedia language (default pl)")
    search_parser.set_defaults(func=cmd_search)

    briefing_parser = sub.add_parser("briefing", help="today at a glance, assembled locally")
    briefing_parser.add_argument("--spoken", action="store_true", help="the shorter form, for reading aloud")
    briefing_parser.set_defaults(func=cmd_briefing)

    gh_parser = sub.add_parser("gh", help="plan a pull request merge, list issues or runs")
    gh_parser.add_argument("repo", help="OWNER/REPO")
    gh_parser.add_argument("number", nargs="?", type=int, default=None, help="pull request number")
    gh_parser.add_argument("--action", choices=("plan", "issues", "runs"), default="plan")
    gh_parser.add_argument("--state", default="open", help="issue state")
    gh_parser.add_argument("--limit", type=int, default=20)
    gh_parser.add_argument("--merge", action="store_true", help="merge if the plan allows it")
    gh_parser.add_argument("--method", choices=("merge", "squash", "rebase"), default="merge")
    gh_parser.add_argument("--token", default="", help="defaults to GITHUB_TOKEN / GH_TOKEN")
    gh_parser.set_defaults(func=cmd_gh)

    docker_parser = sub.add_parser("docker", help="review a Dockerfile and compose without running docker")
    docker_parser.add_argument("path", nargs="?", default=".")
    docker_parser.add_argument("--verbose", action="store_true", help="show the fix for each finding")
    docker_parser.set_defaults(func=cmd_docker)

    scaffold_parser = sub.add_parser("scaffold", help="write a project that passes its own checks")
    scaffold_parser.add_argument("name", help="project name; becomes a module name")
    scaffold_parser.add_argument("--template", default="api", choices=["api", "static"])
    scaffold_parser.add_argument("--path", default=".", help="where to write it")
    scaffold_parser.add_argument("--no-test", action="store_true", help="skip running the generated tests")
    scaffold_parser.set_defaults(func=cmd_scaffold)

    db_parser = sub.add_parser("db", help="read a SQLite schema and name what will hurt later")
    db_parser.add_argument("path")
    db_parser.add_argument("--verbose", action="store_true", help="show the fix for each finding")
    db_parser.set_defaults(func=cmd_db)

    browse_parser = sub.add_parser("browse", help="read a page as a form and fill it")
    browse_parser.add_argument("url")
    browse_parser.add_argument("--goal", default="", help="what to do: 'log in', 'search for X'")
    browse_parser.add_argument("--set", action="append", metavar="FIELD=VALUE", help="a field value")
    browse_parser.add_argument("--send", action="store_true", help="actually submit the form")
    browse_parser.set_defaults(func=cmd_browse)

    read_parser = sub.add_parser("read", help="read a web page as text, navigation removed")
    read_parser.add_argument("url")
    read_parser.add_argument("--selector", default="", help="read only this part (tag, .class, #id)")
    read_parser.add_argument("--depth", type=int, default=None, help="follow links this many levels")
    read_parser.add_argument("--limit", type=int, default=10, help="max pages when crawling")
    read_parser.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    read_parser.add_argument("--ignore-robots", action="store_true", help="for a page you own")
    read_parser.set_defaults(func=cmd_read)

    mock_parser = sub.add_parser("mock", help="answer from an API contract (OpenAPI or a path map)")
    mock_parser.add_argument("contract", help="the JSON contract")
    mock_parser.add_argument("method", nargs="?", default="GET", help="HTTP method for a one-shot request")
    mock_parser.add_argument("path", nargs="?", default="/", help="the path to answer")
    mock_parser.add_argument("--serve", action="store_true", help="serve every route instead of one request")
    mock_parser.add_argument("--host", default="127.0.0.1", help="bind address (loopback by default)")
    mock_parser.add_argument("--port", type=int, default=8787)
    mock_parser.add_argument("--seed", type=int, default=0)
    mock_parser.add_argument("--delay", type=int, default=0, help="milliseconds per response")
    mock_parser.set_defaults(func=cmd_mock)

    meeting_parser = sub.add_parser("meeting", help="turn a transcript into decisions, tasks and questions")
    meeting_parser.add_argument("path", nargs="?", default="", help="transcript file (omit to read stdin)")
    meeting_parser.add_argument("--title", default="", help="what to call the meeting")
    meeting_parser.set_defaults(func=cmd_meeting)

    git_parser = sub.add_parser("git", help="read the history: messages, size, lost work")
    git_parser.add_argument("--count", type=int, default=20, help="how many commits")
    git_parser.add_argument("--range", default="", help="a git revision range, e.g. main..HEAD")
    git_parser.add_argument("--commit", default="", help="check one commit, e.g. HEAD")
    git_parser.set_defaults(func=cmd_git)

    perf_parser = sub.add_parser("perf", help="measure: hotspots, memory, and how it scales")
    perf_parser.add_argument("message", nargs="?", default="co zajmuje dysk", help="sentence to route, as the workload")
    perf_parser.add_argument("--top", type=int, default=8, help="how many hotspots to show")
    perf_parser.add_argument("--scaling", action="store_true", help="also measure how it grows with the workload")
    perf_parser.set_defaults(func=cmd_perf)

    triage_parser = sub.add_parser("triage", help="run the tests and diagnose what broke, by cause")
    triage_parser.add_argument("--command", default="", help="test command (default: this interpreter's pytest -q)")
    triage_parser.add_argument("--rerun", action="store_true", help="run twice and mark what is flaky, not fixed")
    triage_parser.set_defaults(func=cmd_triage)

    review_parser = sub.add_parser("review", help="review code: structural mistakes and risky diffs")
    review_parser.add_argument("path", nargs="?", default=".", help="file or folder (default: here)")
    review_parser.add_argument("--diff", action="store_true", help="also review the change against HEAD")
    review_parser.set_defaults(func=cmd_review)

    secrets_parser = sub.add_parser("secrets", help="scan for leaked credentials (read-only, offline)")
    secrets_parser.add_argument("path", nargs="?", default=".", help="folder to scan (default: here)")
    secrets_parser.add_argument("--max-files", type=int, default=4000, help="stop after N files")
    secrets_parser.set_defaults(func=cmd_secrets)

    pair = sub.add_parser("pair", help="pair this device with a phone or computer")
    pair.add_argument("--connect", nargs="?", const="", metavar="CODE", help="join using the code shown on the other device")
    pair.add_argument("--devices", action="store_true", help="list paired devices")
    pair.add_argument("--remove", action="store_true", help="forget paired devices")
    pair.add_argument("ids", nargs="*", help="device ids for --remove")
    pair.add_argument("--wait", type=int, default=120, help="seconds to wait for the other side")
    pair.add_argument("--address", default="", help="advertise this address to the peer")
    pair.set_defaults(func=cmd_pair, action="show")

    doctor = sub.add_parser("doctor", help="check configuration and connectivity")
    doctor.set_defaults(func=cmd_doctor)

    setup = sub.add_parser("setup", help="move this build into a folder and add a Start Menu entry")
    setup.add_argument("target", nargs="?", default=None, help="folder to install into (default: ask)")
    setup.add_argument("--no-shortcut", action="store_true", help="do not create a Start Menu / desktop entry")
    setup.set_defaults(func=cmd_setup)

    uninstall = sub.add_parser("uninstall", help="remove shortcuts and the installed files, keep your data")
    uninstall.add_argument("--keep-files", action="store_true", help="only remove the shortcuts")
    uninstall.add_argument("--quiet", action="store_true", help="no dialog or chatter; for Settings → Installed apps")
    uninstall.set_defaults(func=cmd_uninstall)

    probe = sub.add_parser("probe-tk", help="internal: check that a Tk window can open")
    probe.set_defaults(func=cmd_probe_tk)

    reinstall = sub.add_parser(
        "reinstall",
        help="remove every previous Ultron, then install this build cleanly",
    )
    reinstall.add_argument("target", nargs="?", default=None, help="folder to install into (default: the standard one)")
    reinstall.add_argument("--no-shortcut", action="store_true", help="do not create a Start Menu / desktop entry")
    reinstall.add_argument("--keep-data", action="store_true", help="accepted and ignored: data is always kept")
    reinstall.set_defaults(func=cmd_reinstall)

    gui = sub.add_parser("gui", help="launch the desktop app")
    gui.set_defaults(func=lambda args: _launch_gui())

    return parser


def cmd_setup(args: argparse.Namespace) -> int:
    """Install this build, either to a named folder or through the wizard."""
    from . import installer

    if not installer.is_frozen():
        print("Instalacja dotyczy pobranej aplikacji (.exe). Ze źródeł użyj: pip install -e .")
        print("Chcesz zacząć od czystej instalacji? Pobierz najnowszy Ultron-Setup.exe")
        print("z https://github.com/rejson59/ultron/releases i uruchom go bez argumentów.")
        return 2
    if args.target:
        try:
            result = installer.install(
                Path(args.target).expanduser(),
                create_shortcuts=not args.no_shortcut,
                report=lambda line: print(f"  {line}"),
            )
        except Exception as exc:
            print(f"Instalacja nie udała się: {exc}")
            return 1
        print(f"Gotowe: {result['path']}")
        return 0
    from .install_wizard import run_wizard

    return run_wizard()


def cmd_uninstall(args: argparse.Namespace) -> int:
    from . import installer

    result = installer.uninstall(remove_files=not args.keep_files)
    lines = [f"Usunięto skrótów: {result['shortcuts']}"]
    if result["files"]:
        lines.append("Pliki aplikacji usunięte. Twoje dane w ~/.ultron zostały nietknięte.")
    elif result.get("blocked_by_running_copy"):
        if result.get("self_clean"):
            # Uninstalling from Settings runs the very exe being removed; the
            # folder finishes going away the moment this process exits. Saying
            # "run uninstall again" here would be a riddle — the scheduled rd
            # is the answer.
            lines.append("Odinstalowanie zakończone.")
            lines.append("Folder programu zostanie usunięty po zamknięciu tej aplikacji.")
        else:
            lines.append("Pliki zostały, bo Ultron działa właśnie z tego folderu — Windows nie pozwoli")
            lines.append("usunąć uruchomionego pliku. Zamknij program i wpisz:")
            lines.append("    ultron uninstall")
    elif result.get("kept_data") and not args.keep_files:
        lines.append("Nie znalazłem folderu instalacji (może był już usunięty).")
    if args.keep_files:
        lines.append("Pliki aplikacji zostają (--keep-files).")
    for line in lines:
        print(line)
    # Settings → Uninstall launches a windowed exe with no console: without
    # this the person who just uninstalled sees nothing at all — the exact
    # silence this whole round exists to end.
    if not args.quiet:
        from . import dialogs

        dialogs.announce("\n".join(lines) + "\n\nTwoje dane (pamięć, klucze, uprawnienia) zostają w ~/.ultron.")
    return 0


def cmd_reinstall(args: argparse.Namespace) -> int:
    """Remove every old copy and install this build from scratch.

    The command exists because "it does not start" has one useful answer that
    does not require reading a log: start from a known-clean folder. It names
    what it removed rather than reporting a bare success, and it never touches
    memory, keys or permissions.
    """
    from . import installer

    if not installer.is_frozen():
        print("Reinstalacja dotyczy pobranej aplikacji (.exe). Ze źródeł użyj: pip install -e \".[all]\" --force-reinstall")
        return 2

    target = Path(args.target).expanduser() if args.target else installer.default_install_dir()
    print(f"Czyszczę stare instalacje i instaluję od nowa do: {target}")
    print("Twoje dane (pamięć, klucze, uprawnienia) nie są ruszane.")
    print("")
    try:
        result = installer.reinstall(
            target,
            create_shortcuts=not args.no_shortcut,
            report=lambda line: print(f"  {line}"),
        )
    except Exception as exc:
        print(f"Reinstalacja nie udała się: {exc}")
        return 1

    cleanup = result.get("cleanup") or {}
    removed = cleanup.get("removed") if isinstance(cleanup, dict) else []
    if removed:
        print(f"Usunięto starych instalacji: {len(removed)}")
    else:
        print("Nie znalazłem żadnej starej instalacji do usunięcia.")
    print(f"Gotowe: {result['path']}")
    return 0


def _launch_gui() -> int:
    try:
        from .gui.app import run
    except ImportError as exc:
        print(f"PyQt6 is not installed ({exc}). Install with: pip install 'ultron[gui]'")
        return 1
    return run()


def _first_run_onboarding(args: argparse.Namespace) -> None:
    """Ask about permissions exactly once, on the first real run.

    Skipped for non-interactive shells and for the commands that manage the
    question itself, so nothing recurses and scripts never block on input.
    """
    if not _interactive():
        return
    if getattr(args, "command", "") in ("permissions", "install", "uninstall", "update", "help", None):
        return
    from . import permissions as perms

    if perms.store().asked:
        return
    _run_onboarding(perms.store())


def _migrate_data_out_of_the_install() -> None:
    """Say out loud when user data had to be rescued from an install folder.

    The move itself lives in ``paths``. It is reported here because a migration
    a user cannot see is indistinguishable from data loss: the app starts,
    everything is there, and nobody knows a copy was left behind in a folder
    that an uninstall might still remove.
    """
    from . import paths

    message = paths.migrate_data_out_of_the_install_folder()
    if message:
        print(message)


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
    argv = list(sys.argv[1:] if argv is None else argv)

    # A downloaded, double-clicked .exe is an installer first. Handle that before
    # argparse so an unknown argument cannot turn the very first run into a
    # usage error in a window that immediately closes.
    if not argv and _offer_install():
        return 0

    parser = build_parser()
    args = parser.parse_args(argv)

    # First-run conveniences must never be able to stop the app from starting.
    # They are niceties: a shortcut in the Start Menu and a one-time permissions
    # question. A user who cannot launch Ultron at all because a nicety raised is
    # a total failure of the product, so each is contained individually — the
    # same mistake in a helper must not take the whole launch down again.
    for step in (
        _first_run_install_shortcut,
        _migrate_data_out_of_the_install,
        lambda: _first_run_onboarding(args),
    ):
        try:
            step()
        except Exception:
            logger.debug("first-run step failed; continuing to launch", exc_info=True)

    if not getattr(args, "func", None):
        return _launch_gui_or_help(parser)
    return args.func(args)


def _offer_install() -> bool:
    """True when an install wizard was shown (and this process should stop)."""
    try:
        from . import installer, install_wizard

        if not installer.is_frozen() or installer.is_installed():
            return False
        if os.environ.get("ULTRON_SKIP_INSTALL") == "1":
            return False
        # A wizard is a window with buttons, so the question is whether a window
        # can be shown — not whether we can type. Asking `_interactive()` here
        # was the bug behind a downloaded .exe doing nothing at all: a windowed
        # build has sys.stdin == None, so this returned False, the wizard never
        # appeared, and the app exited silently into its log.
        if not _can_show_a_window():
            return False
    except Exception:
        return False
    try:
        # The wizard's Tk() can wedge: a real machine showed three alive
        # processes and no window at all. A window that never arrives must
        # not freeze the launch — wait for it, speak up when it does not
        # come, and continue into the GUI, which is another toolkit and may
        # well work.
        wizard_error: list = []

        def _wizard() -> None:
            try:
                install_wizard.run_wizard()
            except Exception as exc:  # surfaced below, in the frame with the dialog
                wizard_error.append(exc)

        install_wizard.WINDOW_UP.clear()
        wizard_thread = threading.Thread(target=_wizard, daemon=True)
        wizard_thread.start()
        deadline = time.monotonic() + install_wizard.WIZARD_WINDOW_TIMEOUT_S
        while (
            not install_wizard.WINDOW_UP.is_set()
            and wizard_thread.is_alive()
            and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        if wizard_error:
            raise wizard_error[0]
        if install_wizard.WINDOW_UP.is_set():
            wizard_thread.join()
            return True
        message = (
            "Kreator instalacji nie otworzył okna.\n\n"
            "Uruchamiam główne okno aplikacji. Jeśli ono też się nie pokaże, "
            "wpisz w terminalu:\n    Ultron-Setup.exe doctor\ni wyślij mi wynik."
        )
        try:
            from .dialogs import show_error

            show_error(message)
        except Exception:
            pass
        logger.warning(
            "kreator: okno nie stanęło w %.0f s — idę dalej do GUI",
            install_wizard.WIZARD_WINDOW_TIMEOUT_S,
        )
        return False
    except Exception as exc:  # never let the installer take the app down
        message = (
            f"Kreator instalacji nie wystartował: {exc}\n\n"
            "Uruchom ręcznie: ultron install C:\\Programy\\Ultron"
        )
        # A windowed build has no console: printing here is the same as doing
        # nothing. The dialog chain guarantees the user sees why the setup
        # they clicked produced no window — tkinter, then the OS message box.
        try:
            from .dialogs import show_error

            show_error(message)
        except Exception:
            pass  # the dialog chain is a nicety; the print below still runs
        print(message)
        return False
    return True


def _launch_gui_or_help(parser: argparse.ArgumentParser) -> int:
    from . import install_wizard

    try:
        from .gui.app import run

        return int(run() or 0)
    except ImportError as exc:
        # A windowed build has no console, so printing help looked exactly like
        # a crash: a window appears, nothing happens, everything closes.
        #
        # Two different failures land here and the fix differs, so the user is
        # asked instead of told: PyQt6 absent from the build, or present with a
        # missing platform library. Both used to end in a silent exit.
        mode = install_wizard.choose_start_mode()
        if mode == "browser":
            return _start_browser_ui()
        if mode == "reinstall":
            return cmd_reinstall(argparse.Namespace(target=None, no_shortcut=False, keep_data=True))
        if mode == "gui":
            # The dialog only offers this when PyQt6 imports, so the first
            # attempt failed for another reason. Say so rather than looping.
            message = f"Nie udało się otworzyć okna aplikacji:\n\n{exc}"
        else:
            message = (
                "Ultron nie ma części graficznej (PyQt6) w tym buildzie.\n\n"
                "Uruchom go w przeglądarce:  ultron serve\n"
                "a potem otwórz adres, który wypisze.\n\n"
                f"Szczegóły: {exc}"
            )
        if not _show_message("Ultron", message):
            parser.print_help()
        return 1


def _start_browser_ui() -> int:
    """Start the local server that serves the phone UI and say where to look.

    The build without PyQt6 is not a broken build: the same agent, memory and
    skills answer over HTTP. Starting that instead of exiting is the difference
    between "it does nothing" and a working program.
    """
    import webbrowser

    port = int(os.environ.get("ULTRON_PORT", "8765"))
    url = f"http://127.0.0.1:{port}/"
    try:
        print(f"Ultron uruchamia się w przeglądarce: {url}")
        print("Zamknij to okno (albo Ctrl+C), żeby go zatrzymać.")
        if _can_show_a_window():
            try:
                webbrowser.open(url)
            except Exception:
                pass
        # The same path `ultron serve` takes, so there is one implementation of
        # "serve the UI" rather than two that drift apart.
        return cmd_serve(argparse.Namespace(host="0.0.0.0", port=port))
    except Exception as exc:
        message = (
            "Nie udało się uruchomić wersji przeglądarkowej.\n\n"
            f"Szczegóły: {exc}\n\n"
            "W terminalu:  ultron serve --port 8765"
        )
        _show_message("Ultron", message)
        return 1


def _show_message(title: str, text: str) -> bool:
    """Show a dialog if there is a screen. Returns False when it had to give up.

    Never under pytest: a message box is a modal window, and in an automated
    run it waits for a click that can never come. That is how a CI job sat on
    its Test step for forty minutes — the dialog's own frame was the last line
    in the log. Having no stdin is *not* the same thing: a windowed build has
    none and a working desktop, and that conflation is why a build without the
    GUI appeared to do nothing instead of saying so.
    """
    if not _can_show_a_window():
        try:
            print(text)
        except Exception:
            pass
        return False
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showinfo(title, text)
        root.destroy()
        return True
    except Exception:
        try:
            print(text)
        except Exception:
            pass
        return False


if __name__ == "__main__":
    sys.exit(main())
