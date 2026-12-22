"""Candidate generators — EM-302 (plan §3.6).

Each generator is a function ``(ctx: RetrievalContext) -> list[Candidate]``,
returning *ranked* ``(owner_type, owner_id, raw_score)`` triples restricted by
the caller's scope and, for memories, ``status='active'`` (§3.6):

| Generator  | Source                              | Default k |
|------------|-------------------------------------|-----------|
| ``bm25``   | ``memories_fts MATCH``              | 40        |
| ``entity`` | ``memory_entities`` (+1 hop)        | 30        |
| ``episodic`` | ``episodes_fts`` + time window    | 10        |
| ``recent`` | memories updated in the last 48 h   | 10        |
| ``pinned`` | ``pinned=1`` or ``kind='constraint'`` | 10      |

``vector`` searches embeddings already stored for the scope. It runs only
when the caller hands it a query vector (this module never embeds) and only
when at least half the active memories in scope have a vector for that model.
No query vector — the pipeline's default — means it returns ``[]`` and does
no SQL. The numpy cache, the embed job and the backends are the rest of
EM-303.

Two conventions this module fixes and the tests pin:

* **``raw_score`` is higher-is-better.** SQLite's ``bm25()`` is
  lower-is-better, so the FTS generators negate it; a source with no score of
  its own (``pinned``, ``recent``, ``entity`` direct) uses ``1.0``. The value
  is informational — §3.6's fusion is *rank*-based, so it consumes the order
  of the returned list, not this field.
* **Deadline discipline.** Every generator asks
  :meth:`RetrievalContext.out_of_time` *before* touching the database and
  again between result pages, so a generator whose deadline has passed does no
  SQL at all and one that runs out mid-scan returns what it has (§3.6's AC:
  "partial within 5 ms of deadline").

Stdlib only (plan §3.2).
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ..clock import to_iso
from ..embeddings.cache import cached_vectors, search_vectors
from ..store.embeddings import (
    VECTOR_MIN_COVERAGE,
    count_active_memories,
    count_episodes,
    count_other_model_vectors,
    count_stale_vectors,
)
from ..store.types import OWNER_ONLY_TIERS, Scope, may_read_owner_only
from .query import MAX_TERMS, AnalyzedQuery

log = logging.getLogger("em.retrieval.vectors")

__all__ = [
    "BM25_WEIGHTS",
    "Candidate",
    "MAX_TERMS",
    "GENERATOR_LIMITS",
    "GENERATORS",
    "OWNER_TYPE_EPISODE",
    "OWNER_TYPE_MEMORY",
    "RetrievalContext",
    "bm25",
    "entity",
    "episodic",
    "match_expression",
    "pinned",
    "recent",
    "scope_sql",
    "vector",
]

OWNER_TYPE_MEMORY = "memory"
OWNER_TYPE_EPISODE = "episode"

#: §3.6's per-generator default ``k``. ``vector`` is EM-303's generator; its
#: row is kept because it is the plan's table, and ``RetrievalContext.k`` will
#: find it when that card lands.
GENERATOR_LIMITS: Mapping[str, int] = {
    "bm25": 40,
    "vector": 40,
    "entity": 30,
    "episodic": 10,
    "recent": 10,
    "pinned": 10,
}

#: §3.6: ``bm25(memories_fts, 1.0, 0.5, 0.3, 0.1)`` — the weights for
#: ``content``, ``summary``, ``tags``, ``domain``, which is the column order
#: ``memories_fts`` is declared with (migration 0002).
BM25_WEIGHTS: Tuple[float, ...] = (1.0, 0.5, 0.3, 0.1)

_BM25_CALL = "bm25(memories_fts, " + ", ".join(repr(w) for w in BM25_WEIGHTS) + ")"

#: Rows fetched per page. The deadline is checked between pages, which is what
#: makes an interrupted generator return a *partial* list rather than nothing.
_PAGE = 10

#: §3.6's "recent" window. The card also says "in current session", which needs
#: a session id ``RetrievalContext`` does not carry (see the module docstring in
#: ``em/retrieval/__init__.py`` for the recorded gap).
RECENT_WINDOW = timedelta(hours=48)

#: §3.6/EM-308 score factor for one hop of expansion.
_HOP_FACTOR = 0.5

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _log_vector_coverage(
    owner_type: str,
    model: str,
    *,
    coverage: float,
    usable: int,
    active: int,
    stale: int,
) -> None:
    """Per-query observability, so a silent recall drop is visible in logs.

    One INFO line per query in vector mode with the coverage and the stale
    count; a WARNING whenever vectors were excluded as stale, because that is
    the coverage drop the re-embed queue has to catch up with.
    """
    if stale:
        log.warning(
            "vector[%s] model=%s: %d stale vector(s) excluded as stale "
            "(content changed after embedding; re-embed queued)",
            owner_type,
            model,
            stale,
        )
    log.info(
        "vector[%s] model=%s: coverage=%.3f usable=%d active=%d stale_excluded=%d",
        owner_type,
        model,
        coverage,
        usable,
        active,
        stale,
    )


def _monotonic() -> float:
    """``time.monotonic`` behind a name, so a test can drive the deadline."""
    return time.monotonic()


# --- scope (§3.5) ---------------------------------------------------------


def scope_sql(scope: Scope, *, table: str = "m", owner_only: bool = True) -> Tuple[str, List[Any]]:
    """The §3.5 read rule as a SQL fragment plus its parameters.

    Returns ``(clause, params)`` for ``WHERE <clause>`` against a table aliased
    ``table``. The clause is exactly ``MemoryStore._in_scope``:

    * same profile, and
    * the row is the caller's own or profile-wide, and
    * in a chat context, the row belongs to that chat or is chat-wide, and
    * an owner-only row is excluded unless the caller is the owner context — a
      ``sensitive``/``secret`` tier, or a profile-wide row stamped
      ``visibility='user'`` (the two conditions of
      :func:`em.store.types.row_is_owner_only`).

    The row decision comes from :func:`em.store.types.row_is_owner_only`, the
    caller decision from :func:`em.store.types.may_read_owner_only` and the chat
    decision from :func:`em.store.types.chat_in_scope` — the same three functions
    ``MemoryStore._in_scope`` calls — so the SQL form and the row-by-row form
    cannot disagree about who may read what, and
    ``tests/unit/test_em_retrieval_scope_sql.py`` cross-checks them against real
    rows rather than trusting that.

    ``table`` defaults to ``m`` because every retrieval query joins ``memories``
    as ``m``; pass ``table="e"`` for episodes, or ``table=""`` for a bare query.

    ``owner_only`` is False for a table with no ``sensitivity`` column —
    ``episodes`` is the only one — where the tier half of the rule cannot apply
    and only the profile/user/chat halves are emitted.
    """
    prefix = f"{table}." if table else ""
    clause = (
        f"{prefix}scope_profile = ?"
        f" AND ({prefix}scope_user = ? OR {prefix}scope_user = '')"
    )
    params: List[Any] = [scope.profile, scope.user]

    if scope.chat:
        clause += f" AND ({prefix}scope_chat = ? OR {prefix}scope_chat = '')"
        params.append(scope.chat)

    if scope.hidden_domains and table != "e":
        marks = ", ".join("?" for _ in scope.hidden_domains)
        clause += f" AND {prefix}domain NOT IN ({marks})"
        params.extend(scope.hidden_domains)

    if owner_only and not may_read_owner_only(scope):
        # Exclude every owner-only row: the tiers, and the profile-wide row
        # stamped `visibility='user'`. The tier names come from the same tuple
        # `row_is_owner_only` consults, so adding one there cannot forget the SQL
        # side. No `IS NULL` escape is needed for `sensitivity`: it is NOT NULL in
        # the schema (pinned by a test), and if that ever changed, `IN` would be
        # false for the NULL and the row would be excluded — the safe direction.
        placeholders = ", ".join("?" for _ in OWNER_ONLY_TIERS)
        clause += (
            f" AND NOT ({prefix}sensitivity IN ({placeholders})"
            f" OR ({prefix}scope_user = '' AND {prefix}visibility = 'user'))"
        )
        params.extend(OWNER_ONLY_TIERS)

    return clause, params


# --- types ----------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    """One ranked hit: §3.6's ``(owner_type, owner_id, raw_score)``.

    Deliberately three fields. The generator that produced a candidate is known
    to its caller (it named the function), and the rank is the candidate's
    position in the list, so fusion (EM-304) needs nothing else and this stays
    exactly the shape the plan specifies.
    """

    owner_type: str
    owner_id: str
    raw_score: float


@dataclass(frozen=True)
class RetrievalContext:
    """Everything a generator may look at.

    ``aq``, ``scope``, ``now``, ``limits`` and ``deadline`` are the fields §3.6
    names. ``conn`` is not in that list and is still required: a generator's
    whole job is SQL, and the stated signature ``(ctx) -> list[Candidate]``
    gives it nowhere else to get a read connection.

    ``deadline`` is an absolute ``time.monotonic()`` reading (``None`` = no
    deadline), not a wall-clock time, so it cannot be fooled by a clock change.
    ``limits`` overrides :data:`GENERATOR_LIMITS` per generator.
    """

    conn: sqlite3.Connection
    aq: AnalyzedQuery
    scope: Scope
    now: datetime
    deadline: Optional[float] = None
    limits: Mapping[str, int] = field(default_factory=dict)
    #: Precomputed. ``None`` — the default — means the vector generator does
    #: nothing and does not embed. EM-303 forbids an embedding call here.
    query_vector: Optional[Tuple[float, ...]] = None
    embedding_model: Optional[str] = None
    #: EM-412's search diagnostics: what this pass's vector readers observed
    #: (coverage, stale exclusions, rows skipped for another model). The
    #: pipeline builds one context per generator and passes the **same** dict
    #: to all of them, so a caller reads everything from one place.
    diagnostics: Dict[str, Any] = field(default_factory=dict)

    def k(self, generator: str) -> int:
        """The row cap for ``generator`` — its limit, else §3.6's default."""
        if generator in self.limits:
            return int(self.limits[generator])
        return int(GENERATOR_LIMITS[generator])

    def out_of_time(self) -> bool:
        """True once the wall has passed the deadline (§3.6's AC)."""
        if self.deadline is None:
            return False
        return _monotonic() >= self.deadline


# --- FTS MATCH expression -------------------------------------------------


def _quote(term: str) -> str:
    """One literal FTS5 phrase, prefixed per §3.6's length rule."""
    quoted = '"' + term.replace('"', '""') + '"'
    return quoted + ("*" if len(term) >= 4 else "")


def match_expression(terms: Sequence[str]) -> str:
    """Build the FTS5 ``MATCH`` expression for a set of analyzed terms.

    EM-301 chooses *which* terms; this only renders them safely. Each term is
    reduced to ``\\w+`` runs so punctuation can never produce an FTS5 syntax
    error, tokens shorter than 2 characters are dropped (§3.6), terms of 4 or
    more characters get the prefix ``*`` and shorter ones are exact (§3.6), and
    the result is capped at :data:`MAX_TERMS`.

    Returns ``''`` when nothing usable remains. Callers **must** treat that as
    "no matches" and skip the query, never as "match everything".
    """
    kept: List[str] = []
    seen = set()
    for raw in terms:
        for token in _WORD_RE.findall(raw):
            key = token.lower()
            if len(token) < 2 or key in seen:
                continue
            seen.add(key)
            kept.append(token)
            if len(kept) >= MAX_TERMS:
                break
        if len(kept) >= MAX_TERMS:
            break
    return " OR ".join(_quote(t) for t in kept)


# --- fetch ----------------------------------------------------------------


def _fetch(ctx: RetrievalContext, sql: str, params: Sequence[Any], k: int) -> List[sqlite3.Row]:
    """Run ``sql`` in pages of :data:`_PAGE`, stopping at ``k`` or the deadline.

    ``sql`` must not carry its own ``LIMIT``/``OFFSET``. The deadline is checked
    *before* each page, so an expired context issues no query at all and one
    that expires mid-scan returns the pages already collected.

    This is the generator deadline contract in one place: ``test_the_deadline_
    is_checked_before_a_page_not_after_it`` and ``test_a_generator_that_runs_
    out_midway_returns_a_partial_list`` pin its stop point and its partial
    shape directly. ``bm25`` deliberately does **not** page through it — see
    that generator for why.
    """
    rows: List[sqlite3.Row] = []
    while len(rows) < k:
        if ctx.out_of_time():
            break
        want = min(_PAGE, k - len(rows))
        batch = ctx.conn.execute(
            sql + " LIMIT ? OFFSET ?", (*params, want, len(rows))
        ).fetchall()
        if not batch:
            break
        rows.extend(batch)
    return rows


# --- generators (§3.6) ----------------------------------------------------


def bm25(ctx: RetrievalContext) -> List[Candidate]:
    """Lexical search over ``memories_fts`` with §3.6's column weights.

    **One bounded query, not :func:`_fetch`'s pages (EM-403).** Every page of a
    paged FTS query re-scores and re-sorts *every* match before applying its
    ``OFFSET`` — measured at 50k rows, four 10-row pages cost 78 ms where one
    40-row query costs 20 ms, so the paging bought deadline granularity with a
    4× tax on every query. The deadline still binds: an expired generator does
    no SQL and returns ``[]`` (the same structural contract ``_fetch``
    documents, pinned by the tests that now drive ``_fetch`` directly), and the
    run's partial story is §4.2's between-generator skip plus the prefetch
    service's watchdog. What this generator cannot do is return *mid-scan*: it
    returns its top-k whole, at most one query's time past the deadline — which
    is the same overrun any in-flight page query has always had.
    """
    expr = match_expression(ctx.aq.terms)
    if not expr or ctx.out_of_time():
        return []
    clause, scope_params = scope_sql(ctx.scope, table="m")
    sql = (
        f"SELECT m.id AS id, {_BM25_CALL} AS score "
        "FROM memories_fts JOIN memories m ON m.rid = memories_fts.rowid "
        "WHERE memories_fts MATCH ? AND m.status = 'active' AND " + clause + " "
        "ORDER BY score"
    )
    rows = ctx.conn.execute(
        sql + " LIMIT ?", [expr, *scope_params, ctx.k("bm25")]
    ).fetchall()
    return [Candidate(OWNER_TYPE_MEMORY, r["id"], -float(r["score"] or 0.0)) for r in rows]


def vector(ctx: RetrievalContext) -> List[Candidate]:
    """Memories by cosine against a precomputed query vector (§3.6).

    Returns nothing — and touches no SQL — unless both a query vector and a
    model were supplied, the deadline has not passed, and at least half the
    active memories in scope have a usable vector for that model. This
    function does not embed.
    """
    if ctx.out_of_time():
        return []
    query = ctx.query_vector
    model = ctx.embedding_model
    if not query or not model:
        return []
    clause, params = scope_sql(ctx.scope, table="m")
    entry = cached_vectors(
        ctx.conn,
        owner_type="memory",
        model=model,
        scope_clause=clause,
        scope_params=params,
        width=len(query),
    )
    active = count_active_memories(ctx.conn, scope_clause=clause, scope_params=params)
    coverage = (entry.count / active) if active > 0 else 0.0
    stale = count_stale_vectors(
        ctx.conn, owner_type="memory", model=model, scope_clause=clause, scope_params=params
    )
    _log_vector_coverage(
        "memory", model, coverage=coverage, usable=entry.count, active=active, stale=stale
    )
    other_model = count_other_model_vectors(
        ctx.conn, owner_type="memory", model=model, scope_clause=clause, scope_params=params
    )
    if other_model:
        log.debug(
            "vector[memory] model=%s: %d vector(s) for another model skipped",
            model,
            other_model,
        )
    ctx.diagnostics.setdefault("vector", {})["memory"] = {
        "model": model,
        "coverage": coverage,
        "usable": entry.count,
        "active": active,
        "stale_excluded": stale,
        "other_model_skipped": other_model,
    }
    if active <= 0 or coverage < VECTOR_MIN_COVERAGE:
        return []
    if ctx.out_of_time():
        return []
    ranked = search_vectors(
        ctx.conn,
        owner_type="memory",
        model=model,
        scope_clause=clause,
        scope_params=params,
        query=query,
        k=ctx.k("vector"),
    )
    return [
        Candidate(OWNER_TYPE_MEMORY, owner_id, score) for owner_id, score in ranked
    ]


def pinned(ctx: RetrievalContext) -> List[Candidate]:
    """Pinned rows and constraints for the scope; these bypass the gate."""
    clause, params = scope_sql(ctx.scope, table="m")
    sql = (
        "SELECT m.id AS id FROM memories m "
        "WHERE m.status = 'active' AND (m.pinned = 1 OR m.kind = 'constraint') "
        "AND " + clause + " ORDER BY m.pinned DESC, m.updated_at DESC"
    )
    return [
        Candidate(OWNER_TYPE_MEMORY, r["id"], 1.0)
        for r in _fetch(ctx, sql, params, ctx.k("pinned"))
    ]


def recent(ctx: RetrievalContext) -> List[Candidate]:
    """Memories updated in the last 48 h, for temporal and lookup intents."""
    if ctx.aq.intent not in ("temporal", "lookup"):
        return []
    since = to_iso(ctx.now - RECENT_WINDOW)
    clause, params = scope_sql(ctx.scope, table="m")
    sql = (
        "SELECT m.id AS id FROM memories m "
        "WHERE m.status = 'active' AND m.updated_at >= ? AND " + clause + " "
        "ORDER BY m.updated_at DESC"
    )
    return [
        Candidate(OWNER_TYPE_MEMORY, r["id"], 1.0)
        for r in _fetch(ctx, sql, [since, *params], ctx.k("recent"))
    ]


def episodic(ctx: RetrievalContext) -> List[Candidate]:
    """Episodes by FTS, plus vector recall when a query vector is available.

    Returns ``owner_type='episode'`` (§3.6). ``episodes`` has no ``status`` and
    no ``sensitivity`` column, so neither applies: the scope clause is the
    profile/user half only, and every episode row is live.

    The FTS hits keep their order (the card's generator). When the caller
    supplied a query vector and the scope's episode coverage clears the same
    50% gate the memory generator uses, vector-only episodes are **appended**:
    the pipeline feeds their cosines to the gate's support test, and EM-307's
    renderer prints whatever survives under "Recent episodes".
    """
    expr = match_expression(ctx.aq.terms)
    clause, scope_params = scope_sql(ctx.scope, table="e", owner_only=False)
    lexical: List[Candidate] = []
    if expr:
        where = ["episodes_fts MATCH ?", clause]
        params: List[Any] = [expr, *scope_params]

        window = ctx.aq.temporal
        if window is not None:
            # §3.6/§3.10: an episode's world time is `start_at`, falling back to
            # when it was written.
            column = "COALESCE(e.start_at, e.created_at)"
            if window.start is not None:
                where.append(f"{column} >= ?")
                params.append(to_iso(window.start))
            if window.end is not None:
                where.append(f"{column} <= ?")
                params.append(to_iso(window.end))

        sql = (
            "SELECT e.id AS id, bm25(episodes_fts) AS score "
            "FROM episodes_fts JOIN episodes e ON e.rid = episodes_fts.rowid "
            "WHERE " + " AND ".join(where) + " ORDER BY score"
        )
        rows = _fetch(ctx, sql, params, ctx.k("episodic"))
        lexical = [Candidate(OWNER_TYPE_EPISODE, r["id"], -float(r["score"] or 0.0)) for r in rows]

    seen = {candidate.owner_id for candidate in lexical}
    extras = [c for c in _episode_vector_candidates(ctx) if c.owner_id not in seen]
    return lexical + extras


def _episode_vector_candidates(ctx: RetrievalContext) -> List[Candidate]:
    """Vector-ranked episodes for the query, under the same coverage gate."""
    query = ctx.query_vector
    model = ctx.embedding_model
    if not query or not model or ctx.out_of_time():
        return []
    clause, params = scope_sql(ctx.scope, table="e", owner_only=False)
    entry = cached_vectors(
        ctx.conn,
        owner_type="episode",
        model=model,
        scope_clause=clause,
        scope_params=params,
        width=len(query),
    )
    active = count_episodes(ctx.conn, scope_clause=clause, scope_params=params)
    coverage = (entry.count / active) if active > 0 else 0.0
    stale = count_stale_vectors(
        ctx.conn, owner_type="episode", model=model, scope_clause=clause, scope_params=params
    )
    _log_vector_coverage(
        "episode", model, coverage=coverage, usable=entry.count, active=active, stale=stale
    )
    other_model = count_other_model_vectors(
        ctx.conn, owner_type="episode", model=model, scope_clause=clause, scope_params=params
    )
    if other_model:
        log.debug(
            "vector[episode] model=%s: %d vector(s) for another model skipped",
            model,
            other_model,
        )
    ctx.diagnostics.setdefault("vector", {})["episode"] = {
        "model": model,
        "coverage": coverage,
        "usable": entry.count,
        "active": active,
        "stale_excluded": stale,
        "other_model_skipped": other_model,
    }
    if active <= 0 or coverage < VECTOR_MIN_COVERAGE:
        return []
    ranked = search_vectors(
        ctx.conn,
        owner_type="episode",
        model=model,
        scope_clause=clause,
        scope_params=params,
        query=query,
        k=ctx.k("episodic"),
    )
    return [Candidate(OWNER_TYPE_EPISODE, owner_id, score) for owner_id, score in ranked]


def entity(ctx: RetrievalContext) -> List[Candidate]:
    """Memories mentioning a detected entity, then one hop out via relations.

    Direct hits score ``1.0``; a memory reached through a relation scores
    ``0.5``, the same one-hop factor EM-308 uses for wikilink expansion. The
    hop is only walked if the direct pass left room under ``k`` (and time on
    the clock), so a query with easily-satisfied direct hits stays cheap.
    """
    entity_ids = list(ctx.aq.entities)
    if not entity_ids:
        return []
    k = ctx.k("entity")
    marks = ", ".join("?" for _ in entity_ids)
    clause, scope_params = scope_sql(ctx.scope, table="m")

    direct_sql = (
        "SELECT m.id AS id FROM memory_entities me JOIN memories m ON m.id = me.memory_id "
        f"WHERE me.entity_id IN ({marks}) AND m.status = 'active' AND {clause} "
        "ORDER BY m.importance DESC, m.updated_at DESC"
    )
    direct = _fetch(ctx, direct_sql, [*entity_ids, *scope_params], k)
    out = [Candidate(OWNER_TYPE_MEMORY, r["id"], 1.0) for r in direct]
    seen = {c.owner_id for c in out}
    if len(out) >= k or ctx.out_of_time():
        return out

    hop_sql = (
        "SELECT DISTINCT m.id AS id FROM relations r JOIN memories m ON m.id = r.memory_id "
        f"WHERE (r.subject_id IN ({marks}) OR r.object_id IN ({marks})) "
        f"AND r.memory_id IS NOT NULL AND r.scope_profile = ? "
        "AND m.status = 'active' AND " + clause + " "
        "ORDER BY m.importance DESC, m.updated_at DESC"
    )
    hop_params = [*entity_ids, *entity_ids, ctx.scope.profile, *scope_params]
    for row in _fetch(ctx, hop_sql, hop_params, k):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        out.append(Candidate(OWNER_TYPE_MEMORY, row["id"], _HOP_FACTOR))
        if len(out) >= k:
            break
    return out


#: §3.6's generators, by name. ``vector`` joins in EM-303.
GENERATORS: Mapping[str, Callable[[RetrievalContext], List[Candidate]]] = {
    "bm25": bm25,
    "vector": vector,
    "entity": entity,
    "episodic": episodic,
    "recent": recent,
    "pinned": pinned,
}
