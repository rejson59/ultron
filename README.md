# Ultron

> A self-evolving personal AI with a desktop shell, that can write itself new
> skills, heal its own code with proof, and reverse-engineer software you own
> — evidence first.

```
  ██╗   ██╗██╗  ████████╗██████╗  ██████╗ ███╗   ██╗
  ██║   ██║██║  ╚══██╔══╝██╔══██╗██╔═══██╗████╗  ██║
  ██║   ██║██║     ██║   ██████╔╝██║   ██║██╔██╗ ██║
  ██║   ██║██║     ██║   ██╔══██╗██║   ██║██║╚██╗██║
  ╚██████╔╝███████ ██║   ██║  ██║╚██████╔╝██║ ╚████║
   ╚═════╝ ╚══════╝╚═╝   ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═══╝
```

## What this is

| Organ | What it does |
|---|---|
| **Forge** | Describe a capability. Ultron writes the skill, sandbox-verifies it in the **Crucible**, installs it and hot-loads it — usable without restart. |
| **Crucible** | Static analysis + resource-limited sandbox. Rejects `subprocess`, sockets, `eval`, dunder escapes, absolute paths, credential access. |
| **Healer** | Give it a traceback. It finds the failing frame in *its own* code, writes a whole-file fix, verifies it (tests), and rolls back automatically if verification fails. |
| **Registry** | Hot-loading skill registry with a loader that bypasses bytecode caches — verified code is what runs. |
| **Memory** | Facts, **learned rules** injected into every prompt, **lessons** from failures, habit signals. |
| **REA arm** | MCP client for [`rea-agents`](https://github.com/morluto/rea) plus the investigation playbook: frame → map → trace → evidence → reconstruct → verify. |
| **Desktop** | PyQt6 dark console: chat, forge, self-heal and reverse tabs, live activity trace, malfunction banner, audit everything. |
| **MCP hub** | Attach *any* Model Context Protocol server (filesystem, git, fetch, sqlite, playwright, rea, spotify, time — or your own). Tools appear as `server__tool`; the command allow-list is enforced. |
| **Phone** | `ultron serve` exposes a token-authenticated HTTP + WebSocket API and an installable PWA: streaming chat, dictation, forge, heal, status. |
| **Documents** | Real `.docx`, `.xlsx`, `.pptx`, `.pdf` output with correct Polish diacritics (embedded Unicode font, never transliteration). |
| **Voice** | TTS through edge-tts → pyttsx3 → gTTS; local transcription with faster-whisper and an energy gate for wake words. |
| **Patterns** | Notices repeated requests (`"check the bitcoin price" ×7`) and proposes forging them, with the evidence and the counts. |
| **Routines** | Scheduled habits (`hourly`/`daily`/`weekly`) stored in SQLite, listed and fired through the CLI, agent or phone. |

## Windows: one file, and it installs itself

Download `Ultron-Setup.exe` from the [latest release](https://github.com/rejson59/ultron/releases/latest)
and double-click it. That is the whole procedure — there is no separate
installer to run afterwards.

The executable *is* the installer. It asks for a folder (default
`%LOCALAPPDATA%\Programs\Ultron`), copies the complete application there — staged in a
sibling folder and swapped in, so an interrupted install leaves the previous
one working — creates a Start-menu entry that points at the installed copy, and
relaunches from it. Your data stays in `%USERPROFILE%\.ultron` — a different
folder from the program — and survives both reinstalling and uninstalling.
Earlier builds kept both in `%LOCALAPPDATA%\Ultron`, where reinstalling removed
the data with the program; the first start after upgrading copies it across and
says so.

```powershell
Ultron-Setup.exe setup D:\Apps\Ultron   # skip the dialog, choose the folder upfront
ultron reinstall                        # delete every old copy, install this build cleanly
ultron uninstall                        # remove shortcuts and files, keep your data
```

The install dialog offers **delete all previous versions and install from
scratch** as a checked option, because the usual reason for running a setup
program is an old copy that stopped working. `ultron reinstall` is the same
thing from a terminal, and it is what to reach for when the app starts and
nothing happens. It removes every copy it can find — the recorded one, the
default folder, and leftovers from an interrupted upgrade — takes the old
Start-menu entries away, and installs into a folder that is then the only
Ultron on the machine. Memory, keys, permissions and forged skills are never
touched.

Prefer no install at all? `ultron-windows-x64.zip` is the same build as a
portable folder.

**If nothing appears when you run it,** run `ultron doctor` from a terminal, or
read `%USERPROFILE%\.ultron\ultron.log`. Every start writes there, and a crash
shows the last lines in a dialog. If the build has no desktop shell, Ultron now
says so and offers to open the browser interface instead of exiting: a windowed
build has no stdin, and treating "nobody can type" as "nothing can be shown" was
what made 0.4.5 look like a program that does nothing at all. The release build
is now checked for a working GUI before it is published.

## Quick start

Requirements: **Python 3.11+**, and for the RE arm **Node.js 22.23.4+ /
24.22.1+ / 26.12.1+** (REA's own requirement).

```bash
git clone <this repo> ultron && cd ultron
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[all]"     # everything; or ".[core]" for a headless server

cp .env.example .env        # add at least one provider key
ultron doctor               # verify config, providers, node, skills
python scripts/run_gui.py   # desktop app
```

Optional extras, if you want a smaller install: `gui` (PyQt6), `office`
(document writers), `voice` (TTS + faster-whisper), `system` (psutil), `core`
(server only), `all`.

### What it can do before you teach it anything

Nineteen skills ship with the package. Three of them answer the questions a
person asks every day and need no API key and no account:

| skill | what it answers | why it is built this way |
|---|---|---|
| `weather` | "jaka pogoda w Krakowie" | open-meteo, keyless. **No network is an answer, never a guessed temperature.** |
| `calendar` | "co mam w planach", "zaplanuj dentysta jutro 15:00" | A JSON file in your home folder. No Google account, works offline, cancel returns what it removed. |
| `web_search` | "kto to był Kopernik" | Wikipedia/Wikidata, and **the source URL comes back with the answer**. It would rather say it could not check than answer from memory. |

The other sixteen are `file_search`, `file_read`, `file_write`, `file_organize`,
`app_launch`, `window_control`, `system_control`, `net_scan`, `clipboard`,
`screen_look`, `notebook`, `notes_search`, `android_control`, and the
screen/sound helpers. They are ordinary skills: a manifest, a `skill.py`,
declared permissions, and tests. Read them, fork them, delete them. The forge is
for the twentieth.

```bash
ultron init                # one consent screen, then a health check
ultron see "co to za błąd?"  # look at the screen and answer
ultron camera "co trzymam?"   # one photo from the webcam, one answer
ultron watch               # report screen changes as they happen
```

### Watching the screen without watching the wallet

A live view that ships every frame to a model is slow, expensive, and mostly
narrates a still image. So `watch` runs in two tiers: every tick hashes a 32×32
grey thumbnail and compares it with the last frame it actually sent — no
network, milliseconds. Only frames that genuinely changed are encoded, shown,
and (if you add `--describe`) explained.

```bash
ultron watch --for 60            # a minute of change reports, no tokens spent
ultron watch --describe          # same, but say what changed
ultron watch --save              # keep each reported frame in ~/.ultron/captures
```

The same stream is what the PWA's **Dostęp → Wzrok** panel drives over the
WebSocket: `stream` starts or stops it, `see` answers a question with the frame
first so you see what is being looked at.

### Switched off means not loaded

`ultron plugins` lists every skill on this machine and can switch one off. The
distinction matters: a disabled skill is **not discovered**, so the model never
sees its name and a call cannot arrive by accident. Hiding it from a list while
the agent still had the tool would be a switch that lies.

```bash
ultron plugins                    # everything installed, and its state
ultron plugins disable weather    # not offered as a tool from now on
ultron plugins enable weather     # back
ultron plugins remove my_skill    # only for skills you wrote
```

Switching off never touches a skill's files — the decision lives in
`~/.ultron/plugins.json`, so a shipped skill can be turned off without editing
the install, and an upgrade does not resurrect it. Deleting is different, and
is refused for anything that ships with Ultron: the next update would put it
back, and "it came back by itself" is the worst bug report to receive. The same
list is the **WTYCZKI** tab in the window.

### The camera, once per question

`ultron camera` takes a single frame from the webcam, sends it to a
vision-capable model, and returns the answer. One photo per question, not a
stream: a camera that ships every frame is the screen-watching problem with
worse lighting. It finds a backend itself — `ffmpeg` with DirectShow,
AVFoundation or V4L2, then `imagesnap`, then `fswebcam` — and when none is
there it names the one to install instead of failing silently.

```bash
ultron camera                      # what does the photo show?
ultron camera "co mówi etykieta?"  # ask about this frame
ultron camera --save               # keep the JPEG, and print the path
```

The same frame is what the **KAMERA** tab in the window shows: a preview, the
question, the answer. The photo goes to the model and is written nowhere else
unless you ask for `--save`. `camera.capture` is its own permission, separate
from `screen.capture` — granting one does not grant the other.

### Most questions never reach a model

Sixteen rules answer the mechanical ones locally — memory, battery, IP, "open
Spotify", "what is on screen", "tidy Downloads", "add a note", and the three
everyday questions (weather, calendar, a fact to look up) — in about two
milliseconds instead of a round-trip. Anything the rules are not sure about
falls through to the model exactly as before, and eight tests exist to assert
what the router *refuses*, because a wrong match performs an action nobody
asked for.

```bash
ultron routes                          # what is answered locally
ultron routes --try "jaka pogoda we Wrocławiu"

ultron weather [CITY] --days 3         # no key, no browser tab
ultron calendar --add "Dentysta|jutro 15:00"
ultron calendar --days 14
ultron search kto to był Kopernik      # the answer, with its source
```

### It starts talking before it has finished thinking

Rendering a whole paragraph to an audio file and then playing it means seconds
of silence followed by a burst. Speech is synthesised sentence by sentence in a
background thread and streamed to the client, which plays the chunks in order —
so the first sentence is heard while the second is still being generated.
Saying something new cuts off the old answer mid-word instead of queueing
behind it.

```bash
curl -N -X POST localhost:8765/api/speak/stream \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"text": "Pierwsze zdanie. Drugie zdanie."}'   # newline-delimited JSON
```

In the PWA, the 🔈 button next to the microphone toggles it.

### The phone is not a remote control

The APK (`android/`) bundles CPython through Chaquopy and runs the whole agent
on the device: its own memory, its own skills, its own keys. Close the laptop
and it still answers. When both are awake they can hand each other work:

```bash
ultron pair                      # shows a six-digit code
ultron pair --connect 123456     # on the other device
ultron pair --devices            # who is trusted; --remove to revoke
```

Pairing uses UDP broadcast to find the peer and HMAC-signed requests after
that. The trust file stores only SHA-256 digests, and a revoked device is
refused immediately.

### Update it, and let it sit in the Start menu

The packaged build is a folder, not an installer, so it can replace its own
files without administrator rights — that is what makes self-update possible.

```bash
ultron update              # check, download, verify SHA-256, swap, restart
ultron update --no-restart # stage it and exit
ultron install             # add to the app list (Start menu on Windows)
ultron install --remove    # take the entry back out
ultron setup [folder]      # frozen build: install into a folder (GUI wizard without an argument)
ultron reinstall [folder]  # delete every previous copy, then install this build cleanly
```

The desktop app checks GitHub shortly after launch and shows an **Update**
button when a newer release exists. Assets without a published
`SHA256SUMS.txt` are refused rather than trusted. On Windows the first frozen
launch registers the app in the Start menu automatically, with the icon, so it
is searchable and pinnable like any other program.

### Run it on your phone

```bash
ultron serve                # binds 0.0.0.0:8765
```

It prints a LAN URL and the token (also stored in `.ultron/api_token`). Open the
URL on a phone on the same Wi-Fi and choose **Add to Home Screen** — you get a
standalone app that streams replies token-by-token, dictates via the mic,
forges skills and shows system status. Loopback clients are trusted; anything
else must send `Authorization: Bearer <token>`.

No install needed for the CLI:

```bash
cp .env.example .env
python scripts/run_cli.py doctor
python scripts/run_cli.py chat
```

## Providers

Ultron speaks to any of these, tried in `ULTRON_PROVIDER_ORDER` with
automatic fallback:

- **OpenAI-compatible** — OpenAI, OpenRouter, Groq, vLLM, LM Studio, Ollama
- **Google Gemini** (native API)
- **Anthropic** (native Messages API)

```ini
ULTRON_OPENAI_API_KEY=sk-...
ULTRON_OPENAI_MODEL=gpt-4.1

# or
ULTRON_OPENROUTER_API_KEY=sk-or-...
ULTRON_OPENROUTER_MODEL=anthropic/claude-sonnet-4.5

# or local, no key
ULTRON_OLLAMA_ENABLED=1
ULTRON_OLLAMA_MODEL=qwen2.5-coder:14b
```

## Using it

### Teach it a skill

```
you ▸ write yourself a skill that converts a CSV file into JSON and summarises the columns
ultron ▸ Forged and hot-loaded skill 'csv_to_json'. It is callable now — no restart needed.
```

Under the hood: synthesis → manifest validation → AST safety → sandbox
execution with resource limits → repair loop with the real error → install →
register → audit.

### Let it heal itself

```
you ▸ Traceback (most recent call last):
        File "src/ultron/skills/registry.py", line 123, in execute
          ...
      KeyError: 'result'
```

The Healer isolates the innermost first-party frame, extracts scope, asks for
a whole-file fix, validates it, applies it atomically, runs the test suite,
and rolls back on failure. Every patch is in `ultron patches` with its diff.

### Reverse-engineer something you own

```bash
python scripts/run_cli.py rea /path/to/your/app --question "how does search work?"
```

If `rea-agents` is available, Ultron connects over MCP and lists the real
tools. If not (old Node, offline), it still produces the evidence-first
investigation plan — the method is the product, the server is the tool.

## CLI

```
ultron chat [message...]          interactive session
ultron doctor                     check config, providers, Node, skills
ultron forge "<goal>"             write + verify + hot-load a skill
ultron heal <file|traceback>      diagnose and patch (--dry-run, --no-verify)
ultron skills [list|show|remove]  inspect the skill vault
ultron crucible <file>            verify a skill file before trusting it
ultron rea <target>               REA investigation (--tool, --arguments)
ultron patches [--rollback ID]    patch history and rollback
ultron audit [--limit N]          append-only audit trail

ultron serve [--port 8765]        HTTP + WebSocket API and the phone PWA
ultron mcp list|recipes|tools     manage MCP servers
ultron mcp add --recipe filesystem
ultron mcp add --name mine --command npx -- -y some-mcp-server
ultron mcp enable|disable NAME

ultron system snapshot            CPU / memory / disks / battery
ultron system processes --sort memory
ultron system network             interfaces + connectivity
ultron system kill PID [--force]  guarded: refuses PID<=1 and itself
ultron system open PATH

ultron weather [CITY] [--days N]  today and the next few days; keyless, and honest when offline
ultron calendar [--add T|WHEN]    a local JSON calendar: list, add, cancel
ultron search QUERY...            Wikipedia/Wikidata, with the source printed
ultron briefing [--spoken]        today from six local sources; no model, no network
ultron secrets [PATH]             scan for leaked credentials; offline, read-only,
                                  never prints the key, exit code 1 on a critical find
ultron review [PATH] [--diff]     review code: silent excepts, mutable defaults,
                                  oversized diffs, guards that disappeared
ultron triage [--rerun]           run the tests, then diagnose by cause; --rerun
                                  separates a broken test from a flaky one
ultron perf [--scaling]           hotspots, peak memory, and how the time grows
ultron git [--range R] [--commit C]  read the history: messages, size, lost work
ultron meeting [FILE] [--title T]  a transcript into decisions, tasks and open questions
ultron mock CONTRACT [METHOD PATH]  answer from an API contract (--serve for all routes)
ultron read URL [--selector S] [--depth N]  a web page as text, robots.txt respected
ultron browse URL [--goal G] [--set F=V] [--send]  read a page as a form and fill it
ultron db FILE [--verbose]          read a SQLite schema: what will hurt later
ultron docker [PATH] [--verbose]    review a Dockerfile and compose, without docker
ultron gh OWNER/REPO [PR] [--merge]  plan a pull request merge, list issues or runs
ultron scaffold NAME [--template api|static]  write a project that passes its own checks
ultron draw "PROMPT" [--size 1024x1024] [--out FILE]  make an image, say where it went
ultron space [PATH] [--files]     what is filling the disk; deletes nothing
ultron network [--probe]          who is on the network; scans only with --probe
ultron desk save NAME             record the apps, folders and tabs you have open
ultron desk restore NAME          print what it would reopen; --apply to do it
ultron desk list|forget NAME

ultron memory [--release]         how much is free, or trim and measure the difference
ultron clipboard [--watch]        what you copied, and whether it is worth asking about
ultron whoami [set|forget]        what it knows about you — and what it will not guess
ultron document read PATH         text out of a PDF, .docx, .xlsx or .pptx — with notes on what was unreadable
ultron volume [PERCENT]           read or set the output level
ultron mute                       toggle the output mute
ultron brightness [PERCENT]       read or set the screen brightness
ultron permissions [grant|revoke] what Ultron is allowed to touch
ultron plugins [enable|disable|remove] skills on this machine, and a switch for each
ultron attention [--preview]      what it would say unprompted, and why it stays quiet
ultron brain [--install]          which local model answers, and how to get one

ultron speak "text" [--play]      TTS with backend fallback
ultron patterns                   skill suggestions from your own habits
ultron routine add --name newsy --prompt "podsumuj wiadomości" --schedule daily
ultron routine list|remove|disable

ultron gui                        desktop app
```

## Safety model

Ultron edits itself. The design assumes that is dangerous:

- **Everything is audited** — `.ultron/audit.jsonl`, append-only.
- **State lives outside git** — `.ultron/` is git-ignored by default.
- **Protected files** — the patcher cannot modify itself, the healer, the
  Crucible, tests, or build config.
- **Verification or rollback** — a patch that breaks the test suite is
  reverted automatically.
- **Autonomy levels** — `full`, `tiered`, `confirm` (`ULTRON_AUTONOMY`).
- **No silent dependency installs** — missing packages are reported to the
  model, not pip-installed behind your back.
- **Sandbox limits** — CPU, memory, file size, processes, wall clock.

Full details and the reasoning: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Tests

```bash
pip install -e ".[dev]"
pytest                      # 156 tests, ~7 s
ruff check src tests tools --select F,E9
```

Covers: crucible rejection of 7 dangerous patterns, skill hot-reload, forge
repair loop, patch rollback, verification-driven rollback, MCP framing against
a real fake stdio server, agent tool protocol, memory/lessons, Polish
inflection recall, document generation in four formats, pattern detection,
API authentication (token, query param, loopback exemption) and every TTS
fallback path. GUI tests skip automatically on machines without Qt platform
libraries.

### Builds and releases

`packaging/ultron.spec` produces a single-file binary with PyInstaller; the
`web/` PWA is bundled inside it so `ultron serve` works from the frozen exe.
Tagging `v*` runs `.github/workflows/release.yml`, which tests on
Linux + Windows, builds `Ultron-Setup.exe`, `ultron-windows-x64.zip` and
`ultron-linux-x64.tar.gz`, and attaches them to the GitHub release. There is
no macOS build yet (Windows-first); `pip install -e ".[all]"` works there.
The project site in `site/` deploys to GitHub Pages through
`.github/workflows/pages.yml`.

## Provenance and licences

Ultron is an independent, clean-room implementation. It was *informed by*
studying two public repositories:

- [`morluto/rea`](https://github.com/morluto/rea) (**MIT**) — the
  reverse-engineering MCP server and its investigation methodology. Ultron
  integrates it as an optional MCP server (`npx -y rea-agents@latest`) and
  distils its evidence-first method into `src/ultron/re/playbook.py`.
  Attribution is kept here and in the module docstring.
- [`titechprabhasolutions/Brahma-Ai-Evo`](https://github.com/titechprabhasolutions/Brahma-Ai-Evo)
  (**source-available, non-distribution licence**) — studied for its
  architecture only (skill forge, crucible, registry, self-heal). **No code
  was copied, adapted or redistributed.** Ultron's implementation differs
  substantially: whole-file atomic patching instead of string diffing, a real
  resource-limited sandbox instead of a bare subprocess, cache-defeating
  module loading, declared permissions, automatic rollback and audit.

Ultron itself has **no licence yet**: none has been chosen, so the default applies (all rights reserved). This will be decided deliberately rather than inherited by accident.

## Roadmap

- [x] Voice (STT/TTS) on top of the same agent
- [x] Phone control: local API + installable PWA
- [x] MCP hub with recipes and an allow-list
- [x] Documents, system introspection, patterns and routines
- [ ] Multi-skill plans with a DAG executor and step budgets
- [ ] Learned rules extracted from corrections automatically (opt-in)
- [ ] Skill marketplace export/import with signature verification
- [ ] Read-only telemetry mirror (Vercel + Supabase) fed by the audit log

### Why there is no `.apk`

Ultron's desktop shell is PyQt6, which cannot be packaged as an Android APK.
The phone experience is the installable PWA served by `ultron serve` — the same
agent, the same memory, real token streaming. Termux can also run the CLI
natively. Shipping a placeholder APK would be worse than shipping none.
