# EntropicMem: remaining plan

**Current plan summary.** The live pages are this page, [MASTER_TODO.md](../../MASTER_TODO.md),
[NEXT_CHUNK.md](NEXT_CHUNK.md) and [BASELINE.md](BASELINE.md). The full historical
ledger, the old §1–§10 records and the complete per-chunk detail moved to
[REMAINING_PLAN_HISTORY.md](archive/REMAINING_PLAN_HISTORY.md) on 2026-12-23 so the
live page stays short; every old line is preserved there. The full next-chunk history
is in [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).

## 0. What this project is

EntropicMem is a local long-term memory system for Hermes Agent, OpenBot, Orca and
other MCP harnesses. The v2 engine (`MemoryEngine`) is the legacy store; the v3 engine
(`em/`) is the current store with migrations, retrieval, jobs, vault projection and
audit. The 2.8.x line is frozen on `release/2.8.x`; the 3.x line develops on `main` and
is released from `release/3.0.x`.

## 1. Sources of truth

| Source | Where |
|---|---|
| Code on `main` | `github.com/Ufonik88/EntropicMem` |
| Rules and invariants | [`AGENTS.md`](../../AGENTS.md), [`docs/V3_FOUNDATIONS.md`](../V3_FOUNDATIONS.md) |
| Current status | [`MASTER_TODO.md`](../../MASTER_TODO.md) |
| Test figures of record | [`docs/plan/BASELINE.md`](BASELINE.md) |
| Release and catalog procedure | [`docs/MARKETPLACE.md`](../MARKETPLACE.md) |

## 2. Where things stand (2026-12-23)

- **3.0.6 is released** (`v3.0.6`, tag and GitHub Release at `602e4aa`). The release
  workflow built the wheel and sdist; all assets return 200. `release/3.0.x` is at
  `602e4aa` and protected.
- **Catalogs:** the Hermes catalog entry is being re-pinned from 3.0.4 to 3.0.6 in
  `NousResearch/hermes-agent#175010`; the OpenBot listing is `openbot-hub/openbot#37552`
  (3.0.6, fresh branch off current main; the old 3.0.5 PR #35301 is closed). Both are
  open upstream PRs awaiting review.
- **Live host on this box:** `~/.hermes/entropicmem/memory.db` is now v3
  (`user_version=5`), migrated losslessly with its pre-migration backup. The prune job
  ran on a copy and live and was a safe no-op (0 embeddings rows). There were zero
  blank-profile rows, so no merge was needed. `doctor` reports `store: PASS` and no
  blank-profile warning.
- **Docs archive PR #42** landed on `main` at `376df7d`; historical planning records
  are in `docs/plan/archive/` and the live pages are short.
- **3.1.0 candidates merged to `main` at `91a2ced`** (PR #43, fast-forward; code/test through `3bf34f6`, CI green on `2e07b5c` and `91a2ced`, 13/13 jobs): legacy
  provider tool aliases removed, v3 retrieval on by default with an explicit off
  switch, fresh Hermes installs created as v3 while existing v2 stores stay v2, and
  the provider/CLI split by responsibility; version prepared as 3.1.0 in source and
  manifests. The default-on prefetch worker shutdown race found during the chunk is
  fixed (joinable `_spawn` thread; service-owned connections). Figures and verification
  are in [BASELINE.md](BASELINE.md).
- **3.1.0 release in progress (owner-approved 2026-12-23)** from `main`: the
  `v3.1.0` tag, GitHub Release and `release/3.1.x` are cut from the release
  docs tip; the catalog re-pins follow. No 3.1.0 release existed before this
  pass.

## 3. How work is done (short form)

- Work in small chunks on feature/fix branches; commit tests and CHANGELOG with the
  card, push, open a PR, wait for green CI on the exact SHA, then merge fast-forward.
- Never force-push or rewrite published history; never delete a tag, branch or commit a
  release/catalog pin points at; never rename or change `provides_tools` /
  `provides_hooks` outside a release that re-pins the catalog.
- Never write to the live store in tests; use copies and explicit temp paths. Never
  commit a real person, employer, family or bank name; use synthetic data.
- Public/upstream actions (merges to `main` after approval, tags, releases, catalog PRs,
  live-data changes) are owner-approved; the agent prepares and verifies, then asks.
- Full historical rules and records: [REMAINING_PLAN_HISTORY.md](archive/REMAINING_PLAN_HISTORY.md).

## 6. What is left

1. **3.1.0 release (owner-approved 2026-12-23, in progress)** — annotated tag
   `v3.1.0`, GitHub Release with workflow-built wheel/sdist, `release/3.1.x`,
   and the Hermes/OpenBot catalog re-pin PRs from that release commit. The
   candidate code is merged to `main` at `91a2ced` and version 3.1.0 is in
   source/manifests.
2. **Upstream catalog review** of `NousResearch/hermes-agent#175010` and
   `openbot-hub/openbot#37552` (not local work).
3. **Known gaps from 3.0.6** — recurring-job seam coverage runs four of twelve
   `KNOWN_JOB_TYPES`; no real embedding backend is installed on this box.

## 8. Budgets and gates

- Prefetch warm p95 ≤ 20 ms; 50k vector search p95 < 25 ms; 50k warm-p95 gate keeps
  its 150 ms budget and best-of-five-window statistic; 5k refresh gate uses the
  same-run ratio with its 300 ms floor.
- CI gates: full suite on Python 3.10–3.14, `ruff==0.16.2`, `identity-guard`,
  `plugin-validate` (including installed CLI smoke), `windows-import`, `evals-ci`,
  `bench`, `perf-smoke` and `semantic-st`. Never weaken a gate; report a failure.
- Test figures of record live only in [BASELINE.md](BASELINE.md); this page states no
  triple of its own.

## 11. Picking this up (cold start)

Read [MASTER_TODO.md](../../MASTER_TODO.md) first, then this section, then the current
`NEXT_CHUNK.md` and the archive for history.

### State as of 2026-12-23 (reconciled against `main` and PR #43; released line `v3.0.6`; catalogs open upstream)

| What | Where |
|---|---|
| **Released version** | **`v3.0.6`** tagged at `602e4aa`; GitHub Release published with workflow-built wheel and sdist; `release/3.0.x` fast-forwarded to `602e4aa` and protected. The Hermes catalog live entry remains 3.0.4 until PR #175010 merges; OpenBot listing PR #37552 is open. The 3.1.0 release is being cut from the docs tip on top of `cd66adf`. |
| **Development line** | `main` at `cd66adf` carries the 3.1.0 release docs (3.1.0 candidates merged fast-forward via PR #43 at `91a2ced`; code/test through `3bf34f6`; prior docs archive at `376df7d`), source version 3.1.0. CI is green on `91a2ced` (13/13 jobs); the 3.12 figure of record lives in [BASELINE.md](BASELINE.md). |
| **Last landed chunk** | **3.1.0 candidates (PR #43), merged fast-forward at `91a2ced`** — legacy tool aliases removed, v3 retrieval default-on with explicit off switch, fresh Hermes installs as v3 while existing v2 stays v2, provider/CLI responsibility split, default-on prefetch worker shutdown race fixed, version prepared 3.1.0, docs/tests updated. Code/test through `3bf34f6`, CI read on `2e07b5c`, all 13 checks green on `91a2ced`; eight test cases added over 3.0.6. Before it: docs archive PR #42 at `376df7d`, 3.0.6 PR #39 merged at `55496df`, CI-portability fix `e53add1`, figures re-anchor `369688f`, read/allowlist `1d38579`, release docs `602e4aa`, implementation `1a667be`, cut from `310bcff`. |
| **In flight** | **3.1.0 release** (owner-approved 2026-12-23): tag, GitHub Release, `release/3.1.x` and the catalog re-pins from the release commit. PR #43 merged to `main` at `91a2ced` with all 13 checks green. The live store is already v3; no live migration is pending. |
| **Next piece of development** | The 3.1.0 catalog re-pins after the release, and monitoring the 3.0.6 catalog PRs; no new software chunk is queued. |
| **Stage** | 3.0.6 is released; docs archive is landed; 3.1.0 candidates are merged at `91a2ced`; the 3.1.0 release is in progress from the docs tip; catalog PRs are at upstream review. |

### Pre-flight before touching anything

```bash
git fetch --all --prune && git status -sb && git log --oneline -12
git ls-remote --heads origin        # expect main, release/3.0.x, release/2.8.x, active branches
env -u ENTROPICMEM_MEMORY_DB -u ENTROPICMEM_INDEX_DB -u ENTROPICMEM_VAULT_PATH \
  python3 -m pytest -q
/tmp/ruff-parity/bin/ruff check skills/ plugins/ scripts/ tests/ benchmarks/ evals/
```

# The repo's own pre-flight. Expect the figure in `docs/plan/BASELINE.md` —
# the SINGLE place the expected counts are written (this page states none of
# its own). The triple is `passed / skipped / xfailed`, in that order, and
# `failed` is always 0 on a green run: a skip means the test did not run
# because something it needs is absent on that machine, not that it failed.
# If your run disagrees with BASELINE.md, stop and report; do not assume an older
# figure is right. On a box without the private digest list the privacy guard
# skips; CI has the secret. The digests file lives at
# ~/.hermes/attachments/privacy-digests.txt (owner box) or
# ~/Documents/EntropicMem Dev docs/privacy-digests.txt (OpenCode box).
# CI pins ruff==0.16.2; a newer local ruff may disagree in both directions.

### What to do next, in order

1. Read the current `NEXT_CHUNK.md` Part B and `MASTER_TODO.md`; confirm the tree is
   clean and CI on `main` is green.
2. 3.1.0 release: the owner approved it on 2026-12-23. Follow
   [MARKETPLACE.md](../MARKETPLACE.md) §3: release line, tag, GitHub Release,
   then catalog re-pins from the release commit. PR #43 is merged at `91a2ced`
   and the figures record is stamped.
3. Watch the existing catalog PRs (#175010, #37552) for upstream review.

### If a gate goes red

Do not widen it. Read the job log and reproduce on the exact SHA; a perf flake is
evidenced by a rerun of the same SHA and the shape of its samples. Report a failure
that cannot be made green honestly rather than weakening a test.

## Archive

- [REMAINING_PLAN_HISTORY.md](archive/REMAINING_PLAN_HISTORY.md) — full old §1–§12,
  including the entire §5 ledger, old card texts, decisions and release records.
- [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md) — full old Part A/Part B.
- [MASTER_TODO_HISTORY.md](archive/MASTER_TODO_HISTORY.md) — old status page.
- [CHANGELOG_HISTORY.md](archive/CHANGELOG_HISTORY.md) — releases before 3.0.6.
