"""The shared job registry builder (EM-410).

One place decides which handlers a fresh worker carries, so the CLI's
``entropicmem worker run`` and the provider's in-process worker cannot drift.
Stdlib-only (plan §3.2): the handler factories come from this repository, not
from the host.

The formation types (``extract_session`` / ``extract_window``) are EM-502's:
registered here together with ``em.jobs.BUILT_FORMATION_HANDLERS``, which is
what lets the provider enqueue them — a worker must not claim work nothing can
run, and the two lists must agree.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional

from .worker import HandlerRegistry

#: The job types this build carries a handler for.
KNOWN_JOB_TYPES = (
    "backup",
    "link",
    "embed",
    "embed_backfill",
    "prune",
    "maintenance",
    "project_vault",
    "reindex_vault",
    "retract_turns",
    "extract_window",
    "extract_session",
    "reconcile",
)


def _embedding_service_kwargs(embeddings: Any) -> dict:
    """Translate the typed ``embeddings`` config into ``EmbeddingService`` args.

    Missing or disabled config selects the ``none`` backend: a worker never
    embeds (and never downloads a model or calls a remote endpoint) without
    consent. When enabled, the configured backend and model are passed through
    so the stored vectors carry the same model name queries use.
    """
    if embeddings is None:
        return {"preference": "none"}
    if isinstance(embeddings, dict):
        enabled = bool(embeddings.get("enabled", False))
        backend = embeddings.get("backend") or "auto"
        model = embeddings.get("model") or None
    else:
        enabled = bool(getattr(embeddings, "enabled", False))
        backend = getattr(embeddings, "backend", "auto") or "auto"
        model = getattr(embeddings, "model", None) or None
    if not enabled:
        return {"preference": "none"}
    return {"preference": backend, "model": model}


def build_registry(
    db_path: "str | Path",
    *,
    types: Optional[Iterable[str]] = None,
    embeddings: Any = None,
) -> HandlerRegistry:
    """A ``HandlerRegistry`` for *db_path*, restricted to *types* when given.

    Selecting ``embed`` or ``embed_backfill`` builds one ``EmbeddingService``
    for the pair. Construction is configuration-reading only — the backend
    warms lazily inside the handler, so a request thread never pays for it
    (§4.1: the model load belongs to the worker thread). Without enabled
    embedding config the service is the no-op ``none`` backend.
    """
    selected = list(types) if types is not None else list(KNOWN_JOB_TYPES)
    registry = HandlerRegistry()
    if "backup" in selected:
        from ..store.backup import BackupManager, make_backup_handler

        registry.register("backup", make_backup_handler(BackupManager(db_path)))
    if "link" in selected:
        from ..formation.entity_linker import make_link_handler

        registry.register("link", make_link_handler())
    if "retract_turns" in selected:
        from ..store.retract import make_retract_handler

        registry.register("retract_turns", make_retract_handler())
    if "extract_window" in selected or "extract_session" in selected:
        from ..formation.extract_jobs import (
            make_extract_session_handler,
            make_extract_window_handler,
        )

        if "extract_window" in selected:
            registry.register("extract_window", make_extract_window_handler())
        if "extract_session" in selected:
            registry.register("extract_session", make_extract_session_handler())
    if "reconcile" in selected:
        from ..formation.extract_jobs import make_reconcile_handler

        registry.register("reconcile", make_reconcile_handler())
    if "prune" in selected:
        from ..embeddings.prune import make_prune_handler

        registry.register("prune", make_prune_handler(db_path))
    if "maintenance" in selected:
        from .maintenance import make_maintenance_handler

        registry.register("maintenance", make_maintenance_handler(db_path))
    if "project_vault" in selected:
        from ..vault.schedule import make_project_vault_handler

        # No fallback root: the payload carries it, and the provider sets it
        # from `paths.vault_path` when it enqueues. A payload with no root is a
        # bug upstream, and the handler says so loudly rather than guessing.
        registry.register("project_vault", make_project_vault_handler())
    if "reindex_vault" in selected:
        from ..vault.schedule import make_reindex_vault_handler

        # EM-603: the handler takes both paths from its payload (the projection
        # enqueues it with the configured index db), so no path is guessed here.
        registry.register("reindex_vault", make_reindex_vault_handler())
    if "embed" in selected or "embed_backfill" in selected:
        from ..embeddings.jobs import make_embed_backfill_handler, make_embed_handler
        from ..embeddings.service import EmbeddingService

        service = EmbeddingService(
            str(db_path), **_embedding_service_kwargs(embeddings)
        )
        if "embed" in selected:
            registry.register("embed", make_embed_handler(service))
        if "embed_backfill" in selected:
            registry.register("embed_backfill", make_embed_backfill_handler(service))
    return registry


__all__ = ["KNOWN_JOB_TYPES", "build_registry"]
