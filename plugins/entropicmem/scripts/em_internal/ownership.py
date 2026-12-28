"""Explicit ownership rules for vault, backup and store files.

Encryption, plaintext-remnant cleanup, permission tightening and capsule
export/import must only touch files EntropicMem itself created.  A configured
vault can also contain unrelated Markdown notes and another tool's encrypted
files, and a ``backups/`` directory can hold hand-made copies; treating every
file under those roots as ours would encrypt, delete or overwrite someone
else's data.

The rules here are deliberately conservative:

* vault: the seeded root/template/Core files, generated domain ``Index.md``
  maps, ``Core/.history`` snapshots, and any Markdown file whose frontmatter
  carries an ``entropic_*`` key or whose body carries an EntropicMem auto
  section marker;
* backups: BackupManager snapshot directories and their known member names,
  legacy flat snapshot pairs (``<reason>-<stamp>...db/.json``), v2
  ``memory_<stamp>.db`` backups and pre-migrate/pre-restore safety copies;
* everything else is not ours and is left alone.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath
from typing import List, Union

__all__ = [
    "OWNED_VAULT_FILES",
    "OWNED_BACKUP_SNAPSHOT_FILES",
    "vault_owned_content",
    "is_owned_vault_file",
    "owned_vault_files",
    "owned_vault_ciphertext_files",
    "is_owned_vault_relpath",
    "is_owned_backup_relpath",
    "owned_backup_files",
    "owned_backup_ciphertext_files",
]

#: Exact vault-relative paths EntropicMem creates itself.
OWNED_VAULT_FILES = frozenset(
    {
        "AGENTS.md",
        "SCHEMA.md",
        "index.md",
        "log.md",
        "Wiki-Cache.md",
        "Core/Persona.md",
        "Core/User_Profile.md",
        "templates/permanent.md",
        "templates/literature.md",
        "templates/moc.md",
        "templates/index.md",
    }
)

#: File names BackupManager writes inside a snapshot directory (plus WAL/SHM
#: companions from the raw pre-restore safety copy).
OWNED_BACKUP_SNAPSHOT_FILES = frozenset(
    {
        "manifest.json",
        "memory.db",
        "index.db",
        "memory.db-wal",
        "memory.db-shm",
        "index.db-wal",
        "index.db-shm",
    }
)

_SNAPSHOT_STAMP = r"\d{8}-\d{6}-\d{3}"
_SNAPSHOT_NAME_RE = re.compile(
    rf"^[a-z0-9][a-z0-9-]{{0,63}}-{_SNAPSHOT_STAMP}(?:-\d+)?$"
)
_SNAPSHOT_FLAT_RE = re.compile(
    rf"^[a-z0-9][a-z0-9-]{{0,63}}-{_SNAPSHOT_STAMP}(?:-\d+)?\.(?:db|json)$"
)
_V2_BACKUP_RE = re.compile(r"^memory_\d{8}_\d{6}(?:_\d+)?\.db$")
_LEGACY_SAFETY_RE = re.compile(r"^pre-(?:migrate|restore)[A-Za-z0-9._-]*\.(?:db|json)$")

_OWNED_MARKER = b"<!-- entropicmem:auto:"
_DOMAIN_MOC_MARKER = b"> Auto-generated MOC."
_OWNED_FRONTMATTER_RE = re.compile(
    rb"(?m)^(?:entropic_id|entropic_entity|entropic_vault)\s*:"
)
_FRONTMATTER_RE = re.compile(
    rb"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL
)


def _rel_parts(relative: Union[Path, str]) -> tuple:
    text = str(relative).replace("\\", "/")
    pure = PurePosixPath(text)
    return tuple(part for part in pure.parts if part not in ("", "."))


def _frontmatter(data: bytes):
    match = _FRONTMATTER_RE.match(data[:65536])
    return match.group(1) if match else None


def _is_domain_index(rel_parts: tuple, data: bytes) -> bool:
    if len(rel_parts) != 2 or rel_parts[1] != "Index.md":
        return False
    if _DOMAIN_MOC_MARKER in data:
        return True
    fm = _frontmatter(data)
    if fm is None:
        return False
    return bool(re.search(rb"(?m)^type:\s*[\"']?index[\"']?\s*$", fm) and b"source:" in fm)


def vault_owned_content(relative: Union[Path, str], data: bytes) -> bool:
    """True when vault-relative *relative* with these bytes is ours."""
    parts = _rel_parts(relative)
    if not parts or ".." in parts:
        return False
    rel = "/".join(parts)
    if rel in OWNED_VAULT_FILES:
        return True
    if len(parts) == 3 and parts[0] == "Core" and parts[1] == ".history":
        return True
    if parts[-1].endswith(".enc") or not parts[-1].endswith(".md"):
        return False
    if _is_domain_index(parts, data):
        return True
    if _OWNED_MARKER in data:
        return True
    fm = _frontmatter(data)
    if fm is not None and _OWNED_FRONTMATTER_RE.search(fm):
        return True
    return False


def is_owned_vault_relpath(relative: Union[Path, str]) -> bool:
    """Path-only ownership for a vault file (content not inspected).

    Used for legacy encryption markers that listed no paths; content-based
    ownership still checks note frontmatter and auto markers separately.
    """
    parts = _rel_parts(relative)
    if not parts or ".." in parts:
        return False
    rel = "/".join(parts)
    if rel in OWNED_VAULT_FILES:
        return True
    if len(parts) == 3 and parts[0] == "Core" and parts[1] == ".history":
        return True
    if len(parts) == 2 and parts[1] == "Index.md":
        return True
    return False


def _walk_files_no_symlinks(root: Path):
    """Yield regular files under *root*, never following symlinks."""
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


def is_owned_vault_file(vault_dir: Union[Path, str], relative: Union[Path, str]) -> bool:
    root = Path(vault_dir)
    target = root.joinpath(*_rel_parts(relative))
    if target.is_symlink() or not target.is_file():
        return False
    try:
        data = target.read_bytes()
    except OSError:
        return False
    return vault_owned_content(relative, data)


def owned_vault_files(vault_dir: Union[Path, str]) -> List[Path]:
    """Existing plaintext vault files EntropicMem owns, sorted."""
    root = Path(vault_dir)
    if not root.is_dir():
        return []
    out: List[Path] = []
    for path in _walk_files_no_symlinks(root):
        try:
            relative = path.relative_to(root)
            data = path.read_bytes()
        except OSError:
            continue
        if vault_owned_content(relative, data):
            out.append(path)
    return sorted(out)


def owned_vault_ciphertext_files(vault_dir: Union[Path, str]) -> List[Path]:
    """Existing ``*.enc`` vault files whose stripped path is path-owned."""
    root = Path(vault_dir)
    if not root.is_dir():
        return []
    out: List[Path] = []
    for path in _walk_files_no_symlinks(root):
        if not path.name.endswith(".enc"):
            continue
        relative = path.relative_to(root)
        plain = Path(str(relative)[: -len(".enc")])
        if is_owned_vault_relpath(plain):
            out.append(path)
    return sorted(out)


def _backup_rel_owned(parts: tuple) -> bool:
    if not parts or ".." in parts:
        return False
    if len(parts) == 1:
        name = parts[0]
        return bool(
            _SNAPSHOT_FLAT_RE.fullmatch(name)
            or _V2_BACKUP_RE.fullmatch(name)
            or _LEGACY_SAFETY_RE.fullmatch(name)
        )
    if len(parts) == 2:
        parent, name = parts
        return bool(_SNAPSHOT_NAME_RE.fullmatch(parent) and name in OWNED_BACKUP_SNAPSHOT_FILES)
    return False


def is_owned_backup_relpath(relative: Union[Path, str]) -> bool:
    """True when backups-relative *relative* matches an owned backup shape."""
    return _backup_rel_owned(_rel_parts(relative))


def owned_backup_files(backup_dir: Union[Path, str]) -> List[Path]:
    """Existing plaintext backup files owned by BackupManager/v2 backups."""
    root = Path(backup_dir)
    if not root.is_dir():
        return []
    out: List[Path] = []
    for entry in sorted(root.iterdir()):
        if entry.is_symlink():
            continue
        if entry.is_dir():
            if not _SNAPSHOT_NAME_RE.fullmatch(entry.name):
                continue
            for child in sorted(entry.iterdir()):
                if child.is_symlink() or not child.is_file():
                    continue
                if child.name in OWNED_BACKUP_SNAPSHOT_FILES:
                    out.append(child)
        elif entry.is_file():
            if is_owned_backup_relpath(Path(entry.name)):
                out.append(entry)
    return sorted(out)


def owned_backup_ciphertext_files(backup_dir: Union[Path, str]) -> List[Path]:
    """Existing ``*.enc`` backup files whose stripped path is owned."""
    root = Path(backup_dir)
    if not root.is_dir():
        return []
    out: List[Path] = []
    for entry in sorted(root.iterdir()):
        if entry.is_symlink():
            continue
        candidates = []
        if entry.is_dir():
            if not _SNAPSHOT_NAME_RE.fullmatch(entry.name):
                continue
            candidates = [
                child
                for child in sorted(entry.iterdir())
                if not child.is_symlink() and child.is_file()
            ]
        elif entry.is_file():
            candidates = [entry]
        for path in candidates:
            if not path.name.endswith(".enc"):
                continue
            relative = path.relative_to(root)
            plain = Path(str(relative)[: -len(".enc")])
            if is_owned_backup_relpath(plain):
                out.append(path)
    return sorted(out)
