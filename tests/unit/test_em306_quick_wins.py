"""EntropicMem 3.0.6 — Phase 1 quick wins (cards 1.1–1.7)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
PLUGIN = REPO / "plugins" / "entropicmem"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import entropicmem  # noqa: E402
import memory_engine  # noqa: E402
from em.store.db import Store, write_txn  # noqa: E402
from em.store.migrations import migrate  # noqa: E402


def _pyproject() -> str:
    return (REPO / "pyproject.toml").read_text(encoding="utf-8")


# ── 1.1 / 1.2 packaging ─────────────────────────────────────────────────────


def test_pyproject_uses_the_spdx_license_form_and_no_license_classifier():
    text = _pyproject()
    assert re.search(r'^license\s*=\s*"MIT"\s*$', text, re.M)
    assert re.search(r'^license-files\s*=\s*\[\s*"LICENSE"\s*\]\s*$', text, re.M)
    assert "License ::" not in text
    assert re.search(
        r'^requires\s*=\s*\[\s*"setuptools>=83\.0\.0,<85"\s*,\s*"wheel"\s*\]\s*$',
        text,
        re.M,
    )


def test_wheel_ships_the_cli_and_its_graph_static_dependency():
    text = _pyproject()
    match = re.search(r"^py-modules\s*=\s*\[(.*?)\]", text, re.M | re.S)
    assert match
    modules = set(re.findall(r'"([^"]+)"', match.group(1)))
    assert {"entropicmem", "graph_static"} <= modules
    assert "parity_audit" not in modules
    assert re.search(r'^entropicmem\s*=\s*"entropicmem:main"\s*$', text, re.M)


def test_entropicmem_cli_module_has_a_main_entry_point():
    assert callable(getattr(entropicmem, "main", None))


# ── 1.3 vault snippet column ────────────────────────────────────────────────


def test_vault_search_snippet_contains_the_body_match_not_the_domain(tmp_path):
    from em_internal.index import VaultIndex
    from em_internal.vault import Vault

    root = tmp_path / "vault"
    (root / "People").mkdir(parents=True)
    vault = Vault(root)
    rel = vault.write_note(
        "People", "Profile note", "The zzzuniqueword lives here.", domain="People"
    )
    index = VaultIndex(tmp_path / "index.db")
    try:
        index.upsert_note(vault.read_note(rel))
        hits = index.search_fts("zzzuniqueword")
        assert hits
        assert "zzzuniqueword" in hits[0].snippet
        assert "People" not in hits[0].snippet
    finally:
        index.close()


# ── 1.4 v2 backup collisions ────────────────────────────────────────────────


def test_three_forgets_in_one_second_keep_three_distinct_backups(tmp_path, monkeypatch):
    real_dt = memory_engine.datetime

    class FixedDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2026, 1, 1, 12, 0, 0, tzinfo=tz)

    monkeypatch.setattr(memory_engine, "datetime", FixedDT)
    db = tmp_path / "memory.db"
    eng = memory_engine.MemoryEngine(db)
    try:
        ids = [
            eng.remember(f"Acme fact number {i}", domain="Knowledge")
            for i in range(3)
        ]
        for eid in ids:
            assert eng.forget(eid, confirm=True)
    finally:
        eng.close()

    backups = sorted((tmp_path / "backups").glob("memory_*.db"))
    assert len(backups) == 3
    counts = []
    for path in backups:
        conn = sqlite3.connect(str(path))
        try:
            counts.append(conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0])
        finally:
            conn.close()
    assert counts == [3, 2, 1]


# ── 1.5 _v3_store must not create a file ────────────────────────────────────


def test_v3_store_probe_on_missing_file_creates_nothing(tmp_path):
    from em.mcp_server import StandaloneHost
    from em.provider.provider import EntropicMemProvider

    provider = EntropicMemProvider(config={}, host=StandaloneHost(tmp_path))
    provider._memory_db = tmp_path / "memory.db"
    assert provider._v3_store() is False
    assert not (tmp_path / "memory.db").exists()
    assert provider._prefetch_service_kind is None


def test_build_provider_with_embeddings_on_bootstraps_v3(tmp_path):
    from em.facade.select import store_kind
    from em.mcp_server import build_provider

    (tmp_path / "config.json").write_text(
        json.dumps({"embeddings": {"enabled": True}}), encoding="utf-8"
    )
    provider = build_provider(tmp_path)
    try:
        assert store_kind(provider._memory_db) == "v3"
    finally:
        provider.shutdown()


# ── 1.6 write_txn rollback after failed COMMIT ──────────────────────────────


def test_write_txn_recovers_after_a_failed_commit(tmp_path):
    store = Store(str(tmp_path / "memory.db"))
    try:
        with store.writer() as conn:
            migrate(conn)
            conn.execute(
                "CREATE TABLE parent (id INTEGER PRIMARY KEY)"
            )
            conn.execute(
                "CREATE TABLE child (pid INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED)"
            )
        conn = store.writer()
        with pytest.raises(sqlite3.IntegrityError):
            with write_txn(conn):
                conn.execute("INSERT INTO child (pid) VALUES (999)")
        # The writer connection is usable again after the failed COMMIT.
        with write_txn(conn):
            conn.execute("INSERT INTO parent (id) VALUES (1)")
            conn.execute("INSERT INTO child (pid) VALUES (1)")
        assert conn.execute("SELECT COUNT(*) FROM child").fetchone()[0] == 1
    finally:
        store.close()


# ── 1.7 CLI defects ──────────────────────────────────────────────────────────


def _capsule_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    ent = home / "entropicmem"
    memory_db = ent / "memory.db"
    index_db = ent / "index.db"
    vault = ent / "vault"
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(memory_db))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(index_db))
    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(vault))
    vault.mkdir(parents=True, exist_ok=True)
    eng = memory_engine.MemoryEngine(memory_db)
    eng.remember("Acme budget runs quarterly", domain="Knowledge")
    eng.close()
    return memory_db


def test_export_capsule_is_private_and_manifest_has_no_home_path(tmp_path, monkeypatch):
    _capsule_env(tmp_path, monkeypatch)
    out = tmp_path / "capsule.tar.gz"
    res = entropicmem.export_capsule(out)
    assert res["manifest"]["db_path"] == "memory.db"
    assert str(tmp_path) not in json.dumps(res["manifest"])
    if os.name == "posix":
        assert (out.stat().st_mode & 0o777) == 0o600


def test_import_capsule_missing_manifest_raises_value_error(tmp_path, monkeypatch):
    _capsule_env(tmp_path, monkeypatch)
    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(str(bad), "w:gz") as tar:
        import io

        data = b"not a manifest"
        info = tarfile.TarInfo(name="notes.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError, match="missing manifest"):
        entropicmem.import_capsule(bad, trust_unverified=True)


def test_import_capsule_refuses_member_without_manifest_checksum(tmp_path, monkeypatch):
    _capsule_env(tmp_path, monkeypatch)
    bad = tmp_path / "bad.tar.gz"
    import io

    with tarfile.open(str(bad), "w:gz") as tar:
        data = b"hello"
        info = tarfile.TarInfo(name="vault/Note.md")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
        manifest = json.dumps(
            {"version": 2, "exported_at": "2026-01-01T00:00:00", "has_vault": True, "files": {}}
        ).encode()
        minfo = tarfile.TarInfo(name="manifest.json")
        minfo.size = len(manifest)
        tar.addfile(minfo, io.BytesIO(manifest))
    with pytest.raises(ValueError, match="no checksum"):
        entropicmem.import_capsule(bad, trust_unverified=True)
