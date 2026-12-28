# EntropicMem: next steps

**Baseline:** the expected test counts live in [docs/plan/BASELINE.md](BASELINE.md) — the single source; no figure is restated here.

**Status 2026-12-28:** 3.1.1 fixes the Hermes catalog review on branch
`fix/catalog-review-3.1.1` (code/test `c44fd15`, then figures allowlist and
docs/record stamp); the release is cut from the verified tip with the
workflow-built wheel/sdist and `release/3.1.x` at the same commit. `v3.1.0`
(`98ed0b1`), `v3.0.6` (`602e4aa`) and the live Hermes catalog pin `v3.0.4`
(`f406ef4`, stays listed) remain published. The full old Part A/Part B record
is preserved in [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).

## Part A: what just landed

- **3.1.1 catalog-review fixes**, branch `fix/catalog-review-3.1.1`
  (code/tests `c44fd15`):
  1. **Owned-file encryption/cleanup/restore** — `em_internal/ownership.py`
     defines explicitly owned vault/store/backup files; `security enable`,
     `_remove_plaintext_remnants`, `security disable` and
     `fix-permissions` only touch those, leave unrelated vault notes, foreign
     `*.enc` files and hand-made backup files alone, and record the encrypted
     set in a version-2 `.encrypted` marker (legacy fallback decrypts
     candidates in memory to distinguish owned notes from foreign encrypted
     data).
  2. **Collision checks before changes** — encryption/decryption refuse
     existing targets; capsule import refuses non-owned vault members and
     existing vault files with different content before backup/replacement;
     `init` keeps existing templates unless `--force` and never overwrites an
     earlier `.bak`.
  3. **Capsule export/import owned-vault-only** — a mixed vault's unrelated
     files are neither exported nor restored.
  4. **Separate reporter consent** — the standalone MCP Sentry reporter needs
     both `SENTRY_DSN` and explicit `ENTROPICMEM_ERROR_REPORTING` opt-in, and
     docs disclose it; version and install/listing docs move to 3.1.1,
     `v3.0.4` stays listed.
  Figures and verification live in [BASELINE.md](BASELINE.md) and
  `CHANGELOG.md`.
- **Release 3.1.1** — annotated tag `v3.1.1`, GitHub Release with workflow
  wheel/sdist, `release/3.1.x` fast-forwarded and protected; no published
  branch/tag/release removed.
- **Release 3.1.0** — tagged at `98ed0b1` on 2026-12-23; 3.1.0 candidates
  merged via PR #43 at `91a2ced` (legacy aliases removed, v3 retrieval on by
  default, fresh Hermes installs as v3, provider/CLI split); release workflow
  green, wheel/sdist attached.
- **Release 3.0.6** — tagged at `602e4aa`; PR #39 merged at `55496df`; docs
  archive PR #42 at `376df7d`.
- **Catalog PRs** — Hermes `#175149` is the single re-pin to update to 3.1.1
  (supersedes the 3.0.6-only `#175010`); OpenBot `#37552` was opened at 3.1.0
  and the bundle here now names 3.1.1.

## Part B: next chunk — 3.1.1 released 2026-12-28

No new development chunk is queued. The release followed the procedure in
[MARKETPLACE.md](../MARKETPLACE.md) §3 and the upstream catalog re-pins are
now maintainer-review gates:

1. **Released:** annotated tag `v3.1.1`, GitHub Release with the workflow-built
   wheel/sdist, `release/3.1.x` protected; `v3.0.4` and `v3.1.0` stay
   published.
2. Watch the upstream maintainer gates — Hermes #175149 (3.1.1) and OpenBot
   #37552 (3.1.0 listing, needs the 3.1.1 bundle re-pin). None is local work.
3. Known gaps from 3.0.6 remain recorded in MASTER_TODO (recurring-job seam
   coverage runs four of twelve job types; no real embedding backend on this
   box).

## Older plans and records

The complete historical Part A/Part B material (chunks 2–63, EM cards, decisions and
release records) is in [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).
