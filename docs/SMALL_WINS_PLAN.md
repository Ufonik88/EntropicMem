# Small wins — audit backlog and the three implemented fixes

**Opened:** 2026-12-10, from a read-only audit of the tree at the 3.0.4-era tip.
**Status:** LANDED on `main` at `69597d7` (2026-12-10: three cards, the
record and branch-stamp commits, the merge of `origin/main`'s v3.0.5 landing,
and the combined figures stamp, fast-forwarded after 13/13 check-runs went
green on the exact tip; the branch is retired). The landing run's
`test (3.12)` leg read the host-pin projection back exactly, so no figure
moved, and the read pass folded it into the record (the run id is
allowlisted in `tests/test_cited_shas.py` as an Actions id, not a
commit). The landing checklist at the end is closed except the privacy
item, which could not be re-run on this box (the digest list is absent;
see the item).
**Standing constraints (unchanged):** the live embeddings flag stays **OFF**
(supermemory ruling; the flip is the owner's standing trigger, never an
agent act), the live store is never written by tests, no
`provides_tools`/`provides_hooks` change (release-gated), and intentional
v2/v3 duplication (shadow/cutover machinery, the pinned stopwords copy,
spec-vs-calibrated gate defaults) is not a defect.

Selection rule: impact × certainty ÷ risk. The three chosen wins are each
evidence-verified, small, and testable today; the perf items are real but
their estimates are unmeasured, so they stay backlog with a "measure first"
step instead of being shipped on a guess.

## The three implemented wins

- [x] **Win 1 — `doctor` sees the whole config the provider sees.**
  The provider loads host YAML, then dashboard JSON, then env paths
  (`plugins/entropicmem/scripts/em/provider/provider.py`, `_dashboard_config_source`
  and `_env_path_source`); `cmd_doctor` loaded only the YAML
  (`plugins/entropicmem/scripts/entropicmem.py`, config block), so its
  config FAIL/PASS and its embeddings verdict could certify a config that
  serving never sees. Fix: doctor appends the same dashboard JSON source
  (`$HERMES_HOME/entropicmem/config.json`, parsed fail-soft exactly as the
  provider does) and the same env-path source, in the provider's order.
  Test: an invalid value that exists only in the dashboard file must make
  doctor FAIL the config check (red before the fix).
- [x] **Win 2 — the typed mirror default stops lying, and a dead config row goes.**
  `mirror.background_review` defaults to `True` in the typed model
  (`plugins/entropicmem/scripts/em/config.py`, `MirrorConfig`) while shipped
  behaviour is default-off (provider SMART defaults; README agrees). The
  typed leaf is inert today, so this changes no serving behaviour — it
  aligns the schema's generated default with reality and removes the trap
  where wiring the leaf later silently inverts the default. The rule
  description is corrected to the README's semantics (mirroring built-in
  writes whose origin is `background_review`), the pin in
  `tests/unit/test_em407_config.py` moves deliberately `True → False`, and
  README's `extraction_timeout` row (zero hits in `plugins/` or `tests/`)
  is deleted. Test: the updated pin is red before the fix, green after.
- [x] **Win 3 — the upgrade path and current-state stamps tell the truth.**
  `docs/UPGRADING.md` sent upgraders to a raw `python -c` migrator snippet
  and listed `doctor` / `memory upgrade` as missing — both shipped in
  chunk 52 (`plugins/entropicmem/scripts/em/cli/parser.py`). The snippet is
  replaced with the real commands and the false "known gaps" go. Same
  pass: README hero count (36 → the real count), `docs/ARCHITECTURE.md`
  stale stamps (command count, `3.0.0.dev0` / "not wired in", migration
  range, released line), README's command table (add `doctor`, `memory
  upgrade`), and `docs/CLI_REFERENCE.md` rows for shipped subcommands
  (`security fix-permissions`, `audit verify`, `pending prune`,
  `import --trust-unverified`). The drift guard
  (`tests/test_cli_reference_drift.py`) is extended to pin the README hero
  form and the ARCHITECTURE count, which its `top-level commands` regex
  previously missed. Tests red before the doc fixes, green after.

## Backlog — the rest of the audit (not implemented here)

Perf, hot path (measure before/after on the existing harnesses first):

- **[DONE 2026-12-10, see the evidence log]** Engine-open churn per
  prefetch: `store_kind` re-peeks the DB on every `open_engine` (fresh
  read-only connect + master scan) bypassing the cached `_v3_store()`
  probe; on v2, `MemoryEngine._init_schema` re-runs per open. Cache by
  `(path, mtime_ns, size)`; in-process schema-init set.
- Core-memory block re-read, re-screened and re-hashed on every prefetch;
  cache keyed by file stat (the identity-cache pattern already in-tree).
- Triple `Store` open/close cycles per turn for meta writes in the
  provider; one lazy provider-owned meta store, closed at shutdown.
- `load_features` fetching `SELECT m.*` (content included) for features
  that need nine columns; narrow the column lists (zero behaviour change),
  then optionally one shared fetch in `retrieve`.
- Packer re-rendering/re-escaping per trial: bounded cache on the pure
  `escape_untrusted` (`em/provider/render.py`).
- Gate coverage rebuilding a throwaway in-memory FTS index per retrieve.
- `queue_prefetch`'s async candidate pool has no reader in `plugins/`
  (only its topic-state side effect is consumed) — wiring it touches
  dedup/generation semantics; it needs its own card, not a micro-fix.

Perf, batch/write paths:

- Vault index refresh commits per note (~5k commits on a full rebuild);
  add a batch-commit mode. `_rebuild_edges` re-reads files whose bodies
  are already in `notes_fts`.
- `EntityStore.link` per-gram SELECT loop plus a double content scan;
  one batched probe and one scan.

Config and CLI discoverability:

- **[DONE 2026-12-10, see the evidence log]** Dashboard schema gaps: no
  `paths.index_db` field in `SCHEMA_KEYS` / `config_schema.py` though the
  leaf exists and is consumed; and `core.writable_by_agent` declares no
  legacy alias though the file's promise and `LEGACY_KEY_MAP` carry
  `core_memory_writable`.
- `--check-deps` reports only the v2 sentence-transformers stack while
  doctor auto-selects fastembed first; `em_internal/embeddings.py` still
  says `entropicmem[semantic]` installs sentence-transformers (renamed to
  `semantic-st` in `pyproject.toml`).
- README "Known Limitations (2.8.x)" contradicts itself and the v3 line;
  retitle and split v2-store vs v3-store per bullet.

Hygiene:

- Seven grep-verified dead functions in `plugins/` (CLI validators,
  `scan_fact_content`, `delete_links_for_note`, `embed_batch`,
  `with_content`, `iter_leaf_keys`) — delete after an import check.
- `chmod_posix` implemented three times; use `em/util/fsperm.py` everywhere.
- One `_tag_list()` for the facade's three copies; one atomic-write
  helper in `em/util/` (parameterising mode/fsync faithfully); route
  read-only opens through `open_db(readonly=True)`; split `cmd_doctor`
  into per-check helpers.
- Stopwords single source of truth — only by explicitly reversing the
  recorded copy decision (equality is already pinned by test).

## Landing checklist (for the next agent)

- [x] Tests were written first and seen red for the right reason (see the
      evidence notes appended per win below as they complete).
- [x] Mutation checks from byte copies, never `git checkout` (repo rule):
      doctor's dashboard source removed → Win 1 test red; mirror default
      reverted → Win 2 pin red; a stated command count moved → Win 3
      drift tests red. Hash-verify each restore.
- [x] One card per commit with a CHANGELOG line under `[Unreleased]`
      (three win commits, the record commit, and this stamp).
- [x] Targeted guards green in the working tree: doctor/config/drift/
      docs-links/master-todo/cited-shas/suite-figures/mirror-lifecycle,
      the privacy guard with the digest list in place, and a ruff parity
      run (CI pins `ruff==0.16.2`; see `docs/plan/REMAINING_PLAN.md` §11
      for the throwaway-venv recipe). The full suite was also measured
      locally under CI's install line before the stamp (evidence log).
- [x] Figures re-stamp at landing: new tests and the new docs-links case
      for this page move the triples; measured one leg (the full suite
      under CI's install line) and re-recorded with
      `scripts/record_suite_figures.py --derive-from-record` per
      `docs/plan/BASELINE.md` (the record is the one source; plan pages
      state no figure). The CI figure is projected until the landing
      run's 3.12 leg is read.
- [x] Document control finished: `MASTER_TODO.md`,
      `docs/plan/REMAINING_PLAN.md`, `docs/plan/NEXT_CHUNK.md` describe
      committed vs landed honestly (landed on `main` at `69597d7` after
      13/13 green check-runs on the exact tip).
- [ ] Privacy check on changed files before any push (repo rule 4);
      tests ran with `ENTROPICMEM_MEMORY_DB`, `ENTROPICMEM_VAULT_PATH`
      and `ENTROPICMEM_INDEX_DB` unset in the caller's env. **Not
      re-runnable on this box after the landing:** the digest list lives
      outside the repo and is absent here, so the privacy test skips; the
      landed tip's full CI matrix (and `identity-guard`) was green, which
      is the check the repo can still make.

## Evidence log

Appended as each win completes: test names, red→green runs, mutation
checks, and anything not verified.

- **Win 1** (`test_doctor_fails_on_an_invalid_dashboard_config_value`,
  `tests/unit/test_em52_doctor_upgrade.py`): red before the fix (doctor
  exited 0 — the dashboard source was never read), green after.
  Mutation: replacing the dashboard `sources.append` with a pass made
  the test red again; restored from a byte copy, hash-verified, caches
  purged. Doctor now also appends the provider's `ENTROPICMEM_*` path
  source; the detail line names every source read. Malformed or
  non-object dashboard JSON stays fail-soft, exactly as the provider
  treats it.
- **Win 2** (`test_defaults_are_appendix_a_with_em306_owning_the_tuned_numbers`,
  `tests/unit/test_em407_config.py`): pin moved `True → False` first —
  red (`True is False`), green after the typed default flip. Mutation:
  default reverted to `True` → pin red; copy-restored, hash-verified.
  No serving behaviour change (the leaf remains inert in the provider;
  `tests/test_mirror_lifecycle.py` still passes). README's
  `extraction_timeout` row deleted (grep-verified zero code hits).
- **Win 3** (`tests/test_cli_reference_drift.py`): three new pins —
  ARCHITECTURE count, README hero count, pyproject description count.
  Red before the doc fixes (hero and architecture both understated the
  real count), green after. Mutations: hero and architecture counts
  each moved back → their pins red; copy-restored, hash-verified.
  `docs/UPGRADING.md`, `docs/ARCHITECTURE.md`, `docs/CLI_REFERENCE.md`
  and README's command table updated as listed under Win 3.
- **Guards run in the working tree** (throwaway venv, CI-pinned pytest,
  caller env scrubbed of `ENTROPICMEM_*` paths): the doctor, typed
  config, drift, mirror-lifecycle, docs-links, master-todo,
  cited-shas and suite-figures files — all passing together; the
  privacy guard passes with the digest list pointed at in place;
  `ruff==0.16.2` parity clean over `skills/ plugins/ scripts/ tests/
  benchmarks/ evals/`. The branch was then pushed and the **full suite
  measured locally** under CI's own install line against the record
  commit: 1 failed, 3403 passes, 2 skips, 2 xfails — the single red the
  figures guard's ancestry row, exactly the pre-stamp shape. That
  reconciles to the stamped CI-equivalent (3403 + 1, and independently
  the prior record + 5 new tests), recorded with the recorder's derive
  mode and `docs/plan/BASELINE.md` re-stamped projected; the landing
  CI run reads the projected figure back. `origin/main` then moved (the
  v3.0.5 Orca landing, PR #36, itself +5 with an identical stamp), so the
  branch merged `origin/main`, resolved the five shared record files
  keeping both landings' records, re-measured the merged tree (3 failed,
  3406 passes — all three reds stamp-resolved), and re-stamped the
  combined figures (the Orca record + 5).

## Post-landing wins (2026-12-10, after the landing)

The audit backlog's first two entries were implemented later the same day,
each test-first and mutation-checked from byte copies:

- **Dashboard schema gaps** (`97d9f98`): `paths.index_db` gained its
  `config_schema.py` field and `SCHEMA_KEYS` entry (it was already consumed
  by the loader), and `core.writable_by_agent` gained its
  `core_memory_writable` legacy alias. The alias pin test now covers every
  legacy name in `LEGACY_KEY_MAP`; three mutation classes red (field removed,
  schema key removed, alias removed), each restored from a byte copy.
- **Engine-open churn** (`fe0741b`): `store_kind` memoises per file
  fingerprint (path, device, inode, db and WAL mtime/size), and the v2
  schema ladder runs once per store per process, anchored to the `facts`
  table. Measured on this box: `store_kind` 0.444 → 0.030 ms, a full
  `open_engine` 1.352 → 0.643 ms. Four mutation classes red (memo lookup
  removed, fingerprint dropped, ladder skip removed, anchor removed),
  each restored from a byte copy. Refusals are not cached, and an in-place
  migration at the same path is re-peeked - both pinned by tests.

## Closing the backlog (2026-12-10, second pass)

Every remaining backlog entry was either implemented, measured, or refused with a reason.

**Implemented (each test-first, byte-copy mutation checks):**

- `--check-deps` (`0745a8c`): lists fastembed / sentence_transformers /
  openai_compat from `SELECTION_ORDER` and names the `auto` pick; an endpoint
  reads CONFIGURED, not INSTALLED. The stale `entropicmem[semantic]` header in
  `em_internal/embeddings.py` corrected. 3 mutation classes red.
- README's Known Limitations (`1b689e7`): split per store, F-004's v3
  resolution stated, the prefetch gate and the unconsumed pool described as
  the code has them, the unverified recall@5 figure dropped.
- Seven dead helpers (`f8084cb`) and the third `chmod_posix` copy
  (`cf54f7d`), both grep-verified repo-wide first.
- `em/util/atomic.py` (`4b8cb9f`): one atomic writer parameterising mode /
  fsync / newline; 8 tests, 5 mutation classes red. Five raw `mode=ro` opens
  now go through `open_db(readonly=True)`, and `cmd_doctor` is split per
  check with byte-identical output (diffed against a captured run). The
  audit's `_tag_list` copies no longer exist in the tree.
- Core-memory block cache, `escape_untrusted` memo, batched rebuild commits
  (`b7bd860`): 7 mutation classes red; measured above.

**Measured, then left in backlog (the plan's own measure-first rule):**

- `load_features` narrow columns: `SELECT m.*` vs the nine needed columns on
  5k rows / 100 ids measured 0.006 vs 0.003 ms - ~4 µs per retrieve. Noise;
  a change would be churn.
- `queue_prefetch`'s candidate pool: `candidate_pool()` is still unread
  outside tests (checked in `prefetch_service.py`), but wiring it changes
  dedup/generation semantics - its own card, as the plan says.
- `EntityStore.link` batching, gate-coverage FTS reuse, the provider meta
  store's lifetime: not measured in this pass; no change shipped on a guess.

**Refused, needs the owner:**

- The stopwords single source: the copy is a recorded deliberate decision
  (the v3 tree must not import the v2 flat modules) and equality is already
  pinned by a test. Reversing it is an owner call, not an agent one.

**Not re-runnable on this box:** the privacy digest check (the digest list
lives outside the repo and is absent here).

## Branch follow-up (2026-12-10, `small-wins-final`)

The branch's first CI run was red on two rows, both fixed on the branch and
read back from the green run:

- **`windows-import`: `BackupManager.restore` died with `WinError 5`.** The
  audit pass moved the backup verifier's read-only opens onto `open_db`, and
  `open_db` raised from the middle of its pragma set on a file that is not a
  database without closing the connection it had made. The handle survived the
  exception, and Windows refuses to replace a file while one is open on it, so
  the snapshot swap failed on exactly the damaged-store path restore exists
  for (POSIX renames an open file, which is why only Windows saw it). `open_db`
  now closes before re-raising (`3870807`); one portable guard,
  `test_a_failed_open_closes_the_connection_it_made`, proves the close.
- **The figures guard**: re-recorded by the recorder's derive mode at the new
  tree (one new guard), then read back from run `48591303679`'s `test (3.12)`
  leg - `3430 passed, 4 skipped, 2 xfailed`, the projection exactly - so the
  record re-anchors at the allowlist commit `1cad4b8` with CI **read**, not
  projected. [`BASELINE.md`](plan/BASELINE.md) is the record. The branch is
  not merged.
