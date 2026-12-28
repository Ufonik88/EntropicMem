<p align="center">
  <img src="docs/assets/logo.png" width="320" alt="EntropicMem logo: a luminous network of connected nodes around a glowing core, with dissolving particles on one edge">
</p>

# EntropicMem: Standalone Agent Memory System

> A self-contained knowledge engine for Hermes Agent. SQLite memory, Markdown vault, visual graph, and a 38-command knowledge loop. Install from the Hermes plugin catalog or via `/learn`.

> **Public repo.** Never commit personal data: real names beyond the maintainer handle, home paths, emails, IPs, employer or client details, or memory/graph exports. See [CONTRIBUTING.md](CONTRIBUTING.md) for the rule and the pre-commit checklist.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Hermes Agent](https://img.shields.io/badge/Hermes-Agent-blue.svg)](https://hermes-agent.nousresearch.com)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![CI](https://github.com/Ufonik88/EntropicMem/actions/workflows/test.yml/badge.svg)](https://github.com/Ufonik88/EntropicMem/actions/workflows/test.yml)

---

## What It Is

A Hermes Agent memory provider and skill delivering a complete, standalone knowledge system:

| Component | What it does |
|-----------|--------------|
| **Memory engine** | Durable facts with FTS5 search, dedup, versioning, audit log, quarantine |
| **Episodic memory** | Session summaries with time-windowed recall |
| **Knowledge triples** | Subject, predicate, object graph with neighbors, paths, inconsistency checks |
| **Embeddings** | Optional `all-MiniLM-L6-v2` vectors with hybrid FTS and vector recall. Opt-in (`embeddings_enabled: true`), because first use downloads the model. The v3 line adds a fail-soft query-embedding seam behind `embeddings.enabled` (EM-412) |
| **Vault** | Human-browsable, linked, domain-organized Markdown notes |
| **Index** | Vault FTS5 plus graph edges powering cited retrieval |
| **Visual graph** | Self-contained D3 galaxy HTML export with lazy wikilink resolution |
| **MemoryProvider plugin** | 9 `entropicmem_*` tools and 6 lifecycle hooks wired into Hermes |
| **MCP server** | The same nine tools over stdio for OpenBot and other MCP clients, with no network call by default (optional Sentry error reporting is off unless both `SENTRY_DSN` and the explicit `ENTROPICMEM_ERROR_REPORTING=1` plugin reporting consent are set) |

## The v3 Line

The v3 storage and retrieval core lives under `plugins/entropicmem/scripts/em/` (schema v3, typed config). Fresh Hermes installs and MCP homes are created as v3 stores; an existing v2 store is served as-is with the v2 engine and is never migrated automatically (`entropicmem memory upgrade --yes` is the explicit cutover). v3 retrieval and the async prefetch service are on by default since 3.1.0; set `ENTROPICMEM_V3_RETRIEVAL=0` to force the legacy scoring path. Key pieces:

| Card | What it is |
|------|------------|
| **EM-407** | Typed config (`em/config.py`): one defaults source for the provider, the CLI and the dashboard schema |
| **EM-212** | Plugin namespace isolation: the six shared-name engine modules moved under `em_internal/` |
| **EM-303** | Embedding backends, async embedding jobs and the vector cache: `fastembed` / `sentence-transformers` / `openai_compat`, model identity in `meta.embedding_model`, stale-model skips surfaced in search diagnostics |
| **EM-410** | Cron & worker: the provider runs a background `JobWorker` — gated on `jobs.run_in_primary` / `jobs.run_in_cron`, bounded by `jobs.cron_budget_s`, held off while a turn's prefetch is in flight |
| **EM-412** | Query embedding wired into the v3 read paths behind `embeddings.enabled`: one fail-soft seam (`em/embeddings/query.py`) serves the tool search path, `PrefetchService` and the facade's v3 recall |

**New stores use v3.** New `entropicmem-mcp` homes and fresh Hermes installs are
created as v3 stores, with the full nine-tool surface from the first call.
Existing v2 Hermes stores stay on v2 until the explicit migration
(`entropicmem memory upgrade --yes`).

**How the query-embedding seam works (EM-412).** The provider builds one `QueryEmbedder` per session — only when `embeddings.enabled` is on and the store is v3 — and hands it to the three read sites. Every call runs the backend on a short-lived daemon thread the seam joins for at most `timeout_s`, **default 20 s** (matching `openai_compat`'s per-call socket timeout, so the local backends gain the hard bound they shipped without). A raise, a timeout or an unavailable service returns `None` and the caller serves the lexical result — hard fail-soft, so an embed can neither break nor stall a search. A call arriving while a previous embed is still running past its bound fast-fails instead of queueing behind it, so a hung backend costs one bound, not one per search. Calls are counted per session and summarized at `shutdown`, so a potentially paid backend's usage stays visible. With v3 retrieval disabled (`ENTROPICMEM_V3_RETRIEVAL=0`) — or on a v2 store — no backend is selected and the served paths are byte-identical.

Status and what's next: [MASTER_TODO.md](MASTER_TODO.md) and [docs/plan/REMAINING_PLAN.md](docs/plan/REMAINING_PLAN.md).

## Screenshots

![EntropicMem visual graph](docs/assets/banner.png)

| | |
|---|---|
| ![Graph galaxy view](docs/assets/graph-galaxy.png) | **Graph galaxy view:** the D3 visual graph colored by domain or community. |
| ![Note modal](docs/assets/note-modal.png) | **Note modal:** full note body with wikilink navigation and tag chips. |
| ![CLI recall](docs/assets/cli-recall.png) | **CLI recall:** fact search with explainable `why_retrieved` reason tokens. |
| ![Timeline](docs/assets/timeline.png) | **Timeline:** chronological fact and episode view with date filters. |
| ![Prefetch context](docs/assets/prefetch-context.png) | **Prefetch context:** relevance-filtered facts injected into a turn. |

## Install

### Option A: Hermes plugin catalog (recommended)

```bash
hermes plugins install entropicmem
```

Then wire the provider in `~/.hermes/config.yaml` and bootstrap a vault:

```yaml
memory:
  provider: entropicmem
```

```bash
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py init
```

Full detail: [docs/SELF_INSTALL.md](docs/SELF_INSTALL.md).

### Option B: `/learn` skill flow

```bash
/learn https://github.com/Ufonik88/EntropicMem
```

The agent fetches the repo, installs the skill and plugin, bootstraps the vault, and smoke-tests in one pass. Follow [skills/entropicmem/SETUP.md](skills/entropicmem/SETUP.md) for the bootstrap checklist.

### Option C: `pip install` from the release wheel (engine + provider in one distribution)

```bash
pip install https://github.com/Ufonik88/EntropicMem/releases/download/v3.1.2/entropicmem-3.1.2-py3-none-any.whl
```

The wheel and the sdist are attached to every release by
`.github/workflows/release.yml`; the package is not on PyPI yet, so the wheel
URL is the install line (it needs no registry account and no `git`).

The package declares the host's `hermes_agent.memory_providers` entry point
(`entropicmem = entropicmem_plugin:register`) and ships the engine's flat modules, the
`em.*` packages and the plugin directory as the `entropicmem_plugin` package, so
`hermes memory setup` lists `entropicmem` the same way a catalog install does. It
requires a host with `spawn_context_thread` and `RecallStatus` (`requires_hermes:
">=0.21.3"`). The base install is stdlib-only; the optional extras are opt-in:

| Extra | Adds |
|---|---|
| `entropicmem[semantic]` | `fastembed` — the ONNX embedding backend (no torch) |
| `entropicmem[semantic-st]` | `sentence-transformers`, `numpy`, `scikit-learn` — the v2 semantic re-ranker stack |
| `entropicmem[graph]` | `graphviz` for the DOT renderer |
| `entropicmem[security]` | `cryptography` for the encrypted store |
| `entropicmem[serve]` | `fastapi` + `uvicorn` for `graph serve` |
| `entropicmem[dev]` | `pytest` + `ruff` for developing this repo |

Full detail: [docs/SELF_INSTALL.md](docs/SELF_INSTALL.md).

## Works with your agent harness

The same MCP stdio server OpenBot uses (`entropicmem-mcp`) plugs into Claude
Code, Codex, OpenCode, Gemini CLI, Cursor, VS Code, the grok CLI, OpenClaw and
MausBot — and Hermes uses EntropicMem natively as its memory provider.
Copy-paste configs for each, plus the honest status for OpenAI dots (which
reaches local tools only through delegated Codex tasks):
[docs/HARNESSES.md](docs/HARNESSES.md).

### Orca ADE

Orca installs EntropicMem as a plugin and adds `entropicmem` to the agents it
launches. `uv` is the one prerequisite; the package is not on PyPI, so the
plugin runs it with `uvx` from this repository:

```bash
brew install uv        # macOS; see uv's install page for Linux and Windows
```

**Settings → Plugins → Add plugin → From Git URL** → paste
`https://github.com/Ufonik88/EntropicMem` → install and enable, then turn the
server on under **Settings → MCP servers → From plugins**. The first launch
builds the package once;
`uvx --from "git+https://github.com/Ufonik88/EntropicMem@v3.1.2" entropicmem-mcp --version`
pre-warms it. Full notes, the store location and the manual fallback:
[docs/ORCA.md](docs/ORCA.md).

## Quickstart

All commands run through the engine CLI under the plugin directory, `python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py`:

```bash
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py init                       # Bootstrap vault + memory engine
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py ingest "https://..."       # One chunked note under Sources/ (+ pending claims)
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py query "topic" --top-k 10   # Cited vault search
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py recall "durable fact"      # Memory engine search
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py remember "durable fact"    # Store in memory engine
python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py graph export --format html # Galaxy graph (./export/graph.html)
```

## Repository Layout

```
EntropicMem/
├── plugins/entropicmem/         # Hermes MemoryProvider (9 tools, 6 hooks) + engine
│   ├── __init__.py              # Thin host shell (register + MemoryProvider import)
│   ├── config_schema.py         # Dashboard config schema (flat_json; EM-407)
│   ├── _backend.py              # Path resolution helpers
│   ├── plugin.yaml              # Catalog manifest
│   ├── scripts/                 # Engine + CLI (stdlib-only core)
│   │   ├── memory_engine.py     # SQLite FTS5 memory engine
│   │   ├── vault.py             # Markdown vault operations
│   │   ├── index.py             # Vault FTS5 index + graph edges
│   │   ├── retrieval.py         # Composed retrieval stack
│   │   ├── em/graph/            # Graph model, renderers + viewer assets (EM-605)
│   │   ├── graph_static.py      # Hardened stdlib server for `graph serve`
│   │   ├── policy.py / pii.py   # Write policy + PII redaction
│   │   ├── embeddings.py        # Vector search (optional)
│   │   ├── em/                  # v3 storage + retrieval core + typed config (in development)
│   │   │   └── mcp_server.py    # MCP stdio server for OpenBot (stdlib only)
│   │   ├── em_internal/         # The six shared-name engine modules (EM-212)
│   │   └── entropicmem.py       # CLI
│   └── README.md                # Plugin quick reference
├── integrations/openbot/        # Marketplace listing bundle + submission notes
├── skills/entropicmem/          # /learn skill: instructions + references + templates
│   ├── SKILL.md                 # Agent instructions (loaded by /learn)
│   ├── SETUP.md                 # First-run bootstrap checklist
│   ├── references/              # Agent-facing docs (memory model, integration)
│   └── templates/vault/         # Seed vault skeleton used by `init`
├── scripts/graph_server/        # FastAPI graph server (Host allowlist, CSP, token)
├── evals/                       # Eval framework: ci + hard suites, baselines, perf bench
├── benchmarks/                  # Frozen recall benchmark (corpus, probes, runner)
├── docs/                        # User-facing docs (see index below)
├── tests/                       # 3,400+ tests
└── .github/workflows/test.yml   # CI: pytest (3.10 to 3.14) + ruff + plugin validate
```

The engine lives under `plugins/entropicmem/scripts/` so the plugin directory is self-contained: a catalog install (`hermes plugins install entropicmem`) carries the full engine with it. The skill directory holds only instructions, references, and vault templates.

## Configuration

All settings live under `plugins.entropicmem` in `~/.hermes/config.yaml`. Every key is optional; the schema is declared in [`plugins/entropicmem/config_schema.py`](plugins/entropicmem/config_schema.py) and its defaults come from the typed model in `plugins/entropicmem/scripts/em/config.py` (EM-407). Dashboard-written settings arrive as `$HERMES_HOME/entropicmem/config.json` (flat JSON; one step in the read order).

```yaml
plugins:
  entropicmem:
    vault_path: ~/.hermes/entropicmem/vault
    memory_db: ~/.hermes/entropicmem/memory.db
    prefetch_token_budget: 1500
```

| Key | Default | What it does |
|-----|---------|--------------|
| `vault_path` | `~/.hermes/entropicmem/vault` | Vault directory for Markdown notes |
| `index_db` | `~/.hermes/entropicmem/index.db` | Vault index SQLite path (FTS + graph edges) |
| `memory_db` | `~/.hermes/entropicmem/memory.db` | Memory engine SQLite path (facts, episodes, triples) |
| `min_relevance_score` | `0.35` | Minimum combined relevance for prefetch injection (0.0 to 1.0) |
| `max_prefetch_results` | `5` | Maximum facts injected per turn |
| `prefetch_token_budget` | `1500` | Maximum characters of prefetch context per turn |
| `dedup_window` | `5` | Do not repeat a fact within N turns |
| `enabled_domains` | `[]` | Domains to draw prefetch from (empty means all) |
| `high_relevance_threshold` | `0.7` | High tier for progressive disclosure |
| `medium_relevance_threshold` | `0.4` | Medium tier for progressive disclosure |
| `context_window_turns` | `3` | Recent turns used to build the context-aware query |
| `context_query_mode` | `current` | Enhanced query: `current` (query only) or `concat` (prior user turns) |
| `progressive_disclosure` | `false` | Tiered relevance caps in prefetch (max 2/3/5) |
| `max_context_query_length` | `1000` | Maximum length of the context-enhanced query |
| `cache_conversation_context` | `true` | Cache prefetch results with conversation awareness |
| `cache_ttl_seconds` | `300` | Prefetch cache TTL |
| `auto_extract_enabled` | `false` | Background regex fact extraction per turn (off by default) |
| `session_end_capture` | `true` | Flush a session digest episode when a session ends |
| `turn_cadence_flush_turns` | `40` | Flush a partial digest every N turns (0 disables) |
| `turn_cadence_min_interval_sec` | `1800` | Minimum seconds between cadence digest flushes |
| `session_extract_pending` | `true` | Run quarantine-first extraction at session end |
| `core_memory_enabled` | `true` | Inject Core Memory (Persona / User Profile); where is set by `core_inject_mode` |
| `core_inject_mode` | `system_prompt` | `system_prompt`: Core Memory goes into the system prompt once and prefetch carries only a change delta; `prefetch`: legacy full block every turn |
| `core_memory_writable` | `false` | Allow `entropicmem_profile` to modify Core Memory |
| `prefetch_denied_sources` | `["auto_extracted", "test"]` | Fact source tags excluded from prefetch (add your own internal tags in config) |
| `locale_packs` | `[]` | Opt-in region-specific PII patterns (e.g. `["za"]`); empty scans the generic patterns only |
| `owner_user_ids` | `[]` | Gateway `user_id`s that own this profile; any other user runs in guest mode (no `sensitive`/`secret` facts, no `guest_hidden_domains`). Empty = shared pool with a one-time warning. Interim guard, not full per-user isolation |
| `guest_hidden_domains` | `["People", "Finance"]` | Domains never prefetched for guest users |
| `allow_agent_consolidate` | `false` | Previously let the removed legacy consolidate tool archive for real; the tool path previews only now (`entropicmem_review` → `consolidate_preview`), so the real consolidate stays CLI-only (`entropicmem consolidate --confirm`) |
| `mirror.background_review` | `false` | Also mirror built-in `memory` writes whose origin is `background_review` |
| `decay_enabled` | `true` | Temporal decay scoring in recall |
| `decay_half_life_days` | `90` | Half-life for memory decay |
| `decay_floor` | `0.5` | Minimum decay factor; non-durable facts are never erased |
| `evergreen_domains` | `["People"]` | Domains whose facts never decay |
| `touch_on_inject` | `true` | Bump `last_accessed` for injected facts (background write) |
| `reinforcement_boost` | `0.1` | Score boost per fact access (capped) |
| `reinforce_on_recall` | `false` | Bump access count on recall hits |
| `embeddings.enabled` | `false` | v3 line: opt the query-embedding seam into the read paths (EM-412); off = byte-identical v2 behavior |
| `embeddings.backend` | `auto` | v3 line: `auto` (first available), `fastembed`, `sentence_transformers`, `openai_compat`, `none` |
| `embeddings.model` | `BAAI/bge-small-en-v1.5` | v3 line: the embedding model; switching it queues an `embed_backfill` job |
| `jobs.run_in_primary` | `true` | v3 line: run the background `JobWorker` in the primary process (EM-410) |
| `jobs.run_in_cron` | `true` | v3 line: run the `JobWorker` from the cron worker |
| `jobs.cron_budget_s` | `120` | v3 line: wall-clock budget for one cron job run (5–3600) |

Smart context details (how relevance scoring, dedup, and progressive disclosure work): [skills/entropicmem/references/HERMES_INTEGRATION.md](skills/entropicmem/references/HERMES_INTEGRATION.md).

## Memory Model

Five cooperating layers, full model in [docs/MEMORY_MODEL.md](docs/MEMORY_MODEL.md):

| Layer | Where | Purpose |
|-------|-------|---------|
| **Hot cache** | `Wiki-Cache.md` | Instant orientation each session |
| **Facts** | `~/.hermes/entropicmem/memory.db` | Durable facts, episodes, triples, embeddings |
| **Vault** | Markdown files | Human-browsable, linked, domain-organized |
| **Index** | `~/.hermes/entropicmem/index.db` | Vault FTS5 + graph edges for retrieval |
| **Graph** | `export/graph.html` | D3 galaxy visualizer |

**Explainable recall:** every `recall()`, `recall_with_relevance()`, and `recall_hybrid()` hit carries a `why_retrieved` field, a deterministic list of reason tokens (`exact`, `fts`, `vector`, `recency`, `importance`, `triple`, `domain`; the LIKE fallback path also reports `fts`) so you can audit why a fact surfaced. The `entropicmem_search` tool exposes it in its JSON output (`why`; the v2-shaped `why_retrieved` key is still emitted for compatibility).

**Recall benchmark:** run `PYTHONPATH="plugins/entropicmem/scripts" python3 benchmarks/run_recall_bench.py` to measure `precision@5` and `MRR` against a frozen 98-fact corpus with 20 probes. CI enforces a floor (`precision@5 >= 0.50`, `MRR >= 0.50`).

## Commands

38 top-level commands in 10 groups. Full reference: [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md). Invocations use `python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py <command>`.

| Group | Commands |
|-------|----------|
| Vault & knowledge | `init`, `ingest`, `ingest-pile`, `query`, `note`, `research`, `lint`, `moc`, `hotcache`, `open`, `vault lint` |
| Memory engine | `remember`, `recall`, `forget --confirm`, `memory stats/list/project/reindex/upgrade` (`stats` shortcut), `doctor`, `extract`, `reinforce`, `history`, `consolidate --confirm` |
| Episodic & triples | `episode add/list/stats`, `triple extract/list/stats/neighbors/path/inconsistencies` |
| Index & graph | `index rebuild/refresh/status`, `graph export/serve/show` |
| Vectors & time | `embed --rebuild`, `timeline` |
| Security | `security enable/disable/status/fix-permissions`, `patch-core` |
| Portability | `export`, `import [--trust-unverified]` |
| Provenance & sync | `migrate`, `shared-init`, `publish`, `pull` |
| Governance | `audit [verify]`, `pending list/promote/discard/prune` |
| Jobs | `worker run` |

## Hermes Integration

```yaml
# ~/.hermes/config.yaml
memory:
  provider: entropicmem
```

- **Interactive tools (nine):** `entropicmem_remember`, `entropicmem_search`, `entropicmem_update`, `entropicmem_forget`, `entropicmem_timeline`, `entropicmem_entity`, `entropicmem_profile`, `entropicmem_review`, `entropicmem_stats`, plus the built-in `memory` tool. The legacy tool names (`entropicmem_recall`, `entropicmem_query`, `entropicmem_patch_core`, `entropicmem_get`, `entropicmem_consolidate`) were removed in 3.1.0; calling one answers `Unknown tool`. Use the nine names above.
- **Prefetch injection:** relevant facts are prefetched into `<memory-context>` each turn. These are system-injected context, not user input.
- **Lifecycle hooks (6):** `on_memory_write` mirrors built-in `memory` tool writes into the engine; `on_session_switch` tracks session state and resets caches — a rewound switch (host `/undo`) queues a `retract_turns` job that soft-deletes the undone turn's turn-stamped memories (restorable through `entropicmem_review`); `on_session_end` writes an extractive session digest episode (idempotent per session) and runs quarantine-first extraction; `on_turn_start` flushes a partial digest every N turns for always-on sessions; `on_pre_compress` checkpoints a standing-constraints digest before context compression (fail-closed checkpoint API v2); `on_delegation` records a redacted delegation episode and, on v3 stores, queues extraction over it with a 0.6 confidence cap. Config under `plugins.entropicmem` (`session_end_capture`, `turn_cadence_flush_turns`, `turn_cadence_min_interval_sec`, `session_extract_pending`), see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Cron:** Hermes cron runs execute with memory writes disabled; persist durable facts through the CLI or the MemoryEngine API (deterministic, no LLM), never through interactive memory tools.
- **Full integration guide:** [skills/entropicmem/references/HERMES_INTEGRATION.md](skills/entropicmem/references/HERMES_INTEGRATION.md).

## OpenBot Integration

OpenBot connects over a local MCP stdio server that exposes the same nine
`entropicmem_*` tools. Nothing leaves the computer, and no key is needed:

```bash
pipx install https://github.com/Ufonik88/EntropicMem/releases/download/v3.1.2/entropicmem-3.1.2-py3-none-any.whl
# or, with git on the machine:
pipx install "git+https://github.com/Ufonik88/EntropicMem@v3.1.2"
```

Then, in OpenBot: **Settings → MCP servers → Connect to a custom MCP**. Name it
`entropicmem`, choose `stdio`, command `entropicmem-mcp`, no arguments. A new
home is created at `~/.entropicmem` as a v3 store; an existing store is served
as-is and is never migrated automatically.

The server also runs from a checkout with
`PYTHONPATH=plugins/entropicmem/scripts python3 -m em.mcp_server`.

Full guide: [docs/OPENBOT.md](docs/OPENBOT.md). Marketplace bundle:
[`integrations/openbot/plugin.json`](integrations/openbot/plugin.json)
(listing PR: [openbot-hub/openbot#37552](https://github.com/openbot-hub/openbot/pull/37552),
opened at `v3.1.0`; this repo's bundle now names `v3.1.2`).

## Security

- **Write policy:** secret and credential content is blocked. High-confidence `api_key` / `password` findings are auto-redacted; other PII types are recorded as warn-only findings. Auto-extracted facts are quarantined as pending until promoted.
- **Prompt-injection screen:** vault retrieval and prefetch, `recall`, and `get` tool payloads pass a local injection screen. Flagged content ships with a prominent warning marker rather than being dropped (flag-with-warning, fail-open by design: if the screen itself fails, text ships unmarked).
- **Vault path containment:** vault writes are confined to the resolved vault root.
- **Graph viewer:** note markdown is sanitized against stored XSS (rendered HTML from `marked` and lazy-fetched bodies pass a client-side sanitize pass).
- **Graph server:** loopback-only bind enforced at startup; a non-loopback bind is refused unless `ENTROPICMEM_GRAPH_EXPOSE=1` explicitly opts in, and read endpoints then require the `X-EntropicMem-Token` header. `/refresh` always requires the token. The token is `ENTROPICMEM_GRAPH_TOKEN` or, when unset, a random per-run token written owner-only to `~/.hermes/entropicmem/graph_server.token`. A Host-header allowlist (DNS-rebinding guard) and a strict Content-Security-Policy apply to every response. `entropicmem graph serve` (stdlib, no token) enforces the same bind rule, Host allowlist and CSP, and serves only `graph.html`/`graph.json`. See [docs/VISUALIZER.md](docs/VISUALIZER.md).
- **Destructive gates:** `forget` and `consolidate` require `--confirm`; both auto-backup before running.
- **Forget removes the vault copy too:** `entropicmem_forget` / `entropicmem forget --confirm` removes the generated Markdown note (only when it is still agent-written and unchanged) and its index rows, and returns `vault_note_kept` or a warning if a human-edited note was left in place. The v3 store row moves to the terminal `deleted` state and stops being recalled; backups and version/audit history keep their copies.
- **Transcript storage and retention (v3):** when `formation.mode` is not `off`, the provider appends redacted user/assistant text to `transcript_chunks` so the extraction jobs can read sealed windows; with the default `formation.mode: off` nothing is captured. Secrets are removed before storage, and the `maintenance` job deletes chunks older than `privacy.transcript_retention_days` (default 30), keeping chunks for sessions that still have an unsummarised episode.
- **Encryption at rest (opt-in):** `entropicmem security enable` checkpoints the WAL and encrypts `memory.db`, EntropicMem-owned vault files (seeded files, generated maps/projection pages, and notes carrying an EntropicMem frontmatter key or auto-section marker) and owned backups under `backups/`, then removes the derived `index.db` (rebuild with `entropicmem index refresh` after disabling). Unrelated vault notes, foreign `*.enc` files and hand-made backup files are left alone; every target is collision-checked before anything changes. While the marker exists, the store refuses to open or be created and the provider fails soft with no memory; `security disable` refuses to overwrite an existing plaintext file at any restore target. For legacy version-1 markers written by 3.0.4–3.1.0, disable restores every vault/backup `*.enc` that decrypts under the old key regardless of note author, leaves foreign encrypted files untouched, and preserves `.salt` and `.encrypted` until the legacy marker's file count is fully accounted for. See [docs/BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md).
- **Audit log:** every write is append-only audited.
- **Backups:** AES-256-CBC encrypted before cloud upload. See [docs/BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md).

## Network Access

EntropicMem's memory engine, vault and Hermes integration run locally and make no network calls by default (disabled embeddings select a no-op backend; no model is downloaded). These are the exceptions, and each is either opt-in or triggered by you:

| What | When | Where it connects |
|---|---|---|
| Vector embeddings | only with `embeddings_enabled: true` (provider) or `ENTROPICMEM_EMBEDDINGS=1` (CLI), or the CLI's `query --semantic` | first use downloads `all-MiniLM-L6-v2` from Hugging Face |
| v3 query embedding | with `embeddings.enabled` on a v3 store (EM-412) | first use downloads the configured model (default `BAAI/bge-small-en-v1.5`) from Hugging Face |
| `ingest <url>` | when you ingest a URL | that URL, and redirects only to validated public hosts (never loopback, private or metadata addresses) |
| Graph HTML (`graph export`) | when you open the exported file | the browser loads D3 (d3js.org), marked (cdn.jsdelivr.net) and fonts (fonts.googleapis.com, fonts.gstatic.com) |
| `graph serve` / graph server | when you start it | none outbound; serves on loopback only by default |
| Encrypted backup upload | when you run the backup job | your configured rclone remote |
| Optional Sentry error reporting (MCP server) | only when both `SENTRY_DSN` and explicit `ENTROPICMEM_ERROR_REPORTING=1` consent are set | your configured Sentry project endpoint (exception type/message/stack and MCP method only; never tool arguments or results) |

Also: the shared publish store lives at `$HERMES_HOME/entropicmem-shared/` (the root home in profile mode), and `graph export` writes to `./export` in the current directory unless you pass `--output-dir`.

## Known Limitations

Each bullet names the store it applies to. The **v2 engine** serves existing v2 stores until they are migrated; the **v3 engine** (`em/`) serves fresh installs and migrated stores. The v2-engine items are pinned by strict `xfail` tests in `tests/regressions/test_findings_v27.py`, which will start failing (xpass) once each is fixed.

- **Synonym / paraphrase recall (both stores, unless embeddings are enabled).** Retrieval is lexical (FTS5) unless an embedding backend is installed and enabled (`embeddings.enabled: true`). A query that shares no words with the stored fact ("what city am I based in?" against "The user lives in Cape Town") returns nothing. The v3 retrieval line has semantic fusion and is on by default since 3.1.0, but no embedding backend is installed by default, so recall is lexical in practice.
- **Per-user isolation (v2 engine only).** On v2, `owner_user_ids` is an interim owner/guest guard and every user of a profile shares one memory pool. The v3 engine scopes every row by profile/user/chat under the §3.5 read rule (F-004 resolved on the v3 line, 2026-10-17); migrate a v2 store to get that isolation.
- **Prefetch (v2 vs v3).** On v2, `queue_prefetch` is a no-op and prefetch runs inline on the caller. On v3 the prefetch service is used by default since 3.1.0 (`ENTROPICMEM_V3_RETRIEVAL=0` returns to the legacy path); the candidate pool it computes is not consumed by the provider yet - only its topic state is.
- **Episodes are stored but not recalled (v2 engine only).** Session digests land in the timeline, but v2 `recall()` does not surface them. The v3 retrieval line has an episodic candidate generator, so episodes reach recall there.
- **Validator warnings (both).** `hermes plugins validate` prints two "declared but not registered" warnings for `provides_tools`/`provides_hooks`. They are kept on purpose: the Hermes catalog review verifies the plugin against those lists, and the warnings come from the validator not seeing tools a MemoryProvider exposes through `get_tool_schemas()`.

## Documentation

| Doc | Content |
|-----|---------|
| [SETUP.md](SETUP.md) | First-run bootstrap checklist |
| [docs/SELF_INSTALL.md](docs/SELF_INSTALL.md) | Catalog and `/learn` install, verification, uninstall |
| [docs/MEMORY_MODEL.md](docs/MEMORY_MODEL.md) | The five-layer memory model + write policy |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Component architecture, storage layout, data flow, and the v3 `em/` storage core |
| [docs/V3_FOUNDATIONS.md](docs/V3_FOUNDATIONS.md) | The v3 storage core: layers, the ten invariants, recipes, repo guards, recorded deviations |
| [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md) | All commands and subcommands |
| [docs/VISUALIZER.md](docs/VISUALIZER.md) | Graph UI: zoom, overlays, wikilink resolution, security model |
| [docs/BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md) | Encrypted backup + restore drill |
| [MASTER_TODO.md](MASTER_TODO.md) | **Start here** (agents and humans): where the project is, what is in flight, what is next, the gates, and the document-control rule |
| [docs/MARKETPLACE.md](docs/MARKETPLACE.md) | The Hermes Marketplace entry: the pin-is-the-release rule, the owner-gated release procedure, catalog PR mechanics, and the pitfalls |
| [docs/OPENBOT.md](docs/OPENBOT.md) | OpenBot: the local MCP server, its nine tools, custom-MCP setup, and the marketplace listing submission |
| [docs/ORCA.md](docs/ORCA.md) | Orca ADE: installing the Git-URL plugin, the uv prerequisite, the shared store, updates and the manual fallback |
| [docs/plan/REMAINING_PLAN.md](docs/plan/REMAINING_PLAN.md) | **Project status** (§2 state, §11 how to pick it up), what is left of the v3 plan, and the rules for doing it in small chunks |
| [docs/plan/NEXT_CHUNK.md](docs/plan/NEXT_CHUNK.md) | The single next development chunk, planned one ahead (Part A is the chunk that just landed) |
| [docs/BACKFILL_PROCEDURE.md](docs/BACKFILL_PROCEDURE.md) | Opt-in shared-store backfill for multi-profile sync |
| [skills/entropicmem/references/HERMES_INTEGRATION.md](skills/entropicmem/references/HERMES_INTEGRATION.md) | MemoryProvider wiring + smart context |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Public-repo rules + commit checklist |
| [CHANGELOG.md](CHANGELOG.md) | Release history |
| [benchmarks/run_recall_bench.py](benchmarks/run_recall_bench.py) | Recall benchmark runner (precision@5 / MRR) |

## Requirements

- Python 3.10+ (stdlib only for the core path; CI tests 3.10 to 3.14)
- Optional: `sentence-transformers` for semantic search, `graphviz` for DOT export, `fastapi` + `uvicorn` for the graph server

## License

MIT
