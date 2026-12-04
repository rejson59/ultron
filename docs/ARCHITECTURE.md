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

## 7. Autonomy levels

| Level | Forge | Healing |
|---|---|---|
| `full` | install after verification | apply after verification, auto-rollback |
| `tiered` | install after verification | propose, apply on approval |
| `confirm` | propose only | propose only |

Set with `ULTRON_AUTONOMY` in `.env`.
