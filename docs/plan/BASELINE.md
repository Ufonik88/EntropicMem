# Suite baseline — the one place the expected counts are written

**This file is the single source of truth for the expected test counts.**
`MASTER_TODO.md`, `NEXT_CHUNK.md` and `REMAINING_PLAN.md` *reference* it; they
must not restate the numbers, because three hand-copied triples mean three
edits per chunk and a silent one-page drift when one is missed. Update **this
file only** at the end of a chunk.

## Legend

The triple is **`passed / skipped / xfailed`** — in that order, everywhere.

* **passed** — ran and asserted true.
* **skipped** — did not run, by design, because something the test needs is
  absent on that machine (an optional dependency, a private file, the host
  checkout). A skip is not a failure.
* **xfailed** — ran, hit a condition the repo has agreed to accept for now
  (`tests/regressions/test_findings_v27.py`'s tracked debt). Not a failure.

**Failed is a fourth number and it is always 0 on a green run.** When a run
reports `2813 passed, 4 skipped, 2 xfailed`, that is green: nothing failed.
If a summary line ever contains `1 failed`, the run is red regardless of the
other three.

## The numbers

| Environment | Command | Triple |
|---|---|---|
| **CI, `test` job, Python 3.12** (the figure of record) | `pytest -q tests/` | **3654 passed, 4 skipped, 2 xfailed** *(read from the `test (3.12)` job log of run `52352128985` on the 3.1.2 docs commit `0a67bce`; all 13 jobs green on that exact SHA)* |
| This box, bare (`.venv311`, no extras) | `pytest -q tests/` | **3547 passed, 32 skipped, 2 xfailed** |
| This box, + the private digest list | `ENTROPICMEM_PRIVACY_DIGESTS_FILE=… pytest -q` | **3548 passed, 31 skipped, 2 xfailed** |
| This box, CI-equivalent (`.venv` 3.12 + extras + digest) | `pytest -q tests/` | **3656 passed, 2 skipped, 2 xfailed** |
| This box, Python 3.10 (`.venv310`, CI pins) | `pytest -q tests/` | **3656 passed, 2 skipped, 2 xfailed** |

Read as at `44bff62` (the figures allowlist commit for run `52352128985`; the code/test tree is `894779e`, whose allowlist edit changes no test count, and the docs/record stamp is one commit later). The 3.1.2 tree adds four legacy-upgrade guards in `tests/unit/test_em312_legacy_upgrade.py` (3.0.4 and 3.0.6/3.1.0 mixed-vault restore, damaged ciphertexts preserving recovery metadata, missing count preserving recovery metadata); all four are cryptography-guarded and skip on the bare box, so the bare row gains four skips and the CI-equivalent ladder gains four passes: bare **3547 / 32 / 2**, digest **3548 / 31 / 2**, CI-equiv **3656 / 2 / 2** and Python 3.10 **3656 / 2 / 2**. CI is **3654 / 4 / 2**, **read** from the `test (3.12)` job log of run `52352128985` on the 3.1.2 docs commit `0a67bce` (all 13 jobs green): the four CI skips are the two ops tests and the two absent-host pin tests, exactly the host-pin relation, and the run read the projection back exactly.

Read as at `e0b1a31` (the figures allowlist commit for run `52230888680`; the code/test tree is `c44fd15`, whose allowlist edit changes no test count, and the docs/record stamp is one commit later). The 3.1.1 tree adds 18 test cases over the 3.1.0 record: 8 mixed-vault/collision/capsule/init/restore guards in `tests/unit/test_em311_catalog_review.py` (three cryptography-guarded tests skip on the bare box) and 10 separate-consent guards in `tests/test_em_observability.py`. The full suite ran on this box on Python 3.12 with the extras and without the private digest list: **3648 passing tests, 3 skipped, 2 xfailed** plus the one known host-pin mismatch and the two pre-stamp figures-guard rows this record replaces; the CI-equivalent ladder is **3652 / 2 / 2** and Python 3.10 carries the same pinned count, so bare/digest are **3547 / 28 / 2** and **3548 / 27 / 2**. CI is **3650 / 4 / 2**, **read** from the `test (3.12)` job log of run `52230888680` on `77d9f4f` (all 13 jobs green): the four CI skips are the two ops tests and the two absent-host pin tests, exactly the host-pin relation, and the run read the projection back exactly (the pre-stamp branch run read 3648 passing tests with only the two figures guards red, plus 4 skipped and 2 xfailed).

Read as at `1d38579` (the 3.0.6 figures read pass and run-id allowlist commit on `fix/3.0.6`; the measured tree is `e53add1`/`369688f`, whose code and tests are identical in count — the allowlist edit changes no test count — and the branch was cut from `origin/main` at `310bcff`, committed and pushed for PR #39, now merged to `main` at `55496df` (branch retained); the complete tree adds 181 test cases across cards 1.1–9.1 plus the `tests/seams/` matrix and CI checks). **The measured legs are the CI-equivalent and Python 3.10, both 3626 / 2 / 2:** the full suite ran green on this box on Python 3.12 and 3.10 with the extras and the private digest list, the two environment skips being the two ops scripts. Bare is measured at **3524 / 25 / 2** (five additional cryptography-guarded durability tests skip without the security extra, and the digest test skips without the private list); digest is the bare tree plus that list at **3525 / 24 / 2**. CI is **3624 / 4 / 2**, **read** from the `test (3.12)` job log of run `51100672831`: the four CI skips are the two ops tests and the two absent-host pin tests, exactly the host-pin relation (−2 passed, +2 skipped from the CI-equivalent row).

Read as at `28e2b63` (the squash merge of PR #37; the figures were measured on this same tree at `b24cd01` on `props/pii-vault-props` for the property-test review hardening: the generated PII/vault guards strengthened, the `check_pii` locale-forwarding fix and eleven new tests. `git diff b24cd01 28e2b63 -- tests conftest.py pyproject.toml` is empty, so the squash moved only history, not the suite: the re-anchor exists because 28e2b63 is now the newest suite-surface commit and the earlier recorded sha is no longer its ancestor). **The one measured leg is the CI-equivalent, 3445 / 2 / 2, reconciled by the pinned relations:** the full suite under CI's own install line and the private digest list ran on the box against this tree — **1 failed, 3444 passes, 2 skips, 2 xfails in 249.80s** — and the single red is the figures-guard read-as-at row this stamp resolves (the pre-stamp shape), so 3444 + 1 = 3445; the history agrees independently: the previous record's CI-equivalent was 3434 / 2 / 2 and this branch adds exactly +11 guards (7 generated PII properties, 3 vault containment fuzz tests, 1 locale-redaction regression), 3434 + 11 = 3445. bare / digest / 3.10 are derived by the measured +11 delta and the record carries `derived: true` with CI **3443 / 4 / 2**, **projected** by the host-pin relation — the branch has no read figure yet, so a CI run's `test (3.12)` leg reads it and a read pass replaces this projection.

Read as at `f58743e` (the two review fixes OpenBot reproduced: the rebuild rollback, the failed-open close and the peek's catch; the stamp is one commit later, docs-only). **The one measured leg is the CI-equivalent, 3434 / 2 / 2:** the full suite under CI's own install line and the private digest list ran on the box against this tree - **3434 passed, 2 skipped, 2 xfailed in 246.00s** - three more than the previous record (the rebuild-rollback, foreign-store and fd-leak guards). bare / digest / 3.10 are derived by the measured +3 delta and the record carries `derived: true` with CI **3432 / 4 / 2**, **projected** by the host-pin relation - the branch has no read figure yet, so the landing run's `test (3.12)` leg reads it and a read pass replaces the projection.

Read as at `213dc65` (the atomic-writer tests made platform-correct, the newest suite-surface commit; the stamp is one commit later, docs-only). **The one measured leg is the CI-equivalent, 3431 / 2 / 2:** the full suite under CI's own install line and the private digest list ran on the box against this tree - **3430 passed, 1 failed, 2 skipped, 2 xfailed in 256.15s**, the single red being this stamp's own read-as-at guard - plus the 16 tests this branch adds (3 check-deps, 8 atomic-write, 3 core-memory cache, 1 render memo, 1 index batch). bare / digest / 3.10 are derived by the measured +16 delta and the record carries `derived: true` with CI **3429 / 4 / 2**, **projected** by the host-pin relation - the branch has no read figure yet, so the landing run's `test (3.12)` leg reads it and a read pass replaces the projection.

Read as at `fe0741b` (the two post-landing small wins: the dashboard schema gaps `97d9f98` and the engine-open memo `fe0741b`; the stamp is one commit later, docs-only, because the ancestry rule needs a stamp after the last suite-surface commit). **The one measured leg is the CI-equivalent, 3415 / 2 / 2:** the full suite under CI's own install line and the private digest list ran on the box against this tree — **3415 passed, 2 skipped, 2 xfailed in 255.97s** — six more than the previous record (three store-kind tests, three v2-schema tests). bare / digest / 3.10 are derived by the measured +6 delta and the record carries `derived: true` with CI **3413 / 4 / 2**, **projected** by the host-pin relation — the branch has no read figure yet, so the landing run's `test (3.12)` leg reads it and a read pass replaces the projection.

Read as at `4a9b2ce` (the allowlist commit for the landing run id, the newest suite-surface commit; the stamp is one commit later, docs-only, because the ancestry rule needs a stamp after the last suite-surface commit). The measured tree is the small-wins merge of `origin/main` at `1c2f944` — the v3.0.5 Orca landing, PR #36 squash `1b564f1` with its own docs-only re-anchor, merged into the small-wins branch. Both landings added five tests over the Sentry stamp: the Orca guards plus their docs-links case (CI read from run `48382553280`, cited here so its allowlist entry stays checkable — the merge's table-row resolution dropped that citation and this stamp restores it), and the small-wins doctor guard, three drift pins and plan docs-links case. **The one measured leg is the CI-equivalent, 3409 / 2 / 2, reconciled by the pinned relations:** the full suite under CI's own install line ran on the box against the merge tree — **3 failed, 3406 passes, 2 skips, 2 xfails in 240.14s** — and all three reds are rows this stamp resolves (the read-as-at agreement, the projected marking, and the run-id citation), so 3406 + 3 = 3409; independently, the Orca stamp's CI-equivalent plus the small-wins five gives the same figure. bare / digest / 3.10 are derived by the measured +5 delta over the Orca stamp and the record carries `derived: true` with CI **3407 / 4 / 2**, **read** from the landing tip's main push run `48497885620` (`test (3.12)`) — the host-pin projection was exact, so the read pass moved no figure.

Read as at `2f8b044` (the small-wins docs record commit — the stamp is one commit later, docs-only, because the ancestry rule needs a stamp after the last suite-surface commit: three small-win cards — doctor dashboard-config parity with one new guard, the typed mirror default alignment moving its pin, and upgrade/current-state doc truth with three new drift pins — plus `docs/SMALL_WINS_PLAN.md`, whose docs-links case is the fifth new test; mutation checks red per win with hash-verified copy-restores). **The one measured leg is the CI-equivalent, 3404 / 2 / 2, reconciled by the pinned relations:** the full suite under CI's own install line ran on the box against this exact tree — **1 failed, 3403 passes, 2 skips, 2 xfails in 247.72s** — and the single red is the figures-guard read-as-at row this stamp resolves (the pre-stamp shape), so 3403 + 1 = 3404. The history agrees independently: the Sentry stamp's CI-equivalent was 3399 / 2 / 2 and this pass adds exactly **+5** — one doctor guard, three drift pins, one docs-links case — 3399 + 5 = 3404. bare / digest / 3.10 are derived by the measured +5 delta and the record carries `derived: true` with CI **3402 / 4 / 2**, **projected** by the host-pin relation — the branch has no read figure yet, so the landing run's `test (3.12)` leg reads it and a read pass replaces the projection.

Read as at `1b564f1` (the squash merge that landed the Orca plugin as PR #36 —
the merge touches `tests/` through the plugin's guards and the run-id
allowlist, so the ancestry rule needs the docs-only stamp one commit later,
and this is that stamp; the branch commits it replaced are cited by the
landing record only as the squash). **The figures move by the branch's 5 new
guards:** CI-equivalent **3404 / 2 / 2**, bare **3307 / 20 / 2**, digest
**3308 / 19 / 2**, 3.10 **3404 / 2 / 2**, CI **3402 / 4 / 2** read from the
branch run's `test (3.12)` job log (`3402 passed, 4 skipped, 2 xfailed`), the
host-pin relation confirming the derived rows. The first stamp projected CI
one pass low by counting only the four manifest guards and missing the
docs-link case `docs/ORCA.md` adds; the branch's own run caught it, which is
what the read-back exists for. The three local rows are derived from the
recorded CI-equivalent by the recorder's pinned relations rather than re-run:
this box's suite is red on the figures guards mid-stamp plus the two
host-pin tests it passes and CI skips, and a second full local run adds
~18 minutes for rows that cannot disagree with the ladder.

Read as at the `v3.0.4` release-prep tip (re-anchored at the suite-green
tree: the `v3.0.3` tag's figures stamp named the local release-prep branch tip,
and the squash merge that landed PR #28 replaced that history, so the three
record guards fail at the tag on a commit no ref carries — `main` is already
green, PR #31 having re-anchored the record at the landed tip. This stamp
re-anchors the release at that green tree: the version moves to `3.0.4`, the
install lines and both `iconUrl` pins move to the new tag, the CHANGELOG gains
the `[3.0.4]` section, and the version test moves with the bump — no test
added or removed). **No figure moved — the record re-anchors with the triples
unchanged:** CI-equivalent **3387 / 2 / 2**, bare **3290 / 20 / 2**, digest
**3291 / 19 / 2**, 3.10 **3387 / 2 / 2**; CI **3385 / 4 / 2**, **projected**
by the host-pin relation — the branch has no check-run yet, so the landing
run's `test (3.12)` leg reads it and a later read pass replaces the
projection.

Read as at `8de76a5` (the multi-writer contradiction benchmark, re-anchored at the
squash merge that landed it — the merge touches `tests/`, so the ancestry rule
needs the stamp one commit later: `evals/multi_writer/`
generates a corpus in four shapes and runs it through the shipped write and read
path under `append` / `supersede` / `supersede_guard`, scoring which value is
served — 10 guards in `tests/unit/test_em_multi_writer_bench.py`, 3 mutation
checks red, no production line changed). **The one measured leg is the
CI-equivalent, 3387 / 2 / 2, reconciled by the pinned relations:** the full suite
under CI's own install line ran on the box against this exact tree — **3 failed,
3383 passes, 3 skips, 2 xfails in 13:00** — and all three reds are rows this
stamp or the host-pin relation accounts for: the known host-pin mismatch, the
CHANGELOG-figure row the record resolves, and a cited-SHA row raised by an
8-digit corpus seed read as if it were a commit (the seed was rewritten as a
seed before the stamp; no commit was ever cited). The +10 passes over the
`v3.0.3` stamp are the ten new guards. The three derived rows carry the measured
delta: bare **3290 / 20 / 2**, digest **3291 / 19 / 2**, 3.10 **3387 / 2 / 2**;
CI **3385 / 4 / 2**, **projected** by the host-pin relation — the branch is
local-only, so the landing run's `test (3.12)` leg reads it and a later read pass
replaces the projection.

Read as at `fce8c09` (the `v3.0.3` release-prep, re-anchored at the squash merge
that landed it — the merge touches `tests/`, so the ancestry rule needs the stamp
one commit later: the version moves to `3.0.3`
so the tag carries the `entropicmem-mcp` console script `v3.0.2` predates,
`.github/workflows/release.yml` builds the sdist and wheel on a published
release and refuses a wheel without the console script, the provider entry
point or `em/mcp_server.py`, and `integrations/openbot/plugin.json` pins both
`iconUrl` fields to the tag and states the release-wheel install line —
`tests/test_mcp_server.py` gains one validator-shape guard, 3 mutation checks
red against the real bundle, and the version test moves with the bump; no
production line changed). **The one measured leg is the CI-equivalent,
3377 / 2 / 2, reconciled by the pinned relations:** the full suite under CI's
own install line ran on the box against this exact tree — **2 failed, 3374
passes, 3 skips, 2 xfails in 11:48** — and the two reds are the same two
documented rows the previous stamp names: the known host-pin mismatch under
"Known CI coverage gap" (a clean `main` clone fails identically) and the
figures-guard drift row (the pre-stamp shape this stamp resolves). The +1 pass
over the previous stamp is the new listing guard. The three derived rows carry
the measured delta (+1 passed, no skip change): bare **3280 / 20 / 2**, digest
**3281 / 19 / 2**, 3.10 **3377 / 2 / 2**; CI **3375 / 4 / 2**, **projected**
by the host-pin relation — the branch is local-only, so the landing run's
`test (3.12)` leg reads it and a later read pass replaces the projection.

Read as at `ca822f7` (the harness-compatibility card: `docs/HARNESSES.md` maps
the one MCP server onto every common agent harness with verified per-harness
configs — six copy-paste fragments under `integrations/harnesses/`, a README
pointer, the `.gitignore` allowlist that carries them past the blanket
`*.json` privacy guard, and `tests/test_harness_snippets.py`'s eleven guards
pinning the fragment set, the fragments' launch commands, the map's links and
its tool table to the server that ships; no production line changed — every
behaviour asserted is behaviour the server already has). **The one measured
leg is the CI-equivalent, 3376 / 2 / 2, reconciled by the pinned relations:**
the full suite under CI's own install line ran on the box against this exact
tree — **2 failed, 3373 passes, 3 skips, 2 xfails in 13:52** — and the two
reds are each a documented row, not a suite fault: the known host-pin
mismatch under "Known CI coverage gap" (a clean `main` clone fails
identically) and the figures-guard drift row (the pre-stamp shape this stamp
itself resolves, red only because the card added tests while the record
still anchored at `5e72e76`). The recorder refuses a red summary line as a
figure by design, so the triple is carried by the relations it pins instead:
the red provider pin passes on a pin-matched box, the digest skip becomes a
pass with the list, and the drift row goes green at this stamp — 3373 + 3 =
3376, skips 3 − 1 = 2. The history agrees independently: the W48 record's
CI-equivalent was 3364 / 2 / 2 and this card adds exactly **+12** — eleven
new guards plus the one new case `test_docs_links` parametrizes over
`docs/HARNESSES.md` itself: 3364 + 12 = 3376. bare / digest / 3.10 are
derived by the measured +12 delta and the record carries `derived: true`;
the CI row is **projected** by the host-pin relation — the branch is
local-only and the push/PR/ff-merge are GitHubGert's side of the handoff, so
the landing run's `test (3.12)` leg reads the figure and a later read pass
replaces the projection. Both launch forms the fragments name were
smoke-verified on this box — the installed `entropicmem-mcp` console script,
from a throwaway install of this exact tree, and the checkout
`python -m em.mcp_server` form — each answering `initialize` + `tools/list`
with the nine tools at protocol `2025-11-25`. The private digest list is
still not on this host, so the digest leg stays derived and the collision
walk unmeasured, as the W45/W48 landings recorded before it.

Read as at `5e72e76` (the MNT W48 coverage record stamp: nineteen in-process
tests for `em/mcp_server.py`, the OpenBot bridge's MCP stdio server, on the
local branch `w48/coverage-mcp-server`, cut from `origin/main` at `b552761` —
the module at **100%** on the scoped measurement, 24.7% full-scope before it,
243 statements and 183 missed, its existing tests driving it as a subprocess
the suite's own measurement cannot see; 10 mutation checks red, each restored
from a byte copy, hash-verified; the stamp is the record pass over the code
commit, which is the tree these figures measure). **The one measured leg is
the CI-equivalent, 3364 / 2 / 2, reconciled by the pinned relations:** the
full suite under CI's own install line ran on the box against this exact
tree — **2 failed, 3361 passes, 3 skips, 2 xfails in 13:15** — and the two
reds are each a documented row, not a suite fault: the known host-pin
mismatch under "Known CI coverage gap" (the installed `hermes-agent` is
newer than `tests/harness/pinned_memory_provider.json`; a clean `main` clone
fails identically) and the figures-guard drift row (the pre-stamp shape this
stamp itself resolves, red only because the code commit added tests while
the record still anchored at `5f4e0a8`). The recorder refuses a red summary
line as a figure by design, so the triple is carried by the relations it
pins instead: the red provider pin passes on a pin-matched box, the digest
skip becomes a pass with the list, and the drift row goes green at this
stamp — 3361 + 3 = 3364, skips 3 − 1 = 2. The history agrees independently:
the `5f4e0a8` record's CI-equivalent was 3345 / 2 / 2 and this branch adds
exactly **+19** (the file's 13 existing tests plus the 19 new = 32; no other
test moved): 3345 + 19 = 3364. bare / digest / 3.10 are derived by the
measured +19 delta and the record carries `derived: true`; the CI row is
**projected** — the branch is local-only and the push/PR/ff-merge are
GitHubGert's side of the handoff, so the landing run's `test (3.12)` leg
reads the figure and a later read pass replaces the projection.

Read as at `5f4e0a8` (the W45 coverage landing's figures read pass; the
read-pass commit moved the suite surface via the run-id allowlist, so the record
anchors at it — the companion shape every landing uses). **The CI row is read,
not projected:** run `45086186655` — the landing merge's own post-merge run on
`main` — reads **3343 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job
log, 13/13 jobs green on the merge tip `8b1099c`. The merge tip's run before the
stamp was red on the figures-guard pair alone (the documented pre-stamp shape,
and a line carrying `failed` is never recorded), so the stamp was
recorded projected and this pass replaces the projection with the read: the
projection and the read agree exactly, as the host-pin relation predicted.

Read as at `c7b6838` (the W45 coverage merge: nine in-process tests for
`em/jobs/cli.py` landing on the OpenBot-bridge main. A merge commit touches
`tests/` by construction, so by the merge rule above the record anchors here and
one docs-only commit re-stamps the pair; the code and its tests are the merge's,
this stamp is the companion). **The one measured leg is the CI-equivalent,
3345 / 2 / 2**: the full suite under CI's own install line ran on the box against
this exact tree and read red on exactly three rows — the two figures-guard rows
(the pre-stamp shape this stamp resolves) and the one known host-pin mismatch
under "Known CI coverage gap" — with a pass count identical to the merge tip's
own CI read and the only skips the two internal-ops files and the absent private
digest list. The triple follows from that read by the relations the recorder
itself pins: the two host pins of `HOST_PINS` (the cli-mount pin passes here
beside the red provider pin; both pass on a pin-matched box), the one digest row
the ladder pins, and the two guard rows the stamp itself turns green. The history
agrees independently — the OpenBot-bridge record at `b9a2e40` carried **+17** and
this branch carried **+9** over the fork-point CI-equivalent of **3319 / 2 / 2**:
3319 + 17 + 9 = 3345. bare / digest / 3.10 are derived by the measured +9 delta
over the `b9a2e40` record and the record carries `derived: true`; the CI row is
**projected** — the merge tip's own run was red on the figures-guard pair alone,
and the tooling refuses a red summary line as a recorded figure — so the landing
run's `test (3.12)` leg reads the figure and a later read pass can cite it.

Read as at `b9a2e40` (Change Reviewer's two design calls on the OpenBot bridge:
the credential gate that now refuses natural phrasing and raw AWS key ids, and
the honest read-only hints; **+9 tests over the `bda39c6` record** — the
reviewer's `ac8a3bb` added three, this commit adds six — plus the cited-SHAs
allowlist for the OpenBot co-author trailer's GitHub App user id, which closes
the third red that trailer-bearing commits carried). **The CI row is
projected**, not read: the branch is local and unpushed, so no run exists for
this tree. The local figures are the previous record plus the measured +9-test
delta; every new test passes in each variant. The one local red is the
pre-existing host-pin mismatch described under "Known CI coverage gap" — the
installed `hermes-agent` is newer than
`tests/harness/pinned_memory_provider.json`, so the live host pin cannot pass
here, which is unrelated to this branch.

Read as at `bda39c6` (the OpenBot MCP bridge: a stdlib-only MCP stdio server,
the `entropicmem-mcp` console script, the prepared marketplace bundle and
`docs/OPENBOT.md`; **+8 tests** — seven MCP smoke/structural cases and one
docs-links case for the new page). **The CI row is projected**, not read: the
branch is local and unpushed, so no run exists for this tree. The local figures
are the previous record plus the measured +8-test delta; every new test passes
in each variant. The one local red is the pre-existing host-pin mismatch
described under "Known CI coverage gap" — the installed `hermes-agent` is newer
than `tests/harness/pinned_memory_provider.json`, so the live host pin cannot
pass here, which is unrelated to this branch.

Read as at `dfbc004` (the re-arm-preparation read pass; the read-pass commit
moved the suite surface via the run-id allowlist, so the record anchors at it —
the companion shape every landing uses). **The CI row is read, not projected:**
run `44290312795` reads **3317 passed, 4 skipped, 2 xfailed** from its
`test (3.12)` job log — 13/13 jobs green on the branch tip `efc9a9b`, exactly
what the derive mode projected from the one measured leg.

Read as at `ce1a816` (the re-arm-preparation landing: the pre-declared
[`P0C_REARM_DECLARATION.md`](P0C_REARM_DECLARATION.md) with its machinery — the
same-minor carve-out in `_shadow._same_minor`, clean tri-part patch stamps
only, dev-tree stamps still excluded — and `entropicmem doctor`'s
embeddings-readiness section, the re-arm's P1 precondition). **The one
measured leg is the CI-equivalent, 3319 / 2 / 2**, measured on the branch
content at this tree; the +10 delta over the em/net record is the nine new
tests plus the one docs-links parametrized case the new declaration page adds
(the worktree measurement's single red was exactly that case's
exists-on-disk-but-uncommitted artifact, verified green once committed); bare /
digest / 3.10 are derived and the record carries `derived: true`; the CI row is
**projected** — the landing run's `test (3.12)` leg reads the figure and the
read pass replaces the projection.

Read as at `6547e26` (the em/net read pass; the read-pass commit moved
the suite surface via the run-id allowlist, so the record anchors at it — the
companion shape every landing uses). **The CI row is read, not projected:** run
`44278563759` reads **3307 passed, 4 skipped, 2 xfailed** from its
`test (3.12)` job log — 13/13 jobs green on the branch tip `421aab5`, exactly
what the derive mode projected from the one measured leg.

Read as at `af11d24` (the em/net coverage landing: 11 test-only tests re-applied from
the standing branch `land/em-net-tests-w47`, itself recovered from
`land/coverage-net` — the module byte-identical, 4 mutation checks red against
it). **The one measured leg is the CI-equivalent, 3309 / 2 / 2, green** on this
box's `.venv`; bare / digest / 3.10 are derived by the measured +11 delta and
the record carries `derived: true`; the CI row is **projected** — the landing
run's `test (3.12)` leg reads the figure and the read pass replaces the
projection.

Read as at `c47fd06` (the derive-mode read pass; the read-pass commit moved
the suite surface via the run-id allowlist, so the record anchors at it — the
companion shape every landing uses). **The CI row is read, not projected:** run
`44275327193` reads **3296 passed, 4 skipped, 2 xfailed** from its
`test (3.12)` job log — 13/13 jobs green on the branch tip `17c2f5d`, exactly
what the derive mode projected from the one measured leg.

Read as at `05f5ef5` (the derive-mode landing: `scripts/record_suite_figures.py
--derive-from-record`, re-applied from the standing branch `w45/derive-stamp`
with two review defects fixed — the ci-line-vs-measured ladder check now red
under an eighth test, and the end-to-end test no longer coupled to this file's
transient wording). **The one measured leg is the CI-equivalent, 3298 / 2 / 2**
on this box's `.venv`; bare / digest / 3.10 are derived by the measured delta
(+8, the eight new tests) and the record carries `derived: true`; the CI row is
**projected** — the landing run's `test (3.12)` leg reads the figure and the
read pass replaces the projection.

Read as at `2ce814a` (the provenance-fix read pass; the read-pass commit moved
the suite surface via the run-id allowlist, so the record anchors at it — the
companion shape every landing uses). **The CI row is read, not projected:** run
`44272632061` reads **3288 passed, 4 skipped, 2 xfailed** from its
`test (3.12)` job log — 13/13 jobs green on the branch tip `1c61644`, exactly
the projection; the card adds no tests, so the counts carry forward unchanged
from `8c142c3`.

Read as at `6859d7e` (the provenance-fix record re-anchor: the counts are
unchanged by the card — it adds no tests, only `ALLOWED_NON_RESOLVING` entries —
so the measured triples carry forward from `8c142c3` and the CI row is
**projected**; the fix branch's landing run reads the figure and the read pass
replaces the projection).

Read as at `8c142c3` (the turn-source read pass; the read-pass commit
itself touches the allowlist in `tests/test_cited_shas.py`, moving the suite
surface, so the record anchors at this tip instead of the build `a86eb0e` —
the companion shape every landing before it used). **The CI row is read, not
projected:** run `42655175550` reads **3288 passed, 4 skipped, 2 xfailed**
from its `test (3.12)` job log — 13/13 jobs green on that exact SHA, exactly
the projection.

Read as at `a86eb0e` (the turn-source landing: the shadow tags each line as a
real turn or a cron preamble and the report scores real turns only — re-applied
from the source session's `9406c86` with the source SHA credited, plus its
pinning test re-anchored to this suite's five-var hermeticity fixture — the six
new report tests and the pinning test move the totals by +7; **bare is measured
green on the committed tree**, the rest of the legs follow the post-stamp
measured state, and the CI row is **projected** from the CI-equivalent; the
landing run's `test (3.12)` job reads the figure and the re-stamp replaces the
projection).

Read as at `4b4d26b` (the 3.0.2 release-prep read pass; the read-pass commit
itself touches the allowlist in `tests/test_cited_shas.py`, moving the suite
surface, so the record anchors at this tip instead of the build `6eebc76` —
the same companion shape as every landing before it). **The CI row is read,
not projected:** run `42630706326` on `4b4d26b` reads **3281 passed, 4
skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs green on
that exact SHA, exactly what the host-pin relation had projected.

Read as at `6eebc76` (the 3.0.2 release prep: the stray test-only landing recovered —
35 tests for `em.graph.model`, re-applied from the owner's own session's unmerged
branch (the guard's identity read its author name non-noreply, so the SHA the
branch carried shed with it; all
35 green on the current tree — plus the version 3.0.2 stamps everywhere the
release needs them; **bare and the CI-equivalent were measured on this box on the
committed tree**, the 3.10 row is the post-stamp measured state, and the CI row is
**projected** from the CI-equivalent by the host-pin relation; the release run's
`test (3.12)` leg reads the figure and the re-stamp replaces the projection).

Read as at `b2841ce` (the record's citation correction: the first read pass cited the check-run id of the branch-tip job as if it were a run id — it does not resolve as a run; the true source is run `42601854714`, the merge push at `5954862`, whose 3.12 job reads the same figure; the correction commit also touched the allowlist in `tests/test_cited_shas.py`, so the record anchors at it) (the hermeticity fixture: an autouse `tests/conftest.py`
fixture scrubs the five gateway-exported `ENTROPICMEM_*` path vars around each
test — provider.py's env-path source outranks every config a test writes, so a
test's provider resolved to the live store paths wherever a plugin-serving
gateway exports them; measured on the collector's box with its verbatim values,
51 env-caused failures in `tests/unit` that this fixture removes — verified
50 red -> 50 green on the sample file and full `tests/unit` green under the
leak on this box, and the scrub removed once to confirm the class returns).
No test was added or removed. **Bare, digest and the CI-equivalent were measured
on this box on the committed tree** (this box's `.venv311` carries no CI extras,
so its bare row reads lower than the CI-equivalent — the ladder below
reconciles), and the CI row is **projected** from the CI-equivalent by the
host-pin relation; **the CI row is read, not projected:** run `42601854714` on the merge tip `5954862` reads
**3246 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 18/18
check-runs green on that exact SHA, exactly what the host-pin relation had
projected.

**The previous record** — read as at `bcb74e7` (the entity-plan landing on; the companion re-stamp — the read-pass commit itself touches the allowlist in `tests/test_cited_shas.py`, moving the suite surface, so the record anchors at that tip instead) — landing on
`em-entity-plan-alias-first`: the P0c timed sample's own SQL finding —
`detect_entities` drove the alias probe from `entities`' profile autoindex, a
5,178-row scan, 44-324 ms a turn; a `CROSS JOIN` join-order pin restores the
alias-first drive, same rows row-identical at 0.18-0.42 ms and full retrieve
87-181 ms versus 174-404 ms; 1 structural test, 1 red mutation check). **The
bare/digest/CI-equivalent triples were measured green on the dirty tree before it
was committed** (the documented pre-stamp shape); **the 3.10 triple is the
post-stamp measured state** — the leg's first run read red only for the four
figures-guard rows the stamp itself resolves, so its stamped count is the
guard-inclusive total. The record's `.venv310` was REBUILT this session (a
homebrew python upgrade had left it pointing at 3.14 with pytest missing); its
restored package set follows CI's own install line (pytest/fastapi/httpx/
cryptography/pyyaml/numpy), which is why its skip count is 2, matching the
CI-equivalent, and not the 4 of the pre-crash leg. The CI row is **projected**,
not read: no run exists for this tree yet. The previous record (the report-shape
landing's read pass, run `123992897022`, CI **3220 passed, 4 skipped, 2 xfailed**)
remains in the record's historical set.

Read as at `6711e41` (the report-shape landing on `main`; the companion re-stamp — the read-pass commit itself touches the allowlist in `tests/test_cited_shas.py`, moving the suite surface, so the record anchors at that tip instead) on `main`: Hermes pushed a
report-only `_shadow.py` commit directly (`7230675`) under a non-noreply identity —
reverted at `5d7bbd2` and re-applied at `3295968` with the identity the guard
requires, a CHANGELOG entry, and the test holding the new report fields (`gatemix`
+ the raw ms distribution's min/turns); the host-only verbatim-report failure fixed
at `96707da` (`main`'s `--copy` default resolves the configured copy; the test pins
the copy on BOTH sides — 1 mutation check red); the published commit's identity
named by SHA in the guard's `ALLOWED_SHAS` at `7ffd788` rather than rewritten).
**Measured on the committed tree** (the four variant runs executed by the same
commands the `--measure` script drives; the script's own green-refusal tripped on
the lagging record, so the variant envelopes ran directly). **The CI row is read, not projected:** run `123992897022` on `bf25d75`
reads **3220 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log —
13/13 jobs green on that exact SHA, exactly what the host-pin relation
projected. The previous record
(chunk 62's read pass, run `41023060441`, CI **3219 passed, 4 skipped, 2 xfailed**)
remains in the record's historical set.

Read as at `aa0f867` (chunk 61 — the shadow's version read anchored to its own tree:
`_em_version` reads the `plugin.yaml` beside the running `_shadow.py` before falling
back to the imported `em` — a report run without the scripts on PYTHONPATH used to
self-describe as "unknown" and exclude every line (Hermes's readout gotcha), and a
shadowed `em` answered with the wrong tree's version; the discriminating test copies
the module into a tree whose manifest disagrees; 2 new tests, 1 red mutation check)
— **measured on the tree that became the chunk's build commit, before it was
committed** (the documented pre-stamp shape). The CI row is **projected**, not read:
no run exists for this tree yet. The previous record (chunk 60's read pass, run
`40931247338`, CI **3215 passed, 4 skipped, 2 xfailed**) remains in the record's
historical set.

Read as at `9774026` (chunk 60 — the shared-log mixed-version problem, from Hermes's
terminal inventory (11 profile plugin entries + a .bak, every tree stale, all feeding
ONE shared divergence log): the divergence line now records its build
(`em_version`), and the evaluation **excludes and reports** the lines from other
builds — never scores them; the fail-closed property moved to the sample level (the
turn floor counts only the scoring lines, so an excluded-heavy sample cannot read as
met); `doctor` gains the duplicate-plugin-tree check (count + version every
entropicmem tree under the hermes home's plugin paths — the owner's host's exact
situation, catchable in one command); 5 new tests, 2 red mutation checks and one
recorded equivalent (the doctor's `== 1` mutant absorbed by its own else))
— **measured on the tree that became the chunk's build commit, before it was
committed** (the documented pre-stamp shape). The CI row is **projected**, not read:
no run exists for this tree yet. The previous record (chunk 58's read pass, run
`40901576306`, CI **3212 passed, 4 skipped, 2 xfailed**) remains in the record's
historical set.

Read as at `d68d7b7` (chunk 58 — the shadow's miss semantics learn the gate's abstention
(Hermes's early-signal report: every real turn so far read v2=1 injected / v3=0, the
gate's calibrated abstention on short chat turns reading as a 100% miss): the line now
records the gate's own decision (`v3_gate`, derived from the outcome's shape —
`_gate_decision`, pure and pinned structurally), an abstained turn leaves the miss-rate
denominator (the abstain rate is its own reported number; the plan's promotion criteria
reward abstention on noise), `no-candidates` stays a miss (the teeth), and a line
without the gate key (an older log) keeps the strict reading — fail-closed; 6 new
tests, 3 red mutation checks) — **measured on the tree that became the chunk's build
commit, before it was committed** (the documented pre-stamp shape). **The CI row is read, not projected:** run `40901576306` on `9843578` reads
**3212 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs green
on that exact SHA, exactly what the host-pin relation had projected. The previous record (chunk
56's read pass, run `40870987173`, CI **3203 passed, 4 skipped, 2 xfailed**) remains in
the record's historical set.

Read as at `267107d` (chunk 57 — the shadow's silence made visible, from Hermes's
second blocker report: the flip's copy path failed twice silently — `run` swallowed
every failure at debug and a dead collection read as "healthy, no divergence"; the
failure is now counted (`shadow_state()`: failures / failure kinds / the last failure)
and the FIRST failure of each distinct kind logs a WARNING (the EM-703 pattern);
3 new tests, 2 red mutation checks) — **measured on the tree that became the chunk's
build commit, before it was committed** (the documented pre-stamp shape). **The CI row is read, not projected:** run `40901576306` on `9843578` reads
**3212 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs green
on that exact SHA, exactly what the host-pin relation had projected. The previous record (chunk
56's read pass, run `40870987173`, CI **3203 passed, 4 skipped, 2 xfailed**) remains in
the record's historical set.

Read as at `2e78748` (chunk 56 — the shadow's scratch dir is an allowed migration root,
from Hermes's P0c blocker: the guard's catch-all refused the shadow's own copy location,
so the shadow could never migrate its copy on a normal host and the collection produced
nothing; the decision is now a pure `_path_decision` with an **exact**
`<hermes_root>/entropicmem-shadow` allow after the live-store deny rules — the allow is
not a prefix family, siblings and other hermes dirs stay refused, and the deny rules
keep their precedence; 8 new tests, 2 red mutation checks) — **measured on the tree that
became the chunk's build commit, before it was committed** (the documented pre-stamp
shape). **The CI row is read, not projected:** run `124115571537` on `5d71a93` reads
**3222 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13
jobs green on that exact SHA, exactly what the host-pin relation had projected. The
previous record (chunk 55's read pass, run `40856373784`, CI **3195 passed, 4 skipped,
2 xfailed**) remains in the record's historical set.

Read as at `d006666` (chunk 55 / EM-904's prep: the version 3.0.0, the SKILL.md bump, the CHANGELOG's release section; the counts unchanged) — the fabrication evaluation refined to the ruling's own
word: each v3-only id is resolved against the shadow copy — **fabrication** = an
unresolvable or non-servable row (the hard ceiling, 0); a set-size difference (v3's
§3.6 block carries more real rows than v2's top-5) is reported as `extras_resolved`,
never as fabrication; fail-closed to the registered strict reading when no copy is
given; the report CLI gains `--copy` (default: the configured copy when it exists);
4 new tests, 2 red mutation checks) — **measured on the tree that became the chunk's
build commit, before it was committed** (the documented pre-stamp shape). **The CI row is read, not projected:** run `40850429987` on `01ba5c5` reads
**3195 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs green
on that exact SHA, exactly what the host-pin relation had projected. The previous record (chunk
53's read pass, run `40834857119`, CI **3191 passed, 4 skipped, 2 xfailed**) remains in
the record's historical set.

Read as at `2e6d85c` (chunk 53 — the shadow's fabrication rule narrowed to the memory
id-space, from Hermes's P0c proof run: the v3 render's episodic surface legitimately
injects `ep_*`/`mne_*` ids no v2 fact space can contain, and every proof line tripped
the hard `v3_only == 0` ceiling on them; `comparison_ids` now drops the episode space —
memory ids still map, a v3-native memory still fires, an unclassifiable id still passes
through; 2 new tests, 1 red mutation check) — **measured on the tree that became the
chunk's build commit, before it was committed** (the documented pre-stamp shape). **The CI row is read, not projected:** run `40834857119` on `49b63ed` reads
**3191 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs green
on that exact SHA after the re-run, exactly what the host-pin relation had projected. The previous record
(chunk 52's read pass, run `40829666854`, CI **3189 passed, 4 skipped, 2 xfailed**)
remains in the record's historical set.

Read as at `c7b3b8d` (chunk 52 — the release-readiness commands: `doctor` (the read-only
health report: the store's integrity/schema/engine, the config, the vault, the index, the
embedding state; ASCII PASS/WARN/FAIL, exit 1 on any FAIL, never writes) and `memory
upgrade` (the friendly v2→v3 cutover: `--status` read-only, the refusals — already v3, a
migration lock, a running provider, no `--yes` — before anything touches the store, the
migration with the opt-in scoped to the command and the caller's env restored after);
the command count moves 37→38 (doctor), the CLI reference + the README + the pyproject
description updated; 11 new tests, 4 red mutation checks and one recorded equivalent —
the doctor's integrity-status masking is absorbed by the unopenable-store FAIL path)
— **measured on the tree that became the chunk's build commit, before it was committed**
(the documented pre-stamp shape). The CI row is **projected**, not read: no run exists
for this tree yet. The previous record (chunk 51's read pass, run `40752588511`, CI
**3178 passed, 4 skipped, 2 xfailed**) remains in the record's historical set.

Read as at `a26dd8a` (chunk 51 — the cutover-correctness round, from Hermes's audit:
the migration guard runs only when a migration would run — an already-migrated store
opens without the env var, and an empty store is created without it — the capsule import
refuses a store newer than the build and backs the target up before replacing it, the
profile-patch gate reads the typed `core.writable_by_agent` (the key was inert), and the
stale rename record is corrected (`entropicmem_patch_core_memory` never existed); 8 new
tests, 6 red mutation checks) — **measured on the tree that became the chunk's build
commit, before it was committed** (the documented pre-stamp shape). **The CI row is read, not projected:** run `40752588511` on `4d75616` reads
**3178 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs green
on that exact SHA, exactly what the host-pin relation had projected (the record is
re-stamped at the read pass's own commit because the allowlist entry touches `tests/`).
The previous record (chunk 50's
read pass, run `40721172839`, CI **3170 passed, 4 skipped, 2 xfailed**) remains in the
record's historical set.

Read as at `adb88bc` (chunk 50 — EM-901's upgrade drills: the committed v2.3/2.5/2.7
fixtures and the derived 2.8.1 generation driven to 3.0 — five migrations, legacy-id
resolution through the v3 read path, the old-style vault and legacy index rebuilt and
served, the capsule sync 2.8→3.0 and the pinned 3.0→2.8 limitation; the drill found and
fixed a real old-vault break — a 2.8 vault's `tags: ` null reached `Note.importance` as
`None` and killed the index rebuild; and the capsule export's `with sqlite3.connect(...)` handles never closed — on Windows that deadlocks the export's temp cleanup, the `windows-import` leg caught it; 10 new tests, 5 red mutation checks) — **measured on
the tree that became the chunk's build commit, before it was committed** (the documented
pre-stamp shape). **The CI row is read, not projected:** run `40721172839` on `1765a2d`
reads **3170 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log — 13/13 jobs
green on that exact SHA, exactly what the host-pin relation had projected from the
CI-equivalent (the record is re-stamped at the read pass's own commit because the
allowlist entry touches `tests/` — the read-as-at sha moves with it). The previous record (chunk 49's read pass, run `40693532624`, CI **3159 passed, 4 skipped,
2 xfailed**) remains in the record's historical set.

**The previous record** was EM-703 + EM-705 at `a15892e` (built as `859f12d` + `b570065` on `em-703-705-security`:
every store write screens for prompt injection in overlapping windows, the trust policy decides what a
flagged shape means, and `purge` erases the memory's vectors and schedules the vault's regeneration;
43 new tests and 30 red mutation checks, plus the figures re-stamp, the docs record and the run-id
allowlist) — measured for the tree at that commit. **CI has run for this tree, and this row's
figure is read.** The build tip's own run `39951235609` was red on the figures-guard pair alone —
the ancestry assertion (the record then still named `e4910c7`) and these four figures not yet
being in the record, the documented pre-stamp shape — so the CI row above stood **projected**
from the CI-equivalent reading by the host-pin relation; the record commits (`f7fb7a1` +
`17684d9`) then landed the figures into the record and re-stamped it, and the landing run
`39957746506` read **3135 passed, 4 skipped, 2 xfailed** from its `test (3.12)` job log on
`17684d9` — 13/13 jobs green, exactly what the host-pin relation had projected from the
CI-equivalent. Commits that touch `tests/` (this read pass's own run-id allowlist entry) are
never ancestors of a record written before them: **the companion docs-only commit that made this
tip re-stamped the record at this pass's commit** — the figure stays the landing tree's figure.
**The previous record** was EM-607 at `e4910c7` (bare 2997 / 20 / 2, digest 2998 / 19 / 2,
CI-equivalent 3094 / 2 / 2, 3.10 3092 / 4 / 2, CI 3092 / 4 / 2 **read** from run `39666424863`,
which ran on `e0f39a5`), and before it the cited-SHA reachability fix at `cf872e5` (bare 2967 / 20 / 2,
digest 2968 / 19 / 2, CI-equivalent 3064 / 2 / 2, 3.10 3062 / 4 / 2, CI 3062 / 4 / 2 read from
run `39640594895`, and the landed tip's run `39629454711` on `73bed69` read the
identical triple), and before it EM-606 at `575eb06` (bare **2943 / 20 / 2**, digest **2944 / 19 / 2**, CI-equivalent **3040 / 2 / 2**, 3.10 **3038 / 4 / 2**, CI **3038 / 4 / 2** projected); before it, EM-605 slice 2.5 at `0c40385` (bare **2943 / 19 / 2**, digest **2944 / 18 / 2**, CI-equivalent **3025 / 2 / 2**, 3.10 **3023 / 4 / 2**, CI **3023 / 4 / 2** projected); before it, slice 2.4 at `6936574` (bare **2940 / 19 / 2**, digest **2941 / 18 / 2**, CI-equivalent **3022 / 2 / 2**, 3.10 **3020 / 4 / 2**, CI **3020 / 4 / 2** projected); before it, slice 2.3 at `e08694a` (bare **2932 / 19 / 2**, digest **2933 / 18 / 2**, CI-equivalent **3014 / 2 / 2**, 3.10 **3012 / 4 / 2**, CI **3012 / 4 / 2** projected); before it, slice 2.2 at `1e5b739` (bare **2923 / 19 / 2**, digest **2924 / 18 / 2**, CI-equivalent **3005 / 2 / 2**, 3.10 **3003 / 4 / 2**, CI **3003 / 4 / 2** projected); before it, slice 2.1 at `69dc223` (bare **2911 / 19 / 2**, digest **2912 / 18 / 2**,
CI-equivalent **2993 / 2 / 2**, 3.10 **2991 / 4 / 2**, CI **2991 / 4 / 2** projected); before it,
chunk 43 at `5258b46` —
**confirmed green on that exact SHA:** run **`39251351180`** (a `push` to `em-605-followups`),
all 11 jobs success, `identity-guard` and `windows-import` included (1762 passed there), CI's
3.12 count **2954 / 4 / 2**, all four legs of that matrix identical and read from the job log.
The run before it was **`39236004212`** (the
`em-605-graph-split` push at `2fd7812`: all 11 jobs success, `identity-guard` and
`windows-import` included, CI 3.12 **2936 / 4 / 2** on all four legs), re-verified on `main`
by run **`39237280578`**; before it `e6647e7` (run `39231027295`), `adb1439` (run
`39226716232`) and `4cde953` (run `39219386624`). CI's figure is **read from the job log**,
never assumed: `gh run view <run-id> --log`; at that time all four CI legs (3.10–3.13)
reported the identical triple. **The gap between this box's CI-equivalent reading and CI is in
the middle column, not the total — `3137 / 2 / 2` versus `3135 / 4 / 2` is `−2 passed,
+2 skipped`, the two hermes-agent host pins that pass here and skip in CI**, the same pair the
ladder below walks. **The five rows in this table are the figures of record and live in exactly
one other place, [`suite_figures.json`](suite_figures.json), which
[`scripts/record_suite_figures.py`](../../scripts/record_suite_figures.py) writes from
pytest summary lines and [`tests/test_suite_figures.py`](../../tests/test_suite_figures.py)
checks them against.**

## Why the three environments differ

**CI's 4 skips** — the same four on every leg, because the conditions are
host-absence and are identical on all runners (measured by running these four
files with `HOME` pointed at an empty directory, which reproduces CI exactly:
`42 passed, 4 skipped`):

1. `tests/test_v2_1_8.py` — **module-level** skip, so the whole module counts
   as one: "health/stability-gate scripts live in the internal ops workspace
   (not the public repo)".
2. `tests/test_v2_2_0.py::test_health_check_has_new_checks` — same workspace.
3. `tests/test_provider_contract.py::test_the_pin_matches_the_host_when_the_host_is_reachable`
   — "pinned hermes-agent not reachable on this box".
4. `tests/unit/test_em408_cli_mount.py::test_the_host_discovery_contract_is_pinned`
   — "hermes-agent checkout not reachable (CI: the host is absent)".

The last two **pass** on a dev box that has a `hermes-agent` checkout, which is
why the CI-equivalent local run shows only 2 skips and 2 more passes.

**Bare's 25 skips** — the optional dependencies the bare venv does not install
plus the two ops tests and the absent private digest list. Measured directly,
file by file:

| Reason | Skips | Files |
|---|---|---|
| `could not import 'fastapi'` | 5 | `test_graph_static.py`, `test_graph_server_v2_6.py`, `test_graph_server_titles.py`, `test_graph_server_security.py`, `test_graph_server_hardening_2.py` |
| `cryptography not installed` | 7 | `test_security_decrypt_guard.py` (5), `test_phase11.py` (2) |
| `could not import 'cryptography'` | 8 | `test_storage_modes.py` (3), `test_em306_durability.py` (5) |
| `could not import 'numpy'` | 2 | `test_em_embedding_cache.py` |
| internal ops workspace | 2 | `test_v2_1_8.py`, `test_v2_2_0.py` |
| **private digest list not configured** | **1** | `tests/evals/test_no_personal_data.py` |
| **Total** | **25** | |

Those ten dependency files are **+101 passed / −22 skipped** measured
together (`52 passed, 22 skipped` bare vs `153 passed, 0 skipped` with extras).

**Why bare-with-digest shows 19, not 20.** `tests/evals/test_no_personal_data.py`
skips when the private digest list is absent and **passes** when it is present —
so pointing `ENTROPICMEM_PRIVACY_DIGESTS_FILE` at the list converts exactly one
skip into one pass. **This is by design, not a flake:** the test is the privacy
collision check, it must not run blind, and the two numbers are meant to be read
as a pair. The dev box does not have the list at the default path
(`~/.config/entropicmem/privacy-digests.txt` is absent); it lives at
`~/Documents/EntropicMem Dev docs/privacy-digests.txt`.

**Python 3.10 is a supported target, and the full suite runs there before a landing.**
`requires-python = ">=3.10"` and the `test` matrix runs 3.10–3.14, so 3.10 is not
best-effort: the row above is a full `pytest -q tests/` on this box's 3.10 venv, not
the touched files. (An earlier record said "the 3.10 leg green for the touched
files", which was the weaker check this replaces.)

## Known CI coverage gap — the two host pins

**Two tests pass on a dev box and never run in CI.** They are the two hermes-agent
host pins named in the skip list above:

* `tests/test_provider_contract.py::test_the_pin_matches_the_host_when_the_host_is_reachable`
* `tests/unit/test_em408_cli_mount.py::test_the_host_discovery_contract_is_pinned`

CI has no `hermes-agent` checkout, so both skip on every runner and on every Python
leg — which means the assertions that would catch a drift between the pinned host
contract and the host the plugin actually runs against are **the only two assertions
in the repo that CI never exercises**. Their *shape* is pinned elsewhere (the
provider-contract surface, the CLI mount), but not the pin itself.

**Decision, recorded rather than left implicit:** this is a known gap, not an
oversight. Closing it needs a scheduled or manual job on a host with the checkout
(the same condition `test_the_pin_matches_the_host_when_the_host_is_reachable`
tests for), which is infrastructure the repo does not have today; a runner cannot
manufacture the checkout without fetching and pinning a host, which is a release-
adjacent decision. Until that job exists, a change touching the host contract must
be verified on a box that has one — this box does, which is why the two pins show as
*passes* in both the CI-equivalent 3.12 and Python 3.10 rows above; CI has no host
checkout, so its row shows the four skips.

**The full bare → CI ladder** (the 3.1.0 candidate tree adds 8 test cases over the 3.0.6
record; the measured ladder below carries the rest):

```
bare          3547 / 32 / 2
+ extras      +108 passed, −29 skipped   (fastapi/crypto/numpy files incl. twelve crypto guards)
+ digest list +1 passed,  −1 skipped    (test_no_personal_data.py)
= CI-equiv    3656 /  2 / 2
− host pins   −2 passed,  +2 skipped    (the two hermes-agent tests skip in CI)
= CI          3654 /  4 / 2   (read from run 52352128985's test (3.12) log at 0a67bce)
```

## Citing CI evidence — one trap

The Actions API's `head_sha` for a run can name a commit that **no longer
exists on any branch** — a push that was later rebased, or whose branch was
deleted, with the same content re-landed under a different SHA. Citing that
`head_sha` produces a broken citation, and `tests/test_cited_shas.py` will
(rightly) fail it. **Cite the SHA that is an ancestor of `main`**, and use the
run and job ids (allowlisted there) as the evidence for which run failed.
A 2026-10-17 instance of exactly this: the push that went red on all four legs
reported `head_sha cb88d47`, which is unreachable from every branch; its
content had already landed in main as `8dc725a`.

## Updating this file

At the end of a chunk: **commit the code and its tests first**, then measure the
clean tree at that commit, then edit the five rows above and the `Read as at` SHA
to match, and commit the docs. Measuring an uncommitted tree stamps a SHA that
does not contain what was measured; the guard's ancestry check rejects it.

```
python scripts/record_suite_figures.py --measure \
    --ci-run <the branch's run id> --ci-line "<the 3.12 job log's summary line>"
```

For a landing that is committed locally and not pushed, pass `--ci-run ""` with no
`--ci-line`: an **explicit** empty value clears the run id and records
`ci_projected: true`, while an omitted flag inherits the previous run id (the usual
re-measure after reading CI). A projected record must say so in the CI row, and a
read one must not — the guard checks both directions.

**A merge commit that touches `tests/` reddens the ancestry rule by construction.** The
rule wants the newest commit on the suite surface to be an *ancestor* of the recorded SHA,
and a merge commit is never an ancestor of the commits it merges — even when it changes no
test count. So a landing that merges a branch touching `tests/` takes **one extra docs-only
commit after the merge** that re-stamps `suite_figures.json`'s `sha` and this page's
`Read as at` at the merge commit; the re-stamp is docs, so it does not move the suite
surface, and the pair is green together. The history alternates exactly this way
(`b99437a` red → `55eb8c5` green; `0705d21` red → `aa9a451` green).

**When a read figure replaces a projection, flip the prose in the same commit.** Two
landings' worth of drift came from doing it in halves: the CI row said "read" while the
paragraph under the table still said "CI has not run for it … projected". Both statements
sit on this page, so the guard cannot catch the contradiction — only reading it can.

That measures the four local variants from pytest's own summary lines, refuses a
red run or a figure that breaks the host-pin arithmetic, writes
[`suite_figures.json`](suite_figures.json) and then runs the guard. The guard
fails when this table, the CHANGELOG, the MASTER_TODO ledger, plan §11 or
`NEXT_CHUNK.md` state a triple that is neither current nor historical, or when the
newest commit touching the suite surface is not an ancestor of the measured SHA
(the security-hardening commits added 17 tests after `5258b46` and every guard
stayed green) — which is the drift a hand-typed figure caused on 2026-10-19, twice.
