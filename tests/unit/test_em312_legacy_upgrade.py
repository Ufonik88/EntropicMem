"""Legacy (version-1 marker) upgrade guards for 3.1.2.

3.0.4 through 3.1.0 wrote a version-1 ``.encrypted`` marker with only a file
count and encrypted every vault file regardless of author (3.0.4: every
Markdown file; 3.0.6/3.1.0: every regular vault and backup file).  3.1.1's
ownership-scoped disable skipped user-written ciphertexts and then discarded
the salt they needed.  These tests reproduce the old on-disk format and verify
that disable restores the complete old encrypted set regardless of author,
leaves unrelated plaintext and foreign encrypted files untouched, and keeps
all recovery metadata whenever the legacy set is unaccounted for.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
for _entry in (str(REPO), str(SCRIPTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from em_internal.vault import Vault  # noqa: E402
from memory_engine import MemoryEngine  # noqa: E402

pytest.importorskip("cryptography")

from cryptography.fernet import Fernet  # noqa: E402

from em_internal.security import (  # noqa: E402
    _VERIFIER_PLAINTEXT,
    ENCRYPTED_MARKER,
    SALT_FILE,
    _get_fernet,
    decrypt_db,
    is_encrypted,
)


def _make_store(tmp_path: Path):
    store = tmp_path / "store"
    store.mkdir()
    db = store / "memory.db"
    engine = MemoryEngine(str(db), profile_id="default")
    engine.remember("AcmeLegacyUpgradeFact lives here.")
    engine.close()

    vault = store / "vault"
    vault.mkdir()
    owned_rel = Vault(vault).write_note(
        "Knowledge",
        "Owned note",
        "## Fact\nAcmeLegacyOwnedNote body.\n",
        domain="Knowledge",
    )
    owned_path = vault / owned_rel

    personal = vault / "Personal"
    personal.mkdir()
    journal = personal / "journal.md"
    journal_text = "# My journal\n\nUser-authored markdown with no EntropicMem metadata.\n"
    journal.write_text(journal_text, encoding="utf-8")
    ideas = personal / "notes" / "ideas.md"
    ideas.parent.mkdir()
    ideas_text = "User-authored nested note.\n"
    ideas.write_text(ideas_text, encoding="utf-8")

    # Unrelated plaintext files (not Markdown for the 3.0.4 format).
    unrelated_txt = personal / "todo.txt"
    unrelated_txt.write_text("user's unrelated plain text\n", encoding="utf-8")

    backups = store / "backups"
    backups.mkdir()
    backup_user = backups / "user-copy.txt"
    backup_user.write_text("hand-made user backup\n", encoding="utf-8")

    # Another tool's encrypted files in the same mixed vault.  One is a valid
    # Fernet token under a different key at a .md.enc path, one is raw bytes.
    other_key = Fernet(Fernet.generate_key())
    foreign_md_enc = personal / "bank.md.enc"
    foreign_md_enc.write_bytes(other_key.encrypt(b"another tool's encrypted note"))
    foreign_enc = personal / "secrets.enc"
    foreign_enc.write_bytes(b"RAW-FOREIGN-ENCRYPTED-DATA")

    return {
        "store": store,
        "db": db,
        "vault": vault,
        "owned": owned_path,
        "journal": journal,
        "journal_text": journal_text,
        "ideas": ideas,
        "ideas_text": ideas_text,
        "unrelated_txt": unrelated_txt,
        "backup_user": backup_user,
        "foreign": [foreign_md_enc, foreign_enc],
    }


def _legacy_304_encrypt(db: Path, vault: Path, passphrase: str) -> int:
    """Write exactly the on-disk state 3.0.4's encrypt_db produced.

    3.0.4 wrote a version-1 marker (``files`` count + verifier, no path list)
    and encrypted the database, its WAL/SHM companions and every vault
    ``*.md`` file regardless of author.  It did not encrypt backups.
    """
    sources = []
    if db.exists():
        sources.append(db)
    for suffix in ("-wal", "-shm"):
        companion = db.with_name(db.name + suffix)
        if companion.exists():
            sources.append(companion)
    for path in sorted(vault.rglob("*.md")):
        if path.is_file() and not path.is_symlink():
            sources.append(path)

    salt = os.urandom(16)
    fernet = _get_fernet(passphrase, salt)
    staged = []
    for source in sources:
        enc = Path(str(source) + ".enc")
        enc.write_bytes(fernet.encrypt(source.read_bytes()))
        staged.append((source, enc))

    verifier = fernet.encrypt(_VERIFIER_PLAINTEXT).decode("ascii")
    (db.parent / SALT_FILE).write_bytes(salt)
    (db.parent / ENCRYPTED_MARKER).write_text(
        json.dumps({"version": 1, "files": len(sources), "verifier": verifier}),
        encoding="utf-8",
    )
    for source, _enc in staged:
        source.unlink()
    return len(sources)


def _legacy_306_encrypt(db: Path, vault: Path, passphrase: str) -> int:
    """Write the version-1 on-disk state 3.0.6/3.1.0 produced.

    Those releases also encrypted every regular vault file and every regular
    file under backups/ (all non-``.enc`` files), still regardless of author.
    """
    sources = []
    if db.exists():
        sources.append(db)
    for suffix in ("-wal", "-shm"):
        companion = db.with_name(db.name + suffix)
        if companion.exists():
            sources.append(companion)
    for root in (vault, db.parent / "backups"):
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink() and not str(path).endswith(".enc"):
                sources.append(path)

    salt = os.urandom(16)
    fernet = _get_fernet(passphrase, salt)
    staged = []
    for source in sources:
        enc = Path(str(source) + ".enc")
        enc.write_bytes(fernet.encrypt(source.read_bytes()))
        staged.append((source, enc))

    verifier = fernet.encrypt(_VERIFIER_PLAINTEXT).decode("ascii")
    (db.parent / SALT_FILE).write_bytes(salt)
    (db.parent / ENCRYPTED_MARKER).write_text(
        json.dumps({"version": 1, "files": len(sources), "verifier": verifier}),
        encoding="utf-8",
    )
    for source, _enc in staged:
        source.unlink()
    return len(sources)


def _snapshot(root: Path) -> dict:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink()
    }


def test_upgrade_from_304_mixed_vault_restores_all_legacy_files_and_leaves_unrelated_alone(
    tmp_path,
):
    paths = _make_store(tmp_path)
    store, db, vault = paths["store"], paths["db"], paths["vault"]
    passphrase = "correct horse"
    legacy_files = _legacy_304_encrypt(db, vault, passphrase)
    assert legacy_files >= 4  # database + owned note + two user notes
    assert is_encrypted(db)

    # A mixed vault can also gain unrelated plaintext while the store is locked.
    later_note = vault / "Personal" / "added-later.md"
    later_text = "unrelated note added after the legacy encryption\n"
    later_note.write_text(later_text, encoding="utf-8")

    untouched_before = {
        p: p.read_bytes()
        for p in (
            paths["foreign"][0],
            paths["foreign"][1],
            paths["unrelated_txt"],
            paths["backup_user"],
            later_note,
        )
    }

    result = decrypt_db(db, passphrase, vault_path=vault)

    assert result["decrypted_files"] == legacy_files
    assert not is_encrypted(db)
    assert not (store / SALT_FILE).exists()
    assert not db.with_name(db.name + ".enc").exists()
    assert db.is_file()

    engine = MemoryEngine(str(db), profile_id="default")
    try:
        contents = [r[0] for r in engine.db.execute("SELECT content FROM facts")]
        assert "AcmeLegacyUpgradeFact lives here." in contents
    finally:
        engine.close()

    # Owned and user-written notes from the old encrypted set are all restored.
    assert "AcmeLegacyOwnedNote" in paths["owned"].read_text(encoding="utf-8")
    assert paths["journal"].read_text(encoding="utf-8") == paths["journal_text"]
    assert paths["ideas"].read_text(encoding="utf-8") == paths["ideas_text"]
    assert not paths["journal"].with_name("journal.md.enc").exists()
    assert not paths["ideas"].with_name("ideas.md.enc").exists()

    # Unrelated plaintext and foreign encrypted files stayed byte-for-byte.
    for path, data in untouched_before.items():
        assert path.is_file(), f"unrelated file vanished: {path}"
        assert path.read_bytes() == data, f"unrelated file changed: {path}"


def test_upgrade_from_306_restores_legacy_vault_and_backup_files_regardless_of_author(
    tmp_path,
):
    paths = _make_store(tmp_path)
    store, db, vault = paths["store"], paths["db"], paths["vault"]
    passphrase = "correct horse"
    legacy_files = _legacy_306_encrypt(db, vault, passphrase)
    assert (paths["unrelated_txt"].with_name("todo.txt.enc")).is_file()
    assert paths["backup_user"].with_name("user-copy.txt.enc").is_file()

    foreign_bytes = {p: p.read_bytes() for p in paths["foreign"]}
    result = decrypt_db(db, passphrase, vault_path=vault)

    assert result["decrypted_files"] == legacy_files
    assert not is_encrypted(db)
    assert "user's unrelated plain text" in paths["unrelated_txt"].read_text(encoding="utf-8")
    assert paths["backup_user"].read_text(encoding="utf-8") == "hand-made user backup\n"
    assert paths["journal"].read_text(encoding="utf-8") == paths["journal_text"]
    for path, data in foreign_bytes.items():
        assert path.read_bytes() == data
    assert not (store / SALT_FILE).exists()


def test_legacy_incomplete_set_preserves_marker_salt_and_ciphertexts(tmp_path):
    paths = _make_store(tmp_path)
    store, db, vault = paths["store"], paths["db"], paths["vault"]
    passphrase = "correct horse"
    legacy_files = _legacy_304_encrypt(db, vault, passphrase)
    assert legacy_files >= 4

    damaged = vault / "Personal" / "journal.md.enc"
    damaged.write_bytes(b"damaged legacy ciphertext")
    before = _snapshot(store)
    marker_before = (store / ENCRYPTED_MARKER).read_bytes()
    salt_before = (store / SALT_FILE).read_bytes()

    with pytest.raises(RuntimeError, match="recovery metadata"):
        decrypt_db(db, passphrase, vault_path=vault)

    # Nothing was decrypted or removed: the old set can still be recovered.
    assert _snapshot(store) == before
    assert (store / ENCRYPTED_MARKER).read_bytes() == marker_before
    assert (store / SALT_FILE).read_bytes() == salt_before
    assert not db.exists()
    assert not paths["journal"].exists()
    for path in paths["foreign"]:
        rel = path.relative_to(store).as_posix()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before[rel]

    # Restoring the damaged ciphertext (or fixing the file) lets disable finish.
    original = _legacy_bytes_for(paths, passphrase)
    damaged.write_bytes(original)
    result = decrypt_db(db, passphrase, vault_path=vault)
    assert result["decrypted_files"] == legacy_files
    assert paths["journal"].read_text(encoding="utf-8") == paths["journal_text"]
    assert not is_encrypted(db)
    assert not (store / SALT_FILE).exists()


def _legacy_bytes_for(paths: dict, passphrase: str) -> bytes:
    """Re-create the original ciphertext of the damaged user note."""
    store = paths["store"]
    salt = (store / SALT_FILE).read_bytes()
    fernet = _get_fernet(passphrase, salt)
    return fernet.encrypt(paths["journal_text"].encode("utf-8"))


def test_legacy_marker_without_file_count_preserves_recovery_metadata(tmp_path):
    paths = _make_store(tmp_path)
    store, db, vault = paths["store"], paths["db"], paths["vault"]
    passphrase = "correct horse"
    _legacy_304_encrypt(db, vault, passphrase)

    marker_path = store / ENCRYPTED_MARKER
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker.pop("files")
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    before = _snapshot(store)

    with pytest.raises(RuntimeError, match="no encrypted-file count"):
        decrypt_db(db, passphrase, vault_path=vault)

    assert _snapshot(store) == before
    assert (store / SALT_FILE).exists()
    assert marker_path.exists()
    assert not db.exists()
