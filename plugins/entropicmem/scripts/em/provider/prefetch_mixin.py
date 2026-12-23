"""Prefetch, context selection, scope payloads, caching and the prefetch service seams."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .hooks import fail_soft
from .tools import _screen_for_injection

logger = logging.getLogger("em.provider.provider")


class PrefetchMixin:
    """Prefetch, context selection, scope payloads, caching and the prefetch service seams."""

    @fail_soft
    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        if query:
            self._last_query = query[:2000]
        # The same gate the sync path uses (chunk 35): v3 store AND the flag.
        # ``_ensure_prefetch_service`` still builds the service on a v3 store
        # either way, so ``metrics()`` works with the flag off; only the
        # enqueue is gated.
        service = self._prefetch_service_for_turn()
        if service is not None and query and self._config.get("prefetch_enabled", True):
            try:
                service.queue_precompute(
                    query, session_id=session_id or self._session_id or "",
                    scope=self._turn_scope(),
                )
            except Exception:
                pass

    @fail_soft(fallback=lambda *a, **k: "")
    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """Smart prefetch with relevance filtering, core memory, temporal decay, and deduplication.

        Core memory is always built and prepended OUTSIDE the cache (Persona /
        User Profile edits show up immediately); only the fact block is
        cached, keyed by the enhanced-query hash — the enhanced query carries
        recent conversation turns, so the key is conversation-aware.

        EM-403 slice 3 (chunk 35): on a v3 store with v3 retrieval enabled
        (the default since 3.1.0; ``ENTROPICMEM_V3_RETRIEVAL=0`` keeps the
        legacy path) the fact block is served by §4.2's ``PrefetchService`` — its
        own cache, dedup, hard cap and the five ``prefetch.*`` metrics. Every
        other store / flag combination takes the path below unchanged, and a
        service failure falls back to it, so v2 behaviour is byte-identical by
        construction.
        """
        q = (query or self._last_query or "").strip()
        if not self._config.get("prefetch_enabled", True):
            self._state.note_recall(0)
            return ""
        if not q or not self._scripts_dir or not self._memory_db:
            self._state.note_recall(0)
            return ""
        if self._store_is_encrypted():
            self._state.note_recall(0)
            return ""

        self._turn_counter += 1
        # EM-410: the background worker holds off while a prefetch is in
        # flight, so retrieval never competes with background jobs. Cleared in
        # the ``finally`` — a raising service clears it too.
        self._prefetch_in_flight.set()
        try:
            try:
                # EM-116: core memory lives in the system prompt (default). Prefetch
                # carries at most a one-line delta when core changed since session
                # start; core_inject_mode "prefetch" keeps the legacy full block.
                if self._config.get("core_inject_mode", "system_prompt") == "prefetch":
                    core_block = self._core_memory_block()
                else:
                    core_block = self._core_delta_line()

                # Phase 2.3: Build context-aware query — also the cache key input
                enhanced_query = self._build_context_query(q)

                # EM-403 slice 3: the §4.2 service's turn, when the gate says so.
                # ``served`` is True only for a service call that *returned* — an
                # empty block from the service is an answer, not a failure.
                fact_block: Optional[str] = None
                served = False
                service = self._prefetch_service_for_turn()
                if service is not None:
                    try:
                        result = service.prefetch(
                            enhanced_query,
                            scope=self._turn_scope(),
                            session_id=session_id or self._session_id or "",
                        )
                        fact_block = result.text
                        # §4.1: recall_status() must reflect the LAST prefetch — the
                        # count the service's pack/cap left, same as the v2 path.
                        self._state.note_recall(result.injected_count)
                        served = True
                    except Exception as e:
                        # Fail soft onto the v2 smart-context path: on a v3 store it
                        # is always available (P0b's off path), so a broken service
                        # costs a debug line, never the turn's memory.
                        logger.debug(
                            "EntropicMem PrefetchService failed, falling back to the v2 path: %s", e
                        )

                if not served:
                    use_cache = self._config.get("cache_conversation_context", True)
                    if use_cache:
                        hit = self._check_cache(enhanced_query)
                        if hit is not None:
                            fact_block, injected = hit
                            self._state.note_recall(injected)
                    if fact_block is None:
                        self._state.note_recall(0)
                        fact_block = self._build_fact_block(enhanced_query)
                        if use_cache:
                            self._store_cache(
                                enhanced_query, fact_block, self._state.last_recall_count
                            )

                blocks = [b for b in (core_block, fact_block) if b]
                response = "\n\n".join(blocks)
                self._spawn_shadow(q, response)
                return response

            except Exception as e:
                logger.debug("EntropicMem prefetch failed: %s", e)
                return ""
        finally:
            self._prefetch_in_flight.clear()

    def _turn_scope(self) -> Any:
        """The effective store-level ``Scope`` for this turn (or ``None``).

        Not ``ScopeContext.to_scope()`` alone. The facade engine resolves the
        **profile** from ``profile_id`` (explicit > coerced ``'default'``) and
        takes only the user/chat/owner halves from a passed scope —
        ``em/facade/engine.py``'s "a passed scope can never make rows and reads
        disagree about which profile they belong to". The service reads the
        store directly rather than through the engine, so it must be handed
        that same effective scope or it would query a profile no rows live in
        (``agent_identity`` is usually empty; the store's rows are in
        ``_profile_id or 'default'``).
        """
        from em.store.types import Scope

        scope = getattr(self._state, "scope", None)
        to_scope = getattr(scope, "to_scope", None)
        base = to_scope() if callable(to_scope) else None
        if base is None:
            return None
        return Scope(
            profile=self._profile_id or "default",
            user=base.user,
            chat=base.chat,
            chat_type=base.chat_type,
            author=base.author,
            is_owner=base.is_owner,
            guest=base.guest,
            hidden_domains=base.hidden_domains,
        )

    def _turn_write_scope(self) -> Any:
        """The effective store-level write ``Scope`` for this turn (or ``None``).

        Same profile normalisation as :meth:`_turn_scope` (``_profile_id or
        'default'``) applied to ``ScopeContext.write_scope()``, so the tool
        write path lands in the profile every read looks in while keeping the
        bot-author rule (a bot writes profile-wide).
        """
        from dataclasses import replace

        scope = getattr(self._state, "scope", None)
        write_scope = getattr(scope, "write_scope", None)
        base = write_scope() if callable(write_scope) else None
        if base is None:
            return None
        return replace(base, profile=self._profile_id or "default")

    def _scope_payload(self) -> Dict[str, Any]:
        """The turn's effective scope, serialized for a formation job.

        **``_turn_scope()``, not ``_state.scope``, is deliberate.** The profile a
        later read uses is ``_profile_id or 'default'``; ``_state.scope.profile``
        is ``agent_identity``, usually empty. Serializing the latter would write
        extracted memories into a profile no scoped read ever queries — the
        write/read scope mismatch the extraction jobs exist to avoid.
        """
        scope = self._turn_scope()
        if scope is None:
            return {}
        return {
            "profile": scope.profile,
            "user": scope.user,
            "chat": scope.chat,
            "chat_type": scope.chat_type,
            "author": scope.author,
            "is_owner": scope.is_owner,
            "guest": scope.guest,
            "hidden_domains": list(scope.hidden_domains),
        }

    def _commit_policy_payload(self) -> Dict[str, Any]:
        """The typed config's §3.7 step-3 policy, for the reconcile pass.

        The worker has no provider config; carrying the three values on the job
        is how ``formation.auto_commit_min_confidence`` / ``auto_commit_kinds`` /
        ``pending_ttl_days`` reach the background pass.
        """
        formation = self._typed_config.formation
        return {
            "min_confidence": float(formation.auto_commit_min_confidence),
            "kinds": list(formation.auto_commit_kinds),
            "ttl_days": int(formation.pending_ttl_days),
            "pii_locales": list(self._typed_config.privacy.pii_locales),
        }

    def _injection_trust_payload(self) -> Dict[str, Any]:
        """EM-703: the injection trust pair, for the extraction-job payloads.

        Same reason the commit block rides the job: the worker has no provider
        config. The block is present on every enqueue this provider makes once
        it lands, deliberately — an extraction whose payload lost its policy
        must fall back to the *card's own defaults* (the store's), not to a
        silent weakening of a quarantine into a flag-through; a block that is
        present but half-formed fails the missing/garbage member open to
        ``flag`` in the reader, never to silence. The values come from the
        typed config directly, so the decode is what the config said, not what
        ``_injection_policy``'s build may have folded in a failed load (the
        failure path resets to the default ``Config()``, whose own defaults
        are exactly the card's).
        """
        trust = self._typed_config.trust
        return {
            "extracted": str(trust.injection_policy_extracted),
            "direct": str(trust.injection_policy_direct),
        }

    def _prefetch_service_for_turn(self):
        """``PrefetchService`` for this turn, or ``None`` — the chunk-35 gate.

        The service path requires BOTH a v3 store AND v3 retrieval enabled
        (``v3_retrieval_enabled()``: on by default since 3.1.0; an explicit false
        ``ENTROPICMEM_V3_RETRIEVAL`` value keeps the legacy path). The switch is
        kept alongside the store version so the pre-P0b golden and legacy
        comparisons remain available, and a v2 store never reaches this seam.
        """
        service = self._ensure_prefetch_service()
        if service is None:
            return None
        from em.facade.engine import v3_retrieval_enabled

        return service if v3_retrieval_enabled() else None

    def _spawn_shadow(self, query: str, response: str) -> None:
        """P0: run S3 over the shadow copy, **after** the response exists and off the turn path.

        This is the whole contract of the shadow: the answer the caller gets is the
        one v2 produced, and nothing here can change it or delay it. The injected
        shadow read never raises, and ``_spawn`` puts it on a background thread, so a slow or
        broken shadow costs a log line at worst.

        Returns immediately — including when the feature is off, which is the default
        (``ENTROPICMEM_SHADOW_V3`` unset).
        """
        if not self._memory_db or self._host.shadow_path() is None:
            return
        live_db = str(self._memory_db)
        profile = self._profile_id or ""
        injected = self._host.shadow_injected_ids(response)

        def _shadow_work() -> None:
            # The injected shadow read already promises never to raise; this is the belt to that
            # braces, because an unhandled exception on a daemon thread surfaces in
            # the host's logs as a mystery traceback attributed to no turn.
            try:
                self._host.run_shadow(live_db, profile=profile, query=query, v2_ids=injected)
            except Exception:  # noqa: BLE001 - a diagnostic is never worth a traceback
                logger.debug("EntropicMem v3 shadow crashed", exc_info=True)

        # Through `_spawn`, not a bare `threading.Thread`: F-005b/H3 requires every
        # background thread in this provider to come from that one helper, so there is
        # one place that propagates the caller's context (profile/secret scope) and one
        # place to audit. The cost is that a host which shims `spawn_context_thread`
        # with a non-thread makes `_spawn` return having started nothing — see the note
        # on `_spawn`; in production the host provides a real one.
        self._spawn(_shadow_work, "em-shadow-v3")

    def _core_memory_block(self) -> str:
        """Core Memory (Persona / User Profile) block, screened, within ``core.token_budget``. '' when disabled or missing."""
        if self._store_is_encrypted():
            return ""
        if not (
            self._config.get("core_memory_enabled", True)
            and self._vault_path
            and self._vault_path.is_dir()
        ):
            return ""
        try:
            budget = int(self._typed_config.core.token_budget)
            # Small win (2026-12-10): this runs several times a turn (the
            # system prompt, the prefetch path, the changed-core delta), so
            # the built block is cached against everything it depends on:
            # the guest view, the budget, and both core files' stat.
            core_dir = Path(self._vault_path) / "Core"
            stats = []
            for name in ("Persona.md", "User_Profile.md"):
                try:
                    st = (core_dir / name).stat()
                    stats.append((st.st_mtime_ns, st.st_size))
                except OSError:
                    stats.append(None)
            cache_key = (self._is_guest(), budget, tuple(stats))
            cached = getattr(self, "_core_block_cache", None)
            if cached is not None and cached[0] == cache_key:
                return cached[1]
            self._host.ensure_scripts_on_path(self._scripts_dir)
            from em_internal.vault import CoreMemory
            core = CoreMemory(Path(self._vault_path))
            # EM-118: guests get Persona only — never the User Profile
            core_block = core.injection_block(persona_only=cache_key[0])
            block = ""
            if core_block:
                screened, _ = _screen_for_injection(core_block)
                # EM-409: §4.3's budget — the pair renders within
                # ``core.token_budget``. §3.6's estimator is ceil(len / 4), so
                # ``budget * 4`` characters keep ``estimate_tokens`` at or
                # under the budget on every path that injects core (the
                # system prompt, the legacy full-block prefetch mode, the
                # changed-core delta and its baseline hash).
                block = screened[: budget * 4]
            self._core_block_cache = (cache_key, block)
            return block
        except Exception as e:
            logger.debug("EntropicMem core memory failed: %s", e)
        return ""

    def _core_delta_line(self) -> str:
        """EM-116: one-line delta when Core Memory changed since session start.

        The baseline hash is recorded by system_prompt_block() — or by the
        first prefetch when the host never asks for one. Unchanged core
        produces '' (the full block lives in the system prompt).
        """
        core_block = self._core_memory_block()
        if not core_block:
            return ""
        import hashlib

        current = hashlib.sha256(core_block.encode("utf-8")).hexdigest()
        baseline = self._core_baseline
        if baseline is None:
            self._core_baseline = current
            return ""
        if current == baseline:
            return ""
        flat = " ".join(core_block.split())
        flat = flat.replace("## Core Memory — Persona", "Persona:").replace(
            "## Core Memory — User Profile", "User Profile:"
        )
        return f"[Core Memory changed since session start] {flat[:400]}"

    def _build_fact_block(self, enhanced_query: str) -> str:
        """Run the smart-context pipeline; return the formatted fact block ('' when nothing selected)."""

        engine = self._open_engine()
        try:
            # Phase 1.2 & 2.2: candidates with relevance scoring and domain filtering
            candidates = self._get_candidates(engine, enhanced_query)
            # EM-118: guest mode — never surface sensitive/secret facts or
            # guest_hidden_domains to a non-owner gateway user
            if self._is_guest():
                hidden = set(self._config.get("guest_hidden_domains") or [])
                candidates = [
                    f for f in candidates
                    if (getattr(f, "sensitivity", None) or "internal") not in ("sensitive", "secret")
                    and (getattr(f, "domain", None) or "") not in hidden
                ]
            # Phase 2.1: Apply deduplication
            deduplicated = self._apply_deduplication(candidates)
            # Phase 3.1: Apply progressive disclosure
            selected = self._apply_progressive_disclosure(deduplicated)
            # Phase 1.3: Apply token budget
            budgeted = self._apply_token_budget(selected)
        finally:
            engine.close()

        if not budgeted:
            self._state.note_recall(0)
            return ""
        block = self._format_block(budgeted)
        # Track injected facts for deduplication
        self._track_injected(budgeted)
        # §4.1: recall_status() must reflect the LAST prefetch — the count the
        # budget left, not the candidates that were considered.
        self._state.note_recall(len(budgeted))
        if self._config.get("touch_on_inject", True):
            injected_ids = [f.id for f in budgeted]
            self._spawn(lambda: self._touch_injected(injected_ids), "entropicmem-touch")
        return block

    def _touch_injected(self, fact_ids: List[str]) -> None:
        """EM-106: batched background last_accessed bump for injected facts."""
        try:

            with self._open_engine() as engine:
                engine.touch(fact_ids)
        except Exception as e:
            logger.debug("EntropicMem touch_on_inject failed: %s", e)

    @fail_soft
    def recall_status(self) -> Optional[Any]:
        """What the LAST prefetch injected, for the host's recall indicator.

        §4.1: ``RecallStatus("EntropicMem", last_recall_count)`` when > 0, else
        ``None`` — "Must reflect only the LAST prefetch, never a stale prior
        count", so the number is read from the per-session state
        ``prefetch``/``_build_fact_block`` writes, never from the dedup map
        (which is a window, not a count).
        """
        count = self._state.last_recall_count
        if count <= 0:
            return None
        # Injected: this module imports no host, and the eval adapters load the
        # plugin against a stub that carries the base class only.
        return self._host.recall_status("EntropicMem", count)

    @fail_soft(fallback=lambda *a, **k: {}, budget_ms=5)
    def metrics(self) -> Dict[str, Any]:

        """Surfaced PrefetchService metrics, or ``{}`` on a v2 store."""
        service = self._ensure_prefetch_service()
        return service.metrics.snapshot() if (service is not None and hasattr(service, "metrics")) else {}

    def _cache_key(self, query: str) -> str:
        """Hash key for the prefetch fact-block cache (input: the enhanced query).

        §3.5 (EM-402): the scope is part of the key. One session can carry
        several authors (group chats), and a cache keyed on the query alone
        hands one author's block to the next — a user-private memory leaking
        across authors through the cache. ``scope_key`` guarantees one key ⇒
        one readable set, so a hit is always safe.
        """
        import hashlib
        material = self._state.scope.scope_key + "\x1f" + query
        return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]

    def _check_cache(self, query: str) -> Optional[Tuple[str, int]]:
        """Return ``(fact_block, injected_count)`` for *query*, else None.

        The count rides along with the block so a cache hit can still report
        what the last prefetch injected (§4.1's ``recall_status``) without
        re-running the pipeline.
        """
        with self._prefetch_lock:
            if self._prefetch_cache is None:
                return None

            # Check TTL
            ttl = self._config.get("cache_ttl_seconds", 300)
            if self._get_timestamp() - self._cache_timestamp > ttl:
                self._prefetch_cache = None
                self._prefetch_cache_count = 0
                self._cache_query_key = ""
                return None

            # Check if the enhanced query matches the cached key
            if self._cache_query_key == self._cache_key(query):
                return self._prefetch_cache, self._prefetch_cache_count
            return None

    def _store_cache(self, query: str, fact_block: str, injected_count: int) -> None:
        """Cache the fact block (and its injected count) under the enhanced-query hash."""
        with self._prefetch_lock:
            self._prefetch_cache = fact_block
            self._prefetch_cache_count = int(injected_count)
            self._cache_query_key = self._cache_key(query)
            self._cache_timestamp = self._get_timestamp()
            self._last_conversation_hash = self._conversation_fingerprint()

    def _invalidate_prefetch(self) -> None:
        """Drop cached prefetch state after a successful write.

        The v2 fact-block cache is cleared outright; the v3 ``PrefetchService``
        is told about the write (``note_write`` bumps its write generation),
        which changes its cache key without discarding candidate pools. A
        forget followed by the same query must not serve the forgotten fact.
        """
        with self._prefetch_lock:
            self._prefetch_cache = None
            self._prefetch_cache_count = 0
            self._cache_query_key = ""
            self._cache_timestamp = 0.0
        service = self._prefetch_service
        if service is not None:
            try:
                service.note_write()
            except Exception:
                logger.debug("EntropicMem prefetch invalidation failed", exc_info=True)

    def _conversation_fingerprint(self) -> str:
        """Hash of the recent conversation (what the cache snapshot is compared against)."""
        import hashlib

        from textutil import message_text

        recent_content = " ".join(
            message_text(msg)[:100]
            for msg in self._conversation_history[-4:]
        )
        return hashlib.sha256(recent_content.encode()).hexdigest()[:16]

    def _conversation_changed(self) -> bool:
        """Detect if conversation has changed significantly.

        Pure predicate — no state mutation, so repeated calls agree (the
        snapshot it compares against is written at cache-store time).
        """
        if not self._conversation_history:
            return False
        return self._conversation_fingerprint() != self._last_conversation_hash

    def _build_context_query(self, query: str) -> str:
        """Build enhanced query using conversation context.

        EM-107(a): ``context_query_mode`` defaults to ``current`` (the query
        alone — concatenating prior user turns poisoned retrieval with stale
        terms, F-006); ``concat`` keeps the old multi-turn behaviour.
        """
        from textutil import message_text

        if self._config.get("context_query_mode", "current") == "current":
            return query
        if not self._conversation_history:
            return query

        # Extract recent user messages
        max_turns = self._config.get("context_window_turns", 3)
        recent_user_msgs = [
            message_text(msg)[:200]
            for msg in self._conversation_history[-(max_turns * 2):]
            if msg.get("role") == "user"
        ]

        # Combine with current query
        context_parts = [query] + recent_user_msgs

        # Remove duplicates while preserving order
        seen = set()
        unique_parts = []
        for part in context_parts:
            if part not in seen:
                seen.add(part)
                unique_parts.append(part)

        # Truncate to max length
        max_len = self._config.get("max_context_query_length", 1000)
        combined = " ".join(unique_parts)[:max_len]

        return combined

    def _get_candidates(self, engine, query: str) -> list:
        """Get candidate facts with relevance scoring, domain filtering, and temporal decay."""
        min_relevance = self._config.get("min_relevance_score", 0.35)
        max_results = self._config.get("max_prefetch_results", 5)
        enabled_domains = self._config.get("enabled_domains", [])

        # Get more candidates than needed for filtering
        candidates = engine.recall_with_relevance(
            query,
            top_k=max_results * 2,
            min_relevance=min_relevance,
            decay_enabled=self._config.get("decay_enabled", True),
            decay_half_life_days=self._config.get("decay_half_life_days", 90),
            decay_floor=self._config.get("decay_floor", 0.5),
            evergreen_domains=self._config.get("evergreen_domains") or ["People"],
            reinforcement_boost=self._config.get("reinforcement_boost", 0.1),
            auto_reinforce=self._config.get("reinforce_on_recall", False),
        )

        # Apply domain filtering if configured
        if enabled_domains:
            candidates = [f for f in candidates if f.domain in enabled_domains]

        # Security: drop untrusted / test sources from injection
        denied = set(self._config.get("prefetch_denied_sources") or [])
        if denied:
            candidates = [f for f in candidates if getattr(f, "source", "") not in denied]

        return candidates[:max_results]

    def _apply_deduplication(self, facts: list) -> list:
        """Remove recently injected facts (thread-safe)."""
        dedup_window = self._config.get("dedup_window", 5)

        with self._prefetch_lock:
            fresh = [
                f for f in facts
                if f.id not in self._recently_injected
                or self._turn_counter - self._recently_injected[f.id] > dedup_window
            ]

            # If all facts are duplicates, allow repeats but with penalty
            if not fresh and facts:
                # Sort by recency (prefer facts not seen recently)
                facts.sort(
                    key=lambda f: self._recently_injected.get(f.id, 0)
                )
                return facts[:2]  # Allow max 2 repeats

        return fresh

    def _apply_progressive_disclosure(self, facts: list) -> list:
        """Apply tiered relevance filtering.

        EM-107(b): default OFF — the max-2 tier fired whenever any score was
        'high' (>= 0.7), collapsing full high-relevance sets to 2 (F-007/R7).
        """
        if not facts:
            return []
        if not self._config.get("progressive_disclosure", False):
            return list(facts)

        high_threshold = self._config.get("high_relevance_threshold", 0.7)
        medium_threshold = self._config.get("medium_relevance_threshold", 0.4)

        # Tier 1: High relevance (max 2)
        high_relevance = [f for f in facts if f.relevance_score >= high_threshold]
        if high_relevance:
            return high_relevance[:2]

        # Tier 2: Medium relevance (max 3)
        medium_relevance = [f for f in facts if f.relevance_score >= medium_threshold]
        if medium_relevance:
            return medium_relevance[:3]

        # Tier 3: Low relevance (max 5)
        return facts[:5]

    def _apply_token_budget(self, facts: list) -> list:
        """Apply token budget constraint.

        EM-107(c): pack in combined-score order (was importance-first) and
        never truncate mid-fact — a fact that does not fit is skipped whole
        and packing continues with the smaller ones.
        """
        budget = self._config.get("prefetch_token_budget", 1500)

        selected = []
        char_count = 0

        # Pack by combined relevance score (relevance_score holds combined)
        sorted_facts = sorted(facts, key=lambda f: f.relevance_score, reverse=True)

        for fact in sorted_facts:
            fact_chars = len(fact.content)

            if char_count + fact_chars <= budget:
                selected.append(fact)
                char_count += fact_chars

        return selected

    def _track_injected(self, facts: list) -> None:
        """Track injected facts for deduplication (thread-safe)."""
        with self._prefetch_lock:
            for fact in facts:
                self._recently_injected[fact.id] = self._turn_counter

            # Cleanup old entries
            dedup_window = self._config.get("dedup_window", 5)
            cutoff = self._turn_counter - dedup_window
            self._recently_injected = {
                fid: turn for fid, turn in self._recently_injected.items()
                if turn > cutoff
            }

    def _format_block(self, facts: list) -> str:
        """Format facts into injection block.

        Every fact body is redacted (policy) and injection-screened before it
        reaches the system prompt: flagged content is kept (flag, never drop)
        but prefixed with the unmissable INJECTION_WARNING marker.
        """
        if not facts:
            return ""

        lines = ["## EntropicMem recall"]
        for fact in facts:
            # Include relevance score in output for debugging
            score_str = f" [score:{fact.relevance_score:.2f}]" if fact.relevance_score > 0 else ""
            body = fact.content
            try:
                from em_internal.policy import redact_for_prefetch
                body = redact_for_prefetch(body, getattr(fact, "sensitivity", "internal") or "internal")
            except Exception:
                pass
            body, _ = _screen_for_injection(body)
            # EM-107(d)/(e): no second truncation here (budget already caps
            # the block and cutting at 300 ended bullets mid-word) and each
            # line carries its provenance: (domain · YYYY-MM-DD).
            date_str = (fact.created_at or fact.updated_at or "")[:10] or "unknown"
            prov = f" ({fact.domain} · {date_str})"
            lines.append(f"- [{fact.id}] {body}{prov}{score_str}")

        return "\n".join(lines)

    def _get_timestamp(self) -> float:
        """Get current timestamp."""
        return time.time()

    def _ensure_prefetch_service(self):
        """Lazily build the v3 ``PrefetchService`` (None on v2 stores).

        The connection is kept alive for the service's lifetime so
        ``PRAGMA data_version`` stays meaningful across calls.
        """
        if self._prefetch_service is not None:
            return self._prefetch_service
        if not (self._scripts_dir and self._memory_db and self._v3_store()):
            return None
        self._host.ensure_scripts_on_path(self._scripts_dir)
        from em.provider.prefetch_service import PrefetchService
        from em.store.db import Store, open_db

        store = Store(str(self._memory_db))
        self._prefetch_store = store

        # The service owns its read connections (one on the calling thread, one
        # on its generator worker) and closes them itself; open them outside the
        # Store registry so a worker that outlives the 2 s join timeout can never
        # have its sqlite3 connection closed concurrently by Store.close() — the
        # concurrency crashed CPython 3.10 once v3 retrieval became default-on.
        def connect_service_reader():
            return open_db(str(self._memory_db), check_same_thread=False)

        # EM-407: the §4.2 parameters come from the typed config (the legacy
        # ``prefetch_token_budget`` folded its character count into tokens, and
        # ``prefetch_max_latency_ms`` maps straight across); the gate/ranking
        # seams ride along so the service's ``retrieve`` calls carry them too.
        query_embedder = self._query_embedder()
        service = PrefetchService(
            connect=connect_service_reader,
            spawn_thread=self._spawn,
            token_budget=int(self._typed_config.prefetch.token_budget),
            max_latency_ms=float(self._typed_config.prefetch.max_latency_ms),
            dedup_turns=int(self._config.get(
                "prefetch_dedup_turns", self._typed_config.prefetch.dedup_turns
            )),
            constraint_repeat_turns=int(self._config.get(
                "prefetch_constraint_repeat_turns",
                self._typed_config.prefetch.constraint_repeat_turns,
            )),
            gate_config=self._gate_config,
            rank_weights=self._rank_weights,
            is_trivial=None,
            # EM-412: the async precompute half embeds the query on the
            # service's worker thread (never the prefetch thread); ``None``
            # with the flag off keeps this path byte-identical.
            embed_query=query_embedder,
            embedding_model=(query_embedder.model if query_embedder is not None else None),
        )
        self._prefetch_service = service
        return service

    def _query_embedder(self):
        """EM-412's shared, fail-soft query-embedding seam, or ``None``.

        Built lazily — one ``QueryEmbedder`` per provider (per session, so
        the paid-usage count is one number) — and only when
        ``embeddings.enabled`` is on and the store is v3. Construction needs
        no backend: a box without one still gets the seam, whose
        ``embed_query`` returns ``None`` and every site then serves lexical.
        """
        if self._query_embedding is not None:
            return self._query_embedding
        try:
            if not (self._scripts_dir and self._memory_db):
                return None
            embeddings = getattr(self._typed_config, "embeddings", None)
            if embeddings is None or not bool(embeddings.enabled):
                return None
            if not self._v3_store():
                return None
            from em.embeddings.query import QueryEmbedder
            from em.embeddings.service import EmbeddingService

            service = EmbeddingService(
                str(self._memory_db),
                preference=(embeddings.backend or "auto"),
                model=(embeddings.model or None),
            )
            self._query_embedding = QueryEmbedder(
                service, session_id=self._session_id or ""
            )
            return self._query_embedding
        except Exception as exc:  # noqa: BLE001 - a missing extra never breaks a session
            logger.debug("EntropicMem: query embedding setup failed: %s", exc)
            return None
