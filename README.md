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

## Quick start

Requirements: **Python 3.11+**, and for the RE arm **Node.js 22.23.4+ /
24.22.1+ / 26.12.1+** (REA's own requirement).

```bash
git clone <this repo> ultron && cd ultron
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[gui,test]"

cp .env.example .env        # add at least one provider key
python scripts/run_gui.py   # desktop app
```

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
pip install -e ".[test]"
pytest                      # 78 tests, ~2.5 s
```

Covers: crucible rejection of 7 dangerous patterns, skill hot-reload, forge
repair loop, patch rollback, verification-driven rollback, MCP framing against
a real fake server, agent tool protocol, memory/lessons. GUI tests skip
automatically on machines without Qt platform libraries.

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

Ultron itself is MIT — see [`LICENSE`](LICENSE).

## Roadmap

- [ ] Voice loop (STT/TTS) on top of the same agent
- [ ] Multi-skill plans with a DAG executor and step budgets
- [ ] Learned rules extracted from corrections automatically (opt-in)
- [ ] Skill marketplace export/import with signature verification
- [ ] Vercel/Supabase telemetry dashboard (read-only mirror of the audit log)
