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
is released from the protected `release/3.1.x` line (older 3.0 tags stay on
`release/3.0.x`).

## 1. Sources of truth

| Source | Where |
|---|---|
| Code on `main` | `github.com/Ufonik88/EntropicMem` |
| Rules and invariants | [`AGENTS.md`](../../AGENTS.md), [`docs/V3_FOUNDATIONS.md`](../V3_FOUNDATIONS.md) |
| Current status | [`MASTER_TODO.md`](../../MASTER_TODO.md) |
| Test figures of record | [`docs/plan/BASELINE.md`](BASELINE.md) |
| Release and catalog procedure | [`docs/MARKETPLACE.md`](../MARKETPLACE.md) |

## 2. Where things stand (2026-12-28)

- **3.1.2 fixes the second Hermes catalog review finding** on branch
  `fix/legacy-upgrade-3.1.2` (code/test `894779e`; docs/figures stamp on top):
  legacy version-1 markers from 3.0.4 through 3.1.0 recorded only a file count
  and encrypted all vault/backup files regardless of author; `security disable`
  now restores every old-key vault/backup ciphertext regardless of author,
  leaves unrelated plaintext and foreign `*.enc` files untouched, and preserves
  `.salt`/`.encrypted` plus every ciphertext until the legacy marker's file
  count is fully accounted for. Adds 3.0.4 and 3.0.6 mixed-vault upgrade tests.
- **3.1.2 is released** (`v3.1.2`, tag and GitHub Release from the verified
  branch tip): workflow-built wheel/sdist, `release/3.1.x` at the same commit
  and protected. `v3.1.1` (`2a04d8b`), `v3.1.0` (`98ed0b1`), `v3.0.6`
  (`602e4aa`, `release/3.0.x`) and `v3.0.4` (`f406ef4`, the live Hermes
  catalog pin) remain published; `v3.0.4` and `v3.1.1` stay listed and
  untouched.
- **Catalogs:** the Hermes live entry still pins 3.0.4 until the re-pin of
  `NousResearch/hermes-agent#175149` updates it to 3.1.2 (that PR supersedes
  `#175010`, the 3.0.6-only re-pin). The OpenBot listing
  `openbot-hub/openbot#37552` was opened at 3.1.0; the bundle in this repo now
  names 3.1.2. Both await upstream review.
- **Live host on this box:** the v3 store (`user_version=5`) is unchanged by
  the 3.1.2 work; no live-store writes were made.
- **Earlier line:** 3.1.1 released at `2a04d8b` (first catalog review fixes),
  3.1.0 released at `98ed0b1` (PR #43 merged at `91a2ced`), docs archive PR #42
  at `376df7d`, 3.0.6 released at `602e4aa`. Historical records are in
  `docs/plan/archive/`; live pages are short.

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

1. **Catalog review** of `NousResearch/hermes-agent#175149` (being updated to
   3.1.2 after the second review; supersedes `#175010`) and the OpenBot listing
   `#37552` (opened at 3.1.0, bundle now 3.1.2) — not local code work.
2. **Known gaps from 3.0.6** — recurring-job seam coverage runs four of twelve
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

### State as of 2026-12-28 (reconciled against `fix/legacy-upgrade-3.1.2`; released line `v3.1.2`; catalogs open upstream)

| What | Where |
|---|---|
| **Released version** | **`v3.1.2`** tagged from the verified `fix/legacy-upgrade-3.1.2` tip (2026-12-28); GitHub Release published with the workflow-built wheel and sdist; `release/3.1.x` at the same commit and protected. **`v3.1.1`** (`2a04d8b`), **`v3.1.0`** (`98ed0b1`) and **`v3.0.6`** (`602e4aa`, `release/3.0.x` protected) remain published, and the live Hermes catalog pin **`v3.0.4`** (`f406ef4`) stays listed and untouched until PR #175149 merges at 3.1.2. OpenBot listing PR #37552 was opened at 3.1.0; the bundle here names 3.1.2. |
| **Development line** | `main` at `894779e` carries the 3.1.2 code/tests on `fix/legacy-upgrade-3.1.2` (the figures allowlist and docs/record stamp follow); source version 3.1.2. CI is green on the release tip (13/13 jobs); the 3.12 figure of record lives in [BASELINE.md](BASELINE.md). |
| **Last landed chunk** | **3.1.2 legacy upgrade fixes** — old-key restore of legacy v1 encrypted vault/backup sets regardless of author (`894779e`), foreign `*.enc` and unrelated plaintext untouched, file-count accounting preserves `.salt`/`.encrypted`/ciphertexts until all legacy files are accounted for, 3.0.4 and 3.0.6 mixed-vault upgrade tests. Before it: 3.1.1 catalog-review fixes (`c44fd15`, `v3.1.1` at `2a04d8b`), release 3.1.0 (`v3.1.0` at `98ed0b1`, PR #43 at `91a2ced`, code/test through `3bf34f6`, docs archive `376df7d`), 3.0.6 (`v3.0.6` at `602e4aa`, PR #39 at `55496df`, figures read `1d38579`, implementation `1a667be`, cut from `310bcff`). |
| **In flight** | **Nothing in flight.** The 3.1.2 release is cut; Hermes #175149 (updated to 3.1.2; supersedes #175010) and OpenBot #37552 are upstream review gates. |
| **Next piece of development** | Catalog re-pin review only; no new software chunk is queued. |
| **Stage** | 3.1.2 is released; 3.1.1, 3.1.0, 3.0.6 and 3.0.4 remain available; the catalog re-pins await upstream review. |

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
2. Catalog reviews are open (#175149 updated to 3.1.2, #175010 superseded,
   #37552 OpenBot); watch them for upstream review. `v3.1.2` is cut from
   `fix/legacy-upgrade-3.1.2` and the figures record is stamped in
   [BASELINE.md](BASELINE.md).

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
