"""EntropicMem 3.0.6 — Phase 7 durability and portability (cards 7.1–7.4)."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
for _entry in (str(REPO), str(SCRIPTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)


import entropicmem  # noqa: E402
import memory_engine as me_mod  # noqa: E402
from em.facade.engine import V3Engine  # noqa: E402
from em.facade.select import StoreEncryptedError, open_engine, store_kind  # noqa: E402
from em.mcp_server import StandaloneHost, build_provider  # noqa: E402
from em.provider.provider import EntropicMemProvider  # noqa: E402
from em.store.backup import BackupManager, RestoreRefused  # noqa: E402
from em.store.liveness import provider_running  # noqa: E402
from em_internal.index import VaultIndex  # noqa: E402
from em_internal.security import decrypt_db, encrypt_db, is_encrypted  # noqa: E402
from em_internal.vault import Vault  # noqa: E402
from memory_engine import MemoryEngine  # noqa: E402


def _count(engine, table: str, where: str = "", params: tuple = ()) -> int:
    sql = f"SELECT COUNT(*) FROM {table}"
    if where:
        sql += f" WHERE {where}"
    return int(engine.db.execute(sql, params).fetchone()[0])


# --- 7.1 v2 writes are atomic ----------------------------------------------


class _FlakyDB:
    """Proxy a SQLite connection, raising on one FTS statement."""

    def __init__(self, real, needle="facts_fts"):
        self._real = real
        self._needle = needle

    def execute(self, sql, params=()):
        if self._needle in sql:
            raise sqlite3.OperationalError("fts failure")
        return self._real.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_remember_rolls_back_fact_fts_and_outbox_on_error(tmp_path):
    engine = MemoryEngine(str(tmp_path / "memory.db"), profile_id="default")
    real = engine.db
    try:
        engine.db = _FlakyDB(real)
        with pytest.raises(sqlite3.DatabaseError):
            engine.remember("Acme atomic insert fact.")
        engine.db = real
        assert _count(engine, "facts") == 0
        assert _count(engine, "facts_fts") == 0
        assert _count(engine, "sync_outbox") == 0
        assert not real.in_transaction
    finally:
        engine.db = real
        engine.close()


def test_remember_near_duplicate_path_rolls_back_audit_too(tmp_path, monkeypatch):
    engine = MemoryEngine(str(tmp_path / "memory.db"), profile_id="default")
    real = engine.db
    try:
        existing = engine.remember("Acme deploys the billing service on Tuesdays.")
        engine.db = _FlakyDB(real)
        new_content = "Acme deploys the billing service on Tuesdays maybe"
        from memory_engine import StoredFact

        new_id = StoredFact.make_id(new_content)
        monkeypatch.setattr(engine, "_find_fuzzy_duplicate", lambda content: existing)
        monkeypatch.setattr(engine, "_safe_fuzzy_update", lambda content, old: False)
        with pytest.raises(sqlite3.DatabaseError):
            engine.remember(new_content)
        engine.db = real
        assert _count(engine, "facts") == 1
        assert _count(engine, "facts", "id=?", (new_id,)) == 0
        assert _count(engine, "facts_fts") == 1
        assert _count(engine, "sync_outbox") == 1
        assert _count(engine, "audit_log", "action=?", ("possible_duplicate",)) == 0
        assert not real.in_transaction
        assert engine.get_fact(existing) is not None
    finally:
        engine.db = real
        engine.close()


# --- 7.2 capsule import / liveness -----------------------------------------


def test_import_capsule_removes_stale_wal_and_restores_new_facts(tmp_path, monkeypatch):
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    target_db = store_dir / "memory.db"
    target_vault = store_dir / "vault"
    target_index = store_dir / "index.db"

    # Simulate a crash-left WAL carrying 40 old facts. os._exit skips SQLite's
    # close/checkpoint, leaving the old log on disk.
    crash_code = f"""
import os, sys
sys.path.insert(0, {str(SCRIPTS)!r})
from memory_engine import MemoryEngine
engine = MemoryEngine({str(target_db)!r}, profile_id='default')
engine.db.execute('PRAGMA wal_autocheckpoint=0')
for i in range(40):
    engine.remember(f'Old Acme fact {{i}}')
engine.db.commit()
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", crash_code], check=True)
    assert target_db.with_name(target_db.name + "-wal").exists(), "crash-left WAL expected"

    # Build a capsule from a separate new store and export it.
    new_dir = tmp_path / "new"
    new_dir.mkdir()
    new_db = new_dir / "memory.db"
    new_vault = new_dir / "vault"
    new_vault.mkdir()
    new_engine = MemoryEngine(str(new_db), profile_id="default")
    new_engine.remember("New Globex fact one.")
    new_engine.remember("New Globex fact two.")
    new_engine.close()
    capsule = tmp_path / "capsule.tar.gz"
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(new_db))
    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(new_vault))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(new_dir / "index.db"))
    entropicmem.export_capsule(capsule)

    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(target_db))
    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(target_vault))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(target_index))
    entropicmem.import_capsule(capsule, trust_unverified=True)

    # Stale WAL/SHM removed before the replacement: a replay would restore the
    # old 40 facts.
    assert not target_db.with_name(target_db.name + "-wal").exists()
    assert not target_db.with_name(target_db.name + "-shm").exists()
    check = MemoryEngine(str(target_db), profile_id="default")
    try:
        contents = {
            row["content"]
            for row in check.db.execute("SELECT content FROM facts").fetchall()
        }
        assert contents == {"New Globex fact one.", "New Globex fact two."}
    finally:
        check.close()


def _v3_provider(tmp_path, db):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    provider = EntropicMemProvider(
        config={
            "core_memory_enabled": False,
            "touch_on_inject": False,
            "jobs": {"run_in_primary": False},
        },
        host=StandaloneHost(home, memory_db=db),
    )
    provider.initialize(
        "em306-live",
        hermes_home=str(home),
        agent_context="primary",
        agent_identity="default",
    )
    return provider


def test_live_provider_lock_refuses_import_and_restore(tmp_path, monkeypatch):
    db = tmp_path / "memory.db"
    engine = V3Engine(db)
    engine.remember("Acme live-store fact.")
    engine.close()
    backup = BackupManager(db).create()
    capsule = tmp_path / "empty.tar.gz"
    # build a minimal valid capsule via export from a copy
    other = tmp_path / "other"
    other.mkdir()
    other_db = other / "memory.db"
    MemoryEngine(str(other_db)).close()
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(other_db))
    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(other / "vault"))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(other / "index.db"))
    entropicmem.export_capsule(capsule)
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(db))

    provider = _v3_provider(tmp_path, db)
    try:
        assert provider_running(db) is True
        live_files = list((db.parent / "live").glob("*.lock"))
        assert any(f.name.startswith(f"{os.getpid()}-") for f in live_files)
        with pytest.raises(ValueError, match="provider is running"):
            entropicmem.import_capsule(capsule, trust_unverified=True)
        with pytest.raises(RestoreRefused, match="provider is running"):
            BackupManager(db).restore(backup)
    finally:
        provider.shutdown()

    assert provider_running(db) is False
    assert not list((db.parent / "live").glob("*.lock"))
    # With the provider shut down, the import proceeds.
    result = entropicmem.import_capsule(capsule, trust_unverified=True)
    assert result["manifest"]["version"] == 2


def test_a_killed_provider_leftover_lock_is_cleaned_up(tmp_path):
    db = tmp_path / "memory.db"
    MemoryEngine(str(db)).close()
    code = f"""
import os, sys
sys.path.insert(0, {str(SCRIPTS)!r})
from em.store.liveness import acquire_live_lock
lock, path = acquire_live_lock({str(db)!r})
print(path, flush=True)
os._exit(0)
"""
    proc = subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, text=True
    )
    leftover = Path(proc.stdout.strip().splitlines()[-1])
    assert leftover.exists()
    assert provider_running(db) is False, "an unlocked leftover is not a live provider"
    assert not leftover.exists(), "and the probe removes it"


# --- 7.3 encryption coverage and refusal -----------------------------------


def _encryption_store(tmp_path):
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    db = store_dir / "memory.db"
    engine = MemoryEngine(str(db), profile_id="default")
    engine.remember("AcmeKnownFactAlpha lives here.")
    engine.close()

    vault = store_dir / "vault"
    vault.mkdir(parents=True)
    vault_obj = Vault(vault)
    rel = vault_obj.write_note(
        "Knowledge",
        "Known note",
        "## Fact\nAcmeKnownVaultPhrase body.\n",
        domain="Knowledge",
    )
    index_db = store_dir / "index.db"
    index = VaultIndex(index_db)
    try:
        index.upsert_note(vault_obj.read_note(rel))
    finally:
        index.close()

    backup = store_dir / "backups" / "manual-20260101-000000-000"
    backup.mkdir(parents=True)
    (backup / "manifest.json").write_text(
        json.dumps({"note": "AcmeKnownBackupPhrase"}), encoding="utf-8"
    )
    (backup / "memory.db").write_text("AcmeKnownBackupDbPhrase", encoding="utf-8")
    return store_dir, db, vault, index_db


def test_encrypt_covers_db_vault_backups_and_deletes_index(tmp_path):
    pytest.importorskip("cryptography")
    store_dir, db, vault, index_db = _encryption_store(tmp_path)
    result = encrypt_db(db, "correct horse", vault_path=vault, index_db=index_db)
    assert is_encrypted(db)
    assert not db.exists()
    assert not index_db.exists()
    assert not index_db.with_name(index_db.name + "-wal").exists()
    assert result["vault_files"] == 1
    assert result["backup_files"] == 2
    assert result["index_removed"] is True
    assert (vault / "Knowledge" / "Known note.md.enc").exists()
    assert not (vault / "Knowledge" / "Known note.md").exists()
    assert (store_dir / "backups" / "manual-20260101-000000-000" / "manifest.json.enc").exists()

    markers = (
        b"AcmeKnownFactAlpha",
        b"AcmeKnownVaultPhrase",
        b"AcmeKnownBackupPhrase",
        b"AcmeKnownBackupDbPhrase",
    )
    for path in store_dir.rglob("*"):
        if not path.is_file():
            continue
        data = path.read_bytes()
        for marker in markers:
            assert marker not in data, f"{marker!r} left in plaintext in {path}"


def test_roundtrip_preserves_facts_and_index_refresh_rebuilds_search(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    store_dir, db, vault, index_db = _encryption_store(tmp_path)
    encrypt_db(db, "correct horse", vault_path=vault, index_db=index_db)
    result = decrypt_db(db, "correct horse", vault_path=vault)
    assert result["decrypted_files"] >= 4
    assert not is_encrypted(db)
    assert not index_db.exists(), "the derived index is rebuilt, not restored"
    engine = MemoryEngine(str(db), profile_id="default")
    try:
        facts = [r["content"] for r in engine.db.execute("SELECT content FROM facts")]
        assert "AcmeKnownFactAlpha lives here." in facts
    finally:
        engine.close()
    assert (vault / "Knowledge" / "Known note.md").exists()
    backup = store_dir / "backups" / "manual-20260101-000000-000"
    assert "AcmeKnownBackupPhrase" in (backup / "manifest.json").read_text(encoding="utf-8")

    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(vault))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(index_db))
    assert entropicmem.cmd_index(SimpleNamespace(index_command="refresh")) == 0
    conn = sqlite3.connect(str(index_db))
    try:
        assert conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()[0] >= 1
    finally:
        conn.close()


def test_encrypted_store_is_refused_and_plaintext_is_not_created(tmp_path, caplog):
    pytest.importorskip("cryptography")
    store_dir, db, vault, index_db = _encryption_store(tmp_path)
    encrypt_db(db, "correct horse", vault_path=vault, index_db=index_db)

    with pytest.raises(StoreEncryptedError, match="encrypted"):
        store_kind(db)
    with pytest.raises(RuntimeError, match="encrypted"):
        MemoryEngine(str(db))
    with pytest.raises(RuntimeError, match="encrypted"):
        open_engine(db)
    assert not db.exists(), "refusal must not create a plaintext database"

    # Provider fails soft: one WARNING, no memory, no store created.
    home = tmp_path / "home"
    home.mkdir()
    provider = EntropicMemProvider(
        config={
            "core_memory_enabled": True,
            "touch_on_inject": False,
            "jobs": {"run_in_primary": False},
        },
        host=StandaloneHost(home, memory_db=db, vault_path=vault, index_db=index_db),
    )
    with caplog.at_level(logging.WARNING, logger="em.provider.provider"):
        provider.initialize(
            "em306-enc",
            hermes_home=str(home),
            agent_context="primary",
            agent_identity="default",
        )
    try:
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "encrypted" in r.getMessage()]
        assert len(warnings) == 1
        assert provider.prefetch("what is in memory") == ""
        payload = json.loads(
            provider.handle_tool_call(
                "entropicmem_remember", {"content": "Should not be stored."}
            )
        )
        assert payload["ok"] is False
        assert "encrypted" in payload["error"]
        assert not db.exists()
    finally:
        provider.shutdown()

    # MCP/provider startup refuses with one clear error and releases its lock.
    with pytest.raises(RuntimeError, match="encrypted"):
        build_provider(home, memory_db=db, vault_path=vault, index_db=index_db)
    assert provider_running(db) is False
    assert not db.exists()


def test_decrypt_refuses_to_overwrite_a_plaintext_database(tmp_path):
    pytest.importorskip("cryptography")
    store_dir, db, vault, index_db = _encryption_store(tmp_path)
    encrypt_db(db, "correct horse", vault_path=vault, index_db=index_db)
    db.write_text("new plaintext fact that must not be overwritten", encoding="utf-8")
    with pytest.raises(RuntimeError, match="plaintext database already exists"):
        decrypt_db(db, "correct horse", vault_path=vault)
    assert db.read_text(encoding="utf-8") == "new plaintext fact that must not be overwritten"
    assert is_encrypted(db)
    assert (store_dir / "memory.db.enc").exists()


def test_encrypt_checkpoints_a_crash_left_wal(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    db = store_dir / "memory.db"
    code = f"""
import os, sys
sys.path.insert(0, {str(SCRIPTS)!r})
from memory_engine import MemoryEngine
engine = MemoryEngine({str(db)!r}, profile_id='default')
engine.db.execute('PRAGMA wal_autocheckpoint=0')
engine.remember('AcmeWalCheckpoint fact.')
engine.db.commit()
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", code], check=True)
    assert db.with_name(db.name + "-wal").exists()
    encrypt_db(db, "correct horse", vault_path=store_dir / "vault", index_db=store_dir / "index.db")
    decrypt_db(db, "correct horse", vault_path=store_dir / "vault")
    engine = MemoryEngine(str(db), profile_id="default")
    try:
        facts = [r["content"] for r in engine.db.execute("SELECT content FROM facts")]
        assert "AcmeWalCheckpoint fact." in facts
    finally:
        engine.close()


# --- 7.4 small v2 defects ---------------------------------------------------


def test_prune_pending_uses_the_sqlite_timestamp_format(tmp_path, monkeypatch):
    engine = MemoryEngine(str(tmp_path / "memory.db"), profile_id="default")
    try:
        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 22, 12, 0, 0, tzinfo=tz)

        monkeypatch.setattr(me_mod, "datetime", FrozenDateTime)
        engine.db.execute(
            "INSERT INTO pending_facts (id, content, created_at) VALUES (?,?,?)",
            ("p_newer", "Acme pending just inside", "2026-11-22 12:00:01"),
        )
        engine.db.execute(
            "INSERT INTO pending_facts (id, content, created_at) VALUES (?,?,?)",
            ("p_older", "Acme pending outside", "2026-11-22 11:59:59"),
        )
        engine.db.commit()
        assert engine.prune_pending(older_than_days=30) == 1
        ids = {r[0] for r in engine.db.execute("SELECT id FROM pending_facts")}
        assert ids == {"p_newer"}
    finally:
        engine.close()


def test_archive_copies_provenance_and_enqueues_a_content_free_delete(tmp_path):
    engine = MemoryEngine(str(tmp_path / "memory.db"), profile_id="acme", publish_scope="shared")
    try:
        fid = engine.remember("Old low value Acme note.", domain="Work", importance=0.1)
        engine.remember("Old low value Acme note.", domain="Work", importance=0.1)
        assert int(engine.db.execute("SELECT version FROM facts WHERE id=?", (fid,)).fetchone()[0]) == 2
        ts = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
        engine.db.execute(
            "UPDATE facts SET created_at=?, updated_at=?, last_accessed=? WHERE id=?",
            (ts, ts, ts, fid),
        )
        engine.db.commit()
        engine.consolidate(max_age_days=90, min_access_count=0, dry_run=False, confirm=True)
        arch = engine.db.execute(
            "SELECT profile_id, version FROM facts_archive WHERE id=?", (fid,)
        ).fetchone()
        assert arch is not None
        assert arch["profile_id"] == "acme"
        assert int(arch["version"]) == 2
        rows = engine.db.execute("SELECT op, payload FROM sync_outbox WHERE fact_id=?", (fid,)).fetchall()
        assert [r["op"] for r in rows] == ["delete"]
        assert "content" not in json.loads(rows[0]["payload"])
    finally:
        engine.close()


def test_forgetting_an_unpublished_fact_never_publishes_its_text(tmp_path):
    shared_db = tmp_path / "shared.db"
    MemoryEngine.shared_init(str(shared_db))
    engine = MemoryEngine(str(tmp_path / "a.db"), profile_id="a", publish_scope="shared")
    try:
        fid = engine.remember("Acme unpublished secretive sentence.", domain="Knowledge")
        engine.forget(fid, confirm=True)
        assert _count(engine, "sync_outbox", "fact_id=?", (fid,)) == 1
        row = engine.db.execute("SELECT op, payload FROM sync_outbox WHERE fact_id=?", (fid,)).fetchone()
        assert row["op"] == "delete"
        assert "Acme unpublished secretive sentence" not in row["payload"]
        engine.publish(shared_db)
        conn = sqlite3.connect(str(shared_db))
        try:
            events = conn.execute("SELECT op, payload FROM sync_events").fetchall()
        finally:
            conn.close()
        assert events and all(op == "delete" for op, _ in events)
        assert all("Acme unpublished secretive sentence" not in payload for _, payload in events)
    finally:
        engine.close()


def test_recall_like_fallback_honours_the_temporal_filter(tmp_path):
    engine = MemoryEngine(str(tmp_path / "memory.db"), profile_id="default")
    try:
        old_id = engine.remember("Old Acme marker *** thing.")
        new_id = engine.remember("New Globex marker *** thing.")
        today = date.today().isoformat()
        old_day = (date.today() - timedelta(days=30)).isoformat()
        engine.db.execute(
            "UPDATE facts SET created_at=? WHERE id=?", (f"{old_day}T12:00:00+00:00", old_id)
        )
        engine.db.execute(
            "UPDATE facts SET created_at=? WHERE id=?", (f"{today}T12:00:00+00:00", new_id)
        )
        engine.db.commit()
        rows = engine.recall("*** today")
        assert [r.id for r in rows] == [new_id]
    finally:
        engine.close()
