# EntropicMem — MASTER TODO

> **2026-12-28: EntropicMem 3.1.2 fixes the second Hermes catalog review finding
> and is cut from `fix/legacy-upgrade-3.1.2` (code/test commit `894779e`).** The
> review found that legacy version-1 markers from 3.0.4 through 3.1.0 encrypted
> all vault/backup files regardless of author with only a file count recorded;
> `security disable` now restores every old-key vault/backup ciphertext
> regardless of author, leaves unrelated plaintext and foreign encrypted files
> untouched, and preserves `.salt`, `.encrypted` and every ciphertext until the
> legacy marker's file count is fully accounted for. Version 3.1.2 also carries
> the 3.1.1 owned-file/collision/capsule/reporter-consent fixes and everything
> from 3.0.6 and 3.1.0; the `v3.1.1`, `v3.1.0`, `v3.0.6` and `v3.0.4`
> tags/releases stay available and untouched.
>
> **Released line:** `v3.1.2` is tagged from the verified release tip (workflow
> wheel/sdist attached); `release/3.1.x` carries the same commit and is
> protected. Previous releases `v3.1.1` (`2a04d8b`), `v3.1.0` (`98ed0b1`),
> `v3.0.6` (`602e4aa` on `release/3.0.x`) and the frozen `v2.8.1` line on
> `release/2.8.x` are untouched.
>
> **Catalogs:** the Hermes live entry still pins 3.0.4 (`f406ef4`) until a
> re-pin merges. `NousResearch/hermes-agent#175149` is the single re-pin being
> updated to 3.1.2 (it supersedes `#175010`, the 3.0.6-only PR; the 3.1.1 pin
> drew a second review and remains published); OpenBot `openbot-hub/openbot#37552`
> was opened at 3.1.0 and the bundle in this repo now names 3.1.2.
>
> **Live host (this box):** the store is v3 (`user_version=5`), unchanged by
> this work; no live-store writes were made.
>
> **Documentation:** the finished historical records are in
> [`docs/plan/archive/`](docs/plan/archive/); this page, the plan summary, the
> next-chunk page and `CHANGELOG.md` are the live pages.

**Last reconciled:** 2026-12-28, against branch `fix/legacy-upgrade-3.1.2` at `894779e` (the 3.1.2 code/test commit; the figures allowlist and docs/record stamp follow it; CI read recorded in [docs/plan/BASELINE.md](docs/plan/BASELINE.md)).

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

- **`v3.1.2`** is the latest release, cut from the verified
  `fix/legacy-upgrade-3.1.2` tip: GitHub Release with the workflow-built
  wheel/sdist, and `release/3.1.x` at the same commit, protected against
  force-push and deletion.
- **`v3.1.1`** (`2a04d8b`), **`v3.1.0`** (`98ed0b1`) and **`v3.0.6`**
  (`602e4aa`) remain published; **`v3.0.4`** (`f406ef4`, the current Hermes
  catalog pin) stays listed and its tag/release were not modified or removed.
- **Hermes catalog live entry:** still 3.0.4 at `f406ef4`; PR #175149 is the
  one re-pin being updated to 3.1.2 after the second review (it supersedes the
  3.0.6-only #175010). **OpenBot catalog:** listing PR #37552 was opened at
  3.1.0; the bundle here names 3.1.2.
- **`release/2.8.x` / `v2.8.1`** is the frozen previous line; do not touch it.

### Development line

- `main` now receives the 3.1.2 release: code/tests at `894779e` on
  `fix/legacy-upgrade-3.1.2`, followed by the figures allowlist and docs/record
  stamp commits. CI is green on the release tip (13/13 jobs, identity-guard
  included); the 3.12 figure of record lives in
  [`docs/plan/BASELINE.md`](docs/plan/BASELINE.md).
- **3.1.2 scope** — legacy upgrade fix (2026-12-28): version-1 markers from
  3.0.4 through 3.1.0 encrypted all vault files regardless of author; disable
  now restores every old-key vault/backup ciphertext regardless of author,
  leaves unrelated plaintext and foreign `*.enc` data untouched, preserves
  `.salt`/`.encrypted` and ciphertexts until the legacy marker's file count is
  accounted for, and adds 3.0.4 and 3.0.6 mixed-vault upgrade tests. Carries
  all 3.1.1 owned-file/collision/capsule/reporter-consent fixes; version
  strings and install/listing docs move to 3.1.2.
- **Earlier line:** 3.1.1 (`v3.1.1` at `2a04d8b`; fixes the first Hermes
  review), 3.1.0 (`v3.1.0` at `98ed0b1`; PR #43 at `91a2ced`), 3.0.6
  (`v3.0.6` at `602e4aa`), docs archive PR #42 at `376df7d`. The full
  pre-3.0.6 records are archived under `docs/plan/archive/`.

### Hermes Marketplace and OpenBot

The catalog pin is the release: the entry names an exact 40-hex commit. The
procedure, prerequisites and pitfalls are in
[docs/MARKETPLACE.md](docs/MARKETPLACE.md). The upstream review gates are
external: Hermes #175149 (updated to 3.1.2 after the second review; #175010
closed as superseded) and OpenBot #37552 (opened at 3.1.0, needs the 3.1.2
bundle re-pin).

## What is done

- **3.1.2 legacy upgrade fixes (branch `fix/legacy-upgrade-3.1.2`, code/test
  `894779e`)** — legacy version-1 markers (3.0.4–3.1.0) restore every old-key
  vault/backup ciphertext regardless of author; foreign `*.enc` and unrelated
  plaintext stay untouched; file-count accounting preserves recovery metadata
  (`.salt`/`.encrypted`/ciphertexts) until all legacy files are accounted for;
  `tests/unit/test_em312_legacy_upgrade.py` covers 3.0.4 and 3.0.6 mixed-vault
  upgrades, damaged ciphertexts and missing counts. Figures and verification
  are in [`docs/plan/BASELINE.md`](docs/plan/BASELINE.md).
- **Release 3.1.2** — annotated tag `v3.1.2` from the verified
  `fix/legacy-upgrade-3.1.2` tip, GitHub Release with the workflow-built
  wheel/sdist, `release/3.1.x` fast-forwarded and protected; `v3.1.1`,
  `v3.1.0`, `v3.0.6` and `v3.0.4` remain published.
- **3.1.1 catalog-review fixes (branch `fix/catalog-review-3.1.1`, code/test
  `c44fd15`)** — owned-file rules in `em_internal/ownership.py`; version-2
  `.encrypted` marker listing every encrypted file with legacy fallback;
  collision checks in `em_internal/security.py`, capsule import and `init`;
  owned-only capsule export/import; explicit `ENTROPICMEM_ERROR_REPORTING`
  consent in `em/observability.py`; docs updated; mixed-vault/collision tests
  in `tests/unit/test_em311_catalog_review.py` and consent tests in
  `tests/test_em_observability.py`. Figures and verification are in
  [`docs/plan/BASELINE.md`](docs/plan/BASELINE.md).
- **Release 3.1.0** (2026-12-23, owner-approved) — annotated tag `v3.1.0` at
  `98ed0b1`, GitHub Release with the workflow-built wheel/sdist (assets 200),
  `release/3.1.x` created and protected; PR #43 merged at `91a2ced`.
- **Release 3.0.6** (2026-12-22) — PR #39 merged at `55496df`, tag `v3.0.6`
  at `602e4aa`, GitHub Release, `release/3.0.x` protected.
- **Catalog PRs** — Hermes #175010 (3.0.6), #175149 (updated to 3.1.1, then
  3.1.2 after the second review), OpenBot #37552 (opened at 3.1.0).
- **Owner-gated host work** — v3 live-store cutover completed earlier with
  backup and parity verification; no live-store writes in this work.
- **Earlier history** — the full pre-archive records are preserved in
  [`docs/plan/archive/MASTER_TODO_HISTORY.md`](docs/plan/archive/MASTER_TODO_HISTORY.md),
  [`docs/plan/archive/REMAINING_PLAN_HISTORY.md`](docs/plan/archive/REMAINING_PLAN_HISTORY.md)
  and [`docs/plan/archive/NEXT_CHUNK_HISTORY.md`](docs/plan/archive/NEXT_CHUNK_HISTORY.md).

## What is next

1. **Catalog re-pin review** (#175149 at 3.1.2, #175010 superseded, #37552
   OpenBot) and the upstream maintainer gates; no local code work is queued.
2. **3.1.2 verification evidence** is in [docs/plan/BASELINE.md](docs/plan/BASELINE.md)
   and `CHANGELOG.md`.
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

- **Upstream maintainer review** of Hermes catalog PR #175149 (now to 3.1.2)
  and OpenBot PR #37552; no local action can merge them.
- **Historical owner-only items** from the 3.0.6/3.1.0 plans were explicitly
  authorized and completed earlier: live-store cutover, embeddings prune run,
  blank-profile check, docs-size cleanup and the 3.1.0 candidates. The 3.1.1
  and 3.1.2 fixes were requested by the Hermes catalog review and handed back to
  GitHubGert for the upstream pin update.

## Archive and conventions

- Archived records: [MASTER_TODO_HISTORY.md](docs/plan/archive/MASTER_TODO_HISTORY.md),
  [REMAINING_PLAN_HISTORY.md](docs/plan/archive/REMAINING_PLAN_HISTORY.md),
  [NEXT_CHUNK_HISTORY.md](docs/plan/archive/NEXT_CHUNK_HISTORY.md),
  [CHANGELOG_HISTORY.md](docs/plan/archive/CHANGELOG_HISTORY.md).
- Every commit must use `Ufonik88@users.noreply.github.com`; never force-push,
  never rewrite published history, never write to a live store in tests.
