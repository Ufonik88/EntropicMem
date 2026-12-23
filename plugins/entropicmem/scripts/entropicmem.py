#!/usr/bin/env python3
"""
entropicmem.py — Main CLI entry for EntropicMem, the Hermes Agent second brain.

The commands live in ``em.cli.common``, ``em.cli.commands_vault``,
``em.cli.commands_memory`` and ``em.cli.commands_ops``; this module is the
standalone entry point and the single dispatch table, and re-exports the names
the CLI, the Hermes mount (``plugins/entropicmem/cli.py``) and the tests use.
"""

# ruff: noqa: E402

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from em import __version__  # noqa: E402
from em.cli.commands_memory import (  # noqa: F401
    _configured_embedding_model,
    _rebuild_v3_embeddings,
    cmd_check_deps,
    cmd_embed,
    cmd_episode,
    cmd_extract,
    cmd_forget,
    cmd_memory,
    cmd_patch_core,
    cmd_recall,
    cmd_reinforce,
    cmd_remember,
    cmd_timeline,
    cmd_triple,
)
from em.cli.commands_ops import (  # noqa: F401
    MANIFEST_VERSION,
    _cmd_audit_verify,
    _cmd_memory_upgrade,
    _db_schema_versions,
    _doctor_config,
    _doctor_embeddings,
    _doctor_index,
    _doctor_plugin_trees,
    _doctor_store,
    _doctor_vault,
    _DoctorCheck,
    _integrity,
    _provider_running,
    _ro_connect,
    _sha256_bytes,
    _sha256_file,
    _sqlite_snapshot,
    _validate_capsule_member,
    cmd_audit,
    cmd_consolidate,
    cmd_doctor,
    cmd_export,
    cmd_history,
    cmd_import,
    cmd_migrate,
    cmd_pending,
    cmd_publish,
    cmd_pull,
    cmd_security,
    cmd_shared_init,
    cmd_vault,
    cmd_worker,
    export_capsule,
    import_capsule,
)
from em.cli.commands_vault import (  # noqa: F401
    _ingest_llm,
    _read_ingest_source,
    cmd_graph,
    cmd_hotcache,
    cmd_index,
    cmd_ingest,
    cmd_ingest_pile,
    cmd_init,
    cmd_lint,
    cmd_moc,
    cmd_note,
    cmd_open,
    cmd_query,
    cmd_research,
)
from em.cli.common import (  # noqa: F401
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
from em.cli.parser import build_parser  # noqa: E402 (the shared argparse tree; EM-408)


def dispatch(args, *, dest: str = "command", parser=None) -> int:
    """Run the command argparse selected.

    Shared by the standalone CLI and the ``hermes entropicmem ...`` mount
    (``plugins/entropicmem/cli.py``, EM-408). The mount parses with
    ``dest="entropicmem_command"`` so the host's own ``args.command`` — set by
    the top-level ``hermes`` subparsers — is never clobbered.
    """
    if getattr(args, "version", False):
        print(f"entropicmem v{__version__}")
        return 0

    if getattr(args, "check_deps", False):
        return cmd_check_deps(args)

    command = getattr(args, dest, None)
    if not command:
        (parser or build_parser()).print_help()
        return 0

    # Route to subcommand
    routes = {
        "init": cmd_init,
        "ingest": cmd_ingest,
        "ingest-pile": cmd_ingest_pile,
        "query": cmd_query,
        "note": cmd_note,
        "research": cmd_research,
        "lint": cmd_lint,
        "moc": cmd_moc,
        "hotcache": cmd_hotcache,
        "graph": cmd_graph,
        "recall": cmd_recall,
        "episode": cmd_episode,
        "triple": cmd_triple,
        "vault": cmd_vault,
        "remember": cmd_remember,
        "forget": cmd_forget,
        "open": cmd_open,
        "memory": cmd_memory,
        "stats": cmd_memory,
        "index": cmd_index,
        "extract": cmd_extract,
        "reinforce": cmd_reinforce,
        "patch-core": cmd_patch_core,
        "embed": cmd_embed,
        "timeline": cmd_timeline,
        "security": cmd_security,
        "export": cmd_export,
        "import": cmd_import,
        "history": cmd_history,
        "audit": cmd_audit,
        "pending": cmd_pending,
        "consolidate": cmd_consolidate,
        "migrate": cmd_migrate,
        "doctor": cmd_doctor,
        "shared-init": cmd_shared_init,
        "publish": cmd_publish,
        "pull": cmd_pull,
        "worker": cmd_worker,
    }

    handler = routes.get(command)
    if handler:
        return handler(args)

    print(f"Unknown command: {command}", file=sys.stderr)
    return 1


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return dispatch(args, parser=parser)


if __name__ == "__main__":
    sys.exit(main())
