"""The daily ``maintenance`` job — retention, job pruning and backup scheduling.

One job type owns the housekeeping that previously had implementations and
tests but no caller in product code:

* transcript-chunk retention (``privacy.transcript_retention_days``),
* finished-job pruning (``JobQueue.prune``),
* expiry of pending candidates past ``pending_expires_at`` or
  ``formation.pending_ttl_days``,
* queueing the day's scheduled backup.

Each step runs in its own short transaction (invariant 2), so a slow step
never holds the writer while the next one waits. The payload carries the config
values because the worker has no provider config of its own.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from ..clock import to_iso, utc_now
from ..store.backup import enqueue_daily_backup
from ..store.episodes import EpisodeStore
from ..store.jobs import JobQueue
from ..store.memories import MemoryStore

__all__ = ["MAINTENANCE_JOB_TYPE", "make_maintenance_handler"]

MAINTENANCE_JOB_TYPE = "maintenance"


def _int(payload: dict, key: str, default: int) -> int:
    try:
        return max(0, int(payload.get(key, default)))
    except (TypeError, ValueError):
        return default


def make_maintenance_handler(db_path: "str | Path") -> Callable:
    """Handler factory for the ``maintenance`` job type."""

    def handle(job, ctx) -> None:
        payload = job.payload or {}
        now = utc_now()
        now_iso = to_iso(now)
        retention = _int(payload, "transcript_retention_days", 30)
        ttl = _int(payload, "pending_ttl_days", 30)

        with ctx.store.transaction() as conn:
            EpisodeStore(conn).prune_chunks(retention, now=now_iso)
        if not ctx.heartbeat():
            return
        with ctx.store.transaction() as conn:
            JobQueue(conn).prune()
        if not ctx.heartbeat():
            return
        with ctx.store.transaction() as conn:
            MemoryStore(conn).expire_pending(
                ttl_days=ttl, actor="maintenance", now=now_iso
            )
        if not ctx.heartbeat():
            return
        with ctx.store.transaction() as conn:
            enqueue_daily_backup(JobQueue(conn), now=now)

    return handle
