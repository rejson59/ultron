# Where we stand against Brahma-Ai-Evo

A feature-by-feature comparison against
[`titechprabhasolutions/Brahma-Ai-Evo`](https://github.com/titechprabhasolutions/Brahma-Ai-Evo),
read from its source tree (200+ files) rather than its description. The point is
not to claim parity — it is to name precisely what is missing, what is better
here, and in what order the gaps are worth closing.

Last reviewed: December 2026, Brahma at commit `3d04d90`.

## What Brahma has that we do not

Ordered by how much difference it makes to someone using the thing.

### 1. Offline brain — a local model with tool calling
`core/local_brain.py` talks to any OpenAI-compatible local runtime (Ollama, LM
Studio, vLLM, LocalAI) and, crucially, keeps **tool calling** working there, with
hardware detection for acceleration. This is the single biggest gap: without it,
the app is useless without an API key and without internet. We have a router
that answers twelve things locally, which is not the same claim.

**Done.** `local_brain.py` probes Ollama, LM Studio, llama.cpp, vLLM and
LocalAI, picks a model and applies it before the provider list is built.
`ultron brain` reports the three states a user can be in.

### 2. Undo for every state-changing action
`core/undo.py` keeps one shared stack. The reasoning in its docstring is the
best paragraph in either repository: an assistant that misunderstands and says
"sorry" has already moved your file; asking "are you sure?" before everything is
worse, because every confirmation is a round trip and nobody keeps using an
assistant that asks permission to lower the volume. So: act, remember how to
reverse it, and let the user say *undo*.

**Done.** `undo.py` holds the last twelve reversals; `file_write` registers
both directions; `cofnij` is a 2 ms router rule and `/api/undo` exposes it.

### 3. Anticipatory watcher
`core/anticipatory_watcher.py` watches RAM pressure, latency spikes, late-night
fatigue and game launches, and acts or suggests — with anti-spam cooldowns and a
do-not-disturb mode. We react when asked; we never volunteer.

Worth noting what is right here: it throttles itself. A watcher without
cooldowns is a notification generator.

**Done.** `watcher.py` speaks only after a problem persists across readings,
with per-rule cooldowns. `ultron attention` shows its reasoning.

### 4. Workspace snapshots (FlowState)
`core/flowstate.py` saves and restores a whole working environment — windows,
tabs, running apps — as named restore points that survive reboots.

We launch apps and control windows but cannot say "put my desk back the way it
was at 9 a.m.". **To build**, and cheaper for us than for them: we already have
window enumeration in the window skill.

### 5. Multi-step planner and subagent swarms
`core/omni_planner.py` decomposes a compound request into a DAG of steps across
domains; `core/subagent_orchestrator.py` runs research/coder/test child agents
concurrently so they do not pollute the main context window.

Our agent is one turn at a time. This is the largest architectural difference.
**To build in stages**: a plan executor first, subagents later, because
concurrency without a plan is just parallel confusion.

### 6. Embedded browser under our control
`core/embedded_browser.py` plus a QtWebEngine window the agent can drive
directly. We shell out to whatever browser is installed, which means we cannot
see or steer it. **To build** — and it should be built on QtWebEngine, which we
already ship for the GUI.

### 7. Smart home
`smart_home/` with a provider abstraction and a device manager. We have nothing
here at all, not even a stub. **To build** if it is ever in scope; it is a
different product, not a missing organ.

### 8. Smaller things, each real
- **Daily briefing** that composes calendar, weather, tasks and news into one
  spoken summary.
- **Calendar scheduling** with an actual calendar, not just reminders.
- **Meeting assistant** and **call proxy**: answer or screen a call, transcribe
  it, summarise it into notes.
- **Game sentinel** — detects a running game, boosts it, stops background work.
- **Space cleaner** with a HUD showing what is safe to delete.
- **Travel and shopping agents** (flights, price comparison, review synthesis).
- **Image generation** from the assistant itself.
- **Gesture control** via mediapipe hand landmarks.
- **Local transcription stack** (they aim faster-whisper at the desktop; ours
  exists but is not wired into a wake word loop).
- **Second-factor dashboard**: a web login page with crypto-js, separate from
  the desktop app.
- **Discord bot** as an extra channel.

None of these are hard individually. What they have in common is that they make
the product feel finished in a way a feature list never does.

## What we have that Brahma does not

This matters for the plan: we should not rebuild what is already better here.

- **A test suite that gates every change.** 264 tests, a two-OS matrix on two
  Python versions, and a CI that refuses to merge red. Brahma's Windows check
  runs two test files and compiles the rest.
- **A permission system with a catalog, risk levels and a single consent
  screen.** Brahma exposes capabilities; we gate them and record the decision.
- **An audit log** — every capture, capture size, every command, append-only,
  never the pixels.
- **A working Windows installer.** `Ultron-Setup.exe` copies itself into a
  chosen folder, adds a Start-menu entry and keeps user data outside the install
  directory. Brahma builds a setup `.exe` with PyInstaller; ours is tested for
  the failure modes, including a locked executable mid-swap.
- **Honest absence.** A missing backend produces a sentence explaining what to
  install or enable, never a traceback and never silence.
- **A local router** that answers twelve mechanical requests in ~2 ms and is
  tested for what it *refuses*, because a wrong match performs an action nobody
  asked for.
- **Change-gated vision and streaming speech.** Their voice pipeline is more
  ambitious (bidirectional, barge-in, echo guard); ours is smaller but does not
  ship identical frames or wait for a whole paragraph before speaking.
- **A phone that runs the agent itself.** Their `brahma-connect-android` is
  explicitly *not* an assistant: it is a WebSocket client for the desktop
  gateway, with a first command set. Ours bundles CPython through Chaquopy and
  works with the laptop off. Their README is honest about this; it is worth
  stating plainly rather than treating their phone app as a target.

## Order of work

1. ~~**Local brain**~~ — done. The difference between an app that needs a key
   and one that works on a plane.
2. ~~**Undo**~~ — done. Cheapest large improvement in how the thing feels, and
   it makes every other action less frightening to grant.
3. ~~**Anticipatory watcher**~~ — done. We collected the signals; the judgment
   about when to speak is now written down and tested.
4. **Plan executor**, then subagents.
5. **Workspace snapshots**, then the **embedded browser**.
6. The long tail: briefing, calendar, meeting notes, game sentinel, shopping.

Items 1–3 change what the product is. Items 4–5 change what it can attempt.
Item 6 makes it feel finished.
