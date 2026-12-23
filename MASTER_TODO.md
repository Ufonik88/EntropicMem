# EntropicMem — MASTER TODO

> **2026-12-23: EntropicMem 3.0.6 is released (`v3.0.6` at `602e4aa`), the live
> Hermes store on this box is cut over to v3, and the two catalog re-pin PRs
> are open.**
>
> **Released:** tag `v3.0.6` and GitHub Release published; the release workflow
> built and attached `entropicmem-3.0.6-py3-none-any.whl` and
> `entropicmem-3.0.6.tar.gz`; every asset URL returns 200 and a fresh install in
> an isolated `HERMES_HOME` reported the exact pin. `release/3.0.x` is at
> `602e4aa` (protected, no force-push/deletion).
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
> **Documentation:** the finished records moved to
> [`docs/plan/archive/`](docs/plan/archive/) on 2026-12-23; this page, the plan
> summary, the next-chunk page and `CHANGELOG.md` are the live pages.

**Last reconciled:** 2026-12-23, against branch `main` at `602e4aa` (3.0.6 released; docs archive and 3.1.0 candidate work follow on branches; not merged at the time of this reconciliation).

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

- **`v3.0.6`** is the latest release, tagged at `602e4aa` (the docs tip on
  `main`; the version, manifests and install URLs are 3.0.6). `release/3.0.x`
  is fast-forwarded to the same commit and protected against force-push and
  deletion.
- The release workflow succeeded and attached both distributions. The wheel and
  sdist URLs and all seven raw asset URLs return 200.
- **Hermes catalog live entry:** still 3.0.4 at `f406ef4` until upstream merges
  PR #175010; **OpenBot catalog:** listing PR #37552 is open on a fresh branch
  off current main; the old 3.0.5 PR #35301 is closed as superseded.
- **`release/2.8.x` / `v2.8.1`** is the frozen previous line; do not touch it.

### Development line

- `main` is at `602e4aa` (3.0.6 merged via PR #39 at `55496df`, figures read and
  recorded, docs anchor `1d38579`). CI is green on `602e4aa` (13/13 jobs,
  including 3.10–3.14, lint, plugin-validate, windows-import, evals, perf,
  bench, semantic-st and identity-guard); the 3.12 leg reads the figure of record
  in [`docs/plan/BASELINE.md`](docs/plan/BASELINE.md).
- **Live host:** the real store is now v3; it is the host's `~/.hermes` store
  (1 fact, `default` profile). Backups are retained. The gateway was not
  restarted because EntropicMem is not among its enabled plugins; restart before
  enabling the provider on v3.
- **3.1.0 candidates** (legacy tool aliases removal, v3 retrieval default-on,
  v3 fresh Hermes installs, splitting `provider.py`/`entropicmem.py`) are the
  next development chunk; see [docs/plan/NEXT_CHUNK.md](docs/plan/NEXT_CHUNK.md).

### Hermes Marketplace and OpenBot

The catalog pin is the release: the entry names an exact 40-hex commit. The
procedure, prerequisites and pitfalls are in
[docs/MARKETPLACE.md](docs/MARKETPLACE.md). Both catalog PRs are external
maintainer-review gates now; nothing else on this repo blocks them.

## What is done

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

1. **Merge the docs archive and 3.1.0 candidate work** after its own branch CI
   is green; no release tag is implied by this work yet.
2. **Watch the two catalog PRs** for maintainer review; they are upstream gates,
   not local work.
3. **3.1.0** (breaking minor):
   - remove the legacy `entropicmem_recall`, `_get`, `_query`, `_patch_core`,
     `_consolidate` aliases;
   - turn on v3 retrieval by default;
   - create new Hermes installs as v3;
   - split `em/provider/provider.py` and `scripts/entropicmem.py` by
     responsibility.
   Each candidate needs tests, a CHANGELOG entry, and a figure re-stamp. The
   release/tag/3.1.0 catalog re-pin is a later owner decision.
4. **Known gaps recorded from 3.0.6:** recurring-job seam coverage runs the four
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
  #37552; no local action can merge them.
- **Release of 3.1.0** (tag, GitHub Release, catalog re-pin after its PR lands):
  not done; only 3.0.6 has been released in this pass.
- **Historical owner-only items** from the 3.0.6 plan were explicitly authorized
  and completed on 2026-12-23: live-store cutover, embeddings prune run,
  blank-profile check, docs-size cleanup and 3.1.0 candidate implementation.
  The catalog PRs and any future 3.1.0 release remain public/upstream gates.

## Archive and conventions

- Archived records: [MASTER_TODO_HISTORY.md](docs/plan/archive/MASTER_TODO_HISTORY.md),
  [REMAINING_PLAN_HISTORY.md](docs/plan/archive/REMAINING_PLAN_HISTORY.md),
  [NEXT_CHUNK_HISTORY.md](docs/plan/archive/NEXT_CHUNK_HISTORY.md),
  [CHANGELOG_HISTORY.md](docs/plan/archive/CHANGELOG_HISTORY.md).
- Every commit must use `Ufonik88@users.noreply.github.com`; never force-push,
  never rewrite published history, never write to a live store in tests.
