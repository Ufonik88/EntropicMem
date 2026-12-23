"""Shared provider host seam, defaults and config-nesting helper (split out of provider.py)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


class ProviderHost(ABC):
    """The host-facing seam the provider is given.

    An ABC rather than a Protocol: the plugin package subclasses it, so a method
    the shell forgets to implement fails at class creation rather than at the
    first turn. The plugin package implements it over ``_backend``/``_shadow``/
    the host; see ``plugins/entropicmem/__init__.py``.
    """

    @abstractmethod
    def hermes_home_from_kwargs(self, kwargs: dict) -> Path: ...

    @abstractmethod
    def load_plugin_config(self, hermes_home: Path) -> dict: ...

    @abstractmethod
    def resolve_paths(self, hermes_home: Path, config: dict) -> Tuple[Path, Path, Path]: ...

    @abstractmethod
    def resolve_scripts_dir(self, hermes_home: Path) -> Optional[Path]: ...

    @abstractmethod
    def ensure_scripts_on_path(self, scripts_dir: Path) -> None: ...

    @property
    @abstractmethod
    def spawn_context_thread(self) -> Optional[Callable[..., Any]]:
        """The host's contextvars-bound thread factory, or ``None`` when absent."""

    @abstractmethod
    def recall_status(self, label: str, count: int) -> Any:
        """A host ``RecallStatus`` (the provider does not import the host)."""

    @abstractmethod
    def tool_error(self, message: str) -> str:
        """The host's bounded tool-error body, the way §4.4 returns errors."""

    @abstractmethod
    def shadow_path(self) -> Optional[Path]: ...

    @abstractmethod
    def shadow_injected_ids(self, block: str) -> List[str]: ...

    @abstractmethod
    def run_shadow(self, live_db: str, *, profile: str, query: str, v2_ids: List[str]) -> Any: ...

SMART_CONTEXT_DEFAULTS = {
    # Relevance filtering
    "min_relevance_score": 0.35,
    "max_prefetch_results": 5,

    # Token budget (max characters per prefetch turn)
    "prefetch_token_budget": 1500,

    # Deduplication (don't repeat facts within N turns)
    "dedup_window": 5,

    # Domain filtering (empty = all domains)
    "enabled_domains": [],

    # Decay & access tracking (EM-106): decay never erases durable memory
    "decay_enabled": True,
    "decay_half_life_days": 90,
    "decay_floor": 0.5,
    "evergreen_domains": ["People"],
    "touch_on_inject": True,

    # Progressive disclosure thresholds
    "high_relevance_threshold": 0.7,
    "medium_relevance_threshold": 0.4,

    # Conversation context awareness
    "context_window_turns": 3,
    "max_context_query_length": 1000,
    # EM-107: 'current' (query only) or 'concat' (prior user turns, old F-006)
    "context_query_mode": "current",
    # EM-107: tiered disclosure off by default (old max-2 cap, F-007/R7)
    "progressive_disclosure": False,

    # Cache behavior
    "cache_conversation_context": True,
    "cache_ttl_seconds": 300,

    # Vector embeddings (sentence-transformers): opt-in. Enabling them lets the
    # first use download a model from Hugging Face (network egress).
    "embeddings_enabled": False,

    # Security defaults (Phase 1 hardening)
    "auto_extract_enabled": False,
    "core_memory_writable": False,
    "reinforce_on_recall": False,
    # EM-108: agent-triggered real consolidation needs operator opt-in
    "allow_agent_consolidate": False,
    # EM-116: core memory goes to the system prompt, not per-turn prefetch
    "core_inject_mode": "system_prompt",
    # EM-118: interim gateway privacy guard (owner/guest separation)
    "owner_user_ids": [],
    "guest_hidden_domains": ["People", "Finance"],
    # EM-110: mirror built-in writes (background_review opt-in)
    "mirror": {"background_review": False},
    # EM-115: region-specific PII locale packs (opt-in, default generic only)
    "locale_packs": [],

    # P1 Slice 2: lifecycle hooks (A1/A2/A5/C1)
    "session_end_capture": True,
    "turn_cadence_flush_turns": 40,
    "turn_cadence_min_interval_sec": 1800,
    "session_extract_pending": True,

    "prefetch_denied_sources": [
        "auto_extracted",
        "test",
    ],
}

def _nest_into(target: Dict[str, Any], dotted: str, value: Any) -> None:
    """Set ``a.b.c`` inside ``target``, creating sections on the way (save_config)."""
    parts = [part for part in dotted.split(".") if part]
    if not parts:
        return
    node = target
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value
