"""
security.py — Encryption at rest for EntropicMem (Phase 11.1).

Uses Fernet symmetric encryption with PBKDF2-derived keys.
No key material is stored on disk; the passphrase is required
to encrypt/decrypt. While encrypted, the engine cannot open the DB.

Only files EntropicMem explicitly owns are encrypted or cleaned up (see
:mod:`em_internal.ownership`): the configured store, EntropicMem vault files,
and BackupManager/pre-migration backups.  Unrelated notes, foreign ``*.enc``
files and hand-made files in ``backups/`` are left byte-for-byte alone.  Every
destination is collision-checked before anything is changed.  Legacy
version-1 markers (written by 3.0.4 through 3.1.0, which encrypted all vault
files regardless of author) are restored by decrypting every vault/backup
``*.enc`` under the old key, with the marker, salt and ciphertexts preserved
until the marker's file count is fully accounted for.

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
from pathlib import Path, PurePosixPath

from em.util.atomic import atomic_write
from em.util.fsperm import chmod_posix
from em_internal.ownership import (
    is_owned_backup_relpath,
    is_owned_vault_relpath,
    owned_backup_ciphertext_files,
    owned_backup_files,
    owned_vault_ciphertext_files,
    owned_vault_files,
)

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

# Marker format 2 lists every encrypted file by root + relative path, so
# decryption and cleanup act only on files this encryption run created.
MARKER_VERSION = 2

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


def _encrypted_path(source: Path) -> Path:
    return Path(str(source) + ".enc")


def _plaintext_path(enc_path: Path) -> Path:
    text = str(enc_path)
    if text.endswith(".enc"):
        return Path(text[: -len(".enc")])
    return enc_path.with_suffix("")


def _store_targets(db_path: Path) -> tuple:
    return (
        db_path,
        db_path.with_name(db_path.name + "-wal"),
        db_path.with_name(db_path.name + "-shm"),
    )


def _owned_store_paths(db_path: Path) -> list:
    out = []
    for path in _store_targets(db_path):
        if path.is_file() and not path.is_symlink():
            out.append(path)
    return out


def _walk_regular_files(root: Path):
    """Yield regular files under *root*, never following symlinks."""
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=False):
        base = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not (base / name).is_symlink()
        )
        for name in sorted(filenames):
            path = base / name
            if path.is_symlink() or not path.is_file():
                continue
            yield path


def _legacy_candidate_ciphertexts(db_path: Path, vault_dir: Path) -> list:
    """Every ``*.enc`` path an older (version-1 marker) release could produce.

    3.0.4 encrypted the store database and every vault ``*.md``; 3.0.6 and
    3.1.0 encrypted the database plus every regular vault file and every
    regular file under ``backups/``.  A candidate is only restored when it
    decrypts with the legacy key, so a foreign ``*.enc`` is left untouched.
    """
    files: list = []
    seen: set = set()

    def add(path: Path) -> None:
        if not path.is_file() or path.is_symlink():
            return
        key = str(path)
        if key not in seen:
            seen.add(key)
            files.append(path)

    for target in _store_targets(db_path):
        add(_encrypted_path(target))
    for root in (vault_dir, _backup_dir(db_path)):
        for path in _walk_regular_files(root):
            if path.name.endswith(".enc"):
                add(path)
    return files


def _owned_plaintext_entries(db_path: Path, vault_path: "Path | None" = None) -> list:
    """(root, relative posix path, absolute path) for owned existing plaintext files."""
    entries: list = []
    store_root = db_path.parent
    for path in _owned_store_paths(db_path):
        relative = path.relative_to(store_root).as_posix()
        entries.append(("store", relative, path))
    vault_dir = _vault_dir(db_path, vault_path)
    if vault_dir.is_dir():
        for path in owned_vault_files(vault_dir):
            relative = path.relative_to(vault_dir).as_posix()
            entries.append(("vault", relative, path))
    backups_dir = _backup_dir(db_path)
    if backups_dir.is_dir():
        for path in owned_backup_files(backups_dir):
            relative = path.relative_to(backups_dir).as_posix()
            entries.append(("backups", relative, path))
    return entries


def _roots(db_path: Path, vault_dir: Path) -> dict:
    return {
        "store": db_path.parent,
        "vault": vault_dir,
        "backups": _backup_dir(db_path),
    }


def _read_marker(db_path: Path) -> dict:
    try:
        marker = json.loads((db_path.parent / ENCRYPTED_MARKER).read_text())
    except Exception:
        return {}
    return marker if isinstance(marker, dict) else {}


def _declared_entries(db_path: Path, vault_dir: Path, marker: dict) -> "list | None":
    """The marker's explicit encrypted-file list, or ``None`` for legacy markers.

    Each entry is ``(root, relative posix path, resolved target path)``.  Paths
    are validated so a damaged or edited marker can never point outside the
    store, vault or backup directory.
    """
    raw = marker.get("encrypted")
    if raw is None:
        return None  # v1 marker: no file list, use the ownership rules
    if not isinstance(raw, list):
        raise RuntimeError("invalid encryption marker: 'encrypted' must be a list")
    roots = _roots(db_path, vault_dir)
    allowed_store = {
        db_path.name,
        db_path.name + "-wal",
        db_path.name + "-shm",
    }
    entries = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise RuntimeError("invalid encryption marker entry")
        root = item.get("root")
        path = item.get("path")
        if root not in roots or not isinstance(path, str) or not path:
            raise RuntimeError("invalid encryption marker entry")
        pure = PurePosixPath(path)
        if pure.is_absolute() or not pure.parts or ".." in pure.parts:
            raise RuntimeError(f"invalid encryption marker path: {path!r}")
        relative = Path(*pure.parts)
        if root == "store" and relative.as_posix() not in allowed_store:
            raise RuntimeError(f"invalid encryption marker store path: {path!r}")
        if root == "backups" and not is_owned_backup_relpath(relative):
            raise RuntimeError(f"invalid encryption marker backup path: {path!r}")
        if root == "vault" and not (
            is_owned_vault_relpath(relative) or relative.suffix == ".md"
        ):
            raise RuntimeError(f"invalid encryption marker vault path: {path!r}")
        key = (root, relative.as_posix())
        if key in seen:
            raise RuntimeError(f"duplicate encryption marker path: {path!r}")
        seen.add(key)
        target = roots[root].joinpath(*pure.parts)
        entries.append((root, relative.as_posix(), target))
    return entries


def _legacy_ciphertext_pairs(
    db_path: Path, vault_dir: Path, fernet: "Fernet | None" = None
) -> list:
    """Ciphertexts belonging to a v1 marker that listed no paths.

    Old versions (3.0.4 through 3.1.0) encrypted the store database, every
    regular vault file (3.0.4: every ``*.md``) and, from 3.0.6, every regular
    file under ``backups/``, regardless of who authored a note.  When *fernet*
    is supplied, every ``*.enc`` on that old encryption surface that decrypts
    under the legacy key is part of the old encrypted set and is restored even
    without EntropicMem ownership frontmatter.  A foreign ``*.enc`` that does
    not decrypt under this key is left byte-for-byte alone.  With
    ``fernet=None`` (remnant cleanup without a passphrase), only path-exact
    store ciphertexts and path-owned vault/backup ciphertexts are returned.
    """
    pairs: list = []
    seen: set = set()

    def add(enc: Path, target: Path) -> None:
        key = str(enc)
        if enc.is_file() and not enc.is_symlink() and key not in seen:
            seen.add(key)
            pairs.append((enc, target))

    for target in _store_targets(db_path):
        add(_encrypted_path(target), target)

    if fernet is None:
        backups_dir = _backup_dir(db_path)
        for enc in owned_backup_ciphertext_files(backups_dir):
            add(enc, _plaintext_path(enc))
        if vault_dir.is_dir():
            for enc in owned_vault_ciphertext_files(vault_dir):
                add(enc, _plaintext_path(enc))
        return pairs

    for enc in _legacy_candidate_ciphertexts(db_path, vault_dir):
        if str(enc) in seen:
            continue
        try:
            fernet.decrypt(enc.read_bytes())
        except Exception:
            continue
        add(enc, _plaintext_path(enc))
    return pairs


def _declared_ciphertext_pairs(db_path: Path, entries: list) -> list:
    pairs = []
    for _root, _rel, target in entries:
        enc = _encrypted_path(target)
        if not enc.is_file() or enc.is_symlink():
            raise RuntimeError(f"encrypted file missing: {enc}")
        pairs.append((enc, target))
    return pairs


def _probe_ciphertexts(db_path: Path, vault_dir: Path, declared: "list | None") -> list:
    if declared is not None:
        out = []
        for _root, _rel, target in declared:
            enc = _encrypted_path(target)
            if enc.is_file() and not enc.is_symlink():
                out.append(enc)
        return out
    return _legacy_candidate_ciphertexts(db_path, vault_dir)


def _legacy_file_count(marker: dict) -> "int | None":
    files = marker.get("files") if isinstance(marker, dict) else None
    if isinstance(files, int) and not isinstance(files, bool) and files >= 0:
        return files
    return None


def _assert_legacy_files_accounted(pairs: list, marker: dict) -> None:
    """Refuse to discard legacy recovery metadata while files are unaccounted.

    A v1 marker has no path list, only the count of files the old encryption
    run covered.  Every legacy ciphertext that decrypts under the legacy key
    is in *pairs*; a smaller count means a member is missing, damaged or is an
    unrelated ``*.enc`` we cannot distinguish.  Leave the marker, salt and all
    ciphertexts in place so the old encrypted set can still be recovered.
    """
    expected = _legacy_file_count(marker)
    if expected is None:
        raise RuntimeError(
            "legacy encryption marker has no encrypted-file count; cannot account for "
            "the old encrypted set — refusing to discard recovery metadata "
            f"({ENCRYPTED_MARKER} and {SALT_FILE} were preserved)"
        )
    if len(pairs) < expected:
        raise RuntimeError(
            f"legacy encryption marker lists {expected} encrypted file(s) but only "
            f"{len(pairs)} could be accounted for — refusing to discard recovery metadata "
            f"({ENCRYPTED_MARKER} and {SALT_FILE} were preserved); restore or repair the "
            "missing ciphertext(s) and retry"
        )


def _validate_passphrase(
    fernet: "Fernet",
    db_path: Path,
    vault_dir: Path,
    declared: "list | None" = None,
) -> None:
    """Raise ValueError unless ``fernet`` matches the stored test vector.

    encrypt_db embeds a Fernet token over the known ``_VERIFIER_PLAINTEXT`` in
    the marker file. Markers written by older versions carry no verifier; for
    those, the first owned ciphertext that decrypts in memory proves the
    passphrase. Both paths are read-only: nothing on disk is modified before
    the passphrase is proven correct.
    """
    marker = _read_marker(db_path)
    verifier = marker.get(_VERIFIER_KEY) if isinstance(marker, dict) else None
    if verifier:
        token = verifier.encode("ascii") if isinstance(verifier, str) else bytes(verifier)
        try:
            plain = fernet.decrypt(token)
        except InvalidToken:
            raise ValueError("Wrong passphrase — cannot decrypt")
        if plain != _VERIFIER_PLAINTEXT:
            raise ValueError("Encryption verifier mismatch — cannot decrypt")
        return
    candidates = _probe_ciphertexts(db_path, vault_dir, declared)
    if not candidates:
        return
    for probe in candidates:
        try:
            fernet.decrypt(probe.read_bytes())
            return
        except Exception:
            continue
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


def _remove_plaintext_remnants(db_path: Path, vault_path: "Path | None" = None) -> list:
    """Drop plaintext left beside our ciphertext by an interrupted encrypt run.

    A completed marker means the listed ciphertexts are authoritative; their
    plaintext counterparts can only be remnants from the crash window between
    writing the marker and unlinking the originals. Unlisted ``*.enc`` files are
    never paired with or delete a plaintext file.
    """
    vault_dir = _vault_dir(db_path, vault_path)
    removed = []
    marker = _read_marker(db_path)
    try:
        declared = _declared_entries(db_path, vault_dir, marker)
    except RuntimeError:
        declared = None
    if declared is not None:
        targets = [target for _root, _rel, target in declared]
        encrypteds = [_encrypted_path(target) for target in targets]
    else:
        pairs = _legacy_ciphertext_pairs(db_path, vault_dir, fernet=None)
        targets = [target for _, target in pairs]
        encrypteds = [enc for enc, _ in pairs]
    for enc, target in zip(encrypteds, targets):
        if enc.is_file() and target.is_file() and not target.is_symlink():
            with contextlib.suppress(FileNotFoundError):
                target.unlink()
                removed.append(target)
    return removed


def encrypt_file(path: Path, fernet: "Fernet") -> None:
    """Encrypt a file in-place, replacing it with a private .enc version."""
    enc_path = _encrypted_path(path)
    if enc_path.exists() or enc_path.is_symlink():
        raise RuntimeError(f"encryption refused: file already exists: {enc_path}")
    data = path.read_bytes()
    encrypted = fernet.encrypt(data)
    _write_private_bytes(enc_path, encrypted)
    path.unlink()  # remove plaintext


def decrypt_file(enc_path: Path, fernet: "Fernet") -> Path:
    """Decrypt a .enc file back to its original path.

    The target is collision-checked before anything is written. The ciphertext
    is decrypted in memory first and only then written, so an InvalidToken
    (wrong passphrase / corrupt token) never modifies the filesystem. The
    plaintext is written atomically with mode 0600. See the module docstring
    for the plaintext-remnant caveat.
    """
    original_path = _plaintext_path(enc_path)
    if original_path.exists() or original_path.is_symlink():
        raise RuntimeError(f"decryption refused: file already exists: {original_path}")
    data = enc_path.read_bytes()
    decrypted = fernet.decrypt(data)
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
    Encrypt the owned files of the store directory at rest.

    Covers the memory DB (after checkpointing its WAL), EntropicMem-owned vault
    files, and owned backup files under ``backups/``. The derived ``index.db``
    (plus its ``-wal``/``-shm``) is deleted after the marker lands; it is
    rebuilt by ``entropicmem index refresh``.

    Every destination is checked for a collision before the WAL is checkpointed
    or any file is written. All ciphertexts are staged first; the originals are
    only unlinked after the salt and marker are durable. A failure before that
    point leaves the directory exactly as it was.

    Returns a summary dict including ``encrypted_files``, ``salt`` and the
    coverage counts.
    Raises RuntimeError if cryptography is unavailable or a target exists.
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

    def collisions(entries: list) -> list:
        found = []
        for _root, _rel, source in entries:
            destination = _encrypted_path(source)
            if destination.exists() or destination.is_symlink():
                found.append(destination)
        for artifact in (
            db_path.parent / SALT_FILE,
            db_path.parent / ENCRYPTED_MARKER,
        ):
            if (artifact.exists() or artifact.is_symlink()) and artifact not in found:
                found.append(artifact)
        return found

    entries = _owned_plaintext_entries(db_path, vault_dir)
    found = collisions(entries)
    if found:
        raise RuntimeError(
            "encryption refused: target file(s) already exist: "
            + ", ".join(str(p) for p in found)
        )

    # A live WAL can hold committed pages not yet in memory.db; fold it in so
    # the single ciphertext carries the complete database. This is the first
    # mutation, so it runs only after the collision check above.
    _checkpoint_wal(db_path)
    entries = _owned_plaintext_entries(db_path, vault_dir)
    found = collisions(entries)
    if found:
        raise RuntimeError(
            "encryption refused: target file(s) already exist: "
            + ", ".join(str(p) for p in found)
        )

    sources = [source for _root, _rel, source in entries]
    vault_count = sum(1 for root, _rel, _source in entries if root == "vault")
    backup_count = sum(1 for root, _rel, _source in entries if root == "backups")

    salt = os.urandom(16)
    fernet = _get_fernet(passphrase, salt)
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
            {
                "version": MARKER_VERSION,
                "files": len(sources),
                _VERIFIER_KEY: verifier,
                "encrypted": [
                    {"root": root, "path": rel} for root, rel, _source in entries
                ],
            }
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
    Decrypt the memory DB, owned vault files and owned backups.

    The passphrase is validated against the stored test vector BEFORE any file
    is touched, every destination is collision-checked before anything is
    staged, and every plaintext is staged before any is moved into place, so a
    wrong passphrase, a corrupt member or an existing plaintext target is a
    complete no-op — never a half-decrypted directory with the marker still in
    place.

    Version-1 (legacy) markers list no paths.  Old releases encrypted every
    vault file (3.0.4: every ``*.md``; 3.0.6/3.1.0: every regular file) and
    backups, regardless of author, so every ``*.enc`` that decrypts under the
    legacy key is restored even without EntropicMem ownership frontmatter;
    unrelated foreign encrypted files are left untouched.  The legacy marker's
    file count must be accounted for before the marker and salt are removed —
    if any file is missing or damaged they are preserved for recovery.

    If a plaintext file already exists at any restore target (for example
    ``memory.db`` written while locked, or a vault note restored by hand),
    decryption stops rather than overwriting it.

    Returns {"decrypted_files": int}.
    Raises ValueError if passphrase is wrong.
    """
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("cryptography package not installed. Run: pip install entropicmem[security]")

    if not is_encrypted(db_path):
        return {"decrypted_files": 0, "message": "Not encrypted"}

    if db_path.exists() or db_path.is_symlink():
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
    marker = _read_marker(db_path)
    declared = _declared_entries(db_path, vault_dir, marker)

    # Validate the passphrase against the known test vector BEFORE mutating
    # anything; only then resolve the owned ciphertexts.
    _validate_passphrase(fernet, db_path, vault_dir, declared)
    if declared is not None:
        pairs = _declared_ciphertext_pairs(db_path, declared)
    else:
        pairs = _legacy_ciphertext_pairs(db_path, vault_dir, fernet)
        _assert_legacy_files_accounted(pairs, marker)

    collisions = [
        target for _enc, target in pairs if target.exists() or target.is_symlink()
    ]
    if collisions:
        if db_path in collisions:
            raise RuntimeError(
                f"a plaintext database already exists at {db_path}; refusing to overwrite it — "
                "move it aside and retry 'entropicmem security disable'"
            )
        raise RuntimeError(
            "decryption refused: plaintext file(s) already exist: "
            + ", ".join(str(p) for p in collisions)
        )

    staging = _staging_dir(db_path)
    try:
        staged = []
        for i, (enc_path, target) in enumerate(pairs):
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

        for enc_path, _target in pairs:
            with contextlib.suppress(FileNotFoundError):
                enc_path.unlink()
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    return {"decrypted_files": len(pairs)}


def fix_permissions(
    db_path: Path,
    vault_path: "Path | None" = None,
    index_db: "Path | None" = None,
) -> dict:
    """Apply the private-mode policy to an existing store (explicit opt-in).

    New writes are already private; this is the one-shot migration for a store
    created before that policy existed. Only EntropicMem-owned vault files,
    their parent directories, the store's own encryption artefacts and the
    configured index are tightened; unrelated vault files keep their modes.
    Returns the number of paths changed.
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

    vault_dir = Path(vault_path) if vault_path is not None else None
    encrypted = is_encrypted(db_path)
    declared = None
    if encrypted:
        marker = _read_marker(db_path)
        try:
            declared = _declared_entries(db_path, _vault_dir(db_path, vault_dir), marker)
        except RuntimeError:
            declared = None

    if vault_dir is not None and vault_dir.is_dir():
        if encrypted and declared is not None:
            vault_targets = [
                _encrypted_path(target)
                for root, _rel, target in declared
                if root == "vault" and _encrypted_path(target).is_file()
            ]
        else:
            vault_targets = [
                *owned_vault_files(vault_dir),
                *owned_vault_ciphertext_files(vault_dir),
            ]
        directories = set()
        for path in vault_targets:
            _tighten(path, 0o600)
            parent = path.parent
            while True:
                directories.add(parent)
                if parent == vault_dir or parent == parent.parent:
                    break
                parent = parent.parent
        for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            _tighten(directory, 0o700)

    if index_db is not None:
        _tighten(Path(index_db), 0o600)
    _tighten(db_path.parent / SALT_FILE, 0o600)
    _tighten(db_path.parent / ENCRYPTED_MARKER, 0o600)

    store_artefacts = []
    if encrypted:
        store_artefacts.extend(
            _encrypted_path(path) for path in _owned_store_paths(db_path)
        )
        if declared is not None:
            store_artefacts.extend(
                _encrypted_path(target)
                for root, _rel, target in declared
                if root == "backups" and _encrypted_path(target).is_file()
            )
        else:
            store_artefacts.extend(owned_backup_ciphertext_files(_backup_dir(db_path)))
    for path in store_artefacts:
        if path.is_file():
            _tighten(path, 0o600)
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
