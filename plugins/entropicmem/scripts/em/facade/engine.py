"""EM-211: the v3 facade engine — the v2 ``MemoryEngine`` API over ``em.store``.

``V3Engine`` keeps the v2 engine API (the exact surface the Hermes provider
uses is pinned in ``em.facade.contract``) on top of the v3 storage core.

Chunk 4 landed the READ half: ``get_fact`` (including ``legacy_id``
resolution, which is what the provider's mirror lookup needs), ``stats``,
``recall_with_relevance``, ``recall_hybrid`` and ``next_episode_wave``.
Chunk 5 landed the WRITE half: ``remember``, ``forget``, ``touch``,
``extract_and_store``, ``prune_pending``, ``add_episode`` and ``consolidate``.
The mirror call and the entity linker are chunks 6 and 7. Nothing here is wired
into the provider yet.

Design notes for reviewers:

* The load-bearing pair is ``remember`` + ``get_fact``. The provider finds a
  mirror row with ``get_fact(StoredFact.make_id(content))`` where
  ``make_id = sha256(content)[:16]``; v3 ids are ULIDs, so ``remember`` stamps
  that value as ``legacy_id`` and ``MemoryStore.get`` resolves it. Because
  ``memories.legacy_id`` is UNIQUE and content-derived, it is stamped only for
  a profile-wide write (v2 had one owner per database); a user-scoped row
  leaves it empty so two users can store the same sentence.
* A v2 write did its policy, PII, duplicate, version, outbox and audit work
  inline. Here ``MemoryStore.add`` owns all of it, so ``remember`` is
  translation rather than reimplementation — that is the point of the size
  guard in the plan.
* Writes that mean to destroy or archive first take a throttled snapshot
  (``snapshot_if_due``), outside the write transaction: EM-210's "100 forget
  calls give at most one snapshot an hour" is met here, by the facade, rather
  than by v2's unthrottled per-call ``_backup()``.
* Recall borrows v2's ``StoredFact`` and scoring helpers
  (``build_fts_query``, ``coverage``, ``run_fts_match``, the LIKE fallback)
  from ``memory_engine`` — lazily, because at 3.0 ``memory_engine.py`` becomes
  a back-compat shim over this facade and a module-level import would be a
  cycle — so the parity suite pins identical behaviour while S3 builds the
  real v3 retriever. Returned ``StoredFact.id`` is ``legacy_id`` when the row
  carries one (migrated or mirrored rows) else the v3 id, the card's rule.
* **P0b: the read half has a second mode.** On a v3 store, 3.1.0 enables it by
  default: ``recall_with_relevance`` serves from ``em.retrieval`` unless
  ``ENTROPICMEM_V3_RETRIEVAL`` is explicitly set to a false value (``0``,
  ``false``, ``off``, ``no``, ``""``). It is only reachable on a v3 store,
  because a v2 store never gets this class. It calls the one shared
  ``pipeline.retrieve`` the eval adapter and the shadow call, never a copy of
  the sequence. The off path is byte-identical to the pre-P0b behaviour and
  that is pinned by a golden, not assumed; the on path maps the pipeline's
  **memory** rankings back into v2 ``StoredFact``s, so the provider's renderer
  is untouched and no renderer is added here. Two recorded differences on the
  on path: **episodes are skipped** (a v2 fact has no episode shape, and §3.6's
  renderer is EM-307's), and v2's ``min_relevance``/decay parameters are *not*
  applied on top of S3's gate — the gate's support test and ``min_score`` are
  the filter there, and mixing v2's scale with S3's would be a third rule.
* Only ``status='active'`` memories recall, and a ``deleted`` row reads as
  absent through ``get_fact`` too: v2's ``forget`` removed the row outright.
  Pending rows surface through ``get_fact`` by id (v2 kept them in a separate
  table the recall paths never touched) but never through recall.
* ``recall_hybrid``'s vector leg is EM-303; until it lands, hybrid is the
  FTS-only pass — exactly what v2 does when embeddings are off.
  ``expand_links`` and ``auto_reinforce`` are accepted and inert: graph
  expansion needs the v2 ``graph_edges`` (it moves with the mirror chunk) and
  reinforcement is a graph-edge write that moves with the linker chunk.
  Recorded as ``Deviation:`` in the PR.

Recorded v3 semantic changes from v2, each pinned by a test:

* ``remember`` does not fuzzy-overwrite. v2's EM-109 near-duplicate rule could
  rewrite a stored fact in place; v3 only collapses *exact* duplicates
  (``noop_duplicate``) and otherwise inserts, with the version row recording
  the change. Silent overwrite of a memory is what the card forbids.
* ``forget`` and ``consolidate`` move rows through the §3.4 state machine
  (``deleted`` / ``archived``) instead of deleting them or copying them into a
  side ``facts_archive`` table. ``get_fact`` and ``stats`` read a terminal row
  as absent, so callers see v2's behaviour; the row and its versions stay for
  the audit trail.
* ``add_episode`` has nowhere to put ``linked_fact_ids``, ``domain`` or
  ``source``: v3's ``episodes`` table carries ``decisions``/``open_loops``/
  ``entities`` instead, and adding a column would mean a migration, which this
  chunk does not take. They are accepted and ignored.
* No deprecation warnings. The card asks for once-per-process warnings on
  methods "suled for removal in 3.1"; v2 emits none, no list of which methods
  is recorded anywhere, and the provider calls all of them on every session.
  Emitting warnings v2 never emitted would be a behaviour change nobody asked
  for, so the facade matches v2 and the requirement stays open.

Stdlib-only apart from the v2 helpers named above; never imports the provider
or the Hermes host (plan §3.2).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..clock import parse_iso, to_iso, utc_now
from ..store.audit import append as audit_append
from ..store.backup import BackupManager
from ..store.db import Store
from ..store.episodes import EpisodeStore
from ..store.memories import MemoryStore, _in_scope  # noqa: F401  (the one §3.5 rule)
from ..store.migrations import migrate
from ..store.types import MemoryDraft, Scope

logger = logging.getLogger("em.facade.engine")

__all__ = ["V3Engine", "V3_RETRIEVAL_ENV", "v3_retrieval_enabled"]

#: P0b's switch, enabled by default on v3 stores in 3.1.0: the read half is
#: served by ``em.retrieval`` unless the variable is explicitly set to a false
#: value (``0``, ``false``, ``off``, ``no`` or the empty string), which keeps
#: the pre-P0b v2 scoring available for comparisons and tests.
V3_RETRIEVAL_ENV = "ENTROPICMEM_V3_RETRIEVAL"
_RETRIEVAL_OFF_VALUES = frozenset({"", "0", "false", "off", "no"})


def v3_retrieval_enabled() -> bool:
    """True when the v3 read path should be served by ``em.retrieval`` (P0b).

    v3 retrieval is on by default for v3 stores; set the environment variable to
    ``0`` (or ``false``/``off``/``no``/``""``) to force the legacy v2 scoring
    path. Read per call rather than cached at import so both paths stay
    comparable without a redeploy. Note the switch is *not* an identity input
    (identity is passed in, never environment-read) — it selects a ranking
    stage, and only on a v3 store, so a v2 store's behaviour cannot depend on it.
    """
    raw = os.environ.get(V3_RETRIEVAL_ENV)
    if raw is None:
        return True
    return raw.strip().lower() not in _RETRIEVAL_OFF_VALUES

#: fts columns on ``memories_fts`` the facade searches (v2's ``title`` lives
#: in ``summary`` in v3).
_FTS_FIELDS = ("content", "summary", "tags")

#: How many rows a listing write may consider. A consolidate/prune pass walks
#: candidate rows, so it cannot use ``MemoryStore.list``'s page default; a
#: million-row store is not a real profile, and an unbounded walk would be a
#: long transaction, which invariant 2 forbids.
_SCAN_LIMIT = 10_000

#: v2's ``_EXTRACTION_PATTERNS`` lives on the class, so the preference
#: patterns that v2 wrote inline in ``extract_and_store`` are repeated here
#: rather than imported. They are pure regex with no store access; keeping the
#: copy next to the comment that names the source makes the drift visible.
_PREFERENCE_PATTERNS: tuple[tuple[str, str, float], ...] = (
    (r"(?:i|we)\s+(?:prefer|want|like|use|using|need)\s+(.+?)(?:\.\s|$)", "People", 0.5),
)

#: The shared write-path sanitizer lives in ``em.util.text``; the v2 engine and
#: the provider's tool path both delegate to it, so there is one copy.
from ..util.text import sanitize_fact_text as _sanitize_fact_text  # noqa: E402


def _v2():
    """The v2 ``memory_engine`` module, resolved lazily.

    Chunk 4 borrows v2's ``StoredFact`` and scoring helpers so the parity
    suite pins identical behaviour until S3 ships the v3 retriever. The
    import must NOT be at module level: at 3.0 ``memory_engine.py`` turns into
    a back-compat shim over this facade, and a top-level import there×here
    would deadlock. ``sys.modules`` makes the repeated call a dict lookup.
    """
    mod = sys.modules.get("memory_engine")
    if mod is None:
        import memory_engine as mod
    return mod


def _row_to_fact(row: Dict[str, Any]) -> Any:
    """Build the v2 view of one v3 ``memories`` row.

    ``id`` is ``legacy_id`` when present (migrated v2 rows and mirrored rows
    carry the content-derived id), else the v3 id — the card's rule.
    """
    StoredFact = _v2().StoredFact
    legacy = row.get("legacy_id") or ""
    try:
        tags = json.loads(row.get("tags") or "[]")
    except (TypeError, ValueError):
        tags = []
    return StoredFact(
        id=legacy or row["id"],
        content=row["content"],
        title=row.get("summary") or "",
        source=row.get("source") or "agent",
        importance=row["importance"] if row.get("importance") is not None else 0.5,
        domain=row.get("domain") or "Knowledge",
        tags=list(tags) if isinstance(tags, list) else [],
        created_at=row.get("created_at") or "",
        updated_at=row.get("updated_at") or "",
        last_accessed=row.get("last_accessed_at") or "",
        access_count=row.get("access_count") or 0,
        sensitivity=row.get("sensitivity") or "internal",
    )


def _parse_ts(stamp: Optional[str]) -> Optional[datetime]:
    """Parse a v3 timestamp, or ``None`` if it is missing or malformed.

    The facade must **not** borrow v2's ``_parse_ts``. v3 timestamps are written
    by :func:`em.clock.to_iso` with a trailing ``Z``, and Python 3.10's
    ``datetime.fromisoformat`` rejects that suffix — so on 3.10 v2's parser
    returns ``None`` for every v3 timestamp. That silently made ``consolidate``
    archive nothing (every row looked unparseable, so never old enough) and
    ``_decay_factor`` return 1.0 for everything. ``em.clock.parse_iso``
    normalises the suffix on purpose and is the v3 layer's own parser; this is
    the None-safe wrapper the scoring and consolidation paths need.
    """
    if not stamp:
        return None
    try:
        return parse_iso(stamp)
    except (TypeError, ValueError):
        return None


def _decay_factor(
    fact: Any,
    now_ts: datetime,
    half_life_days: float,
    decay_floor: float,
    evergreen_domains: set,
) -> float:
    """EM-106 decay semantics, the same rule the v2 engine applies (parity)."""
    if (
        fact.importance >= 0.75
        or fact.domain in evergreen_domains
        or fact.source in ("built_in_memory", "promoted")
        or "pinned" in (fact.tags or [])
    ):
        return 1.0
    parse = _parse_ts
    stamps = [s for s in (parse(fact.updated_at), parse(fact.last_accessed)) if s]
    if not stamps:
        return 1.0
    age_days = max(0.0, (now_ts - max(stamps)).total_seconds() / 86400.0)
    lam = math.log(2) / half_life_days if half_life_days > 0 else 0.0
    return max(decay_floor, math.exp(-lam * age_days))


def _episode_to_v2(row: Dict[str, Any]) -> Dict[str, Any]:
    """One v3 episode row in the v2 shape the CLI prints.

    Shared by ``list_episodes`` and ``recall_episodes`` so the two cannot drift:
    the CLI reads ``episode_id``/``start_ts``/``title``/``summary`` from both, and
    a v3-only field (``kind``) rides along rather than replacing a v2 one.
    """
    return {
        "episode_id": row["id"],
        "title": row["title"],
        "summary": row["summary"],
        "start_ts": row.get("start_at"),
        "end_ts": row.get("end_at"),
        "created_at": row["created_at"],
        "importance": row["importance"],
        # v3 has no per-episode domain; "" keeps the v2 key present.
        "domain": "",
        # v3's own field, offered alongside rather than instead.
        "kind": row["kind"],
    }


class V3Engine:
    """The v2 engine API over the v3 store (EM-211: reads and writes)."""

    def __init__(
        self,
        db_path: "Path | str",
        *,
        profile_id: str = "default",
        scope_user: str = "",
        scope_chat: str = "",
        is_owner: bool = False,
        scope: "Scope | None" = None,
        pii_locales: Sequence[str] = (),
        # EM-407: §3.6's configured scalars, passed into every flagged recall's
        # ``retrieve`` call when set; None keeps the pipeline's own defaults.
        gate_config: Any = None,
        rank_weights: Any = None,
        # EM-412: the fail-soft query-embedding seam — the provider's
        # ``QueryEmbedder`` for v3 recall. ``None`` (the default, and always on
        # a v2 store) leaves every read exactly as it was.
        embed_query: Any = None,
        embedding_model: str = "",
        # EM-703: the injection trust pair ``(extracted, direct)`` from the
        # typed config's ``trust.injection_policy_*``. ``None`` keeps the card's
        # own defaults; a v2 store has no such seam and accepts (ignores) it.
        injection_policy: Any = None,
        publish_scope: Optional[str] = None,
        guest: bool = False,
    ) -> None:
        self.db_path = Path(db_path)
        self.store = Store(self.db_path)
        self.publish_scope = str(publish_scope or "shared").lower()
        #: Opt-in PII locale packs (EM-115), forwarded to every write's draft so
        #: redaction uses the caller's packs. v2 took these on the engine; this
        #: is where the facade keeps the same contract.
        self.pii_locales = tuple(pii_locales or ())
        self._gate_config = gate_config
        self._rank_weights = rank_weights
        self._embed_query = embed_query
        self._embedding_model = str(embedding_model or "")
        #: EM-703: the injection trust pair every v3 write this engine drives
        #: forwards to the store's decision point. ``None`` = the store's own
        #: defaults (extracted quarantine, direct flag-through).
        self._injection_policy = injection_policy
        # Profile-wide by default (v2 had one owner per DB): the facade maps a
        # v2 profile onto Scope(profile=..., user="") — §3.5's profile-wide
        # read, which is also the owner context, so the default facade reads and
        # writes exactly as v2 did.
        #
        # EM-402: a caller that has resolved a full :class:`~em.store.types.Scope`
        # (the provider's ``ScopeContext.to_scope()`` / ``write_scope()``) passes
        # it as ``scope``; the scalar trio above stays for callers that only have
        # a gateway user (and for ``open_engine``'s forwarding). Either way the
        # **profile** comes from ``profile_id`` — the engine owns the profile
        # stamp (explicit > coerced 'default'), so a passed scope can never make
        # rows and reads disagree about which profile they belong to.
        #
        # ``is_owner`` defaults to False (fail-closed): a scoped caller must
        # assert ownership to read a `sensitive`/`secret` row, so a wiring
        # mistake hides the owner's own sensitive rows — a visible bug — instead
        # of showing them to a guest, which is a silent one. Never an
        # environment read: identity is passed in, always.
        if scope is not None:
            self.scope = Scope(
                profile=profile_id,
                user=scope.user,
                chat=scope.chat,
                chat_type=scope.chat_type,
                author=scope.author,
                is_owner=scope.is_owner,
                guest=scope.guest,
                hidden_domains=scope.hidden_domains,
            )
        else:
            self.scope = Scope(
                profile=profile_id, user=scope_user, chat=scope_chat, is_owner=is_owner,
                guest=guest,
            )
        with self.store.writer() as conn:
            migrate(conn)

    def profile_id(self) -> str:
        """The owning profile slug, the same contract as ``MemoryEngine``."""
        return str(self.scope.profile)

    def _retrieval_kwargs(self) -> Dict[str, Any]:
        """EM-407's §3.6 seams, passed only when set — a facade engine without
        config (the eval adapters, the CLI) calls ``retrieve`` exactly as it did
        before."""
        kwargs: Dict[str, Any] = {}
        if self._gate_config is not None:
            kwargs["gate_config"] = self._gate_config
        if self._rank_weights is not None:
            kwargs["rank_weights"] = self._rank_weights
        return kwargs

    # --- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "V3Engine":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    # --- reads ---------------------------------------------------------------

    def _reader(self) -> sqlite3.Connection:
        return self.store.reader()

    def _memories(self, conn: sqlite3.Connection) -> MemoryStore:
        return MemoryStore(conn, publish_scope=self.publish_scope)

    def get_fact(self, entropic_id: str) -> Optional[Any]:
        """Resolve by v3 id, v2 ``legacy_id`` (the mirror-lookup path) or id prefix.

        A ``deleted`` row reads as absent: v2's ``forget`` removed the row, so
        callers test absence with ``is None``. The read is scoped: a sensitive or
        secret row resolves only for its owner, so a guest gets ``None`` exactly
        as if it were not there.
        """
        row = self._memories(self._reader()).get(entropic_id, scope=self.scope)
        if row is None or row["status"] == "deleted":
            return None
        return _row_to_fact(row)

    def find_mirrored(self, needle: Optional[str]) -> Optional[str]:
        """EM-110 mirror fallback, v3: the id of an ``active`` mirrored memory.

        The v2 engine owns the same method with the same contract, so the
        provider's ``_locate_mirror`` can call it without knowing which engine
        it holds — that is the whole point of moving the scan off ``engine.db``,
        which was the last raw-connection read the provider made and the one
        thing this facade could not serve.

        Three filters v2 got for free and v3 has to state, because a forgotten
        mirror that is still locatable would let a replace resurrect it:

        * ``status='active'``, so a ``deleted`` or ``archived`` row never matches;
        * the §3.5 scope rule (invariant 5), so one user cannot locate another
          user's mirror — a profile-wide row stays visible to everyone in the
          profile, which is what ``_in_scope`` allows;
        * ``mirrored`` as a whole tag. v3 stores tags as a JSON list, so the SQL
          ``LIKE`` is only a cheap pre-filter; the parsed list is what decides.
          The parse also has to insist on a *list*, because ``tags`` holding the
          JSON scalar ``"mirrored"`` would pass both the ``LIKE`` and a plain
          ``in`` test on the decoded string.

        The returned id resolves through ``get_fact`` and ``forget``, which is
        what the provider does with it.
        """
        text = (needle or "").strip()
        if not text:
            return None

        clauses = ["status='active'", "scope_profile=?", "tags LIKE ?"]
        params: List[Any] = [self.scope.profile, '%"mirrored"%']
        if self.scope.user:
            clauses.append("(scope_user=? OR scope_user='')")
            params.extend([self.scope.user])

        rows = self._reader().execute(
            f"SELECT id, content, tags, scope_profile, scope_user, sensitivity"
            f" FROM memories WHERE {' AND '.join(clauses)}"
            " ORDER BY rid",
            params,
        ).fetchall()
        for row in rows:
            # §3.5 again: a sensitive mirror is owner-only like any other read,
            # so a guest cannot locate (and therefore cannot replace or remove)
            # the owner's mirrored row.
            if not _in_scope(dict(row), self.scope):
                continue
            try:
                tag_list = json.loads(row["tags"] or "[]")
            except (TypeError, ValueError):
                tag_list = []
            if not isinstance(tag_list, list):
                tag_list = []
            if "mirrored" in tag_list and text in (row["content"] or ""):
                return row["id"]
        return None

    def stats(self) -> dict:
        from ..retrieval.candidates import scope_sql

        conn = self._reader()
        clause, params = scope_sql(self.scope, table="m")
        count = conn.execute(
            f"SELECT COUNT(*) FROM memories m WHERE m.status='active' AND {clause}",
            params,
        ).fetchone()[0]
        domains = conn.execute(
            f"SELECT m.domain, COUNT(*) AS cnt FROM memories m"
            f" WHERE m.status='active' AND {clause}"
            " GROUP BY m.domain ORDER BY cnt DESC",
            params,
        ).fetchall()
        return {
            "fact_count": int(count),
            "db_path": str(self.db_path),
            "domains": {r["domain"]: int(r["cnt"]) for r in domains},
        }

    def next_episode_wave(self, episode_base: str) -> int:
        """Next ``{base}_wN`` for migrated/legacy-tagged episode ids (v2 parity).

        v3 episode ids are ULIDs; the wave naming lives in ``legacy_id`` (what
        the v2-to-v3 migration writes, and what the writes chunk will keep
        writing), so the cadence-digest logic survives the cutover untouched.
        """
        like = _v2().escape_like(episode_base) + "_w%"
        rows = self._reader().execute(
            "SELECT legacy_id FROM episodes WHERE legacy_id LIKE ? ESCAPE '\\'",
            (like,),
        ).fetchall()
        n = 0
        for row in rows:
            tail = str(row["legacy_id"]).rsplit("_w", 1)[-1]
            if tail.isdigit():
                n = max(n, int(tail))
        return n + 1

    def recall_with_relevance(
        self,
        query: str,
        top_k: int = 10,
        domain: Optional[str] = None,
        min_relevance: float = 0.0,
        decay_enabled: bool = True,
        decay_half_life_days: float = 90.0,
        decay_floor: float = 0.5,
        evergreen_domains: Optional[Sequence[str]] = None,
        reinforcement_boost: float = 0.1,
        auto_reinforce: bool = False,
    ) -> List[Any]:
        """EM-105/EM-106 scoring over the v3 ``memories_fts`` index.

        Same formula as v2 — relevance = 0.75*coverage + 0.25*rank_bonus,
        combined = relevance * decay * (0.85 + 0.3*importance), clipped — so
        the parity suite pins identical behaviour while S3 replaces this with
        the v3 retriever. ``auto_reinforce`` is accepted and inert here:
        reinforcement is a write and lands with Chunk 5 (``Deviation``).

        With v3 retrieval on (the default in 3.1.0; set
        ``ENTROPICMEM_V3_RETRIEVAL=0`` to force the legacy path) this delegates
        to :meth:`_recall_from_v3` and none of the v2 formula below runs. The
        signature stays the v2 contract either way, which is what keeps the
        provider unchanged; the v2-only parameters are documented on the
        delegated method.
        """
        if not query.strip():
            return []
        if v3_retrieval_enabled():
            return self._recall_from_v3(query, top_k=top_k, domain=domain)

        from ..retrieval.candidates import scope_sql

        v2 = _v2()
        fts_query = v2.build_fts_query(query, fields=_FTS_FIELDS)
        scope_clause, scope_params = scope_sql(self.scope, table="m")
        where = ""
        params: tuple = ()
        if domain:
            where = "AND m.domain = ?"
            params = (domain,)

        match_failed = False
        rows: list = []
        if fts_query:
            found, fts_reason = v2.run_fts_match(
                self._reader(),
                "SELECT m.*, bm25(memories_fts) AS rank"
                " FROM memories_fts JOIN memories m ON memories_fts.rowid = m.rid"
                f" WHERE memories_fts MATCH ? AND m.status='active' AND {scope_clause} {where}"
                " ORDER BY rank LIMIT ?",
                (fts_query, *scope_params, *params, top_k * 2),
            )
            match_failed = fts_reason == v2.FTS_REASON_MATCH_ERROR
            # §3.5: the authoritative rule, applied through the one function that
            # defines it, so recall cannot drift from get_fact. The SQL already
            # narrowed by status; this adds scope and the owner-only tier.
            rows = [row for row in found if _in_scope(dict(row), self.scope)]

        if not rows:
            if not v2._like_fallback_ok(query, match_failed):
                return []
            return self._like_fallback(query, top_k, domain, min_relevance, match_failed)

        query_terms = v2.coverage_terms(query)
        evergreen: set = (
            set(evergreen_domains) if evergreen_domains is not None else {"People"}
        )
        now_ts = utc_now()

        results: List[Any] = []
        for idx, row in enumerate(rows):
            fact = _row_to_fact(dict(row))
            text = " ".join(
                p for p in (fact.title, fact.content, " ".join(fact.tags or [])) if p
            )
            lex = v2.coverage(query_terms, text)
            rank_bonus = 1.0 / (1.0 + 0.15 * idx)
            relevance = 0.75 * lex + 0.25 * rank_bonus
            fact.decay_score = (
                _decay_factor(fact, now_ts, decay_half_life_days, decay_floor, evergreen)
                if decay_enabled
                else 1.0
            )
            combined = min(
                1.0, max(0.0, relevance * fact.decay_score * (0.85 + 0.3 * fact.importance))
            )
            if combined >= min_relevance:
                fact.relevance_score = combined
                fact.why_retrieved = v2.MemoryEngine._build_reasons(
                    fts_match=True,
                    recency_applied=decay_enabled,
                    importance_applied=True,
                    domain_filtered=bool(domain),
                ) + [{"signal": "coverage", "value": round(lex, 4)}]
                results.append(fact)

        results.sort(key=lambda f: f.relevance_score, reverse=True)
        return results[:top_k]

    def _like_fallback(
        self,
        query: str,
        top_k: int,
        domain: Optional[str],
        min_relevance: float,
        match_error: bool,
    ) -> List[Any]:
        """Escaped literal LIKE sweep — v2's symbol-query path, same rule."""
        from ..retrieval.candidates import scope_sql

        v2 = _v2()
        scope_clause, scope_params = scope_sql(self.scope, table="")
        where = ""
        params: tuple = ()
        if domain:
            where = "AND domain = ?"
            params = (domain,)
        like = f"%{v2.escape_like(query)}%"
        rows = self._reader().execute(
            "SELECT * FROM memories"
            " WHERE status='active' AND (content LIKE ? ESCAPE '\\'"
            "  OR summary LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')"
            f" AND {scope_clause} {where} ORDER BY importance DESC LIMIT ?",
            (like, like, like, *scope_params, *params, top_k),
        ).fetchall()
        results = []
        for row in rows:
            # §3.5, the same rule as the FTS path — the exact-query fallback must
            # not become a way around the owner-only tier.
            if not _in_scope(dict(row), self.scope):
                continue
            fact = _row_to_fact(dict(row))
            fact.relevance_score = fact.importance * 0.8
            if fact.relevance_score >= min_relevance:
                fact.why_retrieved = v2.MemoryEngine._build_reasons(
                    like_fallback=True,
                    importance_applied=True,
                    domain_filtered=bool(domain),
                    match_error=match_error,
                )
                results.append(fact)
        return results

    def _recall_from_v3(
        self,
        query: str,
        *,
        top_k: int,
        domain: Optional[str],
    ) -> List[Any]:
        """P0b: serve recall from §3.6's pipeline — **only with the flag on**.

        Calls :func:`em.retrieval.pipeline.retrieve` with the gate, i.e. the
        same single sequence the v3 eval adapter and the shadow read call. It
        never re-sequences generators/fusion/gate itself: a private copy of the
        pipeline is exactly how two "identical" pipelines stop being identical.

        Mapping back to the v2 shape the provider renders:

        * **memories only.** The pipeline also ranks episodes (``owner_type
          'episode'``); a v2 ``StoredFact`` has no episode shape and §3.6's
          renderer is EM-307's, so an episode ranking is skipped here. That is
          a deliberate, recorded omission — not an empty result dressed up.
        * ``id`` is ``legacy_id`` when the row carries one, through
          :func:`_row_to_fact`, so the id the model sees is the id v2 uses and
          the provider's dedup/touch keep resolving it.
        * ``relevance_score`` is the pipeline's final score (already in
          ``[0, 1]``); ``why_retrieved`` is ``fusion.legacy_tokens``' flat,
          string-only v2 form.

        v2-only parameters are deliberately **not** applied on this path:
        ``min_relevance`` is v2's coverage scale and the gate's support test +
        ``min_score`` is S3's filter; decay/evergreen/importance knobs shape
        the v2 formula this path does not run (S3's rerank has its own recency
        term, and EM-306 will make the scalars configurable). ``domain`` is a
        post-filter rather than a SQL pre-filter, so the count can be lower
        than ``top_k`` — the honest answer for a filter the generators do not
        understand. Rows resolve through ``MemoryStore.get``, which re-applies
        §3.5, so this cannot serve a row the scope excludes.
        """
        if top_k <= 0:
            return []

        from ..retrieval.candidates import OWNER_TYPE_MEMORY
        from ..retrieval.fusion import legacy_tokens
        from ..retrieval.pipeline import retrieve

        # EM-412: the flag-on recall embeds the query (hard fail-soft inside
        # the seam), and the vector reaches ``retrieve`` only when one came
        # back — an unavailable or failing embedder serves the lexical
        # ranking byte-for-byte, as does the flag off (``embed_query=None``).
        kwargs = self._retrieval_kwargs()
        if self._embed_query is not None:
            vector = self._embed_query(query)
            if vector is not None and self._embedding_model:
                kwargs["query_vector"] = vector
                kwargs["embedding_model"] = self._embedding_model
        outcome = retrieve(
            self._reader(),
            scope=self.scope,
            query=query,
            with_gate=True,
            **kwargs,
        )
        store = self._memories(self._reader())
        facts: List[Any] = []
        for ranking in outcome.rankings:
            if ranking.owner_type != OWNER_TYPE_MEMORY:
                continue
            row = store.get(ranking.owner_id, scope=self.scope)
            if row is None:
                continue
            fact = _row_to_fact(row)
            if domain and fact.domain != domain:
                continue
            fact.relevance_score = min(1.0, max(0.0, float(ranking.score)))
            fact.why_retrieved = legacy_tokens(ranking)
            facts.append(fact)
            if len(facts) >= top_k:
                break
        return facts

    def recall_hybrid(
        self,
        query: str,
        top_k: int = 10,
        domain: Optional[str] = None,
        fts_weight: float = 0.6,
        vec_weight: float = 0.4,
        expand_links: bool = False,
        auto_reinforce: bool = False,
    ) -> List[Any]:
        """Hybrid recall. Chunk 4: the FTS leg only.

        v2 already falls back to exactly this when embeddings are off, and the
        v3 vector search is EM-303's job (the ``embed`` queue is not wired to
        a retriever yet). ``expand_links`` needs the v2 graph tables and moves
        with the mirror chunk; both differences are ``Deviation:`` in the PR.
        """
        return self.recall_with_relevance(query, top_k=top_k, domain=domain)

    # --- writes ---------------------------------------------------------------

    def _legacy_id(self, content: str) -> str:
        """The v2-shaped id to stamp on this write, or ``""`` for a scoped one.

        ``memories.legacy_id`` is UNIQUE and content-derived. v2 used that id as
        the primary key with one owner per database; v3 scopes every row to a
        user, so two users storing the same sentence are two facts that would
        collide on one hash. Stamping only the profile-wide case keeps the
        provider's mirror lookup (``get_fact(make_id(content))``, which only
        ever looks for the owner's own mirrored content) exactly as reliable as
        v2, and leaves a user-scoped row to resolve by its v3 id.
        """
        if self.scope.user:
            return ""
        return _v2().StoredFact.make_id(content)

    def remember(
        self,
        content: str = "",
        title: str = "",
        source: str = "agent",
        importance: float = 0.5,
        domain: str = "Knowledge",
        tags: Optional[List[str]] = None,
        session_id: str = "",
        sensitivity: Optional[str] = None,
        actor: Optional[str] = None,
        evidence: str = "",
    ) -> str:
        """Store a durable fact and return its id.

        ``MemoryStore.add`` runs the whole v2 pipeline — policy, PII redaction,
        injection screening, exact-duplicate collapse, the version row, the
        sync outbox, the audit row and the queued embed job — so this is
        translation, not a second implementation. A repeated write of identical
        content collapses onto the existing row and returns its id
        (``remember-idempotent``); a policy block raises, as v2 did; a policy
        quarantine lands in ``pending``, as v2's quarantine did.

        ``evidence`` is EM-607's addition: an ingested claim carries the URL it
        came from, and the column already existed (v2 had no way to pass it).
        Empty means "no evidence recorded", which is what every caller but
        ingest means.
        """
        from em_internal.policy import normalize_sensitivity  # local: shared optional module

        text = _sanitize_fact_text(content or "")
        if not text.strip():
            raise ValueError("empty content after sanitize")

        draft = MemoryDraft(
            content=text,
            summary=title,
            domain=domain,
            sensitivity=normalize_sensitivity(sensitivity, domain),
            source=source,
            source_session=session_id,
            importance=importance,
            tags=tuple(tags or ()),
            status="active",
            evidence=evidence,
            legacy_id=self._legacy_id(text),
            pii_locales=self.pii_locales,
        )
        with self.store.transaction() as conn:
            result = self._memories(conn).add(
                draft, scope=self.scope, actor=actor or "facade",
                injection_policy=self._injection_policy,
            )
        if not result.ok:
            # The store already wrote the refusal to the audit chain.
            raise ValueError(result.reason_code or "write blocked by policy")
        return result.id

    def forget(self, entropic_id: str, *, confirm: bool = False) -> bool:
        """Forget a fact by id; requires ``confirm=True``.

        A status transition to ``deleted``, not a row delete: ``get_fact``
        reads a terminal row as absent and ``stats`` leaves it out of the live
        count, so callers see v2's behaviour, while the row and its version
        history stay for the audit trail. Returns True when a row went and
        False when there was nothing left to take — so forgetting twice is
        False the second time, exactly as v2's DELETE reported it.
        """
        if not confirm:
            with self.store.transaction() as conn:
                audit_append(conn, "forget_denied", "facade", entropic_id,
                             {"reason": "confirm_false"}, ok=False)
            raise ValueError("forget requires confirm=True")

        row = self._memories(self._reader()).get(entropic_id)
        if row is None or row["status"] == "deleted":
            return False

        # Outside the write transaction on purpose (§3.3): copying the database
        # is slow work and must not hold the single writer while it happens.
        # Throttled, so a run of forgets cannot fill the backup directory.
        BackupManager(self.db_path).snapshot_if_due(reason="pre-forget")

        with self.store.transaction() as conn:
            result = self._memories(conn).set_status(
                row["id"], "deleted", actor="facade", reason="forget"
            )
        return result.ok

    def touch(self, fact_ids: Sequence[str]) -> int:
        """Batched ``last_accessed`` bump; returns how many ids matched.

        ``last_accessed`` is the decay clock, so this is the same call v2 made.
        Ids are resolved through ``MemoryStore.get``, which also accepts a v2
        ``legacy_id`` or a unique id prefix — the provider passes back whatever
        ``get_fact`` handed it, and on a migrated profile that is a legacy id.
        """
        wanted = [i for i in fact_ids if i]
        if not wanted:
            return 0
        with self.store.transaction() as conn:
            store = self._memories(conn)
            resolved: list[str] = []
            for one in wanted:
                row = store.get(one)
                if row is not None and row["id"] not in resolved:
                    resolved.append(row["id"])
            if resolved:
                store.touch(resolved, field="accessed")
        return len(resolved)

    def extract_and_store(
        self,
        user_text: str = "",
        assistant_text: str = "",
        session_id: str = "",
        source: str = "auto_extracted",
        min_confidence: float = 0.4,
        promote: bool = True,
        source_turn: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Regex extraction of candidate facts; no LLM and no new call.

        Every candidate is quarantined into ``pending`` — the write policy
        routes an ``auto_extracted`` source there — and ``promote=True`` then
        commits it over the ``pending -> active`` edge, which is what v2's
        separate promotion write did. One versioned row instead of v2's two,
        and the extraction record is the same row.

        ``source_turn`` (EM-405) stamps the turn the text came from, so a
        candidate carries the same ``source_session``/``source_turn``
        attribution as the tool path and a promoted row from an undone turn is
        retractable by the same ``retracted_by_undo`` contract.
        """
        combined = f"{user_text}\n{assistant_text}"
        if not combined.strip():
            return []

        candidates: List[tuple[str, str, float, str, str]] = []
        for pattern, domain, importance, tag in _v2()._EXTRACTION_PATTERNS:
            for match in re.finditer(pattern, user_text, re.IGNORECASE):
                content = match.group(0).strip()
                if len(content) < 10 or len(content) > 500:
                    continue
                if importance < min_confidence:
                    continue
                candidates.append((content, domain, importance, tag, "auto_extract"))
        for pattern, domain, importance in _PREFERENCE_PATTERNS:
            for match in re.finditer(pattern, user_text, re.IGNORECASE):
                content = f"Preference: {match.group(1).strip().capitalize().rstrip('.')}."
                if len(content) < 15 or len(content) > 300:
                    continue
                candidates.append(
                    (content, domain, importance, "preference", "auto_extract_preference")
                )

        extracted: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for content, domain, importance, tag, reason in candidates:
            if content in seen:
                continue
            seen.add(content)
            stored = self._store_candidate(
                content=content, domain=domain, importance=importance, tag=tag,
                reason=reason, session_id=session_id, promote=promote,
                source_turn=source_turn,
            )
            if stored is not None:
                extracted.append(stored)
        return extracted

    def _store_candidate(
        self, *, content: str, domain: str, importance: float, tag: str,
        reason: str, session_id: str, promote: bool,
        source_turn: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Quarantine one extracted candidate, optionally promoting it."""
        from em_internal.policy import normalize_sensitivity

        draft = MemoryDraft(
            content=content,
            domain=domain,
            importance=importance,
            tags=(tag,),
            source="auto_extracted",
            # A candidate inherits its domain's tier (People/Finance are
            # sensitive), so locale PII redaction applies to it like any add.
            sensitivity=normalize_sensitivity(None, domain),
            source_session=session_id,
            source_turn=source_turn,
            status="pending",
            pending_reason=reason,
            # No legacy_id: an extracted candidate is not a content-addressed
            # mirror row, so it must not claim the profile-wide content id.
            legacy_id="",
            pii_locales=self.pii_locales,
        )
        with self.store.transaction() as conn:
            store = self._memories(conn)
            result = store.add(draft, scope=self.scope, actor="facade",
                               injection_policy=self._injection_policy)
            if not result.ok or not result.id:
                return None
            pending = result.status == "pending"
            if promote and pending:
                promoted = store.set_status(
                    result.id, "active", actor="facade", reason="auto_commit"
                )
                if promoted.ok:
                    pending = False
        return {
            "id": result.id,
            "content": content,
            "domain": domain,
            "importance": importance,
            "tag": tag,
            "pending": pending,
        }

    def prune_pending(self, older_than_days: int = 30) -> int:
        """TTL purge of the pending quarantine; returns how many went.

        v2 deleted the rows outright. Here each one takes the §3.4
        ``pending -> deleted`` edge with reason ``ttl_expired``, so the purge is
        audited and versioned like every other change.
        """
        cutoff = to_iso(utc_now() - timedelta(days=older_than_days))
        removed = 0
        with self.store.transaction() as conn:
            store = self._memories(conn)
            rows = store.list(scope=self.scope, status=("pending",),
                              limit=_SCAN_LIMIT, order="created_at ASC")
            for row in rows:
                if (row.get("created_at") or "") >= cutoff:
                    continue
                gone = store.set_status(row["id"], "deleted", actor="facade",
                                        reason="ttl_expired")
                if gone.ok:
                    removed += 1
        return removed

    def add_episode(
        self,
        title: str = "",
        summary: str = "",
        *,
        start_ts: Optional[str] = None,
        end_ts: Optional[str] = None,
        source_session: str = "",
        linked_fact_ids: Optional[List[str]] = None,
        importance: float = 0.5,
        domain: str = "Knowledge",
        source: str = "agent",
        episode_id: Optional[str] = None,
        kind: str = "",
    ) -> str:
        """Store a distilled episodic record (session summary / timeline entry).

        The episode id lands in ``episodes.legacy_id``, which is what
        ``next_episode_wave`` reads, so the cadence-digest numbering survives
        the cutover. A caller-supplied ``episode_id`` is replaced in place: the
        provider derives it from the session id and refires it, and v2's
        ``INSERT OR REPLACE`` made that convergent. Without a session key the
        episode is ``manual``, which keeps it out of a session's window
        numbering.

        ``kind`` (EM-405) selects the v3 §Episodes kind explicitly — e.g. the
        ``delegation`` row — for callers that have one; the legacy
        ``source_session``-means-``session`` mapping stays for the v2-era
        call sites. ``linked_fact_ids``, ``domain`` and ``source`` are accepted
        and ignored: v3's ``episodes`` table has no column for them and giving
        it one would mean a migration, which this chunk does not take.
        """
        legacy = episode_id or ("ep_" + uuid.uuid4().hex[:12])
        fields = {
            "title": title,
            "summary": summary,
            "importance": importance,
            "start_at": start_ts,
            "end_at": end_ts,
            "legacy_id": legacy,
        }
        explicit_kind = (kind or "").strip()
        with self.store.transaction() as conn:
            return self._write_episode(
                conn,
                legacy=legacy,
                fields=fields,
                explicit_kind=explicit_kind,
                source_session=source_session,
            )

    def _write_episode(
        self,
        conn: sqlite3.Connection,
        *,
        legacy: str,
        fields: Dict[str, Any],
        explicit_kind: str,
        source_session: str,
    ) -> str:
        """One episode row inside a caller-owned transaction.

        Shared by :meth:`add_episode` and :meth:`archive_pre_compress` so the
        legacy-id convergence rule has exactly one implementation: an existing
        ``legacy_id`` row is replaced in place (v2's ``INSERT OR REPLACE``
        behaviour the provider's idempotent re-fires depend on); otherwise an
        explicit kind wins, then ``source_session`` means ``session``, then
        ``manual``.
        """
        store = EpisodeStore(conn)
        existing = conn.execute(
            "SELECT id, session_id, kind, window_seq FROM episodes WHERE legacy_id=?",
            (legacy,),
        ).fetchone()
        if existing is not None:
            return store.upsert_episode(
                scope=self.scope, kind=existing["kind"],
                session_id=existing["session_id"],
                window_seq=existing["window_seq"], **fields,
            )
        if explicit_kind:
            return store.add_episode(
                scope=self.scope, kind=explicit_kind,
                session_id=source_session, **fields,
            )
        if source_session:
            return store.add_episode(scope=self.scope, kind="session",
                                     session_id=source_session, **fields)
        return store.add_episode(scope=self.scope, kind="manual", **fields)

    def pinned_constraints(self, *, limit: int = 10) -> List[str]:
        """The §4.6 handoff's "currently pinned constraints in scope" (EM-406).

        The same row set the ``pinned`` retrieval generator serves — active
        rows with ``pinned=1`` or ``kind='constraint'`` — read through the one
        §3.5 scope rule, so another user's pins can never leak into a handoff;
        newest first, bounded. Contents only: the handoff is text.
        """
        from ..retrieval.candidates import scope_sql

        clause, params = scope_sql(self.scope, table="m")
        sql = (
            "SELECT m.content AS content FROM memories m "
            "WHERE m.status = 'active' AND (m.pinned = 1 OR m.kind = 'constraint') "
            "AND " + clause + " ORDER BY m.pinned DESC, m.updated_at DESC LIMIT ?"
        )
        rows = self._reader().execute(sql, (*params, int(limit))).fetchall()
        return [row["content"] for row in rows if row["content"]]

    def archive_pre_compress(
        self,
        messages: Sequence[Any],
        *,
        session_id: str,
        title: str,
        summary: str = "",
        importance: float = 0.7,
        episode_id: str = "",
    ) -> Dict[str, Any]:
        """§4.6's checkpoint write (EM-406): evidence + handoff, one transaction.

        Every message lands in ``transcript_chunks`` under
        ``source='precompress'`` — content-addressed, so a retried compression
        inserts nothing — and, when ``summary`` is non-empty, one
        ``precompress`` episode carries the handoff; keying it by
        ``episode_id`` (the caller's evidence fingerprint) makes a retry
        converge onto its window instead of opening a second one. One
        transaction holds both halves, so a non-empty provider return implies
        both committed. An empty ``summary`` still persists the evidence and
        returns an empty episode id. Returns
        ``{"new_chunks": int, "episode_id": str}``.
        """
        new_chunks = 0
        episode = ""
        legacy = episode_id or ("ep_" + uuid.uuid4().hex[:12])
        with self.store.transaction() as conn:
            new_chunks = EpisodeStore(conn).upsert_chunks(
                session_id or "", list(messages or []), source="precompress"
            )
            if summary:
                episode = self._write_episode(
                    conn,
                    legacy=legacy,
                    fields={
                        "title": title,
                        "summary": summary,
                        "importance": importance,
                        "start_at": None,
                        "end_at": None,
                        "legacy_id": legacy,
                    },
                    explicit_kind="precompress",
                    source_session=session_id,
                )
        return {"new_chunks": new_chunks, "episode_id": episode}

    def consolidate(
        self,
        max_age_days: int = 90,
        min_access_count: int = 0,
        dry_run: bool = True,
        confirm: bool = False,
        evergreen_domains: Optional[Sequence[str]] = None,
    ) -> dict:
        """Archive old, low-value facts (I3; safe selection per EM-108/L2).

        A fact is a candidate only when ALL hold: importance < 0.6, domain not
        in ``evergreen_domains``, source not in ``('built_in_memory',
        'promoted')``, no ``pinned`` tag, age from
        ``max(updated_at, last_accessed)`` >= ``max_age_days``, and
        ``access_count <= min_access_count``. Candidates sort lowest
        importance first, oldest first within a tier.

        Archiving is the ``active -> archived`` edge, not v2's copy into a side
        ``facts_archive`` table: the row keeps its sensitivity and its history
        and leaves the live count. ``dry_run`` or a missing ``confirm`` reports
        what would go and changes nothing.
        """
        evergreen = set(evergreen_domains) if evergreen_domains is not None else {"People"}
        now = utc_now()
        candidates: List[Dict[str, Any]] = []
        with self.store.transaction() as conn:
            rows = self._memories(conn).list(scope=self.scope, status=("active",),
                                          limit=_SCAN_LIMIT, order="created_at ASC")
            for row in rows:
                found = self._consolidation_candidate(
                    row, now=now, evergreen=evergreen, max_age_days=max_age_days,
                    min_access_count=min_access_count,
                )
                if found is not None:
                    candidates.append(found)

        candidates.sort(key=lambda c: (c["importance"], c["newest"]))
        candidate_ids = [c["id"] for c in candidates]
        if dry_run or not confirm:
            return {
                "archived": 0,
                "would_archive": len(candidate_ids),
                "candidates": [
                    {
                        "id": c["id"],
                        "title": c["title"],
                        "age": round(c["age_days"], 1),
                        "importance": c["importance"],
                    }
                    for c in candidates
                ],
                "cutoff_days": max_age_days,
                "dry_run": True,
                "confirm_required": not confirm,
            }

        # Outside the write transaction (§3.3), and throttled: archiving a
        # whole profile is one event, not one per row.
        BackupManager(self.db_path).snapshot_if_due(reason="pre-consolidate")

        archived = 0
        with self.store.transaction() as conn:
            store = self._memories(conn)
            for memory_id in candidate_ids:
                moved = store.set_status(memory_id, "archived", actor="facade",
                                         reason="consolidate")
                if moved.ok:
                    archived += 1
        return {"archived": archived, "cutoff_days": max_age_days, "dry_run": False}

    @staticmethod
    def _consolidation_candidate(
        row: Dict[str, Any], *, now: datetime, evergreen: set,
        max_age_days: int, min_access_count: int,
    ) -> Optional[Dict[str, Any]]:
        """One row's candidacy, or ``None``. v2's rule, unchanged."""
        if (row.get("importance") or 0.0) >= 0.6:
            return None
        if (row.get("domain") or "Knowledge") in evergreen:
            return None
        if (row.get("source") or "agent") in ("built_in_memory", "promoted"):
            return None
        tags = row.get("tags")
        try:
            tag_list = json.loads(tags) if isinstance(tags, str) else list(tags or [])
        except (TypeError, ValueError):
            tag_list = []
        if "pinned" in tag_list:
            return None
        if (row.get("access_count") or 0) > min_access_count:
            return None

        parse = _parse_ts
        stamps = [
            s for s in (parse(row.get("updated_at") or ""),
                        parse(row.get("last_accessed_at") or ""))
            if s
        ]
        newest = max(stamps) if stamps else parse(row.get("created_at") or "")
        if newest is None:
            return None
        age_days = (now - newest).total_seconds() / 86400.0
        if age_days < max_age_days:
            return None
        return {
            "id": row["id"],
            "title": row.get("summary") or "",
            "importance": row.get("importance") or 0.0,
            "newest": newest,
            "age_days": age_days,
        }


    # --- CLI compatibility reads (EM-211 Chunk 10.1) ---------------------------
    #
    # The CLI's `_engine()` builds the v2 engine; these methods exist so that it
    # can be pointed at this facade without breaking the read commands (Chunk
    # 10.4). Each returns the shape its **CLI command prints**, not a v3 shape —
    # that is the whole job of this section, so the tests assert the CLI's keys
    # rather than the store's, and a v3-only field is offered *alongside* the v2
    # one, never instead of it.
    #
    # Where v2 could do something v3 cannot, the method **refuses clearly** and
    # names the card, rather than returning a quietly different answer. A named
    # absence is recoverable; a silent one is not.

    def list_facts(self, domain: Optional[str] = None, limit: int = 100) -> List[Any]:
        """Durable facts, most important first — v2's ``list_facts``."""
        from ..retrieval.candidates import scope_sql

        scope_clause, scope_params = scope_sql(self.scope, table="m")
        clause = f"m.status='active' AND {scope_clause}"
        params: List[Any] = list(scope_params)
        if domain:
            clause += " AND m.domain=?"
            params.append(domain)
        rows = self._reader().execute(
            f"SELECT m.* FROM memories m WHERE {clause}"
            " ORDER BY m.importance DESC, m.created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        # §3.5: the owner-only tier applies to a listing exactly as it does to
        # get_fact, so a guest's `list` cannot be used to read around it.
        return [_row_to_fact(dict(r)) for r in rows if _in_scope(dict(r), self.scope)]

    def list_pending(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Quarantined rows in the v2 ``pending`` shape."""
        rows = self._memories(self._reader()).list(
            scope=self.scope, status=("pending",), limit=limit, order="created_at DESC"
        )
        return [
            {
                "id": row["id"],
                "content": row["content"],
                "domain": row["domain"],
                "source": row["source"],
                "importance": row["importance"],
                # v2's column was `reason`; v3's is `pending_reason`.
                "reason": row["pending_reason"] or "",
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def vault_review_hints(self) -> List[Dict[str, Any]]:
        """EM-604 removal hints: a projected line the user deleted, still live.

        Read alongside ``list_pending``, because that is where the user acts on a
        vault edit. A forgotten memory's hint is filtered out at read time.
        """
        from ..vault.ingest import read_hints

        return read_hints(self._reader(), self.scope)

    def list_audit(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Recent audit rows under the v2 names the CLI prints.

        v3 chains the log (``seq``/``prev_hash``/``hash``); v2 numbered it by
        ``id`` and keyed the target as ``fact_id``. The mapping keeps the CLI's
        output line working: ``id`` is ``seq``, ``fact_id`` is ``target_id``.
        """
        rows = self._reader().execute(
            "SELECT seq, ts, action, actor, session_id, target_id, detail, ok"
            " FROM audit_log ORDER BY seq DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "id": row["seq"],
                "ts": row["ts"],
                "action": row["action"],
                "actor": row["actor"],
                "session_id": row["session_id"],
                "fact_id": row["target_id"],
                "detail": row["detail"],
                "ok": bool(row["ok"]),
            }
            for row in rows
        ]

    def get_versions(self, entropic_id: str) -> List[Dict[str, Any]]:
        """Version history, **newest first** — v2's order, keys and content.

        Two normalisations, both to match v2 rather than to invent anything:

        * ``MemoryStore.history`` walks the supersede chain oldest-first and its
          rows carry ``changed_at``, so the order is reversed and the stamp is
          renamed to v2's ``created_at``.
        * v2 had **no creation snapshot** — ``snapshot_version`` ran only before
          an edit — while v3 writes a version row at creation *and* snapshots the
          pre-edit content, so the first edit would otherwise list its content
          twice. Consecutive identical contents are collapsed, which reproduces
          v2's list exactly (checked against v2's own create/update/update
          sequence, not assumed).
        """
        store = self._memories(self._reader())
        row = store.get(entropic_id, scope=self.scope)
        if row is None:
            return []
        versions: List[Dict[str, Any]] = []
        previous_content: Optional[str] = None
        for v in store.history(row["id"]):
            if v["content"] == previous_content:
                continue
            previous_content = v["content"]
            versions.append(
                {
                    "content": v["content"],
                    "importance": v["importance"],
                    "domain": row["domain"],
                    "created_at": v["changed_at"],
                    "source": row["source"],
                }
            )
        versions.reverse()
        return versions

    def episode_stats(self) -> Dict[str, Any]:
        """Episode counts. v3 episodes carry ``kind``, not ``domain``.

        ``by_domain`` is therefore empty rather than absent, so the CLI's
        ``stats["by_domain"].items()`` loop still runs; the real breakdown is
        offered as ``by_kind`` for a CLI that learns to show it.
        """
        conn = self._reader()
        scope = (self.scope.profile, self.scope.user)
        total = conn.execute(
            "SELECT COUNT(*) FROM episodes WHERE scope_profile=? AND scope_user=?", scope
        ).fetchone()[0]
        by_kind = {
            r["kind"]: int(r["n"])
            for r in conn.execute(
                "SELECT kind, COUNT(*) AS n FROM episodes"
                " WHERE scope_profile=? AND scope_user=? GROUP BY kind ORDER BY n DESC",
                scope,
            )
        }
        return {"total": int(total), "by_domain": {}, "by_kind": by_kind}

    def embedding_stats(self) -> Dict[str, Any]:
        """Report the v3 store's stored vectors (EM-303 / 3.0.6)."""
        conn = self._reader()
        rows = conn.execute(
            "SELECT model, COUNT(*) AS n FROM embeddings"
            " WHERE owner_type='memory' GROUP BY model ORDER BY n DESC, model"
        ).fetchall()
        total = int(
            conn.execute(
                "SELECT COUNT(*) FROM memories WHERE status='active'"
            ).fetchone()[0]
        )
        if not rows:
            return {
                "available": False,
                "message": "no embedding vectors stored yet — run 'entropicmem embed --rebuild'",
            }
        by_model = {str(r["model"]): int(r["n"]) for r in rows}
        model = str(rows[0]["model"])
        embedded = int(rows[0]["n"])
        return {
            "available": True,
            "embedded_facts": embedded,
            "total_facts": total,
            "coverage_pct": round((embedded / total * 100.0) if total else 0.0, 1),
            "model": model,
            "by_model": by_model,
        }

    def list_episodes(
        self,
        *,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        domain: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Episodes chronologically — v2's keys, including ``episode_id``.

        ``domain`` is refused rather than ignored: v3 episodes have ``kind``, and
        silently returning every episode for a domain filter would be a wrong
        answer that looks like a right one.
        """
        if domain:
            raise ValueError(
                "v3 episodes have no `domain` field; they carry `kind` instead, so "
                "the filter is v2-only and is refused rather than ignored"
            )
        rows = EpisodeStore(self._reader()).list_episodes(
            scope=self.scope, limit=_SCAN_LIMIT
        )
        entries: List[tuple[tuple[Any, ...], Dict[str, Any]]] = []
        for row in rows:
            found = _episode_to_v2(row)
            when = found["start_ts"] or found["created_at"] or ""
            if from_date and when and when < from_date:
                continue
            if to_date and when and when > (to_date + "T23:59:59"):
                continue
            key = (when, found["created_at"] or "", int(row.get("rid") or 0))
            entries.append((key, found))
        # The newest N episodes, returned in chronological order.
        entries.sort(key=lambda item: item[0])
        if limit <= 0:
            return []
        return [found for _key, found in entries[-limit:]]

    def recall(
        self,
        query: str = "",
        top_k: int = 10,
        domain: Optional[str] = None,
        scope: str = "own",
    ) -> List[Any]:
        """v2's ``recall``.

        ``scope='shared'``/``'all'`` read the shared publish store, which v3 does
        not have yet (S5) — refused by name rather than quietly returning only
        the local half, which would look like a complete answer.
        """
        if scope != "own":
            raise ValueError(
                f"recall(scope={scope!r}) needs the shared publish store, which the "
                "v3 store does not have yet (S5); only 'own' is available"
            )
        return self.recall_with_relevance(query, top_k=top_k, domain=domain)

    # --- CLI compatibility writes/maintenance (EM-211 Chunk 10.2) --------------
    #
    # Same rule as 10.1: the shape is the CLI's, not the store's. These change
    # state, so the tests assert the transition through `get_fact`/`stats` rather
    # than trusting the store's row.

    def promote_pending(self, pending_id: str, *, actor: Optional[str] = None) -> Optional[str]:
        """Promote a quarantined row — v2's ``promote_pending``.

        v2 looked the pending row up, re-``remember``ed it into durable memory and
        deleted the quarantine row, so promotion produced a *new* id. On v3 the
        pending row **is** the memory, so promotion is the ``pending -> active``
        edge and the id is unchanged — one row, one history, which is the
        simplification the v3 model exists for.

        **Deviation, recorded:** v2 re-stamped ``source="promoted"`` and added a
        ``"promoted"`` tag. v3 keeps the original ``source`` (the store does not
        allow editing it) and adds no tag, so a promoted memory stays
        ``auto_extracted`` and is eligible for consolidation after the age/
        access window like any other. Changing that would need a store change.
        """
        store = self._memories(self._reader())
        row = store.get(pending_id, scope=self.scope)
        if row is None or row["status"] != "pending":
            return None
        with self.store.transaction() as conn:
            result = self._memories(conn).set_status(
                row["id"], "active", actor=actor or "facade", reason="promote"
            )
        return row["id"] if result.ok else None

    def discard_pending(self, pending_id: str) -> bool:
        """Drop a quarantined row — v2's ``discard_pending`` returned whether one went.

        v2 deleted the row; v3 takes the ``pending -> deleted`` edge so the row
        stays for audit. The boolean means the same thing either way.
        """
        store = self._memories(self._reader())
        row = store.get(pending_id, scope=self.scope)
        if row is None or row["status"] != "pending":
            return False
        with self.store.transaction() as conn:
            result = self._memories(conn).set_status(
                row["id"], "deleted", actor="facade", reason="discard"
            )
        return result.ok

    def reinforce(self, entropic_id: str) -> bool:
        """Bump a fact's access clock and counter — v2's ``reinforce``.

        ``MemoryStore.touch(field="accessed")`` does exactly what v2's UPDATE did:
        ``last_accessed_at`` to now and ``access_count + 1``.
        """
        with self.store.transaction() as conn:
            store = self._memories(conn)
            row = store.get(entropic_id, scope=self.scope)
            if row is None:
                return False
            store.touch([row["id"]], field="accessed")
        return True

    def rebuild_fts(self) -> Dict[str, Any]:
        """v2's ``memory reindex`` report, on a store whose FTS cannot drift.

        v2 needed this because a delete path could skip its FTS cleanup and leave
        ghost hits. v3's ``memories_fts`` is maintained by ``memories_ai``/``ad``/
        ``au`` triggers in the same transaction as the row, so there is nothing to
        repair: the counts are reported and no rows are touched. It is kept as a
        command because the CLI documents it and a user may run it after an
        upgrade.
        """
        conn = self._reader()
        facts = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        indexed = conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0]
        return {"fts_before": int(indexed), "fts_after": int(indexed), "facts": int(facts)}

    def timeline(
        self,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        domain: Optional[str] = None,
        limit: int = 50,
    ) -> List[Any]:
        """Facts in chronological order within a window — v2's ``timeline``."""
        from ..retrieval.candidates import scope_sql

        scope_clause, scope_params = scope_sql(self.scope, table="m")
        clauses = ["m.status='active'", scope_clause]
        params: List[Any] = list(scope_params)
        if from_date:
            clauses.append("m.created_at >= ?")
            params.append(from_date)
        if to_date:
            clauses.append("m.created_at <= ?")
            params.append(to_date + "T23:59:59")
        if domain:
            clauses.append("m.domain = ?")
            params.append(domain)
        rows = self._reader().execute(
            f"SELECT m.* FROM memories m WHERE {' AND '.join(clauses)}"
            " ORDER BY m.created_at DESC, m.rid DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [
            _row_to_fact(dict(r))
            for r in reversed(rows)
            if _in_scope(dict(r), self.scope)
        ]

    def recall_episodes(
        self,
        query: str = "",
        *,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Episode FTS with a window — v2's ``recall_episodes``.

        The window is applied here rather than handed to
        ``EpisodeStore.search_episodes``, because that filters ``created_at``
        while v2 (and ``list_episodes`` above) use ``start_at`` falling back to
        ``created_at``. Filtering in one place keeps the two episode reads
        consistent with each other.
        """
        rows = EpisodeStore(self._reader()).search_episodes(
            query, self.scope, None, limit=_SCAN_LIMIT
        )
        entries: List[tuple[tuple[Any, ...], Dict[str, Any]]] = []
        for row in rows:
            found = _episode_to_v2(row)
            when = found["start_ts"] or found["created_at"] or ""
            if from_date and when and when < from_date:
                continue
            if to_date and when and when > (to_date + "T23:59:59"):
                continue
            key = (when, found["created_at"] or "", int(row.get("rid") or 0))
            entries.append((key, found))
        entries.sort(key=lambda item: item[0])
        if limit <= 0:
            return []
        return [found for _key, found in entries[-limit:]]
