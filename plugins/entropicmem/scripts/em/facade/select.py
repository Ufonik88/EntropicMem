"""Choose the engine that matches a store's schema (EM-211, Chunk 9).

The provider used to construct the v2 ``MemoryEngine`` unconditionally. This
module picks instead, from the store's own ``PRAGMA user_version``: a v2 store
gets ``MemoryEngine``, a v3 store gets the facade.

**The check is read-only, and it runs before any engine is constructed.** That
ordering is the whole point. ``V3Engine.__init__`` calls ``migrate()``, so
constructing it over a v2 store would perform the v2-to-v3 cutover as a side
effect of merely opening the store — and the cutover is the owner's deliberate
act, not something that happens because the provider started up. Selection must
therefore be decided first, from a peek that cannot write.

The version rule matches what ``migrate()`` already assumes:

* ``user_version == 0`` — a v2 store (the v2 engine never sets the pragma; all
  three committed v2 fixtures are 0), or a store that does not exist yet, which
  the v2 engine will create. Either way: ``MemoryEngine``.
* ``1 <= user_version <= LATEST`` — a v3 store. The facade's ``migrate()`` is
  then a no-op, because the store is already current.
* ``user_version > LATEST`` — newer than this build. Refused, as ``migrate()``
  refuses it, rather than half-served by an engine that does not know the schema.
* a versioned store that has no ``memories`` table is not one of ours. Refused,
  so we never run our migrations against a database from somewhere else.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from ..store.migrations import LATEST
from ..store.types import Scope

__all__ = [
    "StoreEncryptedError",
    "StoreVersionError",
    "open_engine",
    "store_encrypted",
    "store_kind",
]

V2 = "v2"
V3 = "v3"

#: Per-process memo of ``store_kind`` answers, keyed by the store file's
#: identity and write fingerprint (path, device, inode, mtime, size, and the
#: WAL's mtime/size when present). The provider opens the engine several times
#: per turn, and each open used to pay a fresh read-only connection plus a
#: ``sqlite_master`` scan to learn a fact only a deliberate migration changes.
#: Any change to the file (or its uncheckpointed WAL) misses; the dict is
#: capped so a long-lived process cannot grow it without bound.
_KIND_CACHE: Dict[Tuple[Any, ...], str] = {}
_KIND_CACHE_MAX = 16


def _kind_key(path: Path) -> Optional[Tuple[Any, ...]]:
    """The fingerprint a memoised kind is valid for, or None if it cannot be read."""
    try:
        st = path.stat()
        wal = path.with_name(path.name + "-wal")
        try:
            wst = wal.stat()
            wal_part: Any = (wst.st_mtime_ns, wst.st_size)
        except OSError:
            wal_part = None
        return (str(path.resolve()), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, wal_part)
    except OSError:
        return None


class StoreVersionError(RuntimeError):
    """The store cannot be served by this build — too new, or not ours."""


class StoreEncryptedError(StoreVersionError):
    """The store is encrypted at rest and must be decrypted before opening."""


def store_encrypted(db_path: Union[Path, str]) -> bool:
    """True when the store's directory carries the encryption marker.

    Checked before the file-exists test so an encrypted store whose plaintext
    ``memory.db`` is absent is refused rather than treated as a fresh store to
    create.
    """
    try:
        from em_internal.security import ENCRYPTED_MARKER
    except Exception:  # pragma: no cover - security module always ships
        ENCRYPTED_MARKER = ".encrypted"
    return (Path(db_path).parent / ENCRYPTED_MARKER).exists()


def _encrypted_error() -> str:
    try:
        from em_internal.security import ENCRYPTED_STORE_ERROR
    except Exception:  # pragma: no cover
        return "memory store is encrypted — run 'entropicmem security disable' to decrypt it first"
    return ENCRYPTED_STORE_ERROR


def store_kind(db_path: Union[Path, str]) -> str:
    """Return :data:`V2` or :data:`V3` for the store at ``db_path``.

    A path that does not exist yet is :data:`V2`: the v2 engine creates it, which
    is what happened before this module existed, so a fresh install is unchanged.
    Raises :class:`StoreEncryptedError` while the encryption marker exists, and
    :class:`StoreVersionError` for anything else this build must not open.
    """
    path = Path(db_path)
    if store_encrypted(path):
        raise StoreEncryptedError(_encrypted_error())
    if not path.is_file():
        return V2

    key = _kind_key(path)
    if key is not None:
        memo = _KIND_CACHE.get(key)
        if memo is not None:
            return memo

    version, tables = _peek(path)
    if version > LATEST:
        raise StoreVersionError(
            f"{path} has schema user_version={version}, newer than this build "
            f"(latest={LATEST}); refusing to open it"
        )
    if version == 0:
        kind = V2
    elif "memories" not in tables:
        raise StoreVersionError(
            f"{path} reports user_version={version} but has no v3 `memories` table; "
            "it is not an EntropicMem v3 store"
        )
    else:
        kind = V3
    if key is not None:
        if len(_KIND_CACHE) >= _KIND_CACHE_MAX:
            _KIND_CACHE.pop(next(iter(_KIND_CACHE)))
        _KIND_CACHE[key] = kind
    return kind


def _peek(path: Path) -> tuple[int, set[str]]:
    """Read the version and table names without opening the file for writing."""
    from ..store.db import open_db

    conn = None
    try:
        # Inside the try: open_db can raise DatabaseError itself on a foreign
        # file (a pragma runs at connect), and the contract here is
        # StoreVersionError either way.
        conn = open_db(path, readonly=True)
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    except sqlite3.DatabaseError as exc:
        raise StoreVersionError(f"{path} is not a readable SQLite database: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()
    return version, tables


def open_engine(
    db_path: Union[Path, str],
    *,
    profile_id: Optional[str] = None,
    hermes_home: Optional[Path] = None,
    pii_locales: Optional[list] = None,
    scope_user: str = "",
    scope_chat: str = "",
    is_owner: bool = False,
    scope: Optional[Scope] = None,
    # EM-407: §3.6's configured scalars; the v3 engine passes them into the
    # flagged recall's ``retrieve`` call. A v2 store has no such seam and
    # accepts (ignores) them, so callers can pass them unconditionally.
    gate_config: Any = None,
    rank_weights: Any = None,
    # EM-412: the facade's v3 recall embeds its query when a seam is passed
    # (the provider's ``QueryEmbedder``); the v2 engine has no such path and
    # ignores the pair.
    embed_query: Any = None,
    embedding_model: str = "",
    # EM-703: the injection trust pair ``(extracted, direct)``; forwarded to
    # the v3 engine, whose writes hand it to the store's decision point. A v2
    # engine has no such seam and accepts (ignores) it, so callers can pass it
    # unconditionally.
    injection_policy: Any = None,
    publish_scope: Optional[str] = None,
    # 3.1.0: the Hermes provider passes True so a brand-new install creates a
    # v3 store on first use. Existing v2 stores and the CLI's fresh-store
    # fallback keep their schema unless the caller opts in.
    create_v3: bool = False,
):
    """Open the engine the store's schema calls for.

    Takes both engines' arguments and routes them, so the caller does not have to
    know which engine it will get. ``hermes_home`` reaches the v2 engine only
    (the facade derives its paths from the store and profiles its own default);
    the PII locale packs reach both, so a v3 store keeps the locale-aware
    redaction a v2 store had.

    ``profile_id=None`` means **"let the engine decide"**, which is not the same
    as ``"default"``: ``MemoryEngine.profile_id()`` resolves
    ``explicit > hermes_home basename > 'default'``, so passing ``"default"``
    would override the home-derived slug a v2 store has always been stamped with.
    The facade needs a concrete profile and coerces to ``"default"`` itself.

    ``create_v3=True`` creates a missing store as v3 instead of handing it to
    the v2 engine. That is the Hermes provider's 3.1.0 behaviour; CLI/eval
    callers keep the old default unless they opt in, and an existing v2 store
    is never migrated by opening it.

    Both imports are deferred. The v2 one especially: at 3.0
    ``memory_engine.py`` becomes a shim over this facade, so importing it at
    module level would be a cycle.
    """
    path = Path(db_path)
    missing = not path.is_file() and not store_encrypted(path)
    kind = V3 if (missing and create_v3) else store_kind(db_path)
    if kind == V3:
        from .engine import V3Engine

        if missing and create_v3:
            path.parent.mkdir(parents=True, exist_ok=True)
        return V3Engine(
            path,
            profile_id=profile_id or "default",
            scope_user=scope_user,
            scope_chat=scope_chat,
            is_owner=is_owner,
            scope=scope,
            pii_locales=tuple(pii_locales or ()),
            gate_config=gate_config,
            rank_weights=rank_weights,
            embed_query=embed_query,
            embedding_model=embedding_model,
            injection_policy=injection_policy,
            publish_scope=publish_scope,
        )

    from memory_engine import MemoryEngine

    return MemoryEngine(
        path,
        profile_id=profile_id,
        publish_scope=publish_scope,
        hermes_home=hermes_home,
        pii_locales=pii_locales or [],
    )
