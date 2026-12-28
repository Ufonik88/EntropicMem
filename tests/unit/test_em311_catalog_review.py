"""Guards for the catalog-review fixes in 3.1.1.

The upstream review asked for ownership-scoped encryption/cleanup/restore,
collision checks before files change, a mixed-vault test with unrelated
encrypted data, and separate consent for the standalone reporter. These tests
cover the ownership/collision/capsule/init behavior; the reporter consent is
pinned in ``tests/test_em_observability.py``.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
for _entry in (str(REPO), str(SCRIPTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import entropicmem  # noqa: E402
from em.facade.engine import V3Engine  # noqa: E402
from em.store.backup import BackupManager  # noqa: E402
from em_internal.security import decrypt_db, encrypt_db, is_encrypted  # noqa: E402
from em_internal.vault import Vault  # noqa: E402
from memory_engine import MemoryEngine  # noqa: E402


def _store(tmp_path: Path):
    store = tmp_path / "store"
    store.mkdir()
    db = store / "memory.db"
    engine = MemoryEngine(str(db), profile_id="default")
    engine.remember("AcmeKnownFactAlpha lives here.")
    engine.close()
    vault = store / "vault"
    vault.mkdir()
    rel = Vault(vault).write_note(
        "Knowledge",
        "Owned note",
        "## Fact\nAcmeOwnedVaultPhrase body.\n",
        domain="Knowledge",
    )
    backup = store / "backups" / "manual-20260101-000000-000"
    backup.mkdir(parents=True)
    (backup / "manifest.json").write_text('{"note": "AcmeOwnedBackup"}', encoding="utf-8")
    (backup / "memory.db").write_text("AcmeOwnedBackupDb", encoding="utf-8")
    return store, db, vault, vault / rel, backup


def test_encrypt_decrypt_cleanup_ignore_unrelated_files_and_encrypted_data(tmp_path):
    pytest.importorskip("cryptography")
    store, db, vault, owned_note, backup = _store(tmp_path)

    # Unrelated plaintext notes, a foreign encrypted file with a plaintext
    # sibling, a foreign encrypted-only file, a user file in backups/, and an
    # unrelated file inside our snapshot directory.
    personal = vault / "Personal"
    personal.mkdir()
    unrelated_plain = personal / "journal.md"
    unrelated_plain.write_text("user's own plain markdown", encoding="utf-8")
    foreign_pair_plain = personal / "private.md"
    foreign_pair_plain.write_text("user's own private plaintext", encoding="utf-8")
    foreign_pair_enc = personal / "private.md.enc"
    foreign_pair_enc.write_bytes(b"FOREIGN-ENCRYPTED-DATA")
    foreign_only = personal / "other.enc"
    foreign_only.write_bytes(b"FOREIGN-OTHER")
    backup_user_file = store / "backups" / "user-copy.txt"
    backup_user_file.write_text("user backup", encoding="utf-8")
    snapshot_foreign = backup / "foreign.txt"
    snapshot_foreign.write_text("not ours", encoding="utf-8")

    foreign_state = {
        p: p.read_bytes()
        for p in (
            unrelated_plain,
            foreign_pair_plain,
            foreign_pair_enc,
            foreign_only,
            backup_user_file,
            snapshot_foreign,
        )
    }

    result = encrypt_db(db, "correct horse", vault_path=vault, index_db=store / "index.db")
    assert is_encrypted(db)
    assert result["vault_files"] == 1
    assert result["backup_files"] == 2
    assert not owned_note.exists()
    assert (vault / "Knowledge" / "Owned note.md.enc").is_file()
    assert (backup / "manifest.json.enc").is_file()
    assert (backup / "memory.db.enc").is_file()
    for path, data in foreign_state.items():
        assert path.is_file(), f"unrelated file vanished: {path}"
        assert path.read_bytes() == data, f"unrelated file changed: {path}"

    # Calling enable again runs the remnant cleanup; it must remove an owned
    # plaintext remnant but never a plaintext sibling of foreign encrypted data.
    (vault / "Knowledge" / "Owned note.md").write_text("remnant", encoding="utf-8")
    again = encrypt_db(db, "correct horse", vault_path=vault, index_db=store / "index.db")
    assert again["encrypted_files"] == 0
    assert not (vault / "Knowledge" / "Owned note.md").exists()
    for path, data in foreign_state.items():
        assert path.is_file(), f"cleanup removed unrelated file: {path}"
        assert path.read_bytes() == data, f"cleanup changed unrelated file: {path}"

    decrypt_db(db, "correct horse", vault_path=vault)
    assert not is_encrypted(db)
    assert owned_note.is_file()
    assert "AcmeOwnedVaultPhrase" in owned_note.read_text(encoding="utf-8")
    assert (backup / "manifest.json").read_text(encoding="utf-8") == '{"note": "AcmeOwnedBackup"}'
    for path, data in foreign_state.items():
        assert path.is_file(), f"decrypt removed unrelated file: {path}"
        assert path.read_bytes() == data, f"decrypt changed unrelated file: {path}"


def test_encrypt_refuses_collision_before_changing_files(tmp_path):
    pytest.importorskip("cryptography")
    store, db, vault, owned_note, _backup = _store(tmp_path)
    collision = owned_note.with_name(owned_note.name + ".enc")
    collision.write_bytes(b"foreign encrypted data")

    before = {
        p.relative_to(store).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in store.rglob("*")
        if p.is_file()
    }
    with pytest.raises(RuntimeError, match="already exist"):
        encrypt_db(db, "correct horse", vault_path=vault, index_db=store / "index.db")

    assert not is_encrypted(db)
    assert not (store / ".salt").exists()
    assert collision.read_bytes() == b"foreign encrypted data"
    after = {
        p.relative_to(store).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in store.rglob("*")
        if p.is_file()
    }
    assert after == before


def test_decrypt_refuses_plaintext_collisions_before_changing_files(tmp_path):
    pytest.importorskip("cryptography")
    store, db, vault, owned_note, backup = _store(tmp_path)
    encrypt_db(db, "correct horse", vault_path=vault, index_db=store / "index.db")

    owned_note.write_text("hand-restored content", encoding="utf-8")
    vault_collision_plain = owned_note.read_text(encoding="utf-8")
    (backup / "manifest.json").write_text("hand-restored manifest", encoding="utf-8")
    ciphertexts = sorted(p for p in store.rglob("*.enc") if p.is_file())
    before = {p: p.read_bytes() for p in ciphertexts}

    with pytest.raises(RuntimeError, match="already exist"):
        decrypt_db(db, "correct horse", vault_path=vault)

    assert is_encrypted(db)
    assert owned_note.read_text(encoding="utf-8") == vault_collision_plain
    assert (backup / "manifest.json").read_text(encoding="utf-8") == "hand-restored manifest"
    for path, data in before.items():
        assert path.is_file() and path.read_bytes() == data

    # With the collisions moved aside, the same passphrase decrypts cleanly.
    owned_note.unlink()
    (backup / "manifest.json").unlink()
    decrypt_db(db, "correct horse", vault_path=vault)
    assert not is_encrypted(db)
    assert owned_note.is_file()


def test_fix_permissions_restricts_owned_vault_files_only(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX permission modes")
    from em_internal.security import fix_permissions

    vault = tmp_path / "vault"
    vault.mkdir()
    owned = Vault(vault).write_note(
        "Knowledge", "Owned", "## Fact\nAcme owned note.\n", domain="Knowledge"
    )
    owned_path = vault / owned
    unrelated_dir = vault / "Personal"
    unrelated_dir.mkdir()
    unrelated = unrelated_dir / "journal.md"
    unrelated.write_text("unrelated markdown", encoding="utf-8")
    db = tmp_path / "memory.db"
    db.write_text("db", encoding="utf-8")

    os.chmod(owned_path, 0o644)
    os.chmod(owned_path.parent, 0o755)
    os.chmod(unrelated_dir, 0o755)
    os.chmod(unrelated, 0o644)

    fix_permissions(db, vault, None)
    assert (owned_path.stat().st_mode & 0o777) == 0o600
    assert (owned_path.parent.stat().st_mode & 0o777) == 0o700
    assert (unrelated.stat().st_mode & 0o777) == 0o644
    assert (unrelated_dir.stat().st_mode & 0o777) == 0o755


def test_init_keeps_existing_templates_unless_force(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    (tmp_path / "hermes").mkdir()
    vault = tmp_path / "vault"
    (vault / "templates").mkdir(parents=True)
    custom = vault / "templates" / "permanent.md"
    custom_text = "---\ntitle: Custom\ntype: permanent\n---\n\nMy custom template\n"
    custom.write_text(custom_text, encoding="utf-8")
    args = SimpleNamespace(
        vault=str(vault),
        index_db=str(tmp_path / "index.db"),
        dry_run=False,
        force=False,
    )
    assert entropicmem.cmd_init(args) == 0
    assert custom.read_text(encoding="utf-8") == custom_text

    args.force = True
    assert entropicmem.cmd_init(args) == 0
    assert custom.read_text(encoding="utf-8") != custom_text
    assert (vault / "templates" / "permanent.md.bak").read_text(encoding="utf-8") == custom_text


def _set_capsule_env(monkeypatch, home: Path):
    ent = home / "entropicmem"
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(ent / "memory.db"))
    monkeypatch.setenv("ENTROPICMEM_INDEX_DB", str(ent / "index.db"))
    monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(ent / "vault"))
    ent.mkdir(parents=True, exist_ok=True)
    return ent, ent / "memory.db", ent / "index.db", ent / "vault"


def test_capsule_exports_only_owned_vault_files_and_refuses_collisions(tmp_path, monkeypatch):
    source_home = tmp_path / "source"
    ent, db, _index, vault = _set_capsule_env(monkeypatch, source_home)
    engine = MemoryEngine(str(db), profile_id="default")
    engine.remember("Acme capsule fact.")
    engine.close()
    vault.mkdir()
    rel = Vault(vault).write_note(
        "Knowledge", "Owned note", "## Fact\nAcme capsule note.\n", domain="Knowledge"
    )
    (vault / "Personal").mkdir()
    (vault / "Personal" / "user.md").write_text("unrelated note", encoding="utf-8")
    (vault / "Personal" / "user.md.enc").write_bytes(b"foreign-encrypted")

    capsule = tmp_path / "capsule.tar.gz"
    entropicmem.export_capsule(capsule)
    with tarfile.open(capsule, "r:gz") as tar:
        names = set(tar.getnames())
    assert f"vault/{rel.as_posix()}" in names
    assert "vault/Personal/user.md" not in names
    assert "vault/Personal/user.md.enc" not in names

    target_home = tmp_path / "target"
    _ent, target_db, _tindex, target_vault = _set_capsule_env(monkeypatch, target_home)
    target_note = target_vault / rel
    target_note.parent.mkdir(parents=True)
    target_note.write_text("target already has different content", encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        entropicmem.import_capsule(capsule, trust_unverified=True)
    assert not target_db.exists(), "a refused import must not replace the database"
    assert target_note.read_text(encoding="utf-8") == "target already has different content"

    target_note.unlink()
    unrelated = target_vault / "Personal" / "user.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("target's own unrelated note", encoding="utf-8")
    entropicmem.import_capsule(capsule, trust_unverified=True)
    assert target_db.is_file()
    assert "Acme capsule note" in target_note.read_text(encoding="utf-8")
    assert unrelated.read_text(encoding="utf-8") == "target's own unrelated note"


def test_capsule_import_refuses_a_non_owned_vault_member(tmp_path, monkeypatch):
    source_home = tmp_path / "source"
    _ent, source_db, _index, _vault = _set_capsule_env(monkeypatch, source_home)
    engine = MemoryEngine(str(source_db), profile_id="default")
    engine.remember("Acme capsule fact.")
    engine.close()

    target_home = tmp_path / "target"
    _ent, db, _index, vault = _set_capsule_env(monkeypatch, target_home)
    bad = tmp_path / "bad-capsule.tar.gz"
    unrelated = b"not an entropicmem note\n"
    with tarfile.open(bad, "w:gz") as tar:
        info = tarfile.TarInfo(name="vault/Personal/foreign.md")
        info.size = len(unrelated)
        import io

        tar.addfile(info, io.BytesIO(unrelated))
        manifest = json.dumps(
            {
                "version": 2,
                "exported_at": "2026-01-01T00:00:00",
                "has_vault": True,
                "files": {
                    "vault/Personal/foreign.md": {
                        "sha256": hashlib.sha256(unrelated).hexdigest(),
                        "size": len(unrelated),
                    }
                },
            }
        ).encode()
        minfo = tarfile.TarInfo(name="manifest.json")
        minfo.size = len(manifest)
        tar.addfile(minfo, io.BytesIO(manifest))

    with pytest.raises(ValueError, match="not an EntropicMem-owned"):
        entropicmem.import_capsule(bad, trust_unverified=True)
    assert not (vault / "Personal" / "foreign.md").exists()
    assert not db.exists()


def test_backup_restore_leaves_unrelated_vault_and_encrypted_files_untouched(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    db = store / "memory.db"
    engine = V3Engine(db)
    engine.remember("Acme restore fact one.", actor="owner")
    engine.close()
    vault = store / "vault"
    vault.mkdir()
    owned = Vault(vault).write_note(
        "Knowledge", "Owned note", "## Fact\nAcme restore note.\n", domain="Knowledge"
    )
    owned_path = vault / owned
    foreign_dir = vault / "Personal"
    foreign_dir.mkdir()
    foreign = foreign_dir / "private.md.enc"
    foreign.write_bytes(b"FOREIGN-ENCRYPTED-DATA")

    manager = BackupManager(db)
    backup = manager.create(reason="manual")
    engine = V3Engine(db)
    engine.remember("Acme restore fact two.", actor="owner")
    engine.close()

    manager.restore(backup)
    import sqlite3

    conn = sqlite3.connect(str(db))
    try:
        contents = {
            row[0]
            for row in conn.execute("SELECT content FROM memories WHERE status='active'")
        }
    finally:
        conn.close()
    assert "Acme restore fact one." in contents
    assert "Acme restore fact two." not in contents
    assert owned_path.read_text(encoding="utf-8")
    assert foreign.read_bytes() == b"FOREIGN-ENCRYPTED-DATA"
