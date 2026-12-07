"""Local HTTP + WebSocket API — the phone (and PWA) talk to the desktop this way.

Design constraints, and why:

* **Bind on 0.0.0.0** so a device on the same Wi-Fi can reach it, but
  **authentication is mandatory for any non-loopback peer**. A shared token is
  generated on first run and stored in ``$ULTRON_HOME/api_token``; requests
  without it from another machine are rejected before they can touch the agent.
* **No framework.** ``http.server`` + threaded handler keeps the dependency
  surface at zero, which matters for PyInstaller builds.
* **Streaming over WebSocket.** LLM replies arrive token-by-token; a phone
  should feel alive instead of waiting 8 seconds for a paragraph.
* The same object graph as the CLI/GUI (``bootstrap.build_ultron``), so a
  skill forged on the phone is instantly available on the desktop.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from . import __version__, audit
from .bootstrap import Ultron, build_ultron
from .mcp.manager import MCPManager
from .paths import ensure_state_dirs, ultron_home
from .permissions import PermissionDenied
from .watcher import Watcher as AttentionWatcher

logger = logging.getLogger("ultron.api")


def local_brain_status() -> Dict[str, Any]:
    """Which local runtimes are up. Each probe is a TCP connect with a timeout."""
    from . import local_brain

    return local_brain.status()


def attention_preview() -> Dict[str, Any]:
    """What the watcher would say right now, without saying it.

    A fresh Watcher, deliberately: cooldowns are the watcher's memory, and a
    preview must not consume them or checking would silence what is checked.
    """
    from . import system, watcher as watcher_module

    state = watcher_module.state_from_snapshot(system.snapshot())
    preview = watcher_module.Watcher()
    observations: list = []
    for _ in range(3):  # enough confirmations for any default rule
        observations.extend(preview.observe(state))
    return {"state": state, "would_say": [o.to_dict() for o in observations]}

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_BODY = 2 * 1024 * 1024


def token_path() -> Path:
    return ultron_home() / "api_token"


def load_or_create_token() -> str:
    path = token_path()
    if path.is_file():
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    ensure_state_dirs()
    token = secrets.token_urlsafe(24)
    path.write_text(token, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


class UltronService:
    """The shared object graph plus concurrency guards for HTTP workers."""

    def __init__(self, ultron: Optional[Ultron] = None, settings=None):
        self.ultron = ultron or build_ultron(settings)
        self.mcp = MCPManager()
        self.ultron.agent.mcp = self.mcp
        self.token = load_or_create_token()
        # One watcher for the process: its cooldowns are its memory, so a fresh
        # instance per request could never stay quiet.
        self.watcher = AttentionWatcher()
        self._turn_lock = threading.Lock()
        self.started_at = time.time()
        self._history: list[Dict[str, str]] = []
        # How many times each tool has run since this server started. The scale
        # on the dashboard draws these directly: no invented activity, and a
        # tool that has never run is visibly a tool that has never run.
        self._tool_calls: Dict[str, int] = {}
        # A routine that is stored and listed but never executed is a promise the
        # UI cannot keep; the status endpoint has been reporting `due` routines
        # that nothing would ever run.
        self.scheduler = self._build_scheduler()

    def _build_scheduler(self):
        try:
            from . import sensorium
            from .scheduler import Scheduler, default_runner

            service = self

            def presence():
                # Unknown is not present. A turn into an empty room spends tokens
                # and can act on yesterday's context.
                return sensorium.presence().active

            def runner(routine):
                with service._turn_lock:
                    return default_runner(service.ultron.agent)(routine)

            return Scheduler(store=None, runner=runner, presence=presence)
        except Exception:
            logger.debug("scheduler could not be built; routines will not run", exc_info=True)
            return None

    # ── helpers ─────────────────────────────────────────────────────────
    def status(self) -> Dict[str, Any]:
        registry = self.ultron.registry
        return {
            "version": __version__,
            "uptime_s": round(time.time() - self.started_at),
            "providers": self.ultron.settings.available_providers(),
            "autonomy": self.ultron.settings.autonomy,
            "skills": [
                {"name": s.manifest.name, "version": s.manifest.version, "description": s.manifest.description}
                for s in registry.list()
            ],
            "patches": len(self.ultron.healer.history(200)),
            "memory": self.ultron.memory.stats(),
            "mcp": self.mcp.servers(),
            "attention": self.watcher.status()["spoken"][-5:],
            # None when the platform cannot say: a status endpoint must not
            # claim the user is present when that was never established.
            "presence": self._presence(),
            "routines": self.scheduler.status() if self.scheduler is not None else {"running": False},
            # The tool names, so the dashboard's scale draws real tools instead
            # of a decorative row of bars. Sorted and complete: a bar that is
            # missing would be a tool the interface quietly forgot it had.
            "tools": self._tool_names(),
            "tool_calls": dict(self._tool_calls),
        }

    def _tool_names(self) -> List[str]:
        return self.ultron.agent.tool_names()

    @staticmethod
    def _presence() -> Dict[str, Any]:
        try:
            from . import sensorium

            return sensorium.presence().to_dict()
        except Exception:
            return {"active": None, "idle_s": None, "hour": None, "source": "unknown"}

    def _count_tools(self, events: Any) -> None:
        """Tally the tools a turn actually used, from the events it emitted.

        Counting from the event stream rather than instrumenting the dispatcher
        keeps the count honest: it is the same list the user sees, so the scale
        cannot show activity that the conversation does not.
        """
        for event in events or []:
            if not isinstance(event, dict) or event.get("kind") != "tool":
                continue
            name = str(event.get("tool") or "")
            if name:
                self._tool_calls[name] = self._tool_calls.get(name, 0) + 1

    def chat(self, message: str) -> Dict[str, Any]:
        with self._turn_lock:
            turn = self.ultron.agent.chat(message, self._history)
            self._count_tools(turn.events)
            self._history.append({"role": "user", "content": message})
            self._history.append({"role": "assistant", "content": turn.text})
            self._history = self._history[-40:]
            audit.record("api.chat", chars=len(message))
            return {"text": turn.text, "events": turn.events, "elapsed_s": round(turn.elapsed_s, 2)}

    def stream(self, message: str, send) -> None:
        """Stream a plain conversational reply as WebSocket text frames."""
        send(json.dumps({"type": "start"}))
        try:
            system = self.ultron.memory.build_context(message)
            messages = [{"role": "system", "content": system}] if system else []
            messages += self._history[-10:]
            messages.append({"role": "user", "content": message})
            chunks = []
            for delta in self.ultron.llm.chat_stream(messages):
                chunks.append(delta)
                send(json.dumps({"type": "delta", "text": delta}, ensure_ascii=False))
            text = "".join(chunks)
            self._history.append({"role": "user", "content": message})
            self._history.append({"role": "assistant", "content": text})
            self._history = self._history[-40:]
            self.ultron.memory.record_event("chat", message[:120])
            send(json.dumps({"type": "done", "text": text}, ensure_ascii=False))
        except Exception as exc:
            send(json.dumps({"type": "error", "error": str(exc)[:300]}, ensure_ascii=False))

    # ── vision over the socket ──────────────────────────────────────────
    def see(self, question: str, send) -> None:
        """Answer a question about the screen, streaming the sentence as it arrives.

        The answer streams in chunks so the user sees text immediately instead of
        waiting for a whole paragraph; the frame itself is sent first so the UI can
        show what the model is looking at.
        """
        from . import vision

        send(json.dumps({"type": "see_start"}, ensure_ascii=False))
        try:
            frame = vision.capture()
        except vision.VisionUnavailable as exc:
            return send(json.dumps({"type": "error", "error": str(exc)[:300]}, ensure_ascii=False))
        except PermissionDenied as exc:
            return send(json.dumps({"type": "error", "error": str(exc)[:300]}, ensure_ascii=False))
        send(json.dumps({"type": "see_frame", "frame": frame.to_dict(), "image": frame.data_url}, ensure_ascii=False))
        instruction = vision.VISION_PROMPT.get("pl", vision.VISION_PROMPT["en"])
        prompt = f"{instruction}\n\nPYTANIE: {question or 'Co widać na ekranie?'}"
        try:
            answer = self.ultron.llm.vision(prompt, frame.data_url)
        except Exception as exc:
            return send(json.dumps({"type": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}, ensure_ascii=False))
        # Providers return vision in one shot; chunking keeps the UI responsive
        # and matches the text protocol the client already speaks.
        for start in range(0, len(answer), 200):
            send(json.dumps({"type": "delta", "text": answer[start:start + 200]}, ensure_ascii=False))
        audit.record("api.see", question=question[:120], bytes=frame.bytes)
        send(json.dumps({"type": "done", "text": answer}, ensure_ascii=False))

    def start_stream(self, send, *, interval_s: float = 1.0, describe: bool = False, question: str = "", once: bool = False) -> None:
        """Send a frame now, then keep watching in the background.

        One stream at a time: a second request replaces the first, because two
        pollers would double the cost and race on the same screen.
        """
        from . import vision

        self.stop_stream()
        stream = vision.ScreenStream(interval_s=interval_s, describe=describe, question=question, llm=self.ultron.llm)
        event = stream.tick(force=True)
        if event is not None:
            send(json.dumps(event, ensure_ascii=False))
        if once or (event is not None and event.get("type") == "unavailable"):
            return
        stop = threading.Event()
        self._stream = (stream, stop, send)

        def loop() -> None:
            while not stop.wait(stream.interval_s):
                try:
                    item = stream.tick()
                except Exception as exc:  # a dead thread must not take the server with it
                    send(json.dumps({"type": "error", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}, ensure_ascii=False))
                    break
                if item is not None:
                    send(json.dumps(item, ensure_ascii=False))
            self._stream = None

        threading.Thread(target=loop, daemon=True, name="ultron-vision-stream").start()

    def stop_stream(self) -> None:
        current = getattr(self, "_stream", None)
        if current:
            stream, stop, _ = current
            stop.set()
            self._stream = None
            return stream.stats()
        return None

    def close(self) -> None:
        try:
            self.mcp.stop_all()
        finally:
            self.ultron.close()


class _Handler(BaseHTTPRequestHandler):
    server_version = f"Ultron/{__version__}"
    service: UltronService  # injected by make_server
    static_dir: Optional[Path] = None

    # ── logging / auth ──────────────────────────────────────────────────
    def log_message(self, fmt: str, *args: Any) -> None:  # quieter than default
        logger.debug("%s - %s", self.address_string(), fmt % args)

    def _peer_is_local(self) -> bool:
        host = self.client_address[0]
        return host in ("127.0.0.1", "::1", "localhost")

    def _authorised(self) -> bool:
        if self._peer_is_local():
            return True
        header = self.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else self.headers.get("X-Ultron-Token", "")
        if not token:
            # Browsers cannot attach headers to a WebSocket handshake.
            token = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        return secrets.compare_digest(token, self.service.token)

    def _deny(self) -> None:
        self._json({"error": "unauthorised", "hint": "send Authorization: Bearer <token>"}, status=401)

    # ── work that must not block the request thread ─────────────────────
    def run_blocking(self, fn, timeout: float = 12.0):
        """Run a slow probe off-thread and wait only as long as it is worth it.

        A firewall that drops packets to port 11434 does not refuse the
        connection — it waits. Without this, a phone would sit on a spinner with
        no reply at all, and no way to tell "working" from "gone". A timeout
        comes back as an answer instead.
        """
        result: Dict[str, Any] = {}

        def target() -> None:
            try:
                result["value"] = fn()
            except Exception as exc:  # reported, never raised into the socket
                result["error"] = str(exc)

        worker = threading.Thread(target=target, daemon=True, name="ultron-api-probe")
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            return {
                "ok": False,
                "timeout": True,
                "error": f"badanie trwało dłużej niż {timeout:.0f}s — urządzenie lub usługa nie odpowiada",
            }
        if "error" in result:
            return {"ok": False, "error": result["error"]}
        return result.get("value")

    # ── responses ───────────────────────────────────────────────────────
    def _json(self, payload: Any, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'",
        )
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON: {exc}") from exc
        return data if isinstance(data, dict) else {}

    # ── routes ──────────────────────────────────────────────────────────
    def do_GET(self) -> None:  # noqa: N802
        path = "/" + urlparse(self.path).path.strip("/")
        if path == "/healthz":
            return self._json({"ok": True, "version": __version__})
        if not self._authorised():
            return self._deny()
        if path in ("/", "/index.html"):
            return self._serve_static("index.html")
        if path in ("/dashboard", "/dashboard.html"):
            # A separate page from the phone PWA: this one is for a desktop
            # browser and shows state rather than conversation. Serving it from
            # the same origin is what makes the token check work unchanged.
            return self._serve_static("dashboard.html")
        if path in ("/manifest.webmanifest", "/sw.js", "/icon-192.png", "/icon-512.png"):
            return self._serve_static(path.lstrip("/"))
        if path == "/api/release":
            # Public on purpose: the landing page asks "is there a build?" before
            # anyone has signed in, and the answer is a fact about a file on disk,
            # not about the user's data.
            from . import landing

            return self._json(landing.release_manifest(self._release_dir()))
        if path == "/api/feedback":
            from . import landing
            from .paths import ultron_home

            return self._json({"entries": landing.read_feedback(ultron_home())})
        if path == "/api/undo":
            from . import undo as undo_module

            available = undo_module.history()
            return self._json({"available": available, "count": len(available)})
        if path == "/api/brain":
            # Probing five local runtimes means TCP connects: never in the
            # request thread, which also serves the UI and the audio stream.
            return self._json(self.run_blocking(local_brain_status, timeout=12.0))
        if path == "/api/attention":
            return self._json(self.run_blocking(attention_preview, timeout=12.0))
        if path == "/api/permissions":
            from . import permissions as perms

            return self._json(perms.store().summary())
        if path == "/api/device":
            from . import companion

            trust = companion.TrustStore()
            return self._json({
                "id": trust.device_id(),
                "name": trust.device_name(),
                "peers": [p.to_dict() for p in trust.peers()],
            })
        if path == "/api/status":
            return self._json(self.service.status())
        if path == "/api/skills":
            return self._json({"skills": self.service.status()["skills"]})
        if path == "/api/patches":
            return self._json({"patches": self.service.ultron.healer.history(20)})
        if path == "/api/audit":
            return self._json({"entries": audit.tail(50)})
        if path == "/api/memory":
            return self._json({"stats": self.service.ultron.memory.stats(), "rules": self.service.ultron.memory.rules()})
        if path == "/api/patterns":
            from . import patterns as patterns_mod
            from .patterns import PatternStore

            store = PatternStore()
            return self._json({
                "candidates": [
                    {"signature": c.signature, "count": c.count, "days": c.distinct_days, "goal": c.suggested_goal}
                    for c in store.candidates()
                ],
                "routines": store.routines(),
                "due": [r["name"] for r in store.due_routines()],
                # Habits are the "when", which a count cannot express: the same
                # request every morning at nine is a routine worth offering, and
                # the same request twenty times at random hours is not.
                "habits": [
                    {
                        "signature": h.signature,
                        "allowed_at": f"{h.peak_hour:02d}:00±{h.window_hours}h",
                        "peak_hour": h.peak_hour,
                        "window_hours": h.window_hours,
                        "count": h.count,
                        "days": h.distinct_days,
                        "confidence": h.concentration,
                        "example": h.example,
                        "ready": h.confident,
                    }
                    for h in patterns_mod.habits(store)
                ],
                "due_now": [h.signature for h in patterns_mod.due_now(store)],
            })
        return self._json({"error": "not found"}, status=404)

    def _release_dir(self) -> Path:
        """Where a built installer would be. One place, so the page cannot point
        at a directory that is not the one the build writes to."""
        from .paths import ultron_home

        return ultron_home() / "releases"

    def do_POST(self) -> None:  # noqa: N802
        path = "/" + urlparse(self.path).path.strip("/")

        if path == "/api/feedback":
            # Deliberately before the token check: a stranger leaving feedback is
            # exactly the person who does not have the token. The limits live in
            # `landing.submit` — length cap, rate limit, bot-speed check — because
            # "no auth" must not mean "no limits".
            from . import landing
            from .paths import ultron_home

            try:
                body = self._read_json()
                stored = landing.submit(str(body.get("message") or ""),
                                        home=ultron_home(),
                                        kind=str(body.get("kind") or "feedback"),
                                        contact=str(body.get("contact") or ""),
                                        elapsed=body.get("elapsed"))
            except landing.FeedbackError as exc:
                return self._json({"error": str(exc)}, status=422)
            except ValueError as exc:
                return self._json({"error": str(exc)}, status=400)
            return self._json(stored, status=201)

        if not self._authorised():
            return self._deny()
        try:
            body = self._read_json()
        except ValueError as exc:
            return self._json({"error": str(exc)}, status=400)
        try:
            if path == "/api/permissions":
                from . import permissions as perms

                permission = body.get("permission", "")
                action = (body.get("action") or "grant").lower()
                store = perms.store()
                try:
                    if action == "grant":
                        store.grant(permission)
                    elif action == "revoke":
                        store.revoke(permission)
                    else:
                        return self._json({"error": "action must be grant or revoke"}, status=400)
                except KeyError:
                    return self._json({"error": f"unknown permission {permission!r}"}, status=400)
                return self._json(store.summary())
            if path == "/api/pair/start":
                from . import companion

                session = companion.CompanionServer(lambda task, ctx: {"error": "not running"}, port=0)
                return self._json(session.start_pairing())
            if path == "/api/see":
                from . import vision
                from .permissions import PermissionDenied

                try:
                    result = vision.describe(body.get("question", ""), self.service.ultron.llm)
                except PermissionDenied as exc:
                    return self._json({"error": str(exc)}, status=403)
                except vision.VisionUnavailable as exc:
                    return self._json({"error": f"capture failed: {exc}"}, status=503)
                return self._json(result)
            if path == "/api/chat":
                message = str(body.get("message", "")).strip()
                if not message:
                    return self._json({"error": "message is required"}, status=400)
                return self._json(self.service.chat(message))
            if path == "/api/forge":
                goal = str(body.get("goal", "")).strip()
                if not goal:
                    return self._json({"error": "goal is required"}, status=400)
                outcome = self.service.ultron.forge.forge(goal, body.get("name", "") or "", body.get("context", "") or "")
                return self._json(outcome.to_dict())
            if path == "/api/heal":
                tb = str(body.get("traceback", "")).strip()
                if not tb:
                    return self._json({"error": "traceback is required"}, status=400)
                outcome = self.service.ultron.healer.heal(
                    tb,
                    dry_run=bool(body.get("dry_run")),
                    verification=None if body.get("dry_run") else self.service.ultron.healer.verify_with_tests,
                )
                return self._json(outcome.to_dict())
            if path == "/api/undo":
                from . import undo as undo_module

                steps = int(body.get("steps", 1) or 1)
                result = undo_module.undo(steps=max(1, min(12, steps)))
                return self._json(result, status=200 if result["ok"] or result["empty"] else 409)
            if path == "/api/attention/check":
                from . import system, watcher as watcher_module

                # The real thing, not a preview: it may speak, and therefore
                # consumes cooldowns. Cheap enough to be a heartbeat.
                state = watcher_module.state_from_snapshot(system.snapshot())
                heard = self.service.watcher.observe(state)
                return self._json({"observations": [o.to_dict() for o in heard], "count": len(heard)})
            if path == "/api/speak/stream":
                # Newline-delimited JSON chunks of base64 MP3. The first sentence
                # leaves as soon as it is synthesised instead of after the whole reply.
                from .voice import SpeakStream

                text = str(body.get("text", "")).strip()
                if not text:
                    return self._json({"error": "text is required"}, status=400)
                stream = SpeakStream()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                stopped = threading.Event()

                def on_chunk(chunk: bytes) -> None:
                    if stopped.is_set():
                        return
                    try:
                        line = json.dumps({"audio_base64": base64.b64encode(chunk).decode()}) + "\n"
                        self.wfile.write(line.encode("utf-8"))
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        stopped.set()
                        stream.stop()

                stream.start(text, on_chunk=on_chunk)
                stream.wait(timeout=120)
                try:
                    self.wfile.write(b'{"done": true}\n')
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return None
            if path == "/api/speak":
                from .voice import TextToSpeech

                ok, result = TextToSpeech().synthesize(str(body.get("text", "")))
                if not ok:
                    return self._json({"error": result}, status=503)
                data = Path(result).read_bytes()
                return self._json({"ok": True, "audio_base64": base64.b64encode(data).decode(), "format": Path(result).suffix.lstrip(".")})
            if path == "/api/transcribe":
                audio = str(body.get("audio_base64", ""))
                if not audio:
                    return self._json({"error": "audio_base64 is required"}, status=400)
                from .voice import Transcriber

                try:
                    data = base64.b64decode(audio, validate=True)
                except Exception:
                    return self._json({"error": "audio_base64 is not valid base64"}, status=400)
                if len(data) > 25 * 1024 * 1024:
                    return self._json({"error": "audio too large (max 25 MB)"}, status=413)
                ok, text = Transcriber().transcribe_bytes(data, suffix="." + str(body.get("format", "webm")))
                if not ok:
                    return self._json({"error": text}, status=503)
                return self._json({"ok": True, "text": text})
            if path == "/api/remember":
                content = str(body.get("content", "")).strip()
                if not content:
                    return self._json({"error": "content is required"}, status=400)
                if body.get("kind") == "rule":
                    return self._json(self.service.ultron.memory.add_rule(content))
                return self._json(self.service.ultron.memory.remember(content, kind=body.get("kind", "fact")))
            if path == "/api/routine":
                from .patterns import PatternStore

                store = PatternStore()
                return self._json(store.add_routine(body["name"], body["prompt"], body.get("schedule", "daily")))
            if path == "/api/mcp/enable":
                ok = self.service.mcp.set_enabled(str(body.get("name", "")), bool(body.get("enabled", True)))
                return self._json({"ok": ok})
        except KeyError as exc:
            return self._json({"error": f"missing field {exc}"}, status=400)
        except Exception as exc:  # never leak a traceback to the network
            logger.exception("API error on %s", path)
            return self._json({"error": f"{type(exc).__name__}: {str(exc)[:300]}"}, status=500)
        return self._json({"error": "not found"}, status=404)

    # ── websocket upgrade (minimal RFC 6455) ────────────────────────────

    def handle_websocket(self) -> None:
        if "websocket" not in (self.headers.get("Upgrade") or "").lower():
            return self._json({"error": "expected websocket upgrade"}, status=400)
        key = self.headers.get("Sec-WebSocket-Key", "")
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True

        def send_text(text: str) -> None:
            payload = text.encode("utf-8")
            header = bytearray([0x81])
            length = len(payload)
            if length < 126:
                header.append(length)
            elif length < 65536:
                header.append(126)
                header += length.to_bytes(2, "big")
            else:
                header.append(127)
                header += length.to_bytes(8, "big")
            self.wfile.write(bytes(header) + payload)
            self.wfile.flush()

        try:
            while True:
                frame = self._read_frame()
                if frame is None:
                    return
                opcode, data = frame
                if opcode == 0x8:  # close
                    return
                if opcode == 0x9:  # ping
                    self.wfile.write(bytes([0x8A, len(data)]) + data)
                    self.wfile.flush()
                    continue
                if opcode not in (0x1, 0x2):
                    continue
                try:
                    message = json.loads(data.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                if message.get("type") == "chat" and message.get("message"):
                    self.service.stream(str(message["message"]), send_text)
                    continue
                if message.get("type") == "see":
                    self.service.see(str(message.get("question", "")), send_text)
                    continue
                if message.get("type") == "stream":
                    mode = str(message.get("mode", "once"))
                    if mode == "stop":
                        self.service.stop_stream()
                        send_text(json.dumps({"type": "stream_stopped"}, ensure_ascii=False))
                        continue
                    self.service.start_stream(
                        send_text,
                        interval_s=float(message.get("interval_s", 1.0)),
                        describe=bool(message.get("describe", False)),
                        question=str(message.get("question", "")),
                        once=(mode == "once"),
                    )
                    continue
        except (ConnectionError, OSError):
            return

    def _read_frame(self):
        header = self.rfile.read(2)
        if len(header) < 2:
            return None
        opcode = header[0] & 0x0F
        masked = header[1] & 0x80
        length = header[1] & 0x7F
        if length == 126:
            length = int.from_bytes(self.rfile.read(2), "big")
        elif length == 127:
            length = int.from_bytes(self.rfile.read(8), "big")
        if length > MAX_BODY:
            return None
        mask = self.rfile.read(4) if masked else b"\x00\x00\x00\x00"
        payload = bytearray(self.rfile.read(length))
        if masked:
            for i in range(length):
                payload[i] ^= mask[i % 4]
        return opcode, bytes(payload)

    # ── static PWA ──────────────────────────────────────────────────────
    def _serve_static(self, name: str) -> None:
        base = self.static_dir
        if not base:
            return self._json({"error": "no static assets"}, status=500)
        target = (base / name).resolve()
        if base.resolve() not in target.parents and target != base.resolve():
            return self._json({"error": "invalid path"}, status=400)
        if not target.is_file():
            return self._json({"error": "not found"}, status=404)
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".webmanifest": "application/manifest+json",
            ".png": "image/png",
            ".svg": "image/svg+xml",
        }.get(target.suffix, "application/octet-stream")
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


class _WebSocketAwareHandler(_Handler):
    """Route GETs with an Upgrade header to the WebSocket loop."""

    def do_GET(self) -> None:  # noqa: N802
        # BaseHTTPRequestHandler stores headers with .capitalize() ('Upgrade'),
        # so a lowercase lookup misses. Use the case-insensitive .get().
        # The header's *value* is "websocket"; testing for the word "upgrade"
        # inside it always fails (that was a real bug caught by the smoke test).
        if "websocket" in (self.headers.get("Upgrade") or "").lower():
            # NB: rstrip("/") would turn "/ws" into "ws" — strip only the
            # trailing slash, not the leading one.
            path = "/" + urlparse(self.path).path.strip("/")
            if path != "/ws":
                return self._json({"error": "websocket endpoint is /ws"}, status=404)
            if not self._authorised():
                return self._deny()
            return self.handle_websocket()
        return super().do_GET()


def make_server(
    host: str = "0.0.0.0",
    port: int = 8765,
    service: Optional[UltronService] = None,
    static_dir: Optional[Path] = None,
) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (_WebSocketAwareHandler,), {})
    handler.service = service or UltronService()
    handler.static_dir = static_dir
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def serve(host: str = "0.0.0.0", port: int = 8765, static_dir: Optional[Path] = None) -> None:  # pragma: no cover
    service = UltronService()
    server = make_server(host, port, service, static_dir)
    if service.scheduler is not None:
        service.scheduler.start()
        print("Rutyny: harmonogram działa.")
    print(f"Ultron API on http://{host}:{port}  (token: {service.token})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if service.scheduler is not None:
            service.scheduler.stop()
        server.server_close()
        service.close()
