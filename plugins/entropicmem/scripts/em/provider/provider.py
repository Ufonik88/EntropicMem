"""The EntropicMem provider implementation and the §4.1 hook surface (S4).

3.1.0 split the implementation by responsibility while keeping this module the
home of :class:`EntropicMemProvider` and the §4.1 surface table:

* :mod:`em.provider.base` — ``ProviderHost``, the defaults and config nesting;
* :mod:`em.provider.config_mixin` — typed config loading, schema, save and identity;
* :mod:`em.provider.prefetch_mixin` — prefetch, context, scopes, caching and the service seams;
* :mod:`em.provider.lifecycle_mixin` — hooks, writes/extraction, windows, locks, jobs and engine selection;
* :mod:`em.provider.tools` — the nine-tool surface (EM-404).

The class composes those mixins plus ``ToolHandlers``; the engine-open seam,
``_spawn`` and the hook surface table stay here.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..config import Config
from .base import SMART_CONTEXT_DEFAULTS, ProviderHost, _nest_into  # noqa: F401
from .config_mixin import ConfigMixin
from .hooks import HOOK_BUDGETS, fail_soft
from .identity import ConfigSignatureCache
from .lifecycle_mixin import LifecycleMixin
from .prefetch_mixin import PrefetchMixin
from .state import ProviderState
from .tools import ToolHandlers, _screen_for_injection  # noqa: F401

logger = logging.getLogger("em.provider.provider")


class EntropicMemProvider(ToolHandlers, ConfigMixin, PrefetchMixin, LifecycleMixin):
    """The provider implementation, composed from the responsibility mixins.

    ``ProviderHost`` is the injected host seam; ``ConfigMixin`` loads the typed
    config and answers schema/save/identity; ``PrefetchMixin`` owns context,
    prefetch/caching and the prefetch service; ``LifecycleMixin`` owns hooks,
    writes/extraction, windows, locks, jobs and store selection; ``ToolHandlers``
    is the nine-tool surface (EM-404). This module keeps the constructor, the
    session properties, the ``_spawn`` seam, ``_open_engine`` and the hook
    surface table.
    """

    pre_compress_checkpoint_api_version = 2
    _FLAT_TWINS = {
        "scope.owner_user_ids": "owner_user_ids",
        "scope.guest_hidden_domains": "guest_hidden_domains",
        "scope.mode": "scope_mode",
        "core.inject_mode": "core_inject_mode",
        "prefetch.enabled": "prefetch_enabled",
        "prefetch.dedup_turns": "prefetch_dedup_turns",
        "prefetch.constraint_repeat_turns": "prefetch_constraint_repeat_turns",
        "privacy.pii_locales": "locale_packs",
        "sync.publish_scope": "publish_scope",
    }

    def __init__(self, config: Optional[dict] = None, *, host: "ProviderHost"):
        self._host = host
        self._explicit_config = dict(config or {})
        self._config = {**SMART_CONTEXT_DEFAULTS, **self._explicit_config}
        # EM-407: the typed config (Appendix A) is loaded by initialize() from
        # §3.8's read order; until then the defaults stand, and the call sites
        # see None — which is the pipeline's own default, not "unconfigured".
        self._typed_config: Config = Config()
        self._config_errors: Tuple[Any, ...] = ()
        self._gate_config: Any = None
        self._rank_weights: Any = None
        #: EM-703: the injection trust pair (extracted, direct); built by
        #: ``_load_typed_config``, ``None`` until then / on typed-load failure.
        self._injection_policy: Any = None
        self._scripts_dir: Optional[Path] = None
        self._hermes_home: Optional[Path] = None
        self._profile_id: Optional[str] = None
        self._vault_path: Optional[Path] = None
        self._index_db: Optional[Path] = None
        self._memory_db: Optional[Path] = None
        # EM-401: the session-scoped fields the §4.1 hooks read and write live
        # in one holder (see em/provider/state.py). ``_session_id``,
        # ``_agent_context`` and ``_core_baseline`` below are properties over
        # it, so no call site changed and no second copy can drift.
        self._state = ProviderState()
        # §3.5's identity probe (EM-402): one mtime-keyed cache per provider,
        # because the host calls identity_signature() on every inbound message.
        self._identity = ConfigSignatureCache()
        self._prefetch_lock = threading.Lock()
        self._prefetch_cache: Optional[str] = None
        self._prefetch_cache_count: int = 0
        self._cache_query_key: str = ""
        self._prefetch_service = None
        self._prefetch_store = None
        self._prefetch_service_kind: Optional[bool] = None
        # EM-412: the provider's one query-embedding seam (built lazily when
        # ``embeddings.enabled`` is on and the store is v3; ``None`` otherwise).
        self._query_embedding = None
        # EM-410: the background job worker (started by initialize on v3
        # stores — primary, or cron when ``jobs.run_in_cron``) and the event
        # it holds off on while a prefetch is in flight.
        self._prefetch_in_flight = threading.Event()
        self._jobs_started = False
        self._jobs_store = None
        self._jobs_stop = threading.Event()
        self._jobs_done = threading.Event()
        self._jobs_timer: Optional[threading.Timer] = None
        self._last_query: str = ""
        self._conversation_history: List[Dict[str, Any]] = []

        # Smart context tracking
        self._recently_injected: Dict[str, int] = {}  # fact_id -> turn_count
        self._turn_counter: int = 0
        self._cache_timestamp: float = 0.0
        self._last_conversation_hash: str = ""
        self._extract_lock = threading.Lock()
        # 3.0.6 (7.2/7.3): a real-session liveness lock (held initialize ->
        # shutdown) and the encrypted-store fail-soft flag.
        self._live_lock = None
        self._live_lock_path: Optional[Path] = None
        self._store_encrypted = False
        self._encrypted_warned = False

        # P1 Slice 2: session digest state (A1/A5)
        self._session_turns: List[Dict[str, Any]] = []
        self._last_cadence_flush: float = 0.0

    @property
    def _session_id(self) -> str:
        return self._state.session_id

    @_session_id.setter
    def _session_id(self, value: str) -> None:
        self._state.session_id = value or ""

    @property
    def _agent_context(self) -> str:
        return self._state.agent_context

    @_agent_context.setter
    def _agent_context(self, value: str) -> None:
        self._state.agent_context = str(value or "primary")

    @property
    def _core_baseline(self) -> Optional[str]:
        if self._is_guest():
            return self._state.core_baseline_guest
        return self._state.core_baseline

    @_core_baseline.setter
    def _core_baseline(self, value: Optional[str]) -> None:
        # Keep None as "no baseline yet"; an empty string would look like a
        # recorded baseline and make the first prefetch emit a delta.
        normalised = None if value is None else str(value)
        if self._is_guest():
            self._state.core_baseline_guest = normalised
        else:
            self._state.core_baseline = normalised

    @property
    def _gateway_user_id(self) -> Optional[str]:
        """The current §3.5 user bucket (the per-turn author when one is known,
        else the gateway ``user_id``).

        A property over the session's :class:`~em.policy.scopes.ScopeContext`
        since EM-402 — there is one identity, and it is the scope. ``None`` only
        while nothing has been resolved, which is how callers read it as "no
        gateway identity".
        """
        return self._state.scope.user or None

    @_gateway_user_id.setter
    def _gateway_user_id(self, value: Any) -> None:
        """Re-bucket the scope to *value*, against the configured owner list."""
        self._state.scope = self._state.scope.with_user(
            value, owner_user_ids=self._config.get("owner_user_ids") or ()
        )

    @property
    def name(self) -> str:
        return "entropicmem"

    def _writes_allowed(self) -> bool:
        """True only for the primary agent context.

        MemoryProvider contract (``initialize()`` kwargs): 'subagent' | 'cron' |
        'flush' turns must skip writes so they cannot pollute durable memory.
        """
        return self._state.writes_allowed()

    @fail_soft(fallback=lambda *a, **k: False)
    def is_available(self) -> bool:
        try:
            # Stored profile home (initialize) first, then HERMES_HOME env,
            # then ~/.hermes — never a hardcoded home.
            hh = self._hermes_home or self._host.hermes_home_from_kwargs({})
            scripts = self._host.resolve_scripts_dir(hh)
            return scripts is not None
        except Exception:
            return False

    def _is_guest(self) -> bool:
        """EM-118: the current bucket is not the owner context.

        Since EM-402 this is the scope's own flag
        (:attr:`~em.policy.scopes.ScopeContext.is_guest`), so a per-turn author
        in a group chat is judged by the same rule as the gateway user: a guest
        is one whose id is not in a non-empty ``owner_user_ids``. No owner list
        means no guests — v2's single-pool behaviour.
        """
        return self._state.scope.is_guest

    def _spawn(self, target: Callable[..., Any], name: str) -> Optional[threading.Thread]:
        """Start *target* on a background thread, keeping the caller's context.

        Prefers the host primitive ``agent.memory_provider.spawn_context_thread``
        (contextvars-bound worker, EM-103/H3) so profile/secret scope crosses
        into the thread; falls back to a plain named daemon thread when the host
        is absent or the primitive is incompatible (TypeError/ImportError/
        AttributeError).

        Returns the started thread so a caller that owns a worker (the prefetch
        service's generator runner and precompute worker) can join it before a
        store it reads from is closed. A worker left running across Store.close
        can close the same SQLite connection concurrently (a crash on CPython
        3.10); returning the handle keeps shutdown deterministic.
        """
        spawn_context_thread = self._host.spawn_context_thread
        if spawn_context_thread is not None:
            try:
                thread = spawn_context_thread(target, name=name, daemon=True)
                thread.start()
                return thread
            except (TypeError, ImportError, AttributeError):
                pass
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        return thread

    def _error(self, msg: str) -> str:
        """A tool error body, through the host's formatter when it is available."""
        return self._host.tool_error(msg)

    def _open_engine(self, *, scope: Any = None):
        """Open the engine this store's schema calls for, under a §3.5 scope.

        A v2 store gets the v2 ``MemoryEngine``, a v3 store gets the facade —
        decided by the store's own ``user_version``, read read-only *before* any
        engine is constructed, so opening a v2 store cannot migrate it. That
        ordering is deliberate: ``V3Engine.__init__`` runs ``migrate()``, and the
        v2-to-v3 cutover is the owner's act, not a side effect of startup. See
        ``em.facade.select``.

        The gateway identity is threaded here too, which is the half of the §3.5
        owner-only rule the facade's read chunk left for the wiring: a guest gets
        ``is_owner=False``, and the default config (no ``owner_user_ids``) has no
        guests at all, so it stays the owner context exactly as v2 did.

        EM-402: every call resolves through the session's ScopeContext. The
        default scope is the **read** scope (``to_scope()`` — the current turn's
        bucket); content-write paths pass ``write_scope()`` instead (a bot
        author's writes are profile-wide). This one seam is what "all reads and
        writes in provider/tools go through the scope" means in code.
        """
        if not self._scripts_dir:
            raise RuntimeError("EntropicMem not initialized")
        if self._store_is_encrypted():
            from em_internal.security import ENCRYPTED_STORE_ERROR

            raise RuntimeError(ENCRYPTED_STORE_ERROR)
        self._host.ensure_scripts_on_path(self._scripts_dir)
        from em.facade.select import open_engine

        # EM-412: the flag-on recall embeds its query; ``None`` with the flag
        # off (or on a v2 store) leaves the call exactly as before.
        embedder = self._query_embedder()
        return open_engine(
            self._memory_db,
            # Not `or "default"`: `MemoryEngine.profile_id()` resolves
            # explicit > hermes_home basename > 'default', so inventing an
            # explicit value here would stamp every v2 write with "default"
            # instead of the profile slug the store has always carried. The
            # facade coerces None to "default" for its own scope.
            profile_id=self._profile_id,
            hermes_home=self._hermes_home,
            pii_locales=self._config.get("locale_packs") or [],
            scope=scope if scope is not None else self._state.scope.to_scope(),
            # EM-407: §3.6's configured scalars; the facade passes them into
            # every flagged recall's ``retrieve`` call.
            gate_config=self._gate_config,
            rank_weights=self._rank_weights,
            embed_query=embedder,
            embedding_model=(embedder.model if embedder is not None else ""),
            # EM-703: the injection trust pair every v3 write consults; a v2
            # store ignores it.
            injection_policy=self._injection_policy,
            publish_scope=self._config.get("publish_scope"),
            # 3.1.0: a brand-new Hermes install is created as a v3 store; an
            # existing v2 store is still served as-is and never migrated here.
            create_v3=True,
        )

    def _memory_engine(self):
        """Shared helper: ensure scripts on path and open an engine context.

        Returns (engine, None) on success, or (None, error_json) on failure.
        The caller must check the second element before using engine.

        Usage:
            engine, error = self._memory_engine()
            if error:
                return error
            with engine:
                ...
        """
        if not self._memory_db or not self._scripts_dir:
            return None, self._error("EntropicMem not initialized")
        try:
            engine = self._open_engine()
        except Exception as exc:  # noqa: BLE001 - a store we cannot serve is a tool error
            logger.debug("EntropicMem failed to open the store", exc_info=True)
            return None, self._error(
                f"EntropicMem failed to open the store ({type(exc).__name__})"
            )
        return engine, None


AGENT = "agent"
PREFETCH_THREAD = "prefetch thread (8 s join)"
MEM_SYNC = "mem-sync worker"
AGENT_OR_BG = "agent or bg worker"
CALLER = "caller (host drains 5 s)"
CLI = "CLI"
GATEWAY = "gateway (per inbound message)"

#: Statuses a row may carry.
IMPLEMENTED = "implemented"
DEFERRED = "deferred"


@dataclass(frozen=True)
class HookSpec:
    """One row of §4.1's hook table."""

    name: str
    thread: str
    #: §4.1's budget in milliseconds — the number ``fail_soft`` enforces.
    budget_ms: float
    status: str = IMPLEMENTED
    #: The card that lands a deferred hook, and why it is not here yet.
    deferred_to: str = ""
    defer_reason: str = ""
    #: ``provides_hooks`` in plugin.yaml must list it (the catalog review
    #: verifies the plugin against those lists — never rename or drop one
    #: outside a release that re-pins the entry).
    in_manifest: bool = False


def _spec(name: str, thread: str, *, in_manifest: bool = False, **kw) -> HookSpec:
    return HookSpec(
        name=name,
        thread=thread,
        budget_ms=HOOK_BUDGETS[name],
        in_manifest=in_manifest,
        **kw,
    )


HOOK_SURFACE: Tuple[HookSpec, ...] = (
    _spec("name", AGENT),
    _spec("is_available", AGENT),
    _spec("unavailable_reason", AGENT),
    _spec("initialize", AGENT),
    _spec("system_prompt_block", AGENT),
    _spec("on_turn_start", AGENT, in_manifest=True),
    _spec("prefetch", PREFETCH_THREAD),
    _spec("recall_status", AGENT),
    _spec("queue_prefetch", MEM_SYNC),
    _spec("sync_turn", MEM_SYNC),
    _spec("get_tool_schemas", AGENT),
    _spec("handle_tool_call", AGENT),
    _spec("on_memory_write", AGENT, in_manifest=True),
    _spec("on_session_switch", AGENT_OR_BG, in_manifest=True),
    _spec("on_pre_compress", AGENT, in_manifest=True),
    _spec("on_delegation", AGENT, in_manifest=True),
    _spec("on_session_end", AGENT_OR_BG, in_manifest=True),
    _spec("backup_paths", CLI),
    _spec("shutdown", CALLER),
    _spec("get_config_schema", CLI),
    # §3.5 / EM-402: identity_signature is config-derived, cached by file mtime
    # and called on every inbound message (thread: gateway). It is implemented
    # on the provider and deliberately NOT in provides_hooks — the manifest
    # lists only the on_* hooks the catalog review verifies.
    _spec("identity_signature", GATEWAY),
    _spec("save_config", CLI),
    # MemoryProvider gained these four after the pin was taken (2026-10-09).
    # Deferred, not implemented: the plugin inherits the host's defaults, which
    # are the RIGHT behaviour here. EntropicMem declares
    # storage=STORAGE_FLAT_JSON, so the dashboard config panel never reads or
    # writes through the provider, and it keeps no per-profile state to create
    # or re-key. Landing them would change provides_hooks, which AGENTS.md
    # rule 10 gates to a release that also re-pins the catalog entry — EM-904.
    _spec("on_profile_created", CLI, status=DEFERRED, deferred_to="EM-904",
          defer_reason="host default is the correct no-op; the plugin keeps no per-profile state"),
    _spec("on_profile_renamed", CLI, status=DEFERRED, deferred_to="EM-904",
          defer_reason="host default is the correct no-op; nothing is keyed by profile name"),
    _spec("read_config_fields", CLI, status=DEFERRED, deferred_to="EM-904",
          defer_reason="storage=STORAGE_FLAT_JSON: the dashboard never reads through this provider"),
    _spec("write_config_fields", CLI, status=DEFERRED, deferred_to="EM-904",
          defer_reason="storage=STORAGE_FLAT_JSON: the dashboard never writes through this provider"),
)


def specs() -> Tuple[HookSpec, ...]:
    """Every row of the §4.1 surface."""
    return HOOK_SURFACE


def implemented() -> Tuple[str, ...]:
    """The hook names this provider must implement today."""
    return tuple(s.name for s in HOOK_SURFACE if s.status == IMPLEMENTED)


def deferred() -> Dict[str, HookSpec]:
    """``{hook name: spec}`` for hooks deliberately not yet implemented."""
    return {s.name: s for s in HOOK_SURFACE if s.status == DEFERRED}


def manifest_hooks() -> Tuple[str, ...]:
    """Hooks that must appear in plugin.yaml's ``provides_hooks``."""
    return tuple(s.name for s in HOOK_SURFACE if s.in_manifest)


def _provides(provider: object, name: str) -> bool:
    """Does *provider* expose *name* the way the host's contract expects?

    A property row (``name``) is provided when reading it yields a value; a
    method row when the attribute is callable.
    """
    if isinstance(getattr(type(provider), name, None), property):
        return getattr(provider, name, None) is not None
    return callable(getattr(provider, name, None))


def audit(provider: object) -> Tuple[str, ...]:
    """Problems with *provider* against the surface, as human-readable lines.

    Empty means the class implements every row marked ``implemented`` and omits
    every row marked ``deferred``. The contract test asserts this is empty; a
    runtime caller (a future ``doctor``) can use the same answer.
    """
    problems = []
    for spec in HOOK_SURFACE:
        has = _provides(provider, spec.name)
        if spec.status == IMPLEMENTED and not has:
            problems.append(f"{spec.name}: implemented per §4.1 but missing on the provider")
        if spec.status == DEFERRED and has:
            problems.append(
                f"{spec.name}: deferred to {spec.deferred_to} but implemented — "
                "flip the row in em.provider.provider"
            )
    return tuple(problems)
