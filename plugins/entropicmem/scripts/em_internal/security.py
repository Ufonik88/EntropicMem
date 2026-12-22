"""
security.py — Encryption at rest for EntropicMem (Phase 11.1).

Uses Fernet symmetric encryption with PBKDF2-derived keys.
No key material is stored on disk; the passphrase is required
to encrypt/decrypt. While encrypted, the engine cannot open the DB.

Plaintext-remnant caveat (write-then-unlink): encrypt_file and decrypt_file
replace files write-then-unlink (the new .enc or plaintext copy is written and
the counterpart removed with unlink). On journaling, copy-on-write or
SSD wear-leveling filesystems the unlinked plaintext (or the decrypted copy)
may remain recoverable until its blocks are overwritten. Removal is logical,
not forensic — use full-disk encryption when the threat model requires it.

Requires: cryptography (install via `pip install entropicmem[security]`)
"""

import contextlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from em.util.atomic import atomic_write
from em.util.fsperm import chmod_posix

try:
    import base64

    from cryptography.fernet import Fernet, InvalidToken
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

# Marker file placed next to the DB when encryption is active
ENCRYPTED_MARKER = ".encrypted"
SALT_FILE = ".salt"
VAULT_ENCRYPTED_EXT = ".md.enc"
ENCRYPTED_STORE_ERROR = (
    "memory store is encrypted — run 'entropicmem security disable' to decrypt it first"
)

# Known plaintext probe: encrypt_db stores a Fernet token over this constant in
# the marker so decrypt_db can validate the passphrase against a known test
# vector before mutating anything.
_VERIFIER_PLAINTEXT = b"entropicmem-encryption-verifier-v1"
_VERIFIER_KEY = "verifier"


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    """Derive a Fernet-compatible key from passphrase + salt via PBKDF2."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=480_000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))
    return key


def _get_fernet(passphrase: str, salt: bytes) -> "Fernet":
    return Fernet(_derive_key(passphrase, salt))

def _vault_dir(db_path: Path, vault_path: "Path | None" = None) -> Path:
    return Path(vault_path) if vault_path is not None else db_path.parent / "vault"


def _backup_dir(db_path: Path) -> Path:
    return db_path.parent / "backups"


def _regular_files(root: Path, *, exclude_enc: bool = True) -> list:
    if not root.is_dir():
        return []
    out = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if exclude_enc and str(path).endswith(".enc"):
            continue
        out.append(path)
    return out


def _encrypted_path(source: Path) -> Path:
    return Path(str(source) + ".enc")


def _ciphertext_files(db_path: Path, vault_path: "Path | None" = None) -> list:
    """All ciphertext files for this DB directory, in decrypt order.

    Order: the DB itself, then WAL/SHM companions, then vault files and
    snapshots under ``backups/``.
    """
    files: list = []
    seen: set = set()

    def add(path: Path) -> None:
        key = str(path)
        if path.exists() and key not in seen:
            seen.add(key)
            files.append(path)

    add(_encrypted_path(db_path))
    for suffix in ("-wal", "-shm"):
        add(_encrypted_path(db_path.parent / (db_path.name + suffix)))
    vault_dir = _vault_dir(db_path, vault_path)
    if vault_dir.exists():
        for path in sorted(vault_dir.rglob("*.enc")):
            if path.is_file() and not path.is_symlink():
                add(path)
    for path in _regular_files(_backup_dir(db_path), exclude_enc=False):
        if str(path).endswith(".enc"):
            add(path)
    return files


def _validate_passphrase(fernet: "Fernet", db_path: Path, vault_path: "Path | None" = None) -> None:
    """Raise ValueError unless ``fernet`` matches the stored test vector.

    encrypt_db embeds a Fernet token over the known ``_VERIFIER_PLAINTEXT`` in
    the marker file. Markers written by older versions carry no verifier; for
    those, the first ciphertext file is decrypted in memory as the check. Both
    paths are read-only: nothing on disk is modified before the passphrase is
    proven correct.
    """
    verifier = None
    try:
        marker = json.loads((db_path.parent / ENCRYPTED_MARKER).read_text())
        if isinstance(marker, dict):
            verifier = marker.get(_VERIFIER_KEY)
    except Exception:
        verifier = None
    if verifier:
        token = verifier.encode("ascii") if isinstance(verifier, str) else bytes(verifier)
        try:
            plain = fernet.decrypt(token)
        except InvalidToken:
            raise ValueError("Wrong passphrase — cannot decrypt")
        if plain != _VERIFIER_PLAINTEXT:
            raise ValueError("Encryption verifier mismatch — cannot decrypt")
        return
    probe = next(iter(_ciphertext_files(db_path, vault_path)), None)
    if probe is not None:
        try:
            fernet.decrypt(probe.read_bytes())
        except InvalidToken:
            raise ValueError("Wrong passphrase — cannot decrypt")


def is_encrypted(db_path: Path) -> bool:
    """Check whether the DB directory has an active encryption marker."""
    return (db_path.parent / ENCRYPTED_MARKER).exists()


def _write_private_bytes(path: Path, data: bytes) -> None:
    """Atomically write *data* to *path* with a private POSIX mode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, data, mode=0o600, fsync=True)


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":  # pragma: no cover - POSIX durability only
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _staging_dir(db_path: Path) -> Path:
    """A private directory on the same filesystem, so ``os.replace`` is atomic."""
    parent = db_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=".entropicmem-encrypt-", dir=str(parent)))
    chmod_posix(path, 0o700)
    return path


def _plaintext_files(db_path: Path, vault_path: "Path | None" = None) -> list:
    """Every plaintext file that belongs to this store, in encrypt order.

    Covers the memory database with its WAL/SHM companions, the configured
    vault (all regular files), and everything under ``backups/``.
    """
    files: list = []
    seen: set = set()

    def add(path: Path) -> None:
        key = str(path)
        if path.is_file() and key not in seen:
            seen.add(key)
            files.append(path)

    add(db_path)
    for suffix in ("-wal", "-shm"):
        add(db_path.parent / (db_path.name + suffix))
    for path in _regular_files(_vault_dir(db_path, vault_path)):
        add(path)
    for path in _regular_files(_backup_dir(db_path)):
        add(path)
    return files


def _checkpoint_wal(db_path: Path) -> None:
    """Fold committed WAL pages into the database before it is encrypted."""
    if not db_path.is_file():
        return
    try:
        with open(db_path, "rb") as fh:
            header = fh.read(16)
    except OSError:
        return
    # Only a real SQLite file may be opened by sqlite3: connecting to a
    # non-database file (a fixture or a corrupt store) can touch its -wal.
    if header != b"SQLite format 3\x00":
        return
    conn = None
    try:
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()


def _remove_plaintext_remnants(db_path: Path, vault_path: "Path | None" = None) -> None:
    """Drop plaintext left beside a ciphertext by an interrupted encrypt run.

    A completed marker means the ``.enc`` file is authoritative; a plaintext
    counterpart can only be a remnant of the crash window between writing the
    marker and unlinking the originals.
    """
    for enc_path in _ciphertext_files(db_path, vault_path):
        with contextlib.suppress(FileNotFoundError):
            enc_path.with_suffix("").unlink()


def encrypt_file(path: Path, fernet: "Fernet") -> None:
    """Encrypt a file in-place, replacing it with a private .enc version."""
    data = path.read_bytes()
    encrypted = fernet.encrypt(data)
    enc_path = path.with_suffix(path.suffix + ".enc")
    _write_private_bytes(enc_path, encrypted)
    path.unlink()  # remove plaintext


def decrypt_file(enc_path: Path, fernet: "Fernet") -> Path:
    """Decrypt a .enc file back to its original path.

    The ciphertext is decrypted in memory first and only then written, so an
    InvalidToken (wrong passphrase / corrupt token) never modifies the
    filesystem. The plaintext is written atomically with mode 0600. See the
    module docstring for the plaintext-remnant caveat.
    """
    data = enc_path.read_bytes()
    decrypted = fernet.decrypt(data)
    original_path = enc_path.with_suffix("")  # strip .enc
    _write_private_bytes(original_path, decrypted)
    enc_path.unlink()
    return original_path


def encrypt_db(
    db_path: Path,
    passphrase: str,
    vault_path: "Path | None" = None,
    index_db: "Path | None" = None,
) -> dict:
    """
    Encrypt the store directory at rest.

    Covers the memory DB (after checkpointing its WAL), the configured vault
    (all files), and every file under ``backups/``. The derived ``index.db``
    (plus its ``-wal``/``-shm``) is deleted after the marker lands; it is
    rebuilt by ``entropicmem index refresh``.

    All ciphertexts are staged first; the originals are only unlinked after
    the salt and marker are durable. A failure before that point leaves the
    directory exactly as it was.

    Returns a summary dict including ``encrypted_files``, ``salt`` and the
    coverage counts.
    Raises RuntimeError if cryptography is unavailable.
    """
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("cryptography package not installed. Run: pip install entropicmem[security]")

    vault_dir = _vault_dir(db_path, vault_path)
    backups_dir = _backup_dir(db_path)
    index_file = Path(index_db) if index_db is not None else db_path.parent / "index.db"

    if is_encrypted(db_path):
        _remove_plaintext_remnants(db_path, vault_dir)
        return {
            "encrypted_files": 0,
            "message": "Already encrypted",
            "vault_files": 0,
            "backup_files": 0,
            "index_removed": False,
            "vault_path": str(vault_dir),
        }

    # A live WAL can hold committed pages not yet in memory.db; fold it in so
    # the single ciphertext carries the complete database.
    _checkpoint_wal(db_path)

    salt = os.urandom(16)
    fernet = _get_fernet(passphrase, salt)
    sources = _plaintext_files(db_path, vault_dir)
    vault_prefix = str(vault_dir.resolve()) if vault_dir.exists() else str(vault_dir)
    backups_prefix = str(backups_dir.resolve()) if backups_dir.exists() else str(backups_dir)

    def _under(source: Path, root: str) -> bool:
        try:
            return str(source.resolve()).startswith(root.rstrip(os.sep) + os.sep)
        except OSError:
            return False

    vault_count = sum(1 for s in sources if _under(s, vault_prefix))
    backup_count = sum(1 for s in sources if _under(s, backups_prefix))

    staging = _staging_dir(db_path)
    try:
        staged = []
        for i, source in enumerate(sources):
            destination = _encrypted_path(source)
            staged_path = staging / f"file-{i:05d}.enc"
            _write_private_bytes(staged_path, fernet.encrypt(source.read_bytes()))
            staged.append((staged_path, destination))

        verifier = fernet.encrypt(_VERIFIER_PLAINTEXT).decode("ascii")
        marker_data = json.dumps(
            {"version": 1, "files": len(sources), _VERIFIER_KEY: verifier}
        )
        staged_salt = staging / "salt.bin"
        staged_marker = staging / "marker.json"
        _write_private_bytes(staged_salt, salt)
        _write_private_bytes(staged_marker, marker_data.encode("utf-8"))

        # Commit ciphertexts first, then salt, then the marker. Until the
        # marker lands, every plaintext original is still in place.
        for staged_path, destination in staged:
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged_path, destination)
        os.replace(staged_salt, db_path.parent / SALT_FILE)
        os.replace(staged_marker, db_path.parent / ENCRYPTED_MARKER)
        _fsync_dir(db_path.parent)

        for source in sources:
            with contextlib.suppress(FileNotFoundError):
                source.unlink()
        # index.db is derived from the vault; leaving it would retain note
        # bodies (and its WAL could retain recent ones) in plaintext.
        index_removed = False
        for target in (
            index_file,
            index_file.parent / (index_file.name + "-wal"),
            index_file.parent / (index_file.name + "-shm"),
        ):
            if target.exists():
                with contextlib.suppress(FileNotFoundError, OSError):
                    target.unlink()
                    index_removed = True
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    return {
        "encrypted_files": len(sources),
        "salt": salt.hex(),
        "vault_files": vault_count,
        "backup_files": backup_count,
        "index_removed": index_removed,
        "vault_path": str(vault_dir),
        "backup_dir": str(backups_dir),
    }


def decrypt_db(
    db_path: Path,
    passphrase: str,
    vault_path: "Path | None" = None,
) -> dict:
    """
    Decrypt the memory DB, vault and backups.

    The passphrase is validated against the stored test vector BEFORE any file
    is touched, and every plaintext is staged before any is moved into place,
    so a wrong passphrase or a corrupt member is a complete no-op — never a
    half-decrypted directory with the marker still in place.

    If a plaintext ``memory.db`` already exists beside the ciphertext (for
    example a write that slipped through while locked), decryption stops
    rather than overwriting it.

    Returns {"decrypted_files": int}.
    Raises ValueError if passphrase is wrong.
    """
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("cryptography package not installed. Run: pip install entropicmem[security]")

    if not is_encrypted(db_path):
        return {"decrypted_files": 0, "message": "Not encrypted"}

    if db_path.exists():
        raise RuntimeError(
            f"a plaintext database already exists at {db_path}; refusing to overwrite it — "
            "move it aside and retry 'entropicmem security disable'"
        )

    vault_dir = _vault_dir(db_path, vault_path)
    salt_path = db_path.parent / SALT_FILE
    if not salt_path.exists():
        raise RuntimeError("Salt file missing — cannot decrypt")

    salt = salt_path.read_bytes()
    fernet = _get_fernet(passphrase, salt)

    # Validate the passphrase against the known test vector BEFORE mutating
    # anything; only then decrypt all files.
    _validate_passphrase(fernet, db_path, vault_dir)
    ciphertexts = _ciphertext_files(db_path, vault_dir)

    staging = _staging_dir(db_path)
    try:
        staged = []
        for i, enc_path in enumerate(ciphertexts):
            target = enc_path.with_suffix("")
            staged_path = staging / f"plain-{i:05d}"
            try:
                plaintext = fernet.decrypt(enc_path.read_bytes())
            except InvalidToken:
                raise ValueError(
                    f"Ciphertext verification failed for {enc_path.name} — cannot decrypt"
                )
            _write_private_bytes(staged_path, plaintext)
            staged.append((staged_path, target))

        for staged_path, target in staged:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged_path, target)

        (db_path.parent / ENCRYPTED_MARKER).unlink(missing_ok=True)
        salt_path.unlink(missing_ok=True)
        _fsync_dir(db_path.parent)

        for enc_path in ciphertexts:
            with contextlib.suppress(FileNotFoundError):
                enc_path.unlink()
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    return {"decrypted_files": len(ciphertexts)}


def fix_permissions(
    db_path: Path,
    vault_path: "Path | None" = None,
    index_db: "Path | None" = None,
) -> dict:
    """Apply the private-mode policy to an existing store (explicit opt-in).

    New writes are already private; this is the one-shot migration for a vault
    created before that policy existed. Returns the number of paths changed.
    """
    changed = 0

    def _tighten(path: Path, mode: int) -> None:
        nonlocal changed
        try:
            if path.exists() and (path.stat().st_mode & 0o777) != mode:
                chmod_posix(path, mode)
                changed += 1
        except OSError:
            pass

    if vault_path is not None and Path(vault_path).is_dir():
        for dirpath, _dirnames, filenames in os.walk(str(vault_path)):
            _tighten(Path(dirpath), 0o700)
            for name in filenames:
                if name.endswith((".md", ".md.enc")):
                    _tighten(Path(dirpath) / name, 0o600)

    if index_db is not None:
        _tighten(Path(index_db), 0o600)
    _tighten(db_path.parent / SALT_FILE, 0o600)
    _tighten(db_path.parent / ENCRYPTED_MARKER, 0o600)
    for enc_path in db_path.parent.glob("*.enc"):
        _tighten(enc_path, 0o600)
    if vault_path is not None and Path(vault_path).is_dir():
        for enc_path in Path(vault_path).rglob("*.enc"):
            _tighten(enc_path, 0o600)
    return {"changed": changed}


def security_status(db_path: Path) -> dict:
    """Report encryption status."""
    encrypted = is_encrypted(db_path)
    result: dict = {
        "encrypted": encrypted,
        "crypto_available": CRYPTO_AVAILABLE,
    }
    if encrypted:
        marker_path = db_path.parent / ENCRYPTED_MARKER
        try:
            marker = json.loads(marker_path.read_text())
            result["encrypted_files"] = marker.get("files", "unknown")
        except Exception:
            result["encrypted_files"] = "unknown"
    return result
