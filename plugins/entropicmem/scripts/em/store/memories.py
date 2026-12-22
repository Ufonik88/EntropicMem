"""Memories repository (v3 §3.3, card EM-205).

Public API and pipeline order are fixed by the master plan. Two things here are
load-bearing and easy to get wrong:

- **Dedup is a partial-index question, not a constraint question.**
  ``ux_mem_hash_scope`` is ``UNIQUE(content_hash, scope_profile, scope_user,
  scope_chat) WHERE status IN ('active','pending')``. Superseded, archived and
  deleted rows are exempt, so the same content may legitimately exist twice once
  the first copy is superseded. ``add`` therefore *queries* for the duplicate
  and returns ``noop_duplicate``; it does not lean on catching an
  ``IntegrityError``, which would also fire for the exempt case.
- **Nothing is embedded inline.** ``add`` enqueues an ``embed`` job and returns.
  An embedding call in the write transaction would put a network round trip
  inside a SQLite write lock.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any, Callable, Iterable, Literal, Mapping, Sequence

from ..clock import new_id, to_iso, utc_now
from .audit import append as audit_append
from .jobs import JobQueue
from .types import (
    OWNER_ONLY_TIERS,
    MemoryDraft,
    MemoryPatch,
    Scope,
    Status,
    WriteResult,
    chat_in_scope,
    check_deletion_reversal,
    check_transition,
    may_read_owner_only,
    row_is_owner_only,
)

# Columns a caller may never set directly: they are maintained by the store.
_MANAGED = frozenset(
    {
        "rid",
        "id",
        "legacy_id",
        "content_hash",
        "created_at",
        "updated_at",
        "version",
        "superseded_by",
        "access_count",
        "inject_count",
        "helpful_count",
        "unhelpful_count",
        "last_accessed_at",
        "last_injected_at",
    }
)

_PATCHABLE = (
    "content",
    "summary",
    "tags",
    "kind",
    "domain",
    "sensitivity",
    "importance",
    "confidence",
    "evidence",
    "pinned",
    "decay_class",
    "valid_from",
    "valid_to",
)

_VISIBLE_COLUMNS = (
    "rid",
    "id",
    "legacy_id",
    "scope_profile",
    "scope_user",
    "scope_chat",
    "visibility",
    "kind",
    "content",
    "summary",
    "content_hash",
    "domain",
    "tags",
    "status",
    "importance",
    "confidence",
    "sensitivity",
    "source",
    "source_session",
    "source_turn",
    "author_id",
    "evidence",
    "pinned",
    "decay_class",
    "valid_from",
    "valid_to",
    "created_at",
    "updated_at",
    "last_accessed_at",
    "last_injected_at",
    "access_count",
    "inject_count",
    "helpful_count",
    "unhelpful_count",
    "superseded_by",
    "pending_reason",
    "pending_expires_at",
    "trust_flags",
    "token_estimate",
    "version",
)


def _tags_json(tags: Iterable[str]) -> str:
    return json.dumps(sorted({t for t in tags if t}), ensure_ascii=False, separators=(",", ":"))


def _loads(value: Any, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _token_estimate(content: str) -> int:
    """Rough token count. Deliberately stdlib and cheap: len/4 is close enough
    for budgeting and is what the v2 engine used."""
    return max(1, len(content) // 4) if content else 0


class MemoryStore:
    """Read/write access to the v3 ``memories`` table.

    The caller owns the connection and the transaction. Every method that
    writes takes a live ``sqlite3.Connection`` already inside a transaction, so
    an audit row and the change it describes commit or roll back together
    (the same rule ``em.store.audit`` follows).
    """

    def __init__(self, conn: sqlite3.Connection, *, publish_scope: str = "shared") -> None:
        self._conn = conn
        self.publish_scope = str(publish_scope or "shared").lower()

    # --- internals -------------------------------------------------------

    def _content_hash(self, content: str, scope: Scope) -> str:
        """Hash the content *with* its scope.

        Two identical sentences written by different users are two different
        facts for prefetch purposes, so the scope has to be inside the digest.
        """
        scope_key = f"{scope.profile}\x1f{scope.user}\x1f{scope.chat}"
        return hashlib.sha256(f"{content}\x1f{scope_key}".encode("utf-8")).hexdigest()

    def _screen(
        self, content: str, *, source: str, injection_policy: Any = None
    ) -> tuple[list[str], str, str]:
        """Injection screen -> ``(trust flags, action, reason)`` (EM-703).

        The screen runs in **overlapping windows** via
        ``screen_text_windows``: store content is not capped at the screen's
        own 20,000-character single window, so a payload past the cap must
        still be screened — the tail cannot lose the service for being long.

        The flags carry the card's ``injection:<shape>`` format. Only the
        *shapes* are stored, never the matched evidence text: a flag has to be
        safe to write into the audit trail and the sync outbox.

        ``evaluate_injection`` then turns the shapes into the write decision
        the caller's ``(extracted, direct)`` pair asks for; ``None`` keeps the
        card's own defaults (extracted quarantine, direct flag-through), so a
        call site that passes nothing still means the same thing. Never
        raises: a raise inside the screen is the fail-open case — no flags, a
        clean verdict, and the write proceeds exactly as it did before this
        policy existed.
        """
        from em_internal.policy import evaluate_injection
        from injection_screen import screen_text_windows  # local: heavy, optional dep

        try:
            result = screen_text_windows(content)
            shapes = sorted({finding.shape for finding in getattr(result, "findings", ())})
        except Exception:  # pragma: no cover - screening must never break a write
            shapes = []
        action, reason = evaluate_injection(
            shapes, source=source or "agent", policy=injection_policy
        )
        return [f"injection:{shape}" for shape in shapes], action, reason

    def _redact(self, content: str, sensitivity: str, locales: Sequence[str] = ()) -> str:
        """Redact for a sensitive/secret row, honouring the configured packs.

        The tier gate is deliberate and pinned by ``test_public_content_is_not_
        redacted``: v2's write-time pass destroyed only ``SECRET_TYPES`` on every
        write, while v3 redacts every detected type but only where the row is
        sensitive. What was *not* deliberate was dropping the locale packs —
        ``redact_pii`` has always taken them, so a store configured for e.g. the
        ``za`` pack silently lost that detection on v3.
        """
        from pii import check_pii, redact_pii

        try:
            if sensitivity in ("public", "internal"):
                # v2's narrow write-time rule: only api_key/password matches
                # are destroyed; ordinary PII stays warn-only. Applying it here
                # keeps a secret out of the stored text (and the vault note
                # built from it) even on a public/internal row.
                return check_pii(
                    content, mode="redact", locales=tuple(locales or ())
                )["text"]
            return redact_pii(content, locales=tuple(locales or ()))
        except Exception:  # pragma: no cover - never fail a write on redaction
            return content

    def _policy(self, content: str, domain: str, sensitivity: str, source: str) -> tuple[str, str]:
        from em_internal.policy import evaluate_write

        action, reason = evaluate_write(content, domain=domain, sensitivity=sensitivity, source=source)
        return action, reason or ""

    def _insert(
        self,
        draft: MemoryDraft,
        *,
        scope: Scope,
        content: str,
        content_hash: str,
        status: str,
        trust_flags: Sequence[str],
    ) -> tuple[str, int]:
        now = to_iso(utc_now())
        mid = new_id("mem")
        self._conn.execute(
            "INSERT INTO memories (id, legacy_id, scope_profile, scope_user, scope_chat, visibility,"
            " kind, content, summary, content_hash, domain, tags, status, importance,"
            " confidence, sensitivity, source, source_session, source_turn, author_id,"
            " evidence, pinned, decay_class, valid_from, valid_to, created_at, updated_at,"
            " pending_reason, pending_expires_at, trust_flags, token_estimate, version)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                mid,
                draft.legacy_id or None,
                scope.profile,
                scope.user,
                scope.chat,
                _resolved_visibility(draft, scope),
                draft.kind,
                content,
                draft.summary,
                content_hash,
                draft.domain,
                _tags_json(draft.tags),
                status,
                draft.importance,
                draft.confidence,
                draft.sensitivity,
                draft.source,
                draft.source_session,
                draft.source_turn,
                draft.author_id or scope.author,
                draft.evidence,
                int(draft.pinned),
                draft.decay_class,
                draft.valid_from,
                draft.valid_to,
                now,
                now,
                draft.pending_reason if status == "pending" else "",
                draft.pending_expires_at,
                json.dumps(list(trust_flags), separators=(",", ":")),
                _token_estimate(content),
                1,
            ),
        )
        return mid, self._conn.execute("SELECT version FROM memories WHERE id=?", (mid,)).fetchone()[0]

    def _version_row(
        self,
        memory_id: str,
        content: str,
        draft_status: str,
        reason: str,
        actor: str,
        version: int | None = None,
    ) -> None:
        """Snapshot ``content`` as a version row of ``memory_id``.

        ``memory_versions`` is ``UNIQUE(memory_id, version)``, so one row per
        version. ``version`` is passed by callers that have already bumped
        ``memories.version`` (and would otherwise collide with the previous
        snapshot); otherwise the next number is derived from the row.
        """
        row = self._conn.execute(
            "SELECT version, importance, confidence, valid_from, valid_to FROM memories WHERE id=?",
            (memory_id,),
        ).fetchone()
        if version is None:
            version = (row["version"] if row else 0) + 1
        self._conn.execute(
            "INSERT INTO memory_versions (memory_id, version, content, importance, confidence,"
            " status, valid_from, valid_to, changed_at, change_reason, actor)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                memory_id,
                version,
                content,
                row["importance"] if row else None,
                row["confidence"] if row else None,
                draft_status,
                row["valid_from"] if row else None,
                row["valid_to"] if row else None,
                to_iso(utc_now()),
                reason,
                actor,
            ),
        )

    def _enqueue_embed(self, memory_id: str, content: str) -> None:
        """Queue an embedding job. Never called inline (§3.3: no embedding
        inside the write path).

        ``dedupe_key`` is one embed job per (memory, version) so a retried
        write cannot pile up duplicate work; a later version supersedes the
        key and gets its own job. Goes through ``JobQueue.enqueue`` (EM-209)
        so there is exactly one place that writes ``jobs`` rows.
        """
        version = self._conn.execute("SELECT version FROM memories WHERE id=?", (memory_id,)).fetchone()[0]
        JobQueue(self._conn).enqueue(
            "embed",
            {"memory_id": memory_id, "version": version},
            dedupe_key=f"embed:{memory_id}:{version}",
        )

    def _enqueue_link(self, memory_id: str) -> None:
        """Queue an entity-link job (EM-211 chunk 7). Never run the linker
        inline (§3.3: entity work is slow enough to be a job, and the p95 budget
        is measured per memory at 10k entities).

        ``dedupe_key`` is one link job per (memory, version), the same rule the
        embed job follows: a retried write cannot pile up duplicate work, and
        new content gets its own pass because it is new entity material.
        """
        version = self._conn.execute("SELECT version FROM memories WHERE id=?", (memory_id,)).fetchone()[0]
        JobQueue(self._conn).enqueue(
            "link",
            {"memory_id": memory_id, "version": version},
            dedupe_key=f"link:{memory_id}:{version}",
        )

    def _outbox(
        self,
        memory_id: str,
        op: str,
        version: int,
        ts: str,
        payload: Mapping[str, Any],
        *,
        sensitivity: str,
    ) -> None:
        """Append to the sync outbox when the memory is publishable.

        Two conditions, both required: the tier must not be owner-only
        (``sensitive``/``secret`` stays local, which is the whole point of the
        outbox) and the visibility must be ``'profile'`` or ``'shared'`` (a
        user-scoped or chat row never leaves the profile). That is exactly v2's
        gate, ``_publish_allowed(sensitivity)``, plus the v3 visibility dimension.

        **The tier half was missing while looking present.** The docstring always
        said sensitive rows stay local, but the code checked only ``visibility`` —
        and that happened to be enough, because every profile-wide write used to be
        stamped ``'user'`` by the old default and so was never queued at all.
        Resolving the stamp from the scope removes that accident, so the tier check
        is explicit now instead of implied.
        """
        if self.publish_scope == "none":
            return
        if sensitivity in OWNER_ONLY_TIERS:
            return
        if payload.get("visibility") not in ("profile", "shared"):
            return
        self._conn.execute(
            "INSERT INTO sync_outbox (fact_id, op, version, written_at, fact_timestamp, payload, emitted)"
            " VALUES (?,?,?,?,?,?,0)",
            (memory_id, op, version, to_iso(utc_now()), ts, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
        )

    def _find_duplicate(self, content_hash: str, scope: Scope) -> sqlite3.Row | None:
        """Find a live duplicate, honouring the partial index's WHERE clause.

        ``ux_mem_hash_scope`` only covers ``status IN ('active','pending')``, so
        this must filter the same way or a superseded row would look like a
        duplicate and block a legitimate new memory.
        """
        return self._conn.execute(
            "SELECT * FROM memories WHERE content_hash=? AND scope_profile=? AND scope_user=?"
            " AND scope_chat=? AND status IN ('active','pending') LIMIT 1",
            (content_hash, scope.profile, scope.user, scope.chat),
        ).fetchone()

    # --- public API ------------------------------------------------------

    def add(
        self, draft: MemoryDraft, *, scope: Scope, actor: str, injection_policy: Any = None
    ) -> WriteResult:
        """Run the full add pipeline and return the decision.

        normalise -> policy -> PII redaction -> injection screen (windowed) ->
        trust decision -> hash -> exact-duplicate check -> insert -> outbox ->
        audit -> enqueue embed.

        ``injection_policy`` is EM-703's ``(extracted, direct)`` pair from the
        typed config's ``trust.injection_policy_*``; ``None`` keeps the card's
        own defaults. A flagged source whose action is ``quarantine`` re-routes
        the write to ``pending`` (its birth status — never a demotion), and
        ``drop`` is an audited refusal with no row.
        """
        content = (draft.content or "").strip()
        if not content:
            return WriteResult(ok=False, decision="blocked", reason_code="empty_content")

        action, reason = self._policy(content, draft.domain, draft.sensitivity, draft.source)
        if action == "block":
            seq = audit_append(
                self._conn, "add", actor, "", {"reason": "policy_block"}, ok=False, session_id=draft.source_session
            )
            return WriteResult(ok=False, decision="blocked", reason_code="policy_block", audit_seq=seq)

        if action == "quarantine":
            # A quarantined write still gets a row: it lands in `pending` so a
            # later promotion can accept it, and the reason is recorded. The
            # injection decision still consults the policy here: `drop` refuses
            # even a proposal, and a `quarantine` verdict keeps the write
            # policy's own pending reason (an extracted row's proposal status
            # is evaluate_write's word, not the screen's).
            return self._add_as_pending(
                draft, scope=scope, actor=actor, content=content,
                reason_code=reason or "quarantined", injection_policy=injection_policy,
            )

        return self._add_as_live(
            draft, scope=scope, actor=actor, content=content,
            reason_code=reason, injection_policy=injection_policy,
        )

    def _add_as_live(
        self,
        draft: MemoryDraft,
        *,
        scope: Scope,
        actor: str,
        content: str,
        reason_code: str,
        injection_policy: Any = None,
    ) -> WriteResult:
        redacted = self._redact(content, draft.sensitivity, draft.pii_locales)
        flags, injection_action, injection_reason = self._screen(
            redacted, source=draft.source, injection_policy=injection_policy
        )
        if injection_action == "drop":
            seq = audit_append(
                self._conn, "add", actor, "",
                {"reason": injection_reason or "injection_dropped"},
                ok=False, session_id=draft.source_session,
            )
            return WriteResult(
                ok=False, decision="blocked",
                reason_code=injection_reason or "injection_dropped", audit_seq=seq,
            )
        if injection_action == "quarantine":
            # The policy's quarantine of a flagged *new* write: the row lands
            # pending from birth (not a demotion of a live row, which §3.4 has
            # no allowed transition for). Extracted sources already land here
            # via evaluate_write and keep its reason; this is the branch that
            # makes a *direct* source's quarantine policy bite.
            return self._add_as_pending(
                draft, scope=scope, actor=actor, content=content,
                reason_code=injection_reason or "injection_quarantined",
                injection_policy=injection_policy,
            )

        content_hash = self._content_hash(redacted, scope)

        dup = self._find_duplicate(content_hash, scope)
        if dup is not None:
            if dup["status"] == "pending" and draft.status == "active":
                promoted = self.set_status(
                    dup["id"], "active", actor=actor, reason="promote"
                )
                if promoted.ok:
                    return WriteResult(
                        ok=True, id=dup["id"], status="active",
                        decision="noop_duplicate", reason_code="exact_duplicate",
                        audit_seq=promoted.audit_seq,
                    )
            now = to_iso(utc_now())
            # Do not bump version: the queued embed job is keyed on the row's
            # version, and a no-op duplicate would make that job stale.
            self._conn.execute(
                "UPDATE memories SET updated_at=?, confidence=MAX(confidence, ?)"
                " WHERE id=?",
                (now, draft.confidence, dup["id"]),
            )
            seq = audit_append(
                self._conn,
                "noop_duplicate",
                actor,
                dup["id"],
                {"reason": "exact_duplicate", "hash_prefix": content_hash[:12]},
                session_id=draft.source_session,
            )
            return WriteResult(
                ok=True, id=dup["id"], status=dup["status"], decision="noop_duplicate",
                reason_code="exact_duplicate", audit_seq=seq,
            )

        status = "active" if draft.status in ("active", "pending") else draft.status
        mid, version = self._insert(draft, scope=scope, content=redacted, content_hash=content_hash, status=status, trust_flags=flags)
        self._version_row(mid, redacted, status, reason_code or "created", actor, version=1)
        self._outbox(
            mid,
            "upsert",
            1,
            to_iso(utc_now()),
            {
                "id": mid,
                "content": redacted,
                "domain": draft.domain,
                "kind": draft.kind,
                "tags": sorted(draft.tags),
                "visibility": _resolved_visibility(draft, scope),
                "importance": draft.importance,
                "confidence": draft.confidence,
            },
            sensitivity=draft.sensitivity,
        )
        seq = audit_append(
            self._conn, "add", actor, mid, {"kind": draft.kind, "domain": draft.domain, "version": 1},
            session_id=draft.source_session,
        )
        self._enqueue_embed(mid, redacted)
        self._enqueue_link(mid)
        return WriteResult(ok=True, id=mid, status=status, decision="created", reason_code=reason_code, audit_seq=seq)

    def _add_as_pending(
        self,
        draft: MemoryDraft,
        *,
        scope: Scope,
        actor: str,
        content: str,
        reason_code: str,
        injection_policy: Any = None,
    ) -> WriteResult:
        redacted = self._redact(content, draft.sensitivity, draft.pii_locales)
        flags, injection_action, injection_reason = self._screen(
            redacted, source=draft.source, injection_policy=injection_policy
        )
        if injection_action == "drop":
            # `drop` refuses even a proposal: a policy that says "an injected
            # negotiation is never a row" means the same thing on the pending
            # path, so the write is an audited refusal with no row here too.
            seq = audit_append(
                self._conn, "add", actor, "",
                {"reason": injection_reason or "injection_dropped"},
                ok=False, session_id=draft.source_session,
            )
            return WriteResult(
                ok=False, decision="blocked",
                reason_code=injection_reason or "injection_dropped", audit_seq=seq,
            )
        # A `quarantine` verdict does not rewrite the pending reason: the row
        # is a proposal for *evaluate_write's* reason (extract_requires_
        # promotion, a vault edit, an ingest), and the injection flags ride
        # along — that combination is exactly what `commit_policy` reads to
        # keep the candidate in review.
        content_hash = self._content_hash(redacted, scope)

        dup = self._find_duplicate(content_hash, scope)
        if dup is not None:
            seq = audit_append(
                self._conn, "noop_duplicate", actor, dup["id"], {"reason": "exact_duplicate_pending"},
                session_id=draft.source_session,
            )
            return WriteResult(
                ok=True, id=dup["id"], status=dup["status"], decision="noop_duplicate",
                reason_code="exact_duplicate", audit_seq=seq,
            )

        pending = MemoryDraft(
            **{
                **{
                    f: getattr(draft, f)
                    for f in draft.__dataclass_fields__
                },
                "status": "pending",
                "pending_reason": reason_code,
            }
        )
        mid, version = self._insert(pending, scope=scope, content=redacted, content_hash=content_hash, status="pending", trust_flags=flags)
        self._version_row(mid, redacted, "pending", reason_code, actor, version=1)
        seq = audit_append(
            self._conn, "add", actor, mid, {"decision": "quarantined", "reason": reason_code},
            ok=True, session_id=draft.source_session,
        )
        return WriteResult(ok=True, id=mid, status="pending", decision="quarantined", reason_code=reason_code, audit_seq=seq)

    def update(
        self,
        memory_id: str,
        patch: MemoryPatch,
        *,
        actor: str,
        reason: str,
        injection_policy: Any = None,
        pii_locales: Sequence[str] = (),
    ) -> WriteResult:
        """In-place edit: bump ``version``, snapshot the old content, audit.

        ``injection_policy`` (EM-703): a content edit re-screens the new text
        and **refreshes** the row's injection flags — merged with any
        non-injection flags (EM-503's ``conflict:*``), so a cleaned-up edit
        cannot leave a stale injection mark standing. A policy action of
        ``quarantine`` or ``drop`` refuses the edit outright: §3.4's
        ``LEGAL_TRANSITIONS`` deliberately has no active→pending demotion, so
        there is no allowed transition that expresses the quarantine, and a
        ``drop`` edit would otherwise overwrite live content without
        replacing it.
        """
        fields = dict(patch.as_dict())
        if not fields:
            return WriteResult(ok=False, decision="blocked", reason_code="empty_patch")

        row = self._conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        if row is None:
            return WriteResult(ok=False, decision="blocked", reason_code="not_found")

        if row["status"] not in ("active", "pending"):
            return WriteResult(
                ok=False, id=memory_id, status=row["status"], decision="blocked", reason_code="not_editable"
            )

        effective_sensitivity = fields.get("sensitivity", row["sensitivity"])
        action, _policy_reason = self._policy(
            (fields["content"].strip() if "content" in fields else row["content"]),
            fields.get("domain", row["domain"]),
            effective_sensitivity,
            "agent",
        )
        if action == "block":
            seq = audit_append(
                self._conn, "update", actor, memory_id, {"reason": "policy_block"}, ok=False,
            )
            return WriteResult(
                ok=False, id=memory_id, status=row["status"], decision="blocked",
                reason_code="policy_block", audit_seq=seq,
            )

        content_changed = "content" in fields
        rising_into_owner_only = (
            effective_sensitivity in OWNER_ONLY_TIERS
            and row["sensitivity"] not in OWNER_ONLY_TIERS
        )
        if content_changed or rising_into_owner_only:
            candidate = fields["content"].strip() if content_changed else row["content"]
            redacted = self._redact(candidate, effective_sensitivity, pii_locales)
            if content_changed or redacted != row["content"]:
                fields["content"] = redacted
                content_changed = True

        new_hash: str | None = None
        merged_flags: list[str] | None = None
        if content_changed:
            # A content change invalidates the dedup hash, so redaction and
            # re-hashing happen BEFORE anything is written. Two reasons:
            #   1. The new hash can collide with another live row in the same
            #      scope, and `ux_mem_hash_scope` would abort the whole
            #      transaction with an opaque IntegrityError. That is reported
            #      as `duplicate_content` instead, and nothing is written.
            #   2. The version snapshot must capture the *pre-edit* content, so
            #      it cannot be taken until the edit is known to be valid.
            new_content = fields["content"]
            flags, injection_action, injection_reason = self._screen(
                new_content, source=row["source"], injection_policy=injection_policy
            )
            if injection_action in ("quarantine", "drop"):
                # The refusal happens before the version snapshot, so a
                # refused edit writes nothing at all — no snapshot, no flag
                # update, no version bump.
                return WriteResult(
                    ok=False, id=memory_id, status=row["status"], decision="blocked",
                    reason_code=injection_reason or "injection_dropped",
                )
            new_hash = self._content_hash(new_content, _scope_of(row))
            clash = self._find_duplicate(new_hash, _scope_of(row))
            if clash is not None and clash["id"] != memory_id:
                return WriteResult(
                    ok=False, id=clash["id"], status=clash["status"],
                    decision="blocked", reason_code="duplicate_content",
                )
            fields["content"] = new_content
            # The refreshed injection flags replace the stored ones; the row's
            # other flags (a conflict marker) are carried across untouched.
            injection_flags = [f for f in flags if f.startswith("injection:")]
            kept_flags = [
                f for f in _loads(row["trust_flags"], []) if not str(f).startswith("injection:")
            ]
            merged_flags = list(dict.fromkeys(kept_flags + injection_flags))

        # Snapshot the *previous* content, now that the edit is known to be
        # valid and nothing has been written yet.
        self._version_row(memory_id, row["content"], row["status"], reason, actor,
                          version=row["version"] + 1)

        sets, values = [], []
        for column in _PATCHABLE:
            if column in fields:
                value = fields[column]
                if column == "tags":
                    value = _tags_json(value or ())
                sets.append(f"{column}=?")
                values.append(value)
        if content_changed:
            sets.append("content_hash=?")
            values.append(new_hash)
            sets.append("token_estimate=?")
            values.append(_token_estimate(fields["content"]))
            if merged_flags is not None:
                sets.append("trust_flags=?")
                values.append(json.dumps(merged_flags, separators=(",", ":")))
        sets.append("version=version+1")
        sets.append("updated_at=?")
        values.append(to_iso(utc_now()))
        values.append(memory_id)
        self._conn.execute(f"UPDATE memories SET {', '.join(sets)} WHERE id=?", values)

        new_version = self._conn.execute("SELECT version FROM memories WHERE id=?", (memory_id,)).fetchone()[0]
        if content_changed:
            self._enqueue_embed(memory_id, fields["content"])
            self._enqueue_link(memory_id)

        seq = audit_append(
            self._conn, "update", actor, memory_id,
            {"reason": reason, "version": new_version, "fields": sorted(fields)},
        )
        return WriteResult(ok=True, id=memory_id, status=row["status"], decision="updated", reason_code=reason, audit_seq=seq)

    def supersede(
        self,
        old_id: str,
        draft: MemoryDraft,
        *,
        scope: Scope,
        actor: str,
        reason: str,
        injection_policy: Any = None,
    ) -> WriteResult:
        """Replace a memory with a new one, in a single transaction.

        Old row goes ``superseded`` with ``valid_to`` set and ``superseded_by``
        pointing at the new id; any open relations on the old row are closed.

        ``injection_policy`` (EM-703) applies to the *replacement*: the old row
        is untouched by a flagged replacement text under a ``quarantine`` or
        ``drop`` policy (§3.4 has no active→pending demotion, so there is no
        honest way to park the replacement — refusing to take the old row down
        is the decision, and the caller re-signals it), while a ``flag`` action
        writes the replacement through with its ``injection:`` marks.
        """
        old = self.get(old_id, scope=scope)
        if old is None:
            return WriteResult(ok=False, decision="blocked", reason_code="not_found")
        old_id = old["id"]
        if old["status"] not in ("active", "pending"):
            return WriteResult(
                ok=False, id=old_id, status=old["status"], decision="blocked", reason_code="not_supersedable"
            )

        action, _policy_reason = self._policy(
            (draft.content or "").strip(), draft.domain, draft.sensitivity, draft.source
        )
        if action == "block":
            seq = audit_append(
                self._conn, "supersede", actor, old_id, {"reason": "policy_block"},
                ok=False, session_id=draft.source_session,
            )
            return WriteResult(
                ok=False, id=old_id, status=old["status"], decision="blocked",
                reason_code="policy_block", audit_seq=seq,
            )

        _, injection_action, injection_reason = self._screen(
            (draft.content or "").strip(),
            source=draft.source,
            injection_policy=injection_policy,
        )
        if injection_action in ("quarantine", "drop"):
            return WriteResult(
                ok=False, id=old_id, status=old["status"], decision="blocked",
                reason_code=injection_reason or "injection_dropped",
            )

        result = self._add_as_live(
            draft, scope=scope, actor=actor, content=(draft.content or "").strip(),
            reason_code=reason, injection_policy=injection_policy,
        )
        if not result.ok:
            return result
        if result.decision == "noop_duplicate" and result.id == old_id:
            return result

        now = to_iso(utc_now())
        valid_to = draft.valid_from or now
        self._conn.execute(
            "UPDATE memories SET status='superseded', valid_to=?, superseded_by=?, updated_at=?,"
            " version=version+1 WHERE id=?",
            (valid_to, result.id, now, old_id),
        )
        # Close the old row's still-open relations, or they would keep pointing
        # at a superseded memory.
        self._conn.execute(
            "UPDATE relations SET valid_to=? WHERE memory_id=? AND valid_to IS NULL", (valid_to, old_id)
        )
        self._version_row(old_id, old["content"], "superseded", reason, actor, version=old["version"] + 1)
        seq = audit_append(
            self._conn, "supersede", actor, result.id, {"old_id": old_id, "reason": reason},
        )
        return WriteResult(ok=True, id=result.id, status="superseded", decision="superseded", reason_code=reason, audit_seq=seq)

    def set_status(self, memory_id: str, status: Status, *, actor: str, reason: str) -> WriteResult:
        """Apply a §3.4 transition, refusing the illegal ones."""
        row = self._conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        if row is None:
            return WriteResult(ok=False, decision="blocked", reason_code="not_found")

        current = row["status"]
        if current == status:
            return WriteResult(ok=True, id=memory_id, status=status, decision="noop_duplicate", reason_code="already_in_status")
        if current == "deleted" and status == "active":
            # EM-405: the one reversal of a terminal status — ``review``'s
            # restore of a *retraction*. §3.4 keeps ``deleted`` terminal in the
            # transition table; this edge is gated on the row's own deletion
            # record, so a forget can never be quietly undone.
            check_deletion_reversal(current, status, reason, self._deletion_reason(memory_id))
        else:
            check_transition(current, status, reason)

        if status == "active":
            clash = self._find_duplicate(row["content_hash"], _scope_of(row))
            if clash is not None and clash["id"] != memory_id:
                return WriteResult(
                    ok=False, id=memory_id, status=current, decision="blocked",
                    reason_code="duplicate_content",
                )

        now = to_iso(utc_now())
        sets = ["status=?", "updated_at=?"]
        values: list[Any] = [status, now]
        if status == "superseded":
            sets.append("valid_to=?")
            values.append(now)
        elif status == "deleted":
            sets.append("valid_to=?")
            values.append(now)
        elif status == "archived":
            sets.append("pending_reason=?")
            values.append(reason)
        # A status change is a versioned change: the old status is a distinct
        # state of the memory, so it gets its own snapshot number like any
        # other edit. Without the bump, two transitions in a row would collide
        # on `UNIQUE(memory_id, version)`.
        sets.append("version=version+1")
        values.append(memory_id)
        self._conn.execute(f"UPDATE memories SET {', '.join(sets)} WHERE id=?", values)

        # `version` is passed explicitly: the UPDATE above may have bumped
        # `memories.version`, and the snapshot must be the new number, not a
        # repeat of the version `add` already recorded.
        self._version_row(
            memory_id, row["content"], status, reason, actor, version=row["version"] + 1
        )
        if status == "active":
            # Becoming live is what makes a memory linkable and embeddable: a
            # row quarantined at write time had neither job, so promotion
            # queues both now. The dedupe keys make this harmless if jobs for
            # this version already exist.
            self._enqueue_embed(memory_id, row["content"])
            self._enqueue_link(memory_id)
        seq = audit_append(self._conn, "set_status", actor, memory_id, {"from": current, "to": status, "reason": reason})
        return WriteResult(ok=True, id=memory_id, status=status, decision="updated", reason_code=reason, audit_seq=seq)

    def set_trust_flags(
        self, memory_id: str, flags: Sequence[str], *, actor: str, reason: str = "trust_flag"
    ) -> WriteResult:
        """Replace a row's trust flags (EM-503's conflict marker) and audit it.

        Flags are *metadata*, not content: no version row is written, because
        the §3.4 "no overwrite without a version row" rule is about content.
        The audit record is the durable decision trail.
        """
        row = self._conn.execute(
            "SELECT id, status FROM memories WHERE id=?", (memory_id,)
        ).fetchone()
        if row is None:
            return WriteResult(ok=False, decision="blocked", reason_code="not_found")
        clean = [str(flag) for flag in flags]
        now = to_iso(utc_now())
        self._conn.execute(
            "UPDATE memories SET trust_flags=?, updated_at=? WHERE id=?",
            (json.dumps(clean, separators=(",", ":")), now, memory_id),
        )
        seq = audit_append(
            self._conn, "trust_flags", actor, memory_id, {"flags": clean, "reason": reason}
        )
        return WriteResult(
            ok=True, id=memory_id, status=row["status"], decision="updated",
            reason_code=reason, audit_seq=seq,
        )

    def _deletion_reason(self, memory_id: str) -> str:
        """Why the *latest* deletion of ``memory_id`` happened, from its
        version trail. Empty when the row was never deleted."""
        row = self._conn.execute(
            "SELECT change_reason FROM memory_versions WHERE memory_id=? AND status='deleted'"
            " ORDER BY version DESC LIMIT 1",
            (memory_id,),
        ).fetchone()
        return row["change_reason"] if row else ""

    def retract_session(self, session_id: str, from_turn: int, *, actor: str) -> int:
        """§4.1's rewound retraction: soft-delete the undone turn's live rows.

        Every row the provider stamped with ``source_session = session_id`` and
        ``source_turn >= from_turn`` that is still ``active`` takes the
        ``active -> deleted`` edge with reason ``retracted_by_undo`` — audited
        and versioned like any other status change, and reversible by
        ``review``'s restore (the only reversible deletion; see
        ``em.store.types``).

        The quarantine is deliberately out of scope: pending candidates never
        surface in recall and have their own TTL/discard path, and restoring a
        retracted *pending* row as ``active`` would smuggle it past promotion.
        Unstamped rows (``source_turn IS NULL``) are not attributable to a turn
        and survive. Returns how many rows moved.
        """
        rows = self._conn.execute(
            "SELECT id FROM memories WHERE source_session=? AND source_turn IS NOT NULL"
            " AND source_turn>=? AND status='active'",
            (session_id, int(from_turn)),
        ).fetchall()
        retracted = 0
        for row in rows:
            result = self.set_status(
                row["id"], "deleted", actor=actor, reason="retracted_by_undo"
            )
            if result.ok:
                retracted += 1
        return retracted

    def get(self, id_or_prefix_or_legacy: str, *, scope: Scope | None = None) -> dict[str, Any] | None:
        """Look a memory up by full id, unique id prefix, or v2 legacy id.

        A prefix must be unambiguous: two matches returns ``None`` rather than
        an arbitrary one, so a short id can never silently fetch the wrong row.
        """
        lookup = (id_or_prefix_or_legacy or "").strip()
        if lookup.startswith("m·"):
            lookup = lookup[2:].strip()
        row = self._conn.execute("SELECT * FROM memories WHERE id=?", (lookup,)).fetchone()
        if row is None:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE legacy_id=?", (lookup,)
            ).fetchone()
        if row is None:
            # Short ids shown to the model are the last 8 ULID characters
            # (``[m·7Q4F2K9A]``). A unique suffix match resolves them; an
            # ambiguous suffix is refused, exactly like an ambiguous prefix.
            if (
                len(lookup) == 8
                and all(ch.isdigit() or ("A" <= ch.upper() <= "Z" and ch.upper() not in "ILOU") for ch in lookup)
            ):
                suffix = (
                    "%"
                    + lookup.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                )
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE id LIKE ? ESCAPE '\\' LIMIT 2",
                    (suffix,),
                ).fetchall()
                if len(rows) == 1:
                    row = rows[0]
                elif len(rows) > 1:
                    return None
            if row is None:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE id LIKE ? ESCAPE '\\' LIMIT 2",
                    (
                        lookup.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                        + "%",
                    ),
                ).fetchall()
                if len(rows) != 1:
                    return None
                row = rows[0]
        if scope is not None and not _in_scope(row, scope):
            return None
        return dict(row)

    def list(
        self,
        *,
        scope: Scope,
        status: Sequence[str] = ("active",),
        kind: str | None = None,
        limit: int = 100,
        order: str = "updated_at DESC",
    ) -> list[dict[str, Any]]:
        """List memories in a scope. ``order`` is validated against a whitelist."""
        allowed_order = {
            "updated_at DESC", "updated_at ASC", "created_at DESC", "created_at ASC",
            "importance DESC", "importance ASC", "access_count DESC",
        }
        if order not in allowed_order:
            raise ValueError(f"unsupported order {order!r}; allowed: {sorted(allowed_order)}")

        clauses = ["scope_profile=?", "scope_user=?"]
        values: list[Any] = [scope.profile, scope.user]
        if scope.chat:
            clauses.append("(scope_chat=? OR scope_chat='')")
            values.append(scope.chat)
        if status:
            placeholders = ",".join("?" for _ in status)
            clauses.append(f"status IN ({placeholders})")
            values.extend(status)
        if kind:
            clauses.append("kind=?")
            values.append(kind)
        values.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT ?", values
        ).fetchall()
        return [dict(r) for r in rows]

    def expire_pending(
        self,
        *,
        ttl_days: int = 30,
        actor: str = "maintenance",
        now: str | None = None,
    ) -> int:
        """Delete pending rows past ``pending_expires_at`` or the TTL window.

        Returns the number of rows moved to ``deleted`` (reason
        ``ttl_expired``). Both conditions are checked so a row with an explicit
        expiry and a row written before expiry was stamped are handled alike.
        """
        from datetime import timedelta

        from ..clock import parse_iso, to_iso, utc_now

        base = parse_iso(now) if now else utc_now()
        now_iso = to_iso(base)
        cutoff = to_iso(base - timedelta(days=max(0, int(ttl_days))))
        rows = self._conn.execute(
            "SELECT id, pending_expires_at, created_at FROM memories WHERE status='pending'"
        ).fetchall()
        moved = 0
        for row in rows:
            expires = row["pending_expires_at"] or ""
            created = row["created_at"] or ""
            if (expires and expires <= now_iso) or (created and created <= cutoff):
                result = self.set_status(
                    row["id"], "deleted", actor=actor, reason="ttl_expired"
                )
                if result.ok:
                    moved += 1
        return moved

    def history(self, memory_id: str) -> list[dict[str, Any]]:
        """Version history of a memory and everything it replaced, oldest first.

        ``superseded_by`` points forward, so a memory's predecessors are the
        rows whose ``superseded_by`` is *this* id. Walking that edge
        recursively gives the full lineage, which is what makes a superseded
        memory's history one call rather than a chain of lookups by the caller.
        """
        row = self._conn.execute("SELECT 1 FROM memories WHERE id=?", (memory_id,)).fetchone()
        if row is None:
            return []

        seen: set[str] = set()

        def ancestors(mid: str) -> list[str]:
            out: list[str] = []
            for found in self._conn.execute("SELECT id FROM memories WHERE superseded_by=?", (mid,)):
                predecessor = found["id"]
                if predecessor in seen:
                    continue
                seen.add(predecessor)
                out.append(predecessor)
                out.extend(ancestors(predecessor))
            return out

        chain = [memory_id] + ancestors(memory_id)
        versions: list[dict[str, Any]] = []
        for mid in reversed(chain):
            for version in self._conn.execute(
                "SELECT * FROM memory_versions WHERE memory_id=? ORDER BY version", (mid,)
            ):
                versions.append(dict(version))
        return versions

    def predecessors(self, memory_id: str) -> list[dict[str, Any]]:
        """The rows this memory replaced, newest first (walks ``superseded_by``).

        ``history()`` returns version snapshots; this returns the *rows* the
        supersede chain points back to — what ``search(include_history=True)``
        shows next to the current memory, with the fields a caller renders.
        Bounded: 50 rows, because a chain that long is a data problem, not a
        result.
        """
        if self._conn.execute("SELECT 1 FROM memories WHERE id=?", (memory_id,)).fetchone() is None:
            return []
        out: list[dict[str, Any]] = []
        seen: set[str] = {memory_id}
        frontier = [memory_id]
        while frontier and len(out) < 50:
            nxt: list[str] = []
            for current in frontier:
                for found in self._conn.execute(
                    "SELECT * FROM memories WHERE superseded_by=?", (current,)
                ):
                    row = dict(found)
                    if row["id"] in seen:
                        continue
                    seen.add(row["id"])
                    out.append(row)
                    nxt.append(row["id"])
            frontier = nxt
        return out

    def record_feedback(
        self, memory_id: str, *, session_id: str, signal: str, note: str = ""
    ) -> None:
        """Record one ``review.feedback`` signal (EM-404's §4.4 surface)."""
        self._conn.execute(
            "INSERT INTO feedback (memory_id, session_id, signal, note, ts) VALUES (?, ?, ?, ?, ?)",
            (memory_id, session_id, signal, note, to_iso(utc_now())),
        )

    def touch(self, ids: list[str], *, field: Literal["accessed", "injected"]) -> None:
        """Bump access counters in one statement. No audit: not a fact change.

        Only ``injected`` may touch ``last_injected_at``; ``accessed`` must not,
        otherwise a memory would look injected to the retrieval layer when it
        was only ever read.
        """
        if not ids:
            return
        now = to_iso(utc_now())
        if field == "injected":
            self._conn.execute(
                "UPDATE memories SET last_injected_at=?, inject_count=inject_count+1 WHERE id IN (%s)"
                % ",".join("?" for _ in ids),
                [now, *ids],
            )
        else:
            self._conn.execute(
                "UPDATE memories SET last_accessed_at=?, access_count=access_count+1 WHERE id IN (%s)"
                % ",".join("?" for _ in ids),
                [now, *ids],
            )

    def purge(
        self,
        memory_id: str,
        *,
        actor: str,
        schedule_projection: "Callable[[str], None] | None" = None,
    ) -> None:
        """Hard delete: row, versions, relations, entity links, outbox rows and
        entity sightings.

        EM-705 closes the two holes the erase acceptance named: the memory's
        vector rows go too (``embeddings`` is this database's own table, so one
        DELETE covers every model, and only ``owner_type='memory'`` — an
        episode's vector is not this fact), and an optional
        ``schedule_projection`` callback is invoked **once** with the purged id
        after every delete. It is a callback, not a store→vault import:
        ``em.vault`` imports ``em.store``, so the reverse import would cycle.
        The callback is called plainly — no try/except here — because a
        swallowed producer error would leave the caller believing a
        regeneration is scheduled while the vault still renders the purged
        fact; callers pass fail-soft callbacks.

        Stale ``embed:<id>:<version>`` job rows are deliberately not cleaned:
        the embed handler permanent-errors on a missing owner, so they cost a
        queue entry and nothing else. Queued ``project_vault`` dedupe keys
        cover the regeneration the callback asks for.
        """
        row = self._conn.execute(
            "SELECT id, scope_profile FROM memories WHERE id=?", (memory_id,)
        ).fetchone()
        if row is None:
            raise KeyError(memory_id)
        self._conn.execute("DELETE FROM memory_versions WHERE memory_id=?", (memory_id,))
        self._conn.execute("DELETE FROM relations WHERE memory_id=?", (memory_id,))
        self._conn.execute("DELETE FROM embeddings WHERE owner_type='memory' AND owner_id=?", (memory_id,))
        self._conn.execute("DELETE FROM sync_outbox WHERE fact_id=?", (memory_id,))
        # memory_entities.memory_id is a FK to memories(id) with no ON DELETE
        # CASCADE, so without this the DELETE below raises IntegrityError and
        # a hard delete of a linked memory is impossible.
        self._conn.execute("DELETE FROM memory_entities WHERE memory_id=?", (memory_id,))
        self._conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        # A sighting row holds the phrase in its meta key, so a purged memory's
        # names would outlive it. Imported lazily: the entity store is not a
        # dependency of this module's callers.
        from .entities import EntityStore

        EntityStore(self._conn).forget_sightings(memory_id, profile=row["scope_profile"])
        audit_append(self._conn, "purge", actor, memory_id, {"reason": "hard_delete"})
        if schedule_projection is not None:
            # Last, inside the caller's transaction: a raising callback rolls
            # the whole erase back rather than leaving the erasure half-done.
            schedule_projection(memory_id)


def _scope_of(row: Mapping[str, Any]) -> Scope:
    return Scope(profile=row["scope_profile"], user=row["scope_user"], chat=row["scope_chat"])


def _in_scope(row: Mapping[str, Any], scope: Scope) -> bool:
    """§3.5 read rule: profile, user, chat, and the owner-only rows.

    A row is visible when it is in the caller's profile, reads in the caller's
    chat context, and is either scoped to the caller or profile-wide. On top of
    that, an owner-only row — a ``sensitive``/``secret`` tier, or a profile-wide
    row stamped ``visibility='user'`` — is visible only to its owner.

    Two decisions, each with one definition: :func:`em.store.types.row_is_owner_only`
    says whether the *row* is owner-only and
    :func:`em.store.types.may_read_owner_only` says whether the *caller* is the
    owner; :func:`em.store.types.chat_in_scope` covers the chat dimension.
    ``em.retrieval.candidates.scope_sql`` renders the same three into SQL, so the
    row predicate and the query form cannot disagree about who may read what.
    """
    if row["scope_profile"] != scope.profile:
        return False
    if scope.hidden_domains:
        try:
            domain = row["domain"]
        except (KeyError, IndexError, TypeError):
            domain = ""
        if domain in scope.hidden_domains:
            return False
    if row_is_owner_only(row) and not may_read_owner_only(scope):
        return False
    try:
        chat = row["scope_chat"]
    except (KeyError, IndexError):
        chat = ""
    if not chat_in_scope(scope, chat):
        return False
    if row["scope_user"] == scope.user:
        return True
    return row["scope_user"] == ""



def _resolved_visibility(draft: MemoryDraft, scope: Scope) -> str:
    """§3.5's write stamp for a draft, resolving :attr:`MemoryDraft.visibility`.

    A profile-wide write is ``'profile'`` — shared knowledge for the profile,
    which is what v2's single-owner store effectively was — and a user-scoped
    write is ``'user'``. A caller that passes a value keeps it: ``'shared'`` and
    ``'chat'`` are only ever deliberate.

    This also decides publication: ``_outbox`` queues a row for sync when its
    visibility is ``'profile'`` or ``'shared'``. Before this resolver existed the
    default was ``'user'``, so a profile-wide write was *never* queued — while v2's
    gate was ``_publish_allowed(sensitivity)``, i.e. v2 published every
    non-sensitive fact. Resolving here restores that.
    """
    if draft.visibility:
        return draft.visibility
    return "profile" if scope.user == "" else "user"
