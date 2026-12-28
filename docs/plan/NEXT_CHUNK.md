# EntropicMem: next steps

**Baseline:** the expected test counts live in [docs/plan/BASELINE.md](BASELINE.md) — the single source; no figure is restated here.

**Status 2026-12-28:** 3.1.2 fixes the second Hermes catalog review finding
on branch `fix/legacy-upgrade-3.1.2` (code/test `894779e`, then figures
allowlist and docs/record stamp); the release is cut from the verified tip with
the workflow-built wheel/sdist and `release/3.1.x` at the same commit. `v3.1.1`
(`2a04d8b`), `v3.1.0` (`98ed0b1`), `v3.0.6` (`602e4aa`) and the live Hermes
catalog pin `v3.0.4` (`f406ef4`, stays listed) remain published. The full old
Part A/Part B record is preserved in
[NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).

## Part A: what just landed

- **3.1.2 legacy upgrade fixes**, branch `fix/legacy-upgrade-3.1.2`
  (code/tests `894779e`):
  1. **Legacy v1 encrypted set restored regardless of author** — 3.0.4 through
     3.1.0 encrypted all vault files (and from 3.0.6 all backup files) without
     a path list; `security disable` now restores every old-key vault/backup
     `*.enc` that decrypts under the legacy key, including user-written notes
     with no EntropicMem frontmatter.
  2. **Unrelated files untouched** — foreign `*.enc` files that do not decrypt
     under the legacy key and unrelated plaintext notes stay byte-for-byte.
  3. **Recovery metadata preserved** — `.salt`, `.encrypted` and every
     ciphertext stay in place whenever the legacy marker's file count is not
     fully accounted for (missing/damaged ciphertext or missing count); disable
     refuses before mutating anything.
  4. **Upgrade guards** — `tests/unit/test_em312_legacy_upgrade.py` reproduces
     the 3.0.4 and 3.0.6/3.1.0 on-disk formats with mixed vaults, foreign
     encrypted data, damaged ciphertexts and missing counts; version and
     install/listing docs move to 3.1.2, `v3.0.4` and `v3.1.1` stay listed.
  Figures and verification live in [BASELINE.md](BASELINE.md) and
  `CHANGELOG.md`.
- **Release 3.1.2** — annotated tag `v3.1.2`, GitHub Release with workflow
  wheel/sdist, `release/3.1.x` fast-forwarded and protected; no published
  branch/tag/release removed.
- **Release 3.1.1** — tagged at `2a04d8b` on 2026-12-28; owned-file encryption,
  collision checks, owned-only capsule transfer and separate MCP Sentry
  consent; remains published.
- **Release 3.1.0** — tagged at `98ed0b1` on 2026-12-23; 3.1.0 candidates
  merged via PR #43 at `91a2ced`; release workflow green, wheel/sdist attached.
- **Release 3.0.6** — tagged at `602e4aa`; PR #39 merged at `55496df`; docs
  archive PR #42 at `376df7d`.
- **Catalog PRs** — Hermes `#175149` is the single re-pin to update to 3.1.2
  after the second review (supersedes the 3.0.6-only `#175010`); OpenBot
  `#37552` was opened at 3.1.0 and the bundle here now names 3.1.2.

## Part B: next chunk — 3.1.2 released 2026-12-28

No new development chunk is queued. The release followed the procedure in
[MARKETPLACE.md](../MARKETPLACE.md) §3 and the upstream catalog re-pins are
now maintainer-review gates:

1. **Released:** annotated tag `v3.1.2`, GitHub Release with the workflow-built
   wheel/sdist, `release/3.1.x` protected; `v3.1.1`, `v3.1.0`, `v3.0.6` and
   `v3.0.4` stay published.
2. Watch the upstream maintainer gates — Hermes #175149 (3.1.2) and OpenBot
   #37552 (3.1.0 listing, needs the 3.1.2 bundle re-pin). None is local work.
3. Known gaps from 3.0.6 remain recorded in MASTER_TODO (recurring-job seam
   coverage runs four of twelve job types; no real embedding backend on this
   box).

## Older plans and records

The complete historical Part A/Part B material (chunks 2–63, EM cards, decisions and
release records) is in [NEXT_CHUNK_HISTORY.md](archive/NEXT_CHUNK_HISTORY.md).
