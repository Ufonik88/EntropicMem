# EntropicMem: next steps

**Baseline:** the expected test counts live in [docs/plan/BASELINE.md](BASELINE.md) — the single source; no figure is restated here.

**Status 2026-12-23:** 3.0.6 is released (`v3.0.6` at `602e4aa`); the live store on
this box is migrated to v3; the two catalog PRs are open upstream; the docs archive is
in `docs/plan/archive/`. The full old Part A/Part B record is preserved in
[NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).

## Part A: what just landed

- **3.0.6 (cards 1.1–9.1), PR #39**, merged at `55496df` then docs/figures and
  release bookkeeping at `602e4aa`: security/write-safety/config/jobs/retrieval/
  durability fixes, packaging metadata safe for the 2027-02-18 setuptools deadline,
  wheel CLI/assets, docs truth, seam suite and CI checks, version 3.0.6.
- **Release:** annotated tag `v3.0.6` and GitHub Release; release workflow built and
  attached the wheel and sdist; `release/3.0.x` fast-forwarded to `602e4aa`.
- **Catalog PRs:** `NousResearch/hermes-agent#175010` (3.0.6) and
  `openbot-hub/openbot#37552` (3.0.6; replaces closed #35301) are open for upstream
  review.
- **Host cleanup:** live store migrated v2 → v3 with backup/parity checks; embeddings
  prune job run on a copy and live (safe no-op, zero rows); zero blank-profile rows;
  docs-size archive created under `docs/plan/archive/`.

## Part B: next chunk — 3.1.0 candidates

The next development chunk is the set of changes intentionally excluded from 3.0.6:

1. **Remove legacy tool aliases.** Drop the one-minor-version `entropicmem_recall`,
   `entropicmem_get`, `entropicmem_query`, `entropicmem_patch_core` and
   `entropicmem_consolidate` aliases from the provider's tool surface; keep the nine
   `entropicmem_*` tools and update the docs/tests that mention aliases. This is a
   breaking change, so it belongs to 3.1.0 and requires a version/CHANGELOG update.
2. **Enable v3 retrieval by default.** Flip the `ENTROPICMEM_V3_RETRIEVAL` default so
   a v3 store serves its retrieval path without requiring the opt-in variable; retain
   an explicit off switch for tests/comparisons, and update the golden/flag tests and
   docs accordingly.
3. **Create new Hermes installs as v3.** When Hermes creates a fresh store (rather
   than opening an existing v2 store), initialise it directly on the v3 schema instead
   of falling back to v2; keep an existing v2 store served as-is and never migrated
   automatically.
4. **Split by responsibility.** Break `plugins/entropicmem/scripts/em/provider/provider.py`
   and `plugins/entropicmem/scripts/entropicmem.py` into coherent modules while
   preserving public imports, CLI commands, tool schemas and behaviour; keep the drift
   and packaging guards green.

**Rules for the chunk:** one card per commit with a CHANGELOG line under `[Unreleased]`/
Added/Changed/Fixed; test-first and mutation-checked; run the full suite on 3.10 and the
default interpreter; `ruff==0.16.2` clean; re-stamp the figures with
`scripts/record_suite_figures.py`; update `BASELINE.md`, `MASTER_TODO.md`,
`REMAINING_PLAN.md` and this page. A 3.1.0 tag/release/catalog re-pin is a separate
owner decision after the chunk lands.

## Older plans and records

The complete historical Part A/Part B material (chunks 2–63, EM cards, decisions and
release records) is in [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).
