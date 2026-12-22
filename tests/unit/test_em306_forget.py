"""EntropicMem 3.0.6 — Phase 5 forget means forget (cards 5.1–5.2)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import entropicmem  # noqa: E402
from em.mcp_server import StandaloneHost  # noqa: E402
from em.provider.provider import EntropicMemProvider  # noqa: E402
from em.store.db import Store  # noqa: E402
from em.store.migrations import migrate  # noqa: E402


def _home(tmp_path, *, v3=True):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    if v3:
        db = home / "memory.db"
        s = Store(str(db))
        with s.writer() as conn:
            migrate(conn)
        s.close()
    return home


def _provider(home):
    provider = EntropicMemProvider(
        config={"vault_path": str(home / "vault"),
                "memory_db": str(home / "memory.db"),
                "index_db": str(home / "index.db")},
        host=StandaloneHost(home),
    )
    provider.initialize("f5", hermes_home=str(home))
    provider._scripts_dir = SCRIPTS
    provider._profile_id = "default"
    return provider


@pytest.mark.parametrize("v3", [True, False])
def test_remember_twice_writes_one_note_and_forget_removes_it(tmp_path, v3):
    home = _home(tmp_path, v3=v3)
    provider = _provider(home)
    try:
        one = json.loads(provider.handle_tool_call(
            "entropicmem_remember", {"content": "Acme deploys on Tuesdays."}
        ))
        two = json.loads(provider.handle_tool_call(
            "entropicmem_remember", {"content": "Acme deploys on Tuesdays."}
        ))
        assert one["ok"] and two["ok"]
        notes = list((home / "vault").rglob("*.md"))
        assert len(notes) == 1, notes

        forgotten = json.loads(provider.handle_tool_call(
            "entropicmem_forget", {"id": one["id"]}
        ))
        assert forgotten["ok"]
        assert not list((home / "vault").rglob("*.md"))
        assert (home / "index.db").is_file()
        import sqlite3

        idx = sqlite3.connect(str(home / "index.db"))
        try:
            assert idx.execute("SELECT COUNT(*) FROM notes_meta").fetchone()[0] == 0
            assert idx.execute("SELECT COUNT(*) FROM notes_fts").fetchone()[0] == 0
        finally:
            idx.close()
    finally:
        provider.shutdown()


def test_hand_edited_note_survives_forget_with_warning(tmp_path):
    home = _home(tmp_path)
    provider = _provider(home)
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_remember", {"content": "Globex closes at noon."}
        ))
        note = next((home / "vault").rglob("*.md"))
        note.write_text(note.read_text(encoding="utf-8") + "\nMy handwritten note.\n",
                        encoding="utf-8")
        forgotten = json.loads(provider.handle_tool_call(
            "entropicmem_forget", {"id": out["id"]}
        ))
        assert forgotten["ok"]
        assert forgotten.get("vault_note_kept")
        assert note.exists()
    finally:
        provider.shutdown()


def test_update_removes_old_note_and_writes_new_one(tmp_path):
    home = _home(tmp_path)
    provider = _provider(home)
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_remember", {"content": "Initech ships old build."}
        ))
        updated = json.loads(provider.handle_tool_call(
            "entropicmem_update",
            {"id": out["id"], "content": "Acme ships new build.", "mode": "edit"},
        ))
        assert updated["ok"]
        notes = list((home / "vault").rglob("*.md"))
        assert len(notes) == 1
        body = notes[0].read_text(encoding="utf-8")
        assert "Acme ships new build." in body
        assert "Initech ships old build." not in body
        import sqlite3

        idx = sqlite3.connect(str(home / "index.db"))
        try:
            rows = idx.execute("SELECT title, path FROM notes_meta").fetchall()
            assert len(rows) == 1
        finally:
            idx.close()
    finally:
        provider.shutdown()


def test_index_delete_note_normalises_a_path_with_extension(tmp_path):
    from em_internal.index import VaultIndex
    from em_internal.vault import Vault

    root = tmp_path / "vault"
    (root / "Knowledge").mkdir(parents=True)
    vault = Vault(root)
    rel = vault.write_note("Knowledge", "Delete me", "body text", domain="Knowledge")
    index = VaultIndex(tmp_path / "index.db")
    try:
        index.upsert_note(vault.read_note(rel))
        assert index.get_note("Knowledge/Delete me") is not None
        index.delete_note("Knowledge/Delete me.md")
        assert index.get_note("Knowledge/Delete me") is None
    finally:
        index.close()


def test_validate_entropic_id_accepts_mem_ulids_only():
    ulid = "01J" + "A" * 23
    assert entropicmem.validate_entropic_id(f"mem_{ulid}") == f"mem_{ulid}"
    assert entropicmem.validate_entropic_id(f"mem_{ulid.lower()}") == f"mem_{ulid}"
    assert entropicmem.validate_entropic_id("A" * 16) == "a" * 16
    for bad in (f"ep_{ulid}", f"ent_{ulid}", f"job_{ulid}", "mem_short", "mem_" + "I" * 26):
        with pytest.raises(ValueError):
            entropicmem.validate_entropic_id(bad)


def test_cli_forget_works_on_a_v3_mem_id(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    db = home / "entropicmem" / "memory.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(db))
    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(home / "vault"))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(home / "entropicmem" / "index.db"))
    s = Store(str(db))
    with s.writer() as conn:
        migrate(conn)
    s.close()
    engine = entropicmem._engine()
    mid = engine.remember(content="Acme cli forget fact", domain="Knowledge")
    engine.close()
    args = SimpleNamespace(entropic_id=mid, confirm=True)
    assert entropicmem.cmd_forget(args) == 0
    engine = entropicmem._engine()
    try:
        assert engine.get_fact(mid) is None
    finally:
        engine.close()
