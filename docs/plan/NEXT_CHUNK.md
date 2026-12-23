# EntropicMem: next steps

**Baseline:** the expected test counts live in [docs/plan/BASELINE.md](BASELINE.md) — the single source; no figure is restated here.

**Status 2026-12-23:** 3.0.6 is released (`v3.0.6` at `602e4aa`); the live store on
this box is migrated to v3; the two 3.0.6 catalog PRs are open upstream; the docs
archive is in `docs/plan/archive/`; the four 3.1.0 candidates are implemented on
PR #43 (`feat/3.1.0-candidates`, code through `3bf34f6`, CI green on `2e07b5c`
13/13 jobs; merge pending the owner gate).
The full old Part A/Part B record is preserved in
[NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).

## Part A: what just landed

- **3.1.0 candidates, PR #43** (`feat/3.1.0-candidates`, code through `3bf34f6`, CI green on `2e07b5c`):
  1. **Legacy tool aliases removed** — `entropicmem_recall`, `_get`, `_query`,
     `_patch_core` and `_consolidate` answer `Unknown tool`; the nine-tool
     surface and `provides_tools`/`provides_hooks` are unchanged.
  2. **v3 retrieval on by default** — `v3_retrieval_enabled()` defaults true;
     explicit false values (`0`, `false`, `off`, `no`, empty string) keep the
     golden legacy scoring path for comparisons and tests.
  3. **Fresh Hermes installs create v3 stores** — the provider calls
     `open_engine(..., create_v3=True)`; existing v2 stores stay v2 and are
     never migrated on open. `V3Engine.profile_id()` gives the facade the same
     profile contract (`default` when omitted).
  4. **Provider/CLI split by responsibility** — `em/provider/provider.py` keeps
     `EntropicMemProvider`, `_spawn`, `_open_engine`, re-exports and the hook
     surface; implementation lives in `base.py`, `config_mixin.py`,
     `prefetch_mixin.py`, `lifecycle_mixin.py` beside `tools.py`.
     `scripts/entropicmem.py` keeps the entrypoint/dispatch/re-exports; commands
     live in `em/cli/{common,commands_vault,commands_memory,commands_ops}.py`.
  It also fixes the default-on prefetch worker shutdown race (joinable spawn
  thread + service-owned connections; a CPython 3.10 segfault found during the
  chunk), updates tests/docs and prepares version 3.1.0 in source/manifests.
  Figures and verification live in [BASELINE.md](BASELINE.md). **No 3.1.0 tag,
  GitHub Release or catalog re-pin has been made.**
- **Docs archive PR #42**, merged at `376df7d`: finished planning records moved
  to `docs/plan/archive/`; live pages kept short; docs/figures/cited-SHA guards
  green.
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

## Part B: next chunk — 3.1.0 release preparation (owner-gated)

No new development chunk is queued. The next work is the release gate around
PR #43:

1. Land PR #43 fast-forward after the owner merge gate. CI is already green on
   `2e07b5c` (13/13 jobs), and the `test (3.12)` log read the figure now recorded
   in [BASELINE.md](BASELINE.md); an ff-only landing adds no merge commit and
   leaves the figures record valid.
2. **Owner decision:** create annotated tag `v3.1.0`, publish the GitHub Release
   with the workflow-built wheel/sdist, and open the Hermes/OpenBot catalog
   re-pin PRs from that release commit (the catalog review requires an exact
   40-hex pin and matching `provides_tools`/`provides_hooks`).
3. Watch the three external maintainer gates: Hermes #175010, OpenBot #37552,
   and the future 3.1.0 re-pin PRs. None is local work.
4. Known gaps from 3.0.6 remain recorded in MASTER_TODO (recurring-job seam
   coverage runs four of twelve job types; no real embedding backend on this
   box).

A 3.1.0 tag/release/catalog re-pin is a separate owner decision after PR #43
lands — the candidate implementation and version preparation do not create a
release.

## Older plans and records

The complete historical Part A/Part B material (chunks 2–63, EM cards, decisions and
release records) is in [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).
