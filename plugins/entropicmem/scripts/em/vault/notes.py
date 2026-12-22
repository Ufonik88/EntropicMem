"""Shared vault-note helpers for the ``remember`` / ``update`` / ``forget`` paths.

One place decides how a fact's Markdown note is rendered, which notes belong
to a memory id (or its legacy id), and how a note is removed safely: an
agent-written note whose body still equals the generated body is deleted
together with its index row; a hand-edited note is kept and reported instead.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


def note_body(content: str, domain: str = "Knowledge") -> str:
    """The generated body of a fact's vault note (the one ``_project_vault`` writes)."""
    return (
        f"## Fact\n{content}\n\n## Source\n- entropicmem_remember\n\n"
        f"## Links\n- [[{domain}/Index]]\n"
    )


def notes_for_ids(
    index_db: "str | Path | None",
    entropic_ids: Iterable[str],
    vault_path: "str | Path | None" = None,
) -> List[Dict[str, Any]]:
    """Every known note whose ``entropic_id`` is one of *entropic_ids*.

    Reads ``notes_meta`` when the index exists, and also scans the vault when
    it is available (covering a missing/stale index row). Unreadable rows are
    skipped rather than raising.
    """
    ids = [str(i) for i in entropic_ids if str(i)]
    if not ids:
        return []
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    if index_db is not None and Path(index_db).is_file():
        try:
            conn = sqlite3.connect(str(index_db))
            conn.row_factory = sqlite3.Row
            try:
                marks = ",".join("?" for _ in ids)
                rows = conn.execute(
                    f"SELECT note_id, path, entropic_id FROM notes_meta"
                    f" WHERE entropic_id IN ({marks})",
                    tuple(ids),
                ).fetchall()
                for row in rows:
                    path = str(row["path"] or row["note_id"] or "")
                    if path and path not in seen:
                        seen.add(path)
                        out.append({"note_id": row["note_id"], "path": path,
                                    "entropic_id": row["entropic_id"]})
            finally:
                conn.close()
        except Exception:
            pass
    if vault_path is not None and Path(vault_path).is_dir():
        try:
            from em_internal.vault import Vault

            vault = Vault(Path(vault_path))
            for rel in vault.list_notes():
                try:
                    note = vault.read_note(rel)
                except Exception:
                    continue
                if note.entropic_id in ids:
                    path = str(rel)
                    if path not in seen:
                        seen.add(path)
                        out.append({"note_id": note.note_id, "path": path,
                                    "entropic_id": note.entropic_id})
        except Exception:
            pass
    return out


def remove_notes_for_memory(
    *,
    vault_path: "str | Path | None",
    index_db: "str | Path | None",
    entropic_ids: Iterable[str],
    content: Optional[str] = None,
    domain: str = "Knowledge",
    expected_body: Optional[str] = None,
) -> Dict[str, List[str]]:
    """Remove the generated vault notes for *entropic_ids*.

    Returns ``{"removed": [...], "kept": [...]}`` (vault-relative paths). A
    note is removed only when it is agent-written and its body still equals
    the generated body; a human-edited note is kept and listed under ``kept``.
    Failures are swallowed per note so a forget/update never fails on a vault
    problem: the caller sees the outcome in the lists.
    """
    removed: List[str] = []
    kept: List[str] = []
    if vault_path is None or not Path(vault_path).is_dir():
        return {"removed": removed, "kept": kept}
    try:
        from em_internal.index import VaultIndex
        from em_internal.vault import Vault

        vault = Vault(Path(vault_path))
        expected = (
            expected_body
            if expected_body is not None
            else note_body(content or "", domain or "Knowledge")
        )
        notes = notes_for_ids(index_db, entropic_ids, vault_path)
        index = None
        if index_db is not None and Path(index_db).is_file():
            try:
                index = VaultIndex(Path(index_db))
            except Exception:
                index = None
        try:
            for entry in notes:
                rel = entry["path"]
                try:
                    note = vault.read_note(rel)
                except Exception:
                    kept.append(rel)
                    continue
                if not note.agent or note.body.strip() != expected.strip():
                    kept.append(rel)
                    continue
                try:
                    if index is not None:
                        index.delete_note(rel)
                    vault.delete_note(Path(rel))
                    removed.append(rel)
                except Exception:
                    kept.append(rel)
        finally:
            if index is not None:
                index.close()
    except Exception:
        pass
    return {"removed": removed, "kept": kept}
