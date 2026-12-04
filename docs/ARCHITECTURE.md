# Ultron — architecture

Ultron is a self-modifying agent. That sentence only makes sense if the
mechanisms that let it rewrite itself are narrower, more verified and more
audited than the mechanisms that let it act on the world. This document
describes those mechanisms and the reasoning behind each constraint.

```
                    ┌─────────────────────────────────────────────┐
   user  ──────────►│  Agent (src/ultron/agent.py)                │
                    │  intent → skill / tool / forge / heal       │
                    └───────┬───────────────┬──────────────┬──────┘
                            │               │              │
                  ┌─────────▼──────┐ ┌──────▼───────┐ ┌────▼─────────┐
                  │ SkillRegistry  │ │   Forge      │ │   Healer     │
                  │ hot reload     │ │ synthesis    │ │ traceback →  │
                  │ lazy import    │ │ + repair     │ │ patch → verify│
                  └─────────┬──────┘ └──────┬───────┘ └────┬─────────┘
                            │               │              │
                            │        ┌──────▼───────┐      │
                            │        │  Crucible    │      │ PatchEngine
                            │        │ AST + sandbox│      │ backup/atomic/
                            │        └──────┬───────┘      │ rollback/history
                            │               │              │
                  ┌─────────▼───────────────▼──────────────▼─────────┐
                  │  Memory (SQLite): facts · rules · lessons · habits│
                  │  Audit (JSONL): every mutation, append-only       │
                  └───────────────────────────────────────────────────┘
```

## 1. The Crucible (why a subprocess is not a sandbox)

A generated skill is untrusted code. The Crucible applies, in order:

| Layer | What it stops |
|---|---|
| AST pass | `subprocess`, raw `socket`, `ctypes`, `eval`/`exec`, dunder introspection (`__subclasses__` chains), absolute paths, `..` traversal, references to `~/.ssh`, `~/.aws`, `.ultron`, credentials |
| Permission gate | network imports only when `permissions.network` is true; process APIs only when `permissions.subprocess` is true |
| Dependency check | missing packages are **reported**, never installed — self-modification must not mutate the interpreter environment |
| Sandboxed run | fresh temp dir as cwd/HOME/TMPDIR, minimal env, `-I` isolated interpreter |
| Resource limits | POSIX `RLIMIT_CPU`, `RLIMIT_AS`, `RLIMIT_FSIZE`, `RLIMIT_NPROC = 32`, `RLIMIT_CORE = 0`, wall-clock timeout |
| Result validation | every test case's return value is shape-checked and `expect` substrings are honoured |

What it does **not** promise: kernel-level isolation. A determined attacker
with local code execution can still do damage inside those limits (e.g.
exfiltrate through allowed HTTP). That is why network is a declared
permission you can switch off, and why every forged skill is audited and
readable in `.ultron/skills/<name>/skill.py`.

## 2. The Forge (synthesis with bounded attempts)

1. The goal, existing skill names and *lessons from previous failures* form
   the prompt. Lessons live in SQLite so a mistake is not repeated next week.
2. The model returns `{manifest, code, test_cases}` as JSON. The manifest is
   validated (name shape, description, permissions) — never trusted.
3. The Crucible runs the code. On failure the exact report goes back to a
   repair prompt, up to `max_attempts`, with a wall-clock budget.
4. On success the skill is written with a manifest, source and test corpus,
   then registered — usable immediately, without restarting Ultron.

A failed forge is not silent: the audit log gets the failure and the memory
gets a lesson. A "successful" forge means the code passed static analysis
*and* dynamic tests in a resource-limited child process.

## 3. The Healer (self-patching with proof)

Self-patching is the most dangerous capability in the system. Ultron's design
choices, and the failure they prevent:

- **Whole-file output, not a diff.** A diff has to be located and spliced;
  every splice is a chance to corrupt code silently. The model returns the
  entire file, the engine validates it and replaces it atomically.
- **Atomic writes.** Backup → temp file → `os.replace`. A crash mid-write
  cannot leave a half-file.
- **Symbol preservation.** A patch that deletes a top-level function or class
  is rejected before it reaches disk.
- **Protected files.** The patch engine cannot edit itself, the healer, the
  Crucible, `pyproject.toml`, or tests.
- **Automatic rollback on failed verification.** If the caller supplies a
  verifier (by default: the project's test suite) and it fails, the patch is
  reverted immediately and the outcome says so.
- **Concurrency guard.** If the file changed on disk since the patch was
  proposed, the patch is refused.
- **History.** Each patch records its diff, target, backup path and status;
  `ultron patches --rollback <id|latest>` undoes it later.

## 4. Skill loading (and a fresh bug worth documenting)

The first implementation used `importlib.util.spec_from_file_location`.
During end-to-end testing a healed skill kept executing its *old* body. Root
cause: CPython validates cached bytecode by `(path, mtime)`, and Ultron
rewrites skills in place, often within the same timestamp tick. Verification
ran one version; execution ran another.

`src/ultron/skills/loader.py` now compiles skill source in memory and never
consults `__pycache__` for skills. This is exactly the class of bug the
Crucible is meant to catch — and it was caught by testing the real flow
rather than the happy path.

## 5. Memory and rules

- **facts** — durable notes, keyword recall with access counting.
- **rules** — behavioural directives ("always answer in Polish") injected
  into every system prompt. Behaviour changes without code changes.
- **lessons** — what failed and why, surfaced to the Forge and Healer before
  the next attempt.
- **events** — habit signals; repeated patterns become suggestions.

## 6. Reverse engineering arm

The REA integration is two pieces:

- `re/mcp_client.py` — a dependency-free MCP stdio client (JSON-RPC,
  size-capped responses, deadline per request, drained stderr, minimal env).
- `re/playbook.py` — the investigation protocol: frame → map → trace →
  evidence ledger → reconstruct → verify on a corpus → report. This is the
  distilled method from studying REA: reverse engineering produces evidence
  and a *verified* reconstruction, not vibes.

## 7. Retrieval (why recall needed three mechanisms)

A single embedding over bag-of-words failed on Polish, for a concrete reason:
"hela" and "Helios" share no token, and "heliosie" and "helios" share no token
either once tokenisation is naive. Three additions fixed it, in order of
impact:

1. **Light stemming** — a suffix table (longest match first, minimum stem of
   four characters) collapses inflection: `heliosie → helios`, `raporty →
   raport`. Short words are left alone so `dom` does not become `d`.
2. **Character trigrams** — padded 3-grams (`^he`, `hel`, …) catch what
   stemming cannot, at 0.25 weight against 1.0 for a full token match.
3. **Query expansion** — a small Polish synonym lexicon maps question forms
   ("w jakim języku") onto the vocabulary memories are written in ("po
   polsku"). Without it, the shared tokens simply did not exist.

Measured on the fixture set: **5/5 queries return the right memory in the top
3**. BM25 stays at 0.55 weight; the semantic component re-ranks, it does not
replace lexical matching.

## 8. MCP hub

`mcp/manager.py` is a registry of servers with three deliberate constraints:

- **Command allow-list** — only `npx`, `node`, `uvx`, `python`, `deno`, `bun`,
  `docker`, `rea` may be spawned. A config file is not a trusted input.
- **Lazy start, pooled clients** — a server starts on first tool use, not at
  boot, so an offline recipe never delays startup.
- **Namespacing** — tools are exposed to the model as `server__tool`, so two
  servers can both offer `search` without collision.

`mcp/recipes.py` ships eight known-good configurations. The allow-list is
enforced in `client()`, which is the only path to a subprocess.

## 9. The phone (API + PWA)

`api.py` is deliberately dependency-free: `http.server` plus a hand-written
RFC 6455 frame reader. That keeps the frozen binary small and means there is no
web framework version to audit.

Security boundary: **loopback is trusted, everything else is not.**

- The token is generated on first run, stored `0600` in `.ultron/api_token`,
  and compared with `secrets.compare_digest`.
- It may arrive as `Authorization: Bearer …`, `X-Ultron-Token`, or a `?token=`
  query parameter — the last one exists because browsers cannot set headers on
  a WebSocket handshake.
- `/healthz` is the only public route; it returns no state.

Chat streams as `{"type":"start"}` → many `{"type":"delta"}` → `{"type":"done"}`
over `/ws`, so the phone renders tokens as they arrive. The PWA is served from
`ultron/web`, works offline for the shell (service worker caches assets, never
API responses), and is installable via the manifest.

A real bug worth recording: the handler originally tested
`"upgrade" in headers["Upgrade"].lower()`. The header's *value* is
`"websocket"`, which does not contain the word "upgrade" — so every handshake
fell through to a 404. The integration test that compares `Sec-WebSocket-Accept`
against RFC 6455's own example key caught it.

## 10. Documents

One module, four formats, one shared contract (`DocumentResult`). The detail
that matters: **fpdf2's built-in Helvetica has no Polish diacritics**, so a
naive PDF writer silently drops `ł`, `ą`, `ś`. `find_unicode_font()` locates
DejaVu/Liberation/Arial, embeds it, and falls back to transliteration with an
explicit note in the summary rather than pretending the text survived.

Second trap: `multi_cell` defaults to `new_x=RIGHT`, so a second call overflows
the page edge and raises "Not enough horizontal space". Every call passes
`new_x="LMARGIN", new_y="NEXT"`.

## 11. Autonomy levels

| Level | Forge | Healing |
|---|---|---|
| `full` | install after verification | apply after verification, auto-rollback |
| `tiered` | install after verification | propose, apply on approval |
| `confirm` | propose only | propose only |

Set with `ULTRON_AUTONOMY` in `.env`.
