# Gap audit and design proposals

Written after reading Brahma's public site and comparing it against this
codebase, function by function. The point is not to flatter Ultron: where
Brahma is ahead, the section says so, and the proposals that follow are sized
against the code that actually exists.

---

## 1. Brahma, as it presents itself

| Area | Brahma | Status |
|---|---|---|
| Real-time bidirectional audio | Gemini 2.5 Flash Native Audio — one stream, no file round-trip | **ahead** |
| Computer vision | Section-level screening of the screen, live | **ahead** |
| Self-coding skills on demand | Skill forge, hot-loaded | parity |
| Circuit HUD | Live internal state visualisation | **ahead** |
| Auto-Heal Engine | Traceback → patch → verify | parity |
| OS automation | Mouse/keyboard/window control | **ahead** |
| Distribution | `.exe`, plus an APK for Android | **ahead** on mobile |
| Sign-in | Google account, downloads behind it | different, not better |
| Feedback loop | Public form on the site | **ahead** |
| Language | English only | Ultron **ahead** (PL/EN) |

## 2. Where we are genuinely behind

1. **Audio is file-based, not streaming.** Our TTS/STT works in whole
   utterances. Native audio would cut latency from seconds to ~300 ms and is
   the single biggest perceived-quality difference.
2. **No vision at all.** The model cannot see the screen. Every "look at this"
   request degrades into a screenshot the user takes manually.
3. **No OS automation.** We can read the system (psutil) but not drive it: no
   window focus, no clicks, no keyboard. Brahma does this, which is what makes
   its demos look like an agent rather than a chatbot.
4. **No native Android app.** PyQt6 cannot be packaged for Android, so we ship
   a PWA. That is honest, but it is not the same as an installed app.
5. **No user accounts, no public feedback path.** There is no way for a
   stranger to tell us what broke, except opening an issue.

## 3. Where we are ahead, and should say so louder

- **Verification is real.** Brahma forges and loads; we forge, run in an
  isolated interpreter with resource caps and no network, and roll back when
  tests fail. That difference is invisible in a demo and decisive in use.
- **Audit trail.** Append-only JSONL for every load, patch and rollback.
  Nothing else in this space publishes one.
- **Self-update with checksum verification** — refused if `SHA256SUMS.txt` is
  missing, rather than trusting the download.
- **MCP**: any server becomes a tool behind an allow-list, so the capability
  surface grows without shipping code.
- **Memory that survives phrasing.** Hybrid BM25 + embeddings with Polish
  stemming and trigrams — measured 5/5 recall@3 on the project's own cases.
- **Bilingual site and CLI output.** A Polish user gets Polish, not
  transliterated English.

---

## 4. Proposals for the app itself

Ordered by impact per hour of work. Each names the file that would change.

### P1 — Streaming voice (highest impact)  ·  2–3 days
Replace the utterance pipeline with a duplex stream: `sounddevice` capture →
16 kHz frames → provider WebSocket → partial transcripts rendered as they
arrive, and TTS chunked on sentence boundaries so playback starts before the
reply is finished.
*Files:* `voice/__init__.py`, `voice/tts.py` (new `stream()`), `gui/app.py`.

### P2 — Screen vision  ·  1–2 days
A `see_screen` tool: capture the focused window (`mss`), downscale to ≤1280 px,
send as an image part alongside the current turn. Add a hotkey and a HUD
indicator so the user always knows when the camera is open — a vision feature
without a visible indicator is a privacy incident waiting to happen.
*Files:* `system/__init__.py` (new `capture` module), `agent.py` (tool).

### P3 — OS automation behind an allow-list  ·  3–4 days
`pyautogui` for input, `pygetwindow` for focus, but every action routed through
the same permission manifest the Crucible already enforces, logged to
`audit.jsonl` with coordinates and window title. Deny by default; the user
opts into a session. This is precisely where Brahma is most impressive and
most dangerous, and the verification story we already have is the differentiator.
*Files:* new `ultron/automation/`, `agent.py`, `audit`.

### P4 — GUI: make state visible  ·  2 days
The window currently shows a chat and a log. Three cheap additions transform
comprehension:
- a **status strip** under the header: provider, model, tokens this session,
  active MCP servers, skill count — grey when idle, amber when a tool runs;
- a **forge progress** panel that walks the four gates in order and marks each
  green as it passes, because "waiting 40 s with no feedback" is the worst part
  of using a forge;
- **audit as a timeline**, not a log dump: one row per mutation, diff on click.

### P5 — Sessions that survive a crash  ·  1 day
Autosave the conversation and the pending skill draft to `.ultron/session.json`
every few seconds; on start, offer to resume. Today a killed process loses the
whole context, which matters most exactly when something went wrong.
*Files:* `gui/app.py`, new `ultron/session.py`.

### P6 — Signed skill bundles  ·  2 days
`ultron skill export` → zip with manifest + code + SHA-256; `import` verifies
and re-runs the Crucible before registering. Turns the skill registry into
something shareable without turning it into an attack surface.
*Files:* `skills/__init__.py`, `cli.py`.

### P7 — Smaller, still worth it  ·  hours
- Tray icon with a quick-ask field and "pause autonomy".
- Keyboard-first chat: `⌘K` command palette over skills, `⌘↵` send.
- `ultron doctor --fix`: apply the safe subset of its own advice.
- Theme: a light variant that keeps the gold accent; right now it is
  near-black only, which is fine for a demo and tiring at 14:00.
- CLI: `--json` on every command so the app and scripts share one surface.
- Release notes: generate from `git log` between tags, so `ultron update`
  can show what changed *before* restarting.

## 5. Deliberate non-goals

- **An `.apk` that cannot run.** Shipping a wrapper around a PyQt6 shell
  would be a lie. A React Native or Kotlin client is a separate project, not a
  packaging change; until then the PWA is the honest answer.
- **Public accounts.** A desktop agent holding your files should not need a
  server-side identity to start. If sync ever arrives, it should be optional
  and end-to-end encrypted.
- **Autonomy by default.** `--yolo` exists because people ask for it. It should
  never be the thing you get without asking.

## 6. Suggested order

`P1 → P2 → P4 → P5 → P3 → P6 → P7`

Streaming voice and vision close the two gaps a user notices in the first
minute. P4 and P5 make the thing feel finished. P3 is the ambitious one and
should land only with the audit and permission work already proven.
