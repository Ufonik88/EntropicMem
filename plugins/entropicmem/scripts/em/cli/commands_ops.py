"""Capsule/export/import, audit, pending, doctor, migration, worker and shared-store CLI commands."""

# ruff: noqa: E402

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import Any

# Scripts dir on sys.path for the bare modules (memory_engine, em_internal, ...).
_SCRIPT_DIR = Path(__file__).resolve().parents[2]
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from em.store.db import open_db  # noqa: E402 (audit verify opens read-only)
from em.util.fsperm import chmod_posix  # noqa: E402 (private capsule mode)
from em_internal.ownership import owned_vault_files, vault_owned_content  # noqa: E402
from em_internal.vault import (  # noqa: E402
    hermes_home_path,
)
from memory_engine import MemoryEngine  # noqa: E402

from .common import (  # noqa: F401
    _SEED_FILES,
    _V3_UNAVAILABLE,
    MAX_FETCH_REDIRECTS,
    _append_env,
    _engine,
    _memory_db_path,
    _refuse_on_v3,
    _resolve_env,
    _store_is_v3,
    _write_template,
    safe_fetch,
    validate_domain,
    validate_entropic_id,
    validate_url,
)

MANIFEST_VERSION = 2

_DoctorCheck = tuple[str, str, str]

def cmd_security(args) -> int:
    """Enable or disable encryption at rest (Phase 11.1)."""
    from em_internal.security import CRYPTO_AVAILABLE, decrypt_db, encrypt_db, security_status

    db_path = _memory_db_path()

    if args.security_command == "status":
        status = security_status(db_path)
        if not status["crypto_available"]:
            print("Encryption: UNAVAILABLE (install: pip install entropicmem[security])")
            return 0
        if status["encrypted"]:
            print(f"Encryption: ENABLED ({status.get('encrypted_files', '?')} files encrypted)")
        else:
            print("Encryption: DISABLED")
        return 0

    if args.security_command == "fix-permissions":
        from em_internal.security import fix_permissions

        vault_path, index_db = _resolve_env()
        result = fix_permissions(db_path, vault_path, index_db)
        print(f"Restricted {result['changed']} path(s) to private modes.")
        return 0

    if not CRYPTO_AVAILABLE:
        print("Error: cryptography package not installed.", file=sys.stderr)
        print("Install with: pip install entropicmem[security]", file=sys.stderr)
        return 1

    if args.security_command == "enable":
        import getpass
        passphrase = getpass.getpass("Enter encryption passphrase: ")
        confirm = getpass.getpass("Confirm passphrase: ")
        if passphrase != confirm:
            print("Error: passphrases do not match.", file=sys.stderr)
            return 1
        if len(passphrase) < 8:
            print("Error: passphrase must be at least 8 characters.", file=sys.stderr)
            return 1
        vault_path, index_db = _resolve_env()
        try:
            result = encrypt_db(db_path, passphrase, vault_path=vault_path, index_db=index_db)
            print(f"Encrypted {result['encrypted_files']} files. DB is now locked.")
            print(
                f"  Covered: memory database, {result.get('vault_files', 0)} vault file(s) "
                f"in {result.get('vault_path', vault_path)}, "
                f"{result.get('backup_files', 0)} backup file(s) in {result.get('backup_dir', '')}"
            )
            if result.get("index_removed"):
                print(
                    "  Removed derived index.db (plaintext); rebuild search with "
                    "'entropicmem index refresh' after disabling encryption."
                )
            print("You will need this passphrase to access your data.")
            return 0
        except Exception as e:
            print(f"Encryption failed: {e}", file=sys.stderr)
            return 1

    elif args.security_command == "disable":
        import getpass
        passphrase = getpass.getpass("Enter decryption passphrase: ")
        vault_path, _index_db = _resolve_env()
        try:
            result = decrypt_db(db_path, passphrase, vault_path=vault_path)
            print(f"Decrypted {result['decrypted_files']} files. DB is now accessible.")
            return 0
        except ValueError:
            print("Error: wrong passphrase.", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Decryption failed: {e}", file=sys.stderr)
            return 1

    else:
        print("Usage: entropicmem security enable|disable|status", file=sys.stderr)
        return 1

def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def _sqlite_snapshot(src: Path, dest: Path) -> None:
    """Live-copy a SQLite DB via the backup API (safe under concurrent writes).

    Explicit closes, not ``with``: a ``sqlite3`` connection's context manager
    manages a *transaction*, it never closes the handle — and on Windows an
    open handle on the staging file makes the export's TemporaryDirectory
    cleanup fail with WinError 32 (the EM-901 drill's capsule round-trip
    caught it; POSIX never notices).
    """
    src_conn = sqlite3.connect(str(src))
    dest_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dest_conn)
    finally:
        dest_conn.close()
        src_conn.close()

def _db_schema_versions(db_file: Path) -> dict:
    """Schema markers for the manifest: schema_info stamp + SQLite user_version."""
    conn = sqlite3.connect(str(db_file))
    try:
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        try:
            row = conn.execute(
                "SELECT schema_version, phase FROM schema_info ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        except sqlite3.OperationalError:
            row = None
        return {
            "user_version": int(user_version),
            "schema_version": int(row[0]) if row else None,
            "phase": int(row[1]) if row else None,
        }
    finally:
        conn.close()

def export_capsule(output: Path) -> dict:
    """Export memory capsule (live DB copies + vault + manifest v2) as tar.gz.

    EM-113: memory.db/index.db are copied through the SQLite backup API (a
    live-copy that stays consistent under concurrent writes), the vault is
    exported from its RESOLVED path, and the manifest carries schema versions
    plus a sha256 per exported file.
    """
    import tarfile
    from datetime import datetime, timezone

    db_path = _memory_db_path()
    vault_path, index_db = _resolve_env()
    output = Path(output).expanduser().resolve()

    if not db_path.exists():
        raise ValueError(f"memory DB not found at {db_path}")

    # Check if encrypted
    from em_internal.security import is_encrypted
    if is_encrypted(db_path):
        raise ValueError("DB is encrypted. Decrypt first with 'security disable'.")

    files: dict = {}
    with tarfile.open(str(output), "w:gz") as tar, tempfile.TemporaryDirectory() as staging:
        staging = Path(staging)
        for arcname, src in (("memory.db", db_path), ("index.db", index_db)):
            if not src.is_file():
                continue
            snap = staging / arcname
            _sqlite_snapshot(src, snap)
            tar.add(str(snap), arcname=arcname)
            files[arcname] = {"sha256": _sha256_file(snap), "size": snap.stat().st_size}

        has_vault = vault_path.is_dir()
        if has_vault:
            for p in owned_vault_files(vault_path):
                arcname = "vault/" + p.relative_to(vault_path).as_posix()
                tar.add(str(p), arcname=arcname)
                files[arcname] = {"sha256": _sha256_file(p), "size": p.stat().st_size}

        manifest = {
            "version": MANIFEST_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "db_path": db_path.name,
            "has_vault": has_vault,
            "schema_versions": {
                "memory": _db_schema_versions(staging / "memory.db") if (staging / "memory.db").is_file() else None,
                "index": _db_schema_versions(staging / "index.db") if (staging / "index.db").is_file() else None,
            },
            "files": files,
        }
        manifest_bytes = json.dumps(manifest, indent=2).encode()
        info = tarfile.TarInfo(name="manifest.json")
        info.size = len(manifest_bytes)
        tar.addfile(info, io.BytesIO(manifest_bytes))

    chmod_posix(output, 0o600)
    return {"output": str(output), "manifest": manifest}

def _validate_capsule_member(member) -> None:
    """EM-113: only plain regular files at safe relative paths may be extracted.

    Rejects symlinks, hardlinks, device files, absolute paths and any '..'
    component (zip-slip / tar-slip).
    """
    name = member.name
    parts = PurePosixPath(name).parts
    if not member.isfile() or name.startswith("/") or not parts or ".." in parts:
        raise ValueError(f"unsafe member in capsule: {name!r}")

def _provider_running(db_path: Path) -> bool:
    """True while a provider/MCP process holds a live lock for this store.

    Probes the per-process locks under ``<db dir>/live/`` (3.0.6 card 7.2)
    and the legacy ``<db>.lock``. Unlocked leftovers are removed.
    """
    from em.store.liveness import provider_running

    return provider_running(db_path)

def import_capsule(capsule_path: Path, *, trust_unverified: bool = False) -> dict:
    """Import a memory capsule from tar.gz.

    EM-113: fail-closed — refuses while a lock file exists or the provider is
    running, validates every member BEFORE extracting anything, verifies the
    manifest v2 sha256s, and extracts with tarfile's ``data`` filter.

    Capsule checksums prove integrity, not origin: the manifest travels with
    the payload. Import is therefore opt-in (``trust_unverified=True``, CLI
    ``--trust-unverified``) until a signed capsule format exists.
    """
    import tarfile

    capsule_path = Path(capsule_path).expanduser().resolve()
    if not capsule_path.is_file():
        raise ValueError(f"capsule not found: {capsule_path}")

    db_path = _memory_db_path()
    vault_path, index_db = _resolve_env()

    lock = db_path.parent / MemoryEngine.MIGRATION_LOCK_FILENAME
    if lock.exists():
        raise ValueError(f"import refused: {lock.name} present (entropicmem migrate running)")
    if _provider_running(db_path):
        raise ValueError("import refused: provider is running")

    with tarfile.open(str(capsule_path), "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            _validate_capsule_member(member)

        by_name = {m.name: m for m in members}
        manifest_member = by_name.get("manifest.json")
        if manifest_member is None:
            raise ValueError("invalid capsule (missing manifest.json)")
        manifest_file = tar.extractfile(manifest_member)
        if manifest_file is None:
            raise ValueError("invalid capsule (missing manifest.json)")
        manifest = json.loads(manifest_file.read())
        if not isinstance(manifest, dict):
            raise ValueError("invalid capsule (manifest is not an object)")
        expected = manifest.get("files") or {}

        if not trust_unverified:
            raise ValueError(
                "capsule is not signed; import is refused unless its contents are "
                "trusted (re-run with --trust-unverified)"
            )

        with tempfile.TemporaryDirectory() as staging:
            staging = Path(staging)
            if hasattr(tarfile, "data_filter"):
                tar.extractall(path=str(staging), members=members, filter="data")
            else:  # pragma: no cover - Python < 3.12
                tar.extractall(path=str(staging), members=members)  # nosec B202 -- members validated above

            # Verify checksums BEFORE anything reaches its final target
            for member in members:
                if member.name == "manifest.json":
                    continue
                want = (expected.get(member.name) or {}).get("sha256")
                if not want:
                    raise ValueError(f"invalid capsule (no checksum for {member.name!r})")
                if _sha256_bytes((staging / member.name).read_bytes()) != want:
                    raise ValueError(f"checksum mismatch for {member.name!r}")

            # Chunk 51: checksums prove integrity, not compatibility. A store
            # newer than this build is refused (the target would be replaced
            # with something this code cannot serve), a versioned store must
            # actually be ours, and an existing target is backed up before it
            # is replaced — the old store used to vanish unrecoverably.
            staged_db = staging / "memory.db"
            if staged_db.is_file():
                from em.store.migrations import LATEST as _LATEST

                version_conn = sqlite3.connect(str(staged_db))
                try:
                    store_version = int(
                        version_conn.execute("PRAGMA user_version").fetchone()[0]
                    )
                    if store_version > _LATEST:
                        raise ValueError(
                            f"capsule's memory.db has schema user_version={store_version}, "
                            f"newer than this build (latest={_LATEST}); refusing the import"
                        )
                    if store_version >= 1:
                        tables = {
                            row[0]
                            for row in version_conn.execute(
                                "SELECT name FROM sqlite_master WHERE type='table'"
                            )
                        }
                        if "memories" not in tables:
                            raise ValueError(
                                "capsule's memory.db reports a schema version but has "
                                "no v3 `memories` table; it is not an EntropicMem store"
                            )
                finally:
                    version_conn.close()

            # Restore only EntropicMem-owned vault files, and refuse to overwrite
            # a different existing file at the target path. Checked before the
            # pre-import backup or any replacement writes anything.
            vault_targets: dict[str, Path] = {}
            for member in members:
                name = member.name
                if name == "manifest.json" or name in ("memory.db", "index.db"):
                    continue
                if not name.startswith("vault/"):
                    raise ValueError(f"unexpected member in capsule: {name!r}")
                rel_text = name[len("vault/"):]
                if not rel_text:
                    raise ValueError(f"invalid vault member in capsule: {name!r}")
                rel = PurePosixPath(rel_text)
                staged_member = staging / name
                if not staged_member.is_file():
                    raise ValueError(f"invalid vault member in capsule: {name!r}")
                data = staged_member.read_bytes()
                if not vault_owned_content(Path(*rel.parts), data):
                    raise ValueError(
                        f"capsule member {name!r} is not an EntropicMem-owned vault file"
                    )
                target = vault_path.joinpath(*rel.parts)
                try:
                    target.resolve().relative_to(vault_path.resolve())
                except ValueError:
                    raise ValueError(f"vault member escapes the vault: {name!r}")
                if target.exists() or target.is_symlink():
                    if target.is_symlink() or not target.is_file():
                        raise ValueError(
                            f"import refused: vault path already exists: {rel_text}"
                        )
                    if target.read_bytes() != data:
                        raise ValueError(
                            "import refused: vault file already exists with different "
                            f"content: {rel_text}"
                        )
                vault_targets[name] = target

            if db_path.is_file():
                from em.store.backup import BackupManager

                BackupManager(db_path).snapshot(reason="pre-import")

            for member in members:
                name = member.name
                if name == "manifest.json":
                    continue
                if name == "memory.db":
                    target = db_path
                elif name == "index.db":
                    target = index_db
                elif name.startswith("vault/"):
                    target = vault_targets[name]
                else:
                    raise ValueError(f"unexpected member in capsule: {name!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                # Stage beside the target (same directory -> same filesystem)
                # and replace atomically; then remove a stale WAL/SHM for
                # database targets so the old log cannot replay over the new
                # file. The verified pre-import backup already captured it.
                staged_target = target.with_name(target.name + ".importing")
                shutil.copyfile(str(staging / name), str(staged_target))
                try:
                    chmod_posix(staged_target, 0o600)
                except Exception:
                    pass
                if target in (db_path, index_db):
                    for suffix in ("-wal", "-shm"):
                        stale = target.with_name(target.name + suffix)
                        try:
                            stale.unlink(missing_ok=True)
                        except OSError:
                            pass
                os.replace(staged_target, target)

    return {"imported_from": str(capsule_path), "manifest": manifest}

def cmd_export(args) -> int:
    """Export memory capsule (DB + vault + config) as tar.gz."""
    try:
        result = export_capsule(Path(args.output))
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"Capsule exported: {result['output']} ({len(result['manifest']['files']) + 1} items)")
    return 0

def cmd_import(args) -> int:
    """Import a memory capsule from tar.gz."""
    capsule_path = Path(args.input).resolve()
    if not capsule_path.exists():
        print(f"Error: capsule not found: {capsule_path}", file=sys.stderr)
        return 1

    db_path = _memory_db_path()

    # Safety: don't overwrite existing DB without confirmation
    if db_path.exists():
        print(f"Warning: existing DB at {db_path} will be replaced.")
        confirm = input("Continue? [y/N] ").strip().lower()
        if confirm != "y":
            print("Import cancelled.")
            return 0

    try:
        result = import_capsule(
            capsule_path, trust_unverified=bool(getattr(args, "trust_unverified", False))
        )
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(f"Capsule imported to {db_path.parent}")
    print(f"Exported at: {result['manifest'].get('exported_at', 'unknown')}")
    return 0

def cmd_history(args) -> int:
    """Show version history for a fact (append-only mode)."""
    try:
        eid = validate_entropic_id(args.entropic_id)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    engine = _engine()
    versions = engine.get_versions(eid)
    engine.close()

    if not versions:
        print(f"No version history for {eid}")
        print("(Versioning requires facts stored in append-only mode)")
        return 0

    print(f"Version history for {eid} ({len(versions)} versions):")
    for i, v in enumerate(versions):
        marker = " (current)" if i == 0 else ""
        preview = v["content"].replace("\n", " ")[:80]
        print(f"  v{len(versions) - i}: [{v['created_at'][:19]}] {preview}{marker}")
    return 0

def cmd_consolidate(args) -> int:
    """Archive old, low-access facts to free up active memory."""
    engine = _engine()
    result = engine.consolidate(
        max_age_days=args.max_age_days,
        min_access_count=args.min_access_count,
        dry_run=args.dry_run,
        confirm=bool(getattr(args, "confirm", False)),
    )
    engine.close()

    if result.get("dry_run"):
        print(f"Dry run: {result['would_archive']} facts would be archived "
              f"(older than {result['cutoff_days']} days, accessed ≤ {args.min_access_count} times)")
        if result.get("confirm_required"):
            print("Dry run only - re-run with --confirm (and without --dry-run) to actually archive.")
    else:
        print(f"Consolidated: {result['archived']} facts archived "
              f"(cutoff: {result['cutoff_days']} days)")
    return 0

def cmd_audit(args) -> int:
    """Show recent audit log entries, or verify the hash chain (`audit verify`)."""
    if getattr(args, "audit_command", "") == "verify":
        return _cmd_audit_verify(args)
    with _engine() as engine:
        rows = engine.list_audit(limit=getattr(args, "limit", 50))
    for r in rows:
        print(f"{r.get('ts','')} {r.get('action','')} ok={r.get('ok')} id={r.get('fact_id','')} {r.get('detail','')}")
    print(f"({len(rows)} events)")
    return 0

def _cmd_audit_verify(args) -> int:
    """EM-206: walk the v3 hash chain and report the first bad row.

    Reads the chain directly rather than through the v2 engine, because the
    v2 ``audit_log`` is unchained and would report OK on a tampered v3 store.
    """
    from em.store import audit as em_audit

    db = _memory_db_path()
    if not db.exists():
        print(f"no memory database at {db}", file=sys.stderr)
        return 1
    # open_db(readonly=True) directly: Store(db) opens read-write, which chmods
    # the parent dir and DB and sets journal_mode=WAL even on a v2 DB that this
    # command then refuses. A verify command must not mutate anything.
    # closing(): a sqlite3 connection's own context manager only ends the
    # transaction, it never closes, and an open handle keeps the file locked
    # on Windows.
    with contextlib.closing(open_db(db, readonly=True)) as conn:
        has_chain = conn.execute(
            "SELECT count(*) FROM sqlite_master"
            " WHERE type='table' AND name='audit_log'"
            " AND sql LIKE '%prev_hash%'"
        ).fetchone()[0]
        if not has_chain:
            print(
                "audit_log is not hash-chained (v2 schema); nothing to verify",
                file=sys.stderr,
            )
            return 1
        result = em_audit.verify(conn)

    if result.ok:
        print(json.dumps({"ok": True, "checked": result.checked}))
        return 0
    print(
        json.dumps(
            {
                "ok": False,
                "first_bad_seq": result.first_bad_seq,
                "checked": result.checked,
                "reason": result.reason,
            }
        )
    )
    return 1

def cmd_pending(args) -> int:
    """List or promote/discard pending (quarantined) facts."""
    action = getattr(args, "pending_command", "list") or "list"
    with _engine() as engine:
        if action == "list":
            rows = engine.list_pending(limit=getattr(args, "limit", 50))
            for r in rows:
                print(f"{r.get('id')} [{r.get('domain')}] {r.get('reason')}: {(r.get('content') or '')[:100]}")
            print(f"({len(rows)} pending)")
            # EM-604: a projected line the user deleted, still live. ASCII only,
            # so a cp1252 console never trips over the hint.
            collect = getattr(engine, "vault_review_hints", None)
            for hint in collect() if collect else []:
                print(hint.get("text", ""))
            return 0
        if action == "promote":
            eid = engine.promote_pending(args.id)
            if not eid:
                print("not found", file=sys.stderr)
                return 1
            print(json.dumps({"ok": True, "entropic_id": eid}))
            return 0
        if action == "discard":
            ok = engine.discard_pending(args.id)
            print(json.dumps({"ok": ok}))
            return 0 if ok else 1
        if action == "prune":
            # EM-111: TTL purge, e.g. --older-than 30d
            raw = str(getattr(args, "older_than", "30d"))
            days = int(raw[:-1]) if raw.lower().endswith("d") else int(raw)
            n = engine.prune_pending(older_than_days=days)
            print(json.dumps({"pruned": n, "older_than_days": days}))
            return 0
    print("unknown pending action", file=sys.stderr)
    return 1

def _ro_connect(path: Path) -> sqlite3.Connection:
    """A read-only connection: a missing file raises instead of being created."""
    return open_db(path, readonly=True)

def _doctor_store(db_path: Path) -> list[_DoctorCheck]:
    from em.facade.select import store_kind

    checks: list[_DoctorCheck] = []
    # The store.
    if not db_path.is_file():
        checks.append(("WARN", "store", f"no store at {db_path} (created on first use)"))
    else:
        try:
            kind = store_kind(db_path)
            blank_profile = 0
            ro = _ro_connect(db_path)
            try:
                integrity = ro.execute("PRAGMA integrity_check").fetchone()[0]
                uv = int(ro.execute("PRAGMA user_version").fetchone()[0])
                if kind == "v3":
                    blank_profile = int(
                        ro.execute(
                            "SELECT COUNT(*) FROM memories WHERE scope_profile=''"
                        ).fetchone()[0]
                    )
            finally:
                ro.close()
            status = "PASS"
            detail = f"{kind} store at {db_path}, user_version={uv}, integrity={integrity}"
            if kind == "v2":
                detail += "; run 'memory upgrade --yes' to enable the v3 surface"
            checks.append((status, "store", detail))
            if kind == "v3" and blank_profile:
                checks.append((
                    "WARN", "blank profile",
                    f"{blank_profile} memory row(s) have scope_profile='' — reads resolve "
                    "the profile to 'default'; doctor reports these, it does not rewrite them",
                ))
        except Exception as exc:  # a store this build cannot open is a FAIL
            checks.append(("FAIL", "store", f"{db_path}: {type(exc).__name__}: {exc}"))
    return checks

def _doctor_config() -> tuple[list[_DoctorCheck], Any]:
    from em.config import load_config

    checks: list[_DoctorCheck] = []
    # The config: whatever the host's config file says, loaded and judged.
    loaded = None
    try:
        from em_internal.vault import hermes_home_path

        home = hermes_home_path()
        sources = []
        seen = []
        config_file = Path(home) / "config.yaml"
        if config_file.is_file():
            # Chunk 62: import by PATH, not by name — `_backend` lives at the
            # plugin root, which is not on sys.path when the CLI runs outside
            # the plugin mount (the host's doctor run warned
            # ModuleNotFoundError and the config check went blind).
            import importlib.util

            backend_path = Path(__file__).resolve().parents[3] / "_backend.py"
            spec = importlib.util.spec_from_file_location("_backend_doctor", backend_path)
            backend = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(backend)
            sources.append(backend.load_plugin_config(Path(home)))
            seen.append(f"config at {config_file}")
        # Small wins Win 1 (2026-12-10): the provider merges three sources
        # — host YAML, the dashboard's flat JSON, then the ENTROPICMEM_*
        # path env (`em/provider/provider.py`, `_dashboard_config_source`
        # / `_env_path_source`). Doctor judged only the YAML, so its
        # config verdict and its embeddings section could certify a config
        # serving never sees. Append the same two sources, in the same
        # order, parsed fail-soft exactly as the provider parses them.
        dashboard_file = Path(home) / "entropicmem" / "config.json"
        if dashboard_file.is_file():
            try:
                dashboard = json.loads(
                    dashboard_file.read_text(encoding="utf-8-sig")
                )
            except Exception:
                dashboard = {}
            if isinstance(dashboard, dict):
                sources.append(dashboard)
                seen.append(f"dashboard config at {dashboard_file}")
        env_source = {
            typed: os.environ[env]
            for env, typed in (
                ("ENTROPICMEM_VAULT_PATH", "paths.vault_path"),
                ("ENTROPICMEM_MEMORY_DB", "paths.memory_db"),
                ("ENTROPICMEM_INDEX_DB", "paths.index_db"),
            )
            if os.environ.get(env)
        }
        if env_source:
            sources.append(env_source)
            seen.append("ENTROPICMEM_* path env")
        detail = "; ".join(seen) if seen else "no config file (defaults stand)"
        loaded = load_config(sources)
        if loaded.errors:
            checks.append(("FAIL", "config", f"{detail}: {len(loaded.errors)} invalid value(s)"))
        else:
            checks.append(("PASS", "config", detail))
    except Exception as exc:
        checks.append(("WARN", "config", f"could not evaluate: {type(exc).__name__}: {exc}"))
    return checks, loaded

def _doctor_vault(vault_path: Path) -> list[_DoctorCheck]:
    checks: list[_DoctorCheck] = []
    # The vault.
    if not vault_path.is_dir():
        checks.append(("WARN", "vault", f"no vault at {vault_path}"))
    else:
        notes = sum(1 for _ in vault_path.rglob("*.md"))
        checks.append(("PASS", "vault", f"{vault_path}, {notes} note(s)"))
    return checks

def _doctor_index(index_path: Path) -> list[_DoctorCheck]:
    checks: list[_DoctorCheck] = []
    # The index.
    if not Path(index_path).is_file():
        checks.append(("WARN", "index", f"no index at {index_path} (built on first search)"))
    else:
        try:
            from em_internal.index import SCHEMA_VERSION

            ro = _ro_connect(Path(index_path))
            try:
                version = int(ro.execute("PRAGMA user_version").fetchone()[0])
                notes_indexed = ro.execute("SELECT COUNT(*) FROM notes_meta").fetchone()[0]
            finally:
                ro.close()
            if version < SCHEMA_VERSION:
                checks.append((
                    "WARN", "index",
                    f"schema v{version}, current is v{SCHEMA_VERSION}; "
                    "run 'index refresh' to migrate",
                ))
            else:
                checks.append((
                    "PASS", "index",
                    f"schema v{version} (current), {notes_indexed} note(s) indexed",
                ))
        except Exception as exc:
            checks.append(("FAIL", "index", f"{index_path}: {type(exc).__name__}: {exc}"))
    return checks

def _doctor_plugin_trees() -> list[_DoctorCheck]:
    checks: list[_DoctorCheck] = []
    # Duplicate plugin trees: every installed copy of entropicmem under the
    # hermes home's plugin paths, with its version. More than one tree — or
    # versions that disagree with the running build — is how a process ends
    # up importing an old guard while the mounted tree looks current
    # (Hermes's host: 11 profile entries + a .bak, every one stale).
    try:
        import re as _re

        from em_internal.vault import hermes_home_path

        home = Path(hermes_home_path())
        roots = [home / "plugins"]
        if (home / "profiles").is_dir():
            roots.extend((home / "profiles").glob("*/plugins"))
        found: list[tuple[str, str]] = []
        for root in roots:
            if not root.is_dir():
                continue
            for candidate in sorted(root.glob("*/plugin.yaml")):
                try:
                    text = candidate.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if _re.search(r'^name:\s*entropicmem\s*$', text, _re.M):
                    version = _re.search(r'^version:\s*[\"\']?([^\s\"\'#]+)', text, _re.M)
                    found.append((str(candidate.parent), version.group(1) if version else "?"))
        if not found:
            checks.append(("WARN", "plugin trees", "no installed entropicmem tree found under the hermes home"))
        elif len(found) == 1:
            checks.append(("PASS", "plugin trees", f"{found[0][0]} (v{found[0][1]})"))
        else:
            listing = "; ".join(f"{path} (v{version})" for path, version in found[:6])
            checks.append((
                "WARN", "plugin trees",
                f"{len(found)} entropicmem trees installed — a process may import an old "
                f"one: {listing}{' …' if len(found) > 6 else ''}",
            ))
    except Exception as exc:
        checks.append(("WARN", "plugin trees", f"could not scan: {type(exc).__name__}: {exc}"))
    return checks

def _doctor_embeddings(db_path: Path, loaded: Any) -> list[_DoctorCheck]:
    checks: list[_DoctorCheck] = []
    # The embeddings readiness (the re-armed P0c's precondition; read-only —
    # nothing here enables, installs, embeds or writes). Three facts, each
    # measured the way the serving path would measure it: the backend the
    # selection would make, the flag as the config stands, and the store's
    # existing vectors with their model stamps (the P0c readout's finding:
    # rows from a historical backfill sit inert while nothing embeds the
    # query for them).
    try:
        from em.embeddings.backends import select_backend

        cfg = loaded.config.embeddings if loaded is not None else None
        enabled = bool(cfg.enabled) if cfg is not None else False
        preference = cfg.backend if cfg is not None else "auto"
        model = cfg.model if cfg is not None else ""
        backend = select_backend(preference, env=dict(os.environ))
        vectors: list[tuple[str, int]] = []
        if db_path.is_file():
            try:
                ro = _ro_connect(db_path)
                try:
                    vectors = ro.execute(
                        "SELECT model, COUNT(*) FROM embeddings GROUP BY model "
                        "ORDER BY COUNT(*) DESC"
                    ).fetchall()
                finally:
                    ro.close()
            except Exception:  # no embeddings table on this store generation
                vectors = []
        stamp = "; ".join(f"{count} row(s) stamped '{name}'" for name, count in vectors)
        if backend.available():
            detail = f"embeddings.enabled is {'ON' if enabled else 'OFF'}, backend '{backend.name}' available"
            if model:
                detail += f" (config model '{model}')"
            if not enabled:
                detail += (
                    " — present and unused; enabling it is a serving-config change "
                    "the owner makes deliberately (it also turns on semantic recall "
                    "for the live v2 engine), never a doctor act"
                )
            if vectors and model and all(name != model for name, _ in vectors):
                detail += (
                    f"; the store's vectors ({stamp}) do not match the config model — "
                    "a model-switch backfill must run before they serve"
                )
            checks.append(("PASS", "embeddings", detail))
        elif enabled:
            checks.append((
                "FAIL", "embeddings",
                "embeddings.enabled is ON but no backend is available (preference "
                f"'{preference}' resolved to none) — semantic recall silently cannot "
                "run; install an optional extra or point "
                "ENTROPICMEM_EMBEDDINGS_BASE_URL at an endpoint",
            ))
        else:
            detail = (
                "no embeddings backend, recall is lexical (the optional extras "
                "enable one: sentence-transformers, local, downloads its model's "
                "weights on first use — or an ENTROPICMEM_EMBEDDINGS_BASE_URL endpoint)"
            )
            if vectors:
                detail += (
                    f"; {stamp} — inert: no backend generates query vectors for them"
                )
            checks.append(("WARN", "embeddings", detail))
    except Exception as exc:
        checks.append(("WARN", "embeddings", f"could not evaluate: {type(exc).__name__}: {exc}"))
    return checks

def cmd_doctor(args) -> int:
    """Read-only health report (chunk 52): store, config, vault, index.

    ASCII PASS/WARN/FAIL lines and exit 1 when anything FAILED. Never writes:
    the store opens read-only (a missing store is a WARN, not a creation), the
    vault and the index are probed through their own read-only paths.
    """
    checks: list[_DoctorCheck] = []
    db_path = _memory_db_path()
    vault_path, index_path = _resolve_env()
    checks += _doctor_store(db_path)
    config_checks, loaded = _doctor_config()
    checks += config_checks
    checks += _doctor_vault(vault_path)
    checks += _doctor_index(index_path)
    checks += _doctor_plugin_trees()
    checks += _doctor_embeddings(db_path, loaded)

    failed = 0
    for status, name, detail in checks:
        print(f"[{status}] {name}: {detail}")
        if status == "FAIL":
            failed += 1
    print(f"doctor: {len(checks) - failed} ok, {failed} failed")
    return 1 if failed else 0

def _cmd_memory_upgrade(args) -> int:
    """The friendly v2→v3 cutover (chunk 52).

    The wrapper around the real migrator: `--status` reports read-only, the
    refusals (already v3, a migration lock, a running provider, no `--yes`)
    happen before anything touches the store, and the command sets the
    cutover env var in its own process — the user's explicit `--yes`
    invocation IS the deliberate act the guard asks for.
    """
    from em.facade.select import store_kind
    from em.store.migrations import migrate
    from memory_engine import MemoryEngine

    db_path = _memory_db_path()
    if not db_path.is_file():
        print(f"No store at {db_path} — nothing to upgrade (a fresh install creates a v3 store).")
        return 0

    kind = store_kind(db_path)
    if kind == "v3":
        print(f"Store at {db_path} is already a v3 store — nothing to upgrade.")
        return 1

    if getattr(args, "status", False):
        ro = _ro_connect(db_path)
        try:
            uv = int(ro.execute("PRAGMA user_version").fetchone()[0])
            facts = ro.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        finally:
            ro.close()
        print(f"Store: v2 (user_version={uv}), {facts} fact(s).")
        print("An upgrade will: back this store up, copy every fact/episode/version into "
              "the v3 tables (nothing is deleted), verify the counts, and flip the store "
              "to the v3 engine.")
        print("Run 'memory upgrade --yes' to perform it. Restart Hermes afterwards.")
        return 0

    lock = db_path.parent / MemoryEngine.MIGRATION_LOCK_FILENAME
    if lock.exists():
        print(f"Refused: {lock.name} present (a migration is running).", file=sys.stderr)
        return 2
    if _provider_running(db_path):
        print("Refused: the provider is running. Stop Hermes, then upgrade.", file=sys.stderr)
        return 2
    if not getattr(args, "yes", False):
        print("The upgrade converts this v2 store to the v3 engine (one-way).")
        print("It backs the store up first and verifies every count before committing.")
        print("Re-run with --yes to perform it.")
        return 2

    # The opt-in is scoped to THIS command's process act: save the caller's
    # value, set the flag, and restore it after — a leaked flag would disable
    # the guard's protection for real stores everywhere this process goes.
    _saved_allow_live = os.environ.get("ENTROPICMEM_ALLOW_LIVE_MIGRATION")
    os.environ["ENTROPICMEM_ALLOW_LIVE_MIGRATION"] = "1"
    from em.store.db import open_db

    conn = open_db(db_path)
    try:
        applied = migrate(conn)
    finally:
        conn.close()
        if _saved_allow_live is None:
            os.environ.pop("ENTROPICMEM_ALLOW_LIVE_MIGRATION", None)
        else:
            os.environ["ENTROPICMEM_ALLOW_LIVE_MIGRATION"] = _saved_allow_live
    names = ", ".join(f"{m.version:04d}_{m.name}" for m in applied)
    print(f"Applied {len(applied)} migration(s): {names}")

    ro = _ro_connect(db_path)
    try:
        uv = int(ro.execute("PRAGMA user_version").fetchone()[0])
        memories = ro.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    finally:
        ro.close()
    backup_dir = db_path.parent / "backups"
    backups = sorted(backup_dir.glob("pre-migrate-*"), key=lambda p: p.stat().st_mtime)
    backup = backups[-1] if backups else None
    print(f"Store is now v3 (user_version={uv}), {memories} memor(y/ies), "
          f"integrity={'ok' if (ro := _ro_connect(db_path)) and _integrity(ro) else 'FAILED'}")
    if backup:
        print(f"Pre-upgrade backup: {backup}")
    print("Restart Hermes to serve the store with the new engine.")
    return 0

def _integrity(ro) -> str:
    try:
        return ro.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        ro.close()

def cmd_migrate(args) -> int:
    """P1 provenance migration: hold migration.lock (fail-closed window),
    upgrade schema, backfill legacy rows, stamp schema_info, release lock.
    Idempotent and re-runnable."""
    _refuse_on_v3("migrate")
    db = _memory_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    lock = db.parent / MemoryEngine.MIGRATION_LOCK_FILENAME

    if args.status:
        state = {
            "memory_db": str(db),
            "exists": db.exists(),
            "migration_lock_present": lock.exists(),
        }
        if db.exists():
            try:
                engine = _engine(db)
                row = engine.db.execute(
                    "SELECT schema_version, phase, applied_at FROM schema_info "
                    "ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                state["schema_info"] = dict(row) if row else None
                state["profile"] = engine.profile_id()
                reg = engine.db.execute(
                    "SELECT slug, created_at, renamed_to FROM profile_registry ORDER BY created_at"
                ).fetchall()
                state["profile_registry"] = [dict(r) for r in reg]
                engine.close()
            except Exception as exc:  # pragma: no cover - status is best-effort
                state["error"] = str(exc)
        print(json.dumps(state, indent=2, default=str))
        return 0

    if lock.exists():
        print(f"migration.lock already present: {lock}", file=sys.stderr)
        return 1
    lock.write_text(
        f"pid={os.getpid()} started={time.strftime('%Y-%m-%dT%H:%M:%S%z')}\n"
    )
    try:
        engine = _engine(db)
        try:
            result = engine.migrate(schema_version=args.schema_version, phase=args.phase)
            print(json.dumps(result, indent=2, default=str))
            return 0
        finally:
            engine.close()
    finally:
        lock.unlink(missing_ok=True)

def cmd_shared_init(args) -> int:
    """Bootstrap the shared sync store (append-only origin log). Idempotent."""
    res = MemoryEngine.shared_init(
        Path(args.db) if getattr(args, "db", None) else None, hermes_home=hermes_home_path()
    )
    print(json.dumps(res, indent=2))
    return 0

def cmd_vault(args) -> int:
    """Vault projection commands (EM-601 slice 2).

    ``vault lint --root <path>`` reports projected files whose auto-sections
    are unsafe and exits non-zero when any exist, so a gutted projection is
    visible to the person looking at the vault.
    """
    if getattr(args, "vault_command", None) != "lint":
        print(
            "usage: entropicmem vault lint --root <path>", file=sys.stderr
        )
        return 1
    from em.vault.projection import lint

    problems = lint(args.root)
    if problems:
        for p in problems:
            print(f"{p.path}: {p.problem}")
        return 1
    print("Vault lint: 0 problems.")
    return 0

def cmd_worker(args) -> int:
    """Run queued v3 jobs. Never migrates, and refuses a non-v3 database."""
    if getattr(args, "worker_command", None) != "run":
        print(
            "usage: entropicmem worker run [--once] [--types TYPE ...] [--max-seconds N]",
            file=sys.stderr,
        )
        return 1
    from em.jobs.cli import run_worker

    return run_worker(
        _memory_db_path(),
        once=bool(getattr(args, "once", False)),
        types=getattr(args, "types", None),
        max_seconds=getattr(args, "max_seconds", None),
    )

def cmd_publish(args) -> int:
    """Drain local outbox → shared log (or emit all facts with --backfill)."""
    _refuse_on_v3("publish")
    engine = _engine()
    try:
        if getattr(args, "backfill", False):
            res = engine.backfill()
        else:
            res = engine.publish()
        print(json.dumps(res, indent=2))
        return 0
    finally:
        engine.close()

def cmd_pull(args) -> int:
    """Apply new shared events into the local shared_facts projection."""
    _refuse_on_v3("pull")
    engine = _engine()
    try:
        res = engine.pull()
        print(json.dumps(res, indent=2))
        return 0
    finally:
        engine.close()
