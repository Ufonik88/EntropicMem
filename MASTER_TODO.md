# EntropicMem — MASTER TODO

> **2026-12-23: EntropicMem 3.1.0 is releasing from `main`.** The four 3.1.0
> candidates are merged at `91a2ced` (PR #43) and this docs tip finalizes the
> release (`v3.1.0` tag, GitHub Release, `release/3.1.x`). The two 3.0.6 catalog
> re-pin PRs remain open upstream; the 3.1.0 re-pins follow the release.
>
> **Released:** tag `v3.0.6` and GitHub Release published; the release workflow
> built and attached `entropicmem-3.0.6-py3-none-any.whl` and
> `entropicmem-3.0.6.tar.gz`; every asset URL returns 200 and a fresh install in
> an isolated `HERMES_HOME` reported the exact pin. `release/3.0.x` is at
> `602e4aa` (protected, no force-push/deletion). The 3.1.0 release is cut from
> this docs tip (preflight: 3.1.0 wheel and sdist build, nine-tool MCP handshake
> in a clean venv).
>
> **Catalogs:** Hermes `NousResearch/hermes-agent#175010` re-pins `entropicmem`
> from 3.0.4 to 3.0.6 (structural validator OK, pinned-source validation passed,
> fresh-install sha verified); OpenBot `openbot-hub/openbot#37552` adds the
> 3.0.6 listing on a fresh branch off current main (replaces the closed 3.0.5
> PR #35301); generator check and Biome passed. Both await upstream review.
>
> **Live host (this box):** `~/.hermes/entropicmem/memory.db` migrated v2 →
> v3 (user_version=5, 1 memory, 345 versions, integrity ok; pre-migration backup
> under `backups/pre-migrate-v0-to-v5-*` (timestamped); extra manual backup
> `backups/manual-pre-3.0.6-cutover.db`). The embeddings prune job ran
> against live and a copy (`done`, no error; 0 embeddings rows, no model stamp —
> a safe no-op). Zero blank-profile rows existed, so no merge was needed;
> `doctor` reports no blank-profile warning.
>
> **Documentation:** the finished historical records moved to
> [`docs/plan/archive/`](docs/plan/archive/) on 2026-12-23; this page, the plan
> summary, the next-chunk page and `CHANGELOG.md` are the live pages.

**Last reconciled:** 2026-12-23, against branch `main` at `cd66adf` (3.1.0 candidates merged to `main` via PR #43 at `91a2ced`, CI green 13/13 jobs; the 3.1.0 release is cut from this docs tip; the 3.0.6 catalog re-pin PRs are still open upstream).

## The document-control rule (read this before working)

1. **Before starting any work**, update this file and the planning docs so they
   describe the project's real current state — what is done, in detail, and what
   the next logical steps are.
2. **Do the development work.**
3. **Before finishing**, update this file and the planning docs again to describe
   what was completed and what comes next.

Never end a development session without step 3. A task whose code is committed
but whose documentation still describes the previous state is **not finished** —
it has left the next agent to guess. This is enforced by
`tests/test_master_todo.py`; the full rule also lives in [`AGENTS.md`](AGENTS.md).

## Where we are

| Source of truth | What it holds |
|---|---|
| [docs/plan/REMAINING_PLAN.md](docs/plan/REMAINING_PLAN.md) | current state, plan summary, gates, and the §11 cold-start page |
| [docs/plan/NEXT_CHUNK.md](docs/plan/NEXT_CHUNK.md) | the next chunk, planned one ahead |
| [docs/plan/BASELINE.md](docs/plan/BASELINE.md) | the single source of the expected test counts |
| [CHANGELOG.md](CHANGELOG.md) | release history; older entries in [docs/plan/archive/CHANGELOG_HISTORY.md](docs/plan/archive/CHANGELOG_HISTORY.md) |
| [docs/plan/archive/](docs/plan/archive/) | preserved full history of these planning pages before 2026-12-23 |

### Released line

- **`v3.1.0`** is the release being cut from this docs tip (2026-12-23):
  annotated tag, GitHub Release with workflow-built wheel/sdist, and
  `release/3.1.x` at the same commit.
- **`v3.0.6`** is the 3.0.x release, tagged at `602e4aa` (the docs tip on
  `main`; the release manifests and install URLs are 3.0.6). `release/3.0.x`
  is fast-forwarded to the same commit and protected against force-push and
  deletion.
- The release workflow succeeded and attached both distributions. The wheel and
  sdist URLs and all seven raw asset URLs return 200.
- **Hermes catalog live entry:** still 3.0.4 at `f406ef4` until upstream merges
  PR #175010; **OpenBot catalog:** listing PR #37552 is open on a fresh branch
  off current main; the old 3.0.5 PR #35301 is closed as superseded.
- **`release/2.8.x` / `v2.8.1`** is the frozen previous line; do not touch it.

### Development line

- `main` carries the 3.1.0 release docs on top of `cd66adf` (the 3.1.0
  candidates merged fast-forward via PR #43 at `91a2ced`; before them the
  docs-archive PR #42 at `376df7d`, the 3.0.6 merge and release docs at
  `55496df`/`602e4aa`, figures anchor `1d38579`). CI is green on `91a2ced`
  (13/13 jobs, including identity-guard); the 3.12 figure of record lives in
  [`docs/plan/BASELINE.md`](docs/plan/BASELINE.md).
- **PR #43 (merged at `91a2ced`)** — branch commits through code/test `3bf34f6` +
  the docs/figures record; CI read on `2e07b5c`, 13/13 jobs green on `91a2ced` —
  implements all four 3.1.0 candidates: legacy tool aliases
  removed (`Unknown tool`), v3 retrieval default-on with explicit false values
  keeping the golden legacy path, fresh Hermes installs creating v3 stores
  directly (existing v2 stores never migrated on open), and the
  `em/provider/provider.py` / `scripts/entropicmem.py` split by responsibility
  with compatibility re-exports and updated drift guards. It also fixes the
  default-on prefetch worker shutdown race (`_spawn` returns a joinable thread;
  service connections live outside the provider's `Store` registry) found as a
  CPython 3.10 segfault, and prepares version **3.1.0** in source and manifests.
  The owner approved the 3.1.0 release on 2026-12-23.
- **Live host:** the real store is now v3; it is the host's `~/.hermes` store
  (1 fact, `default` profile). Backups are retained. The gateway was not
  restarted because EntropicMem is not among its enabled plugins; restart before
  enabling the provider on v3.

### Hermes Marketplace and OpenBot

The catalog pin is the release: the entry names an exact 40-hex commit. The
procedure, prerequisites and pitfalls are in
[docs/MARKETPLACE.md](docs/MARKETPLACE.md). Both 3.0.6 catalog PRs are external
maintainer-review gates now; nothing else on this repo blocks them. The owner
approved the 3.1.0 release on 2026-12-23; its catalog re-pins are prepared from
the release commit.

## What is done

- **3.1.0 candidates (PR #43, merged to `main` at `91a2ced`; code/test through `3bf34f6`, CI green on `91a2ced` 13/13 jobs)** — all four cards implemented with tests and
  `[Unreleased]` CHANGELOG entries: alias removal; default-on v3 retrieval;
  fresh Hermes installs as v3; provider/CLI split. Version prepared as 3.1.0;
  live docs (`README.md`, `docs/ARCHITECTURE.md`, `docs/UPGRADING.md`,
  `docs/CLI_REFERENCE.md`, `docs/MEMORY_MODEL.md`, `docs/V3_FOUNDATIONS.md`,
  `docs/MARKETPLACE.md`, plugin/skill READMEs) updated. Figures and verification
  are in [`docs/plan/BASELINE.md`](docs/plan/BASELINE.md); no tag/release/catalog
  re-pin performed.
- **Docs archive PR #42** — merged to `main` at `376df7d` (archive under
  `docs/plan/archive/`; live pages slimmed; docs/figures/cited-SHA guards green).
- **3.0.6 cards 1.1–9.1** — packaging quick wins, write safety, config/access,
  jobs/embeddings/transcripts/maintenance/reconcile, forget cleanup + ULID ids,
  retrieval, durability/encryption/locks, docs/seams/CI, version 3.0.6. Merged
  as PR #39 at `55496df` (`1a667be` implementation, `e53add1` CI fixes,
  `369688f`/`1d38579` figures, `55496df` release docs).
- **Release 3.0.6** — annotated tag `v3.0.6`, GitHub Release, workflow-built
  wheel/sdist, asset checks, fresh-install check, `release/3.0.x` fast-forward.
- **Catalog re-pins** — Hermes PR #175010 (3.0.6) and OpenBot PR #37552 (3.0.6,
  fresh branch off current main, replacing #35301).
- **Owner-gated host work** — v3 live-store cutover completed with backup and
  parity verification; embeddings prune job run on a copy and live (safe no-op,
  0 rows); blank-profile merge checked (0 blank rows); docs-size cleanup in
  [docs/plan/archive/](docs/plan/archive/).
- **Earlier history** — the full pre-archive records are preserved in
  [`docs/plan/archive/MASTER_TODO_HISTORY.md`](docs/plan/archive/MASTER_TODO_HISTORY.md),
  [`docs/plan/archive/REMAINING_PLAN_HISTORY.md`](docs/plan/archive/REMAINING_PLAN_HISTORY.md)
  and [`docs/plan/archive/NEXT_CHUNK_HISTORY.md`](docs/plan/archive/NEXT_CHUNK_HISTORY.md).
  `v2.8.1` on `release/2.8.x` remains the frozen legacy line.

## What is next

1. **3.1.0 release (owner-approved 2026-12-23, in progress):** annotated tag
   `v3.1.0`, GitHub Release with workflow-built wheel/sdist, `release/3.1.x`,
   and the Hermes/OpenBot catalog re-pin PRs from that release commit. PR #43 is
   merged to `main` at `91a2ced` with CI green; the version is 3.1.0 in
   source/manifests.
2. **Watch the two catalog PRs** (#175010, #37552) for maintainer review; they
   are upstream gates, not local work.
3. **Known gaps recorded from 3.0.6:** recurring-job seam coverage runs the four
   `requeue_finished` producers (`project_vault`, `reindex_vault`,
   `embed_backfill`, `reconcile`), not all twelve `KNOWN_JOB_TYPES`; no real
   embedding backend is installed on this box.

## Gates that must be green before anything reaches `main`

| Gate | Command | Budget |
|---|---|---|
| Tests | `python -m pytest -q` | **Zero failed.** Expected counts, legend and skips live in [docs/plan/BASELINE.md](docs/plan/BASELINE.md) — the single source; this page states no figure of its own. `failed` is always 0 on a green run. |
| Lint | `ruff check .` under the CI pin `ruff==0.16.2` | clean |
| Evals | `evals run --suite ci --compare evals/baselines/v2.8.0-ci.json` | no gated metric regressed |
| Performance | `evals.perf --sizes 1000 --probes 20` | prefetch warm p95 ≤ 20 ms |
| Identity | CI `identity-guard` | every commit a noreply address |
| Python floor | `pytest -q tests/` on Python 3.10 and the default interpreter | both green; 3.10 is a supported target |

Run the suite with `ENTROPICMEM_MEMORY_DB`, `ENTROPICMEM_VAULT_PATH` and
`ENTROPICMEM_INDEX_DB` unset. CI must be green on the exact SHA before merge;
`identity-guard` must be green after every push to `main`. Never widen a budget
or skip a test to clear red.

## Open blockers (owner-only)

- **Upstream maintainer review** of Hermes catalog PR #175010 and OpenBot PR
  #37552 (both 3.0.6), and of the 3.1.0 re-pins once the release is out; no local
  action can merge them.
- **Historical owner-only items** from the 3.0.6 plan were explicitly authorized
  and completed on 2026-12-23: live-store cutover, embeddings prune run,
  blank-profile check, docs-size cleanup and 3.1.0 candidate implementation.
  The catalog PRs and the 3.1.0 release re-pins remain public/upstream gates;
  PR #43 is merged and its `main` push checks are green.

## Archive and conventions

- Archived records: [MASTER_TODO_HISTORY.md](docs/plan/archive/MASTER_TODO_HISTORY.md),
  [REMAINING_PLAN_HISTORY.md](docs/plan/archive/REMAINING_PLAN_HISTORY.md),
  [NEXT_CHUNK_HISTORY.md](docs/plan/archive/NEXT_CHUNK_HISTORY.md),
  [CHANGELOG_HISTORY.md](docs/plan/archive/CHANGELOG_HISTORY.md).
- Every commit must use `Ufonik88@users.noreply.github.com`; never force-push,
  never rewrite published history, never write to a live store in tests.
