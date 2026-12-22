#!/usr/bin/env python3
"""
entropicmem.py — Main CLI for EntropicMem, the Hermes Agent second brain.

Usage:
  entropicmem init [--vault PATH] [--force] [--dry-run]
  entropicmem ingest <source> [--domain DOMAIN]
  entropicmem ingest-pile <dir> [--domain DOMAIN]
  entropicmem query "<q>" [--top-k N] [--semantic] [--domain DOMAIN]
  entropicmem note [title] [--domain DOMAIN]
  entropicmem research "<q>" [--rounds N]
  entropicmem lint [--domain DOMAIN]
  entropicmem moc [--domain DOMAIN]
  entropicmem hotcache
  entropicmem graph export [--format FORMAT] [--max-nodes N] [--domain D]
  entropicmem graph serve [--port N] [--bind HOST] [--dir DIR]
  entropicmem remember "fact" [--domain D] [--tags t1,t2]
  entropicmem forget <entropic_id>
  entropicmem open <note_id>
  entropicmem recall "<q>"
  entropicmem memory project|stats|list
  entropicmem --check-deps
  entropicmem --version

Standalone memory: vault + MemoryEngine + graph.
"""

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
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

# ── path setup (support both repo-root and ~/.hermes/plugins/entropicmem/scripts/) ──
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

# EM-201: single source of truth is em/__init__.py (pyproject reads it via
# [tool.setuptools.dynamic]; plugin.yaml is kept in sync by a test).
from em import __version__  # noqa: E402
from em.cli.parser import build_parser  # noqa: E402 (the shared argparse tree; EM-408)
from em.graph.export import export_canvas, export_dot, export_html, export_json  # noqa: E402
from em.graph.source import DEFAULT_PROFILE, load_entity_graph  # noqa: E402
from em.ingest import (  # noqa: E402 (EM-607 ingest v2)
    MAX_SOURCE_BYTES,
    SOURCES_FOLDER,
    QueueReport,
    SourceTooLarge,
    build_note,
    check_source_size,
    key_points,
    prepare,
    queue_claims,
)
from em.store.db import open_db  # noqa: E402 (audit verify opens read-only)
from em.util.fsperm import chmod_posix  # noqa: E402 (private capsule mode)
from em_internal.index import VaultIndex  # noqa: E402
from em_internal.retrieval import EMBEDDER_AVAILABLE, retrieve_composed  # noqa: E402
from em_internal.vault import (  # noqa: E402
    DEFAULT_DOMAINS,
    CoreMemory,
    Vault,
    hermes_home_path,
    resolve_vault_path,
)
from memory_engine import MemoryEngine  # noqa: E402
from triple_extract import extract_triples_from_engine  # noqa: E402

# ── input validation helpers ────────────────────────────────────────────────

def validate_domain(domain: str) -> str:
    """Validate and sanitize domain name."""
    if not domain:
        return "Knowledge"
    # Only allow alphanumeric, hyphens, spaces
    import re
    safe = re.sub(r'[^a-zA-Z0-9\s-]', '', domain).strip()
    return safe or "Knowledge"

def validate_entropic_id(eid: str) -> str:
    """Validate an entropic_id: legacy 16-char hex or v3 ``mem_<ULID>``."""
    if not eid:
        return ""
    import re
    eid = str(eid).strip()
    if re.fullmatch(r'[a-fA-F0-9]{16}', eid):
        return eid.lower()
    match = re.fullmatch(r'(?i)mem_([0-9A-HJKMNP-TV-Z]{26})', eid)
    if match:
        return "mem_" + match.group(1).upper()
    raise ValueError(f"Invalid entropic_id format: {eid}")

def validate_url(url: str) -> str:
    """Validate URL scheme and block internal addresses (incl. DNS rebinding)."""
    if not url:
        return ""
    import ipaddress
    import socket
    import urllib.parse
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError("Only http/https URLs allowed")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("URL hostname required")
    blocked_hosts = {
        'localhost', 'localhost.localdomain', 'metadata',
        'metadata.google.internal', '169.254.169.254',
        'metadata.google.com', 'instance-data',
    }
    if hostname in blocked_hosts or hostname.endswith('.local') or hostname.endswith('.internal'):
        raise ValueError("Internal hostname not allowed")

    def _bad_ip(ip: ipaddress._BaseAddress) -> bool:
        return bool(
            ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        )

    # Literal IP
    try:
        ip = ipaddress.ip_address(hostname)
        if _bad_ip(ip):
            raise ValueError("Private/internal IP addresses not allowed")
        return url.strip()
    except ValueError as e:
        if "not allowed" in str(e):
            raise

    # Resolve DNS and re-check all answers (mitigate rebinding to RFC1918)
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as e:
        raise ValueError(f"DNS resolution failed for {hostname}: {e}") from e
    if not infos:
        raise ValueError(f"DNS resolution returned no addresses for {hostname}")
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _bad_ip(ip):
            raise ValueError(f"Resolved address {addr} is private/internal — blocked")
    return url.strip()

#: Redirect hops ``safe_fetch`` follows before giving up (urllib's default is 10).
MAX_FETCH_REDIRECTS = 5


def safe_fetch(url: str, *, timeout: float = 10, max_bytes: int = 10 * 1024 * 1024) -> str:
    """Fetch ``url`` as text, re-validating **every redirect hop**.

    ``validate_url`` on the first URL is not enough: ``urlopen`` follows
    redirects on its own, so a public page answering ``302`` to
    ``http://169.254.169.254/`` or a loopback port would reach it anyway (SSRF
    via redirect). The handler below runs the same check on each ``Location``
    before following it, refuses non-http(s) targets, and bounds the chain.
    Raises ``ValueError`` for a refused URL and ``OSError`` for network errors.
    """
    import urllib.request

    class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
        max_redirections = MAX_FETCH_REDIRECTS

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            validate_url(newurl)  # module-level lookup: the same validator as hop one
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    url = validate_url(url)
    opener = urllib.request.build_opener(_ValidatingRedirectHandler)
    req = urllib.request.Request(url, headers={"User-Agent": "EntropicMem/0.1"})
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(max_bytes).decode("utf-8", errors="replace")


# ── env resolution ──────────────────────────────────────────────────────────

def _resolve_env() -> tuple[Path, Path]:
    """Resolve vault path and index DB path from env vars or defaults."""
    vault_path = resolve_vault_path()
    index_db = Path(
        os.environ.get("ENTROPICMEM_INDEX_DB",
                        str(hermes_home_path() / "entropicmem" / "index.db"))
    )
    return vault_path, index_db


# ── seed templates ──────────────────────────────────────────────────────────

_SEED_FILES = {
    "AGENTS.md": """# AGENTS.md — EntropicMem Vault Boot File

> Boot instructions for any Hermes/agent session reading this vault.

## What This Vault Is
A durable, linked Markdown knowledge base managed by **EntropicMem** — the agent's standalone memory system.

## Storage layout
- `AGENTS.md` — this file
- `SCHEMA.md` — conventions and frontmatter
- `index.md` — sectioned catalog
- `log.md` — append-only action log
- `Wiki-Cache.md` — hot orientation (regenerate with `hotcache`)
- `inbox/` — fleeting captures
- `.raw/` — raw clipper landing
- `templates/` — note templates
- `_archive/` — write-protected archive
- `<Domain>/` — structured knowledge by domain

## Agent loop (CLI)
| Command | Purpose |
|---------|---------|
| `ingest <source>` | Literature + atomic notes |
| `query "q"` | Cited vault retrieval |
| `recall "q"` | Search memory engine facts |
| `remember "fact"` | Durable fact → memory engine + vault |
| `note [title]` | Stdin → permanent note |
| `lint` | Orphans, dead links, stale |
| `moc` | Domain Index + backlinks |
| `hotcache` | Refresh Wiki-Cache.md |
| `graph export` | Galaxy knowledge graph |

## Rules
- Use `[[wikilinks]]` liberally (case-sensitive on Linux)
- Promote `inbox/` → domain folders during maintenance
- Never write to `_archive/` (protected)
- Do not store credentials in the vault
""",
    "SCHEMA.md": """# Vault Schema — EntropicMem

## Conventions
- One idea per permanent note when possible
- Minimum two outbound wikilinks on permanent notes
- Filenames: lowercase, hyphens

## Frontmatter (required)
```yaml
title: "Note Title"
type: literature|permanent|moc|index|log
tags: [tag1, tag2]
created: "YYYY-MM-DD"
updated: "YYYY-MM-DD"
source: agent|url|file|conversation
entropic_id: "16-hex-id"
domain: "Knowledge"
agent: true
```
""",
    "index.md": """# Index — Vault Content Catalog

## Knowledge
<!-- MOC: Knowledge/Index -->

## Infrastructure
<!-- MOC: Infrastructure/Index -->

## Projects
<!-- MOC: Projects/Index -->

## People
<!-- MOC: People/Index -->

## Workflows
<!-- MOC: Workflows/Index -->

## Finance
<!-- MOC: Finance/Index -->
""",
    "log.md": """# Action Log

## Created
- Vault initialized by EntropicMem v1.0.0
- Date: 2026-07-16

---
*Append-only log.*
""",
    "Wiki-Cache.md": """# Wiki-Cache

> Hot orientation: recent + high-value links. Regenerate: `entropicmem hotcache`
> Generated: 2026-07-16

*Vault is fresh — run `entropicmem ingest` or `remember` to populate.*
""",
}




# ── subcommand: init ────────────────────────────────────────────────────────

def cmd_init(args) -> int:
    """Bootstrap a new vault (or bind to existing in safe mode)."""
    vault_path = Path(args.vault).expanduser().resolve() if args.vault else _resolve_env()[0]
    index_path = Path(args.index_db).expanduser().resolve() if args.index_db else _resolve_env()[1]

    if args.dry_run:
        print(f"[dry-run] Would create vault at: {vault_path}")
        print(f"[dry-run] Would create index at: {index_path}")
        return 0

    vault_path.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)

    safe_mode = (vault_path / "AGENTS.md").exists()

    created = []
    skipped = []

    for filename, content in _SEED_FILES.items():
        dest = vault_path / filename
        if dest.exists() and not args.force:
            skipped.append(filename)
            continue
        if dest.exists():
            backup = dest.with_suffix(dest.suffix + ".bak")
            shutil.copy2(dest, backup)
            print(f"  Backed up: {filename} -> {backup.name}")
        dest.write_text(content, encoding="utf-8")
        created.append(filename)

    # Create directories
    for d in ["inbox", ".raw", "templates", "attachments"]:
        (vault_path / d).mkdir(exist_ok=True)
        (vault_path / d / ".gitkeep").touch(exist_ok=True)

    for domain in DEFAULT_DOMAINS:
        (vault_path / domain).mkdir(exist_ok=True)
        (vault_path / domain / ".gitkeep").touch(exist_ok=True)

    # Template files
    tmpl_dir = vault_path / "templates"
    _write_template(tmpl_dir / "permanent.md", "permanent")
    _write_template(tmpl_dir / "literature.md", "literature")
    _write_template(tmpl_dir / "moc.md", "moc")
    _write_template(tmpl_dir / "index.md", "index")

    # Initialize index
    vault = Vault(vault_path)
    index = VaultIndex(index_path)
    index.rebuild(vault)
    index.close()

    # Write env vars
    env_file = hermes_home_path() / ".env"
    memory_path = hermes_home_path() / "entropicmem" / "memory.db"
    _append_env(env_file, vault_path, index_path, memory_path)

    print("\nEntropicMem initialized.")
    print(f"  Vault:      {vault_path} {'(safe mode - AGENTS.md already existed)' if safe_mode else ''}")
    print(f"  Index DB:   {index_path}")
    print(f"  Created:    {', '.join(created) if created else 'none'}")
    if skipped:
        print(f"  Skipped:    {', '.join(skipped)} (use --force to overwrite)")
    print(f"  Domains:    {', '.join(DEFAULT_DOMAINS)}")
    try:
        from em.facade.select import V3, store_kind

        is_v3 = memory_path.is_file() and store_kind(memory_path) == V3
    except Exception:
        is_v3 = False
    if is_v3:
        print(
            "\nOptional: keep background jobs (backup, worker maintenance) flowing — "
            "add an hourly Hermes cron entry:"
        )
        print("  hermes cron create --schedule '0 * * * *' \\")
        print(
            "    --prompt 'Run the EntropicMem worker: python3 "
            "~/.hermes/plugins/entropicmem/scripts/entropicmem.py worker run --max-seconds 120'"
        )
    print("\nNext: entropicmem ingest <source>  or  entropicmem query \"topic\"")
    return 0


def _write_template(path: Path, ttype: str) -> None:
    """Write a default template file."""
    templates = {
        "permanent": """# {{ title }}

## Context
{{ context }}

## Source
- {{ source_link }}

## Links
- [[{{ domain }}/Index]]
""",
        "literature": """# Lit - {{ title }}

**Source:** {{ source_url }}

## Key Points
{% for point in key_points %}
- {{ point }}
{% endfor %}

## Extracted Entities
{% for entity in entities %}
- [[{{ entity }}]]
{% endfor %}

## Links
- [[Wiki-Cache]]
""",
        "moc": """# {{ domain }} — Map of Content

> Auto-generated MOC. Index of all notes in this domain.

## Notes
<!-- MOC: list -->
""",
        "index": """# {{ title }}

## Contents
""",
    }
    content = templates.get(ttype, "# {{ title }}\n\nContent placeholder.\n")
    path.write_text(content, encoding="utf-8")


def _engine(db: "Path | None" = None):
    """The only way the CLI builds an engine.

    Passes the resolved Hermes home, so everything the engine derives from it
    (the profile slug, the shared publish store) follows HERMES_HOME exactly as
    the provider does. A bare ``MemoryEngine(path)`` fell back to ``~/.hermes``
    for those, and the CLI and a running agent then disagreed on where the
    shared log lives. A test guards against bare constructions creeping back.

    **Selection is by the store's own schema**, through the same ``open_engine``
    the provider uses: a v2 store gets the v2 engine, a v3 store the facade.
    Nothing migrates — the version is read read-only before either engine is
    constructed.

    ``profile_id`` is deliberately not passed: ``MemoryEngine.profile_id()``
    resolves ``explicit > hermes_home basename > 'default'``, so an explicit
    ``"default"`` here would change what a v2 store is stamped with. The facade
    needs a concrete profile and coerces on its own side.

    The v2-only commands are refused *before* they reach this function (see
    ``_refuse_on_v3``), so anything that gets here can be served by either engine.
    """
    path = db if db is not None else _memory_db_path()
    from em.facade.select import StoreVersionError, open_engine

    try:
        return open_engine(path, hermes_home=hermes_home_path())
    except StoreVersionError as exc:
        # A store newer than this build. Refuse it here rather than let every
        # command fail differently.
        raise SystemExit(f"Error: {exc}") from exc


#: CLI features whose backing store does not exist on v3 yet. Each names the card
#: that will bring it, so a refusal is actionable rather than just "no". The
#: *ported* commands work on either engine once the CLI is routed (Chunk 10.4);
#: these do not, and without an explicit guard they would fail with an
#: AttributeError the moment routing lands. A named absence is honest; a stack
#: trace is not.
_V3_UNAVAILABLE = {
    "triple": "knowledge triples arrive with S5",
    "memory project": "vault projection arrives with S6",
    "publish": "the shared publish store arrives with S5",
    "pull": "the shared publish store arrives with S5",
    "migrate": (
        "this is the v2 provenance migration; a v3 store carries its own "
        "migrations and they are already applied"
    ),
    "recall --related": "graph-related recall arrives with S6",
    "recall --scope": "the shared scope reads the shared publish store, which arrives with S5",
}


def _store_is_v3() -> bool:
    """True when the configured memory database is a v3 store.

    A store we cannot even identify is left to ``_engine()``, which reports a
    version problem with a better message than this helper could.
    """
    from em.facade.select import StoreVersionError, store_kind

    try:
        return store_kind(_memory_db_path()) == "v3"
    except StoreVersionError:
        return False


def _refuse_on_v3(feature: str) -> None:
    """Exit with a named reason when a v2-only feature is asked of a v3 store."""
    if _store_is_v3():
        raise SystemExit(
            f"Error: `entropicmem {feature}` is not available on a v3 store yet — "
            f"{_V3_UNAVAILABLE[feature]}."
        )


def _memory_db_path() -> Path:
    return Path(os.environ.get(
        "ENTROPICMEM_MEMORY_DB",
        str(hermes_home_path() / "entropicmem" / "memory.db"),
    )).expanduser().resolve()


def _append_env(env_file: Path, vault_path: Path, index_path: Path, memory_path: Path) -> None:
    """Idempotently write EntropicMem env vars to ~/.hermes/.env.

    v2.1.9 fix: the old guard returned only when `ENTROPICMEM_VAULT_PATH` was
    already present, and blindly re-appended the block when any one key was
    missing — so a cleanup that removed the stale vault line caused the next
    `entropicmem init` to re-poison `.env` with a fresh `/tmp` path. Now:

    - Never writes when ANY of the three keys already exist (block-level
      idempotency: re-runs and post-cleanup runs are no-ops).
    - Refuses to persist temp-dir paths (vault/index under `/tmp`), which are
      cutover artifacts that must not shadow the canonical runtime paths.
    """
    keys = ("ENTROPICMEM_VAULT_PATH", "ENTROPICMEM_INDEX_DB", "ENTROPICMEM_MEMORY_DB")
    if env_file.exists():
        text = env_file.read_text(encoding="utf-8")
        if any(k + "=" in text for k in keys):
            return  # already configured — never append duplicates

    temp_prefixes = ("/tmp/", "/var/tmp/", "/private/tmp/")
    if str(vault_path).startswith(temp_prefixes) or str(index_path).startswith(temp_prefixes):
        print(
            "  Note: vault/index under a temp dir — not writing ENTROPICMEM_* to .env "
            "(use canonical ~/.hermes/entropicmem paths)",
            file=sys.stderr,
        )
        return

    entry = (
        "\n# EntropicMem — added by entropicmem init\n"
        'ENTROPICMEM_VAULT_PATH="' + str(vault_path) + '"\n'
        'ENTROPICMEM_INDEX_DB="' + str(index_path) + '"\n'
        'ENTROPICMEM_MEMORY_DB="' + str(memory_path) + '"\n'
    )
    env_file.parent.mkdir(parents=True, exist_ok=True)
    with open(env_file, "a", encoding="utf-8") as f:
        f.write(entry)


# ── subcommand: lint ────────────────────────────────────────────────────────

def cmd_lint(args) -> int:
    """Check vault health: orphans, dead links, stale notes, contradictions."""
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    index = VaultIndex(index_path)

    issues = []
    notes = vault.list_notes(include_archive=False)
    known_titles = vault.get_all_titles()

    skip_stems = {'AGENTS', 'SCHEMA', 'index', 'log', 'Wiki-Cache'}
    lintable: list[Path] = []
    for rel in notes:
        # Skip root seed files, templates, and utility files
        if rel.parent == Path('.') and rel.stem in skip_stems:
            continue
        if str(rel).startswith('templates/'):
            continue
        lintable.append(rel)

    # Link targets are collected in a pass of their own, before any link is
    # validated. Building known_ids inside the validation loop made a link
    # resolve only when its target happened to be iterated earlier, so the same
    # vault linted differently according to sort position.
    loaded = [vault.read_note(rel) for rel in lintable]
    known_ids = {note.note_id for note in loaded}

    for note in loaded:
        nid = note.note_id

        # Check for dead wikilinks
        links = vault.extract_wikilinks(note.body)
        for link in links:
            if link not in known_titles and link not in known_ids:
                issues.append(f"[dead-link] {nid}: [[{link}]] not found")

        # Check for empty notes (less than 50 chars body)
        if len(note.body.strip()) < 50 and note.note_type != "index":
            issues.append(f"[stub] {nid}: body < 50 chars")

        # Check for missing domain
        if not note.domain and note.note_type != "index":
            issues.append(f"[no-domain] {nid}: missing domain in frontmatter")

        # Check for stale (>90 days since update)
        if note.updated:
            try:
                updated_date = date.fromisoformat(note.updated)
                if (date.today() - updated_date).days > 90:
                    issues.append(f"[stale] {nid}: last updated {note.updated} (>90d)")
            except ValueError:
                pass

    # Check for contradictions
    for rel in notes:
        text = (vault_path / rel).read_text(encoding="utf-8")
        if "[!contradiction]" in text:
            issues.append(f"[contradiction] {rel}: contains [!contradiction] callout")

    index.close()

    # Phase 9: PII scan on memory engine facts
    if getattr(args, "pii", False):
        from pii import scan_pii
        engine = _engine()
        facts = engine.list_facts(limit=9999)
        pii_hits = []
        for f in facts:
            findings = scan_pii(f.content)
            if findings:
                types = ", ".join(set(fd.pii_type for fd in findings))
                pii_hits.append(f"[pii] {f.id[:8]}… ({f.domain}): {types}")
        engine.close()
        if pii_hits:
            issues.extend(pii_hits)

    if issues:
        print(f"Lint found {len(issues)} issue(s):")
        for issue in issues:
            print(f"  {issue}")
        return 1

    print(f"Lint: {len(notes)} notes, 0 issues.")
    return 0


# ── subcommand: hotcache ────────────────────────────────────────────────────

def cmd_hotcache(args) -> int:
    """Rebuild Wiki-Cache.md with recent and high-value note links."""
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    index = VaultIndex(index_path)

    # Get recent notes (by created date — approximate via path listing)
    now = date.today()
    recent: list[tuple[str, str, str]] = []  # (domain, title, path)
    longest: list[tuple[str, str, str, int]] = []  # (domain, title, path, char_count)

    for rel in vault.list_notes():
        note = vault.read_note(rel)
        body_len = len(note.body)
        title = note.title
        domain = note.domain or "uncategorized"

        # Recent: if created within 14 days
        if note.created:
            try:
                created_date = date.fromisoformat(note.created)
                if (now - created_date).days <= 14:
                    recent.append((domain, title, str(rel)))
            except ValueError:
                pass

        longest.append((domain, title, str(rel), body_len))

    recent.sort(key=lambda x: x[0])
    longest.sort(key=lambda x: x[3], reverse=True)

    lines = [
        "# Wiki-Cache",
        "",
        "> Auto-generated hot cache. Recent (14d) + high-value notes.",
        f"> Generated: {now.isoformat()}",
        "",
        "## Recent (14 days)",
        "",
    ]
    if recent:
        for domain, title, _ in recent[:30]:
            lines.append(f"- [[{title}]] ({domain})")
    else:
        lines.append("*No recent notes.*")

    lines += ["", "## Longest Notes", ""]
    for domain, title, path, _ in longest[:20]:
        lines.append(f"- [[{title}]] ({domain})")

    lines += ["", "## Domains", ""]
    for domain in vault.get_domains():
        count = len(vault.list_notes(folder=domain))
        lines.append(f"- [[{domain}/Index]] ({count} notes)")

    lines.append("")
    (vault_path / "Wiki-Cache.md").write_text("\n".join(lines), encoding="utf-8")

    index.close()
    print(f"Wiki-Cache.md rebuilt. {len(recent)} recent, {len(longest[:20])} longest, {len(vault.get_domains())} domains.")
    return 0


# ── subcommand: index ──────────────────────────────────────────────────────

def cmd_index(args) -> int:
    """Vault index maintenance: `index refresh` updates the index incrementally
    (EM-603: only notes whose file stat changed are read), `index rebuild` runs
    the same safe refresh under its older name, and `index status` reports
    freshness without touching anything.

    The index (index.db) is only written by `init`, the remember→vault path,
    and `project_to_vault`. Notes added by other tools (wiki.py, Obsidian,
    vault auto-commit) never reach it, so without a periodic refresh the
    health check flags it stale.
    """
    vault_path, index_path = _resolve_env()

    if args.index_command == "status":
        if not index_path.exists():
            print(f"Index DB missing: {index_path}")
            return 1

        age_h = (time.time() - index_path.stat().st_mtime) / 3600
        conn = sqlite3.connect(str(index_path))
        try:
            notes = conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()[0]
        except sqlite3.Error:
            notes = None
        finally:
            conn.close()
        print(f"Index DB:    {index_path}")
        print(f"Notes:       {notes if notes is not None else 'unavailable'}")
        print(f"Age:         {age_h:.1f} h")
        return 0

    if args.index_command in ("rebuild", "refresh"):
        vault = Vault(vault_path)
        index = VaultIndex(index_path)
        try:
            started = time.monotonic()
            count = index.rebuild(vault, include_archive=getattr(args, "include_archive", False))
            elapsed = time.monotonic() - started
            verb = "refreshed" if args.index_command == "refresh" else "rebuilt"
            print(f"Index {verb}: {count} notes in {elapsed:.3f}s ({vault_path} -> {index_path})")
            return 0
        finally:
            index.close()

    print("Usage: entropicmem index rebuild|refresh|status", file=sys.stderr)
    return 1


# ── subcommand: query ──────────────────────────────────────────────────────

def cmd_query(args) -> int:
    """Search the vault and return cited results."""
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    index = VaultIndex(index_path)

    result = retrieve_composed(
        query=args.query,
        vault=vault,
        index=index,
        top_k=args.top_k,
        domain=args.domain,
        use_semantic=args.semantic,
    )

    print(result.to_text())
    index.close()
    return 0


# ── subcommand: note ────────────────────────────────────────────────────────

def cmd_note(args) -> int:
    """Create a permanent note from stdin."""
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)

    body = sys.stdin.read().strip()
    if not body:
        print("Error: no input on stdin. Pipe content to `entropicmem note`.", file=sys.stderr)
        return 1

    title = args.title or "Untitled Note"
    domain = args.domain or "Knowledge"

    path = vault.write_note(
        folder=domain,
        title=title,
        body=body,
        tags=args.tags.split(",") if args.tags else [],
        domain=domain,
    )

    index = VaultIndex(index_path)
    note = vault.read_note(path)
    index.upsert_note(note)
    index.close()

    print(f"Note created: {path}")
    return 0



# ── subcommand: open ────────────────────────────────────────────────────────

def cmd_open(args) -> int:
    vault_path, _ = _resolve_env()
    vault = Vault(vault_path)
    try:
        vault.open_note(args.note_id)
        print(f"Opened: {args.note_id}")
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


# ── subcommand: ingest ──────────────────────────────────────────────────────

def cmd_ingest(args) -> int:
    """Read one source into a single ``Sources/`` note and queue its claims.

    EM-607 replaced the v2 behaviour: that path wrote a literature note into
    ``inbox`` plus one *atomic* note per capitalised phrase, so ingesting a
    single article littered the vault with notes for every proper noun in it.
    Now one document makes one chunked note, and the knowledge it carries
    becomes **pending** memories (``source=ingest``, the URL as evidence) that a
    human promotes — the same review queue EM-604's vault edits use.

    The memory half needs a store that already exists; ingest never creates one,
    because a one-shot CLI read should not bootstrap a memory database as a side
    effect. Without a store the source note is still written.
    """
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    domain = validate_domain(args.domain or "Knowledge")

    try:
        raw, label, is_html, title_hint = _read_ingest_source(args.source)
    except (OSError, ValueError) as exc:
        print(f"Error reading source: {exc}", file=sys.stderr)
        return 1
    if not raw.strip():
        print("Error: the source had no content.", file=sys.stderr)
        return 1

    try:
        source = prepare(raw, url=label, title=title_hint, is_html=is_html)
    except SourceTooLarge as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not source.text:
        print("Error: no readable text in the source.", file=sys.stderr)
        return 1

    llm = None if getattr(args, "no_llm", False) else _ingest_llm()
    points = key_points(source.text, llm=llm)

    report = QueueReport()
    skipped: list[str] = []
    db_path = _memory_db_path()
    if db_path.is_file():
        engine = _engine()
        try:
            report = queue_claims(engine, points.claims, url=source.url, domain=domain)
        except Exception as exc:  # the note still gets written; say why the queue did not
            skipped.append(f"memory queue failed: {exc}")
        finally:
            engine.close()

    title, body = build_note(source, points, entities=report.entities)
    is_url = source.url.startswith(("http://", "https://"))
    path = vault.write_note(
        SOURCES_FOLDER,
        title,
        body,
        tags=["literature", "ingested"],
        source="ingest",
        source_url=source.url if is_url else "",
        note_type="literature",
        domain=domain,
    )
    index = VaultIndex(index_path)
    note = vault.read_note(path)
    index.upsert_note(note)
    index.upsert_edges_for_note(vault, note)
    index.close()

    print(f"  Source note: {path}")
    print(
        f"Ingested: 1 source note, {len(report.pending_ids)} pending memories, "
        f"{len(report.entities)} entity links"
    )
    if points.from_llm:
        print("  Key points: configured LLM")
    if source.truncated:
        print(
            f"  Note: source truncated to {len(source.text):,} of "
            f"{source.original_chars:,} characters"
        )
    if not db_path.is_file():
        print(f"  Memory: no store at {db_path} - source note only")
    for line in skipped:
        print(f"  Warning: {line}", file=sys.stderr)
    return 0


def _read_ingest_source(source_arg) -> tuple[str, str, bool, str]:
    """Return ``(raw, label, is_html, title_hint)`` for one source argument.

    ``-``/absent reads stdin as text; ``http(s)`` fetches and is HTML; anything
    else is a file, and its suffix decides whether it is parsed as HTML. The
    label is what the note records as its source: the URL itself, the path, or
    ``""`` for stdin.
    """
    if source_arg in (None, "", "-"):
        return sys.stdin.read(), "", False, "Stdin Capture"

    source = str(source_arg)
    if source.startswith(("http://", "https://")):
        import http.client

        url = validate_url(source)
        try:
            raw = safe_fetch(url)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise ValueError(f"{url}: {exc}") from exc
        check_source_size(raw)
        return raw, url, True, ""

    path = Path(source)
    if not path.exists():
        raise ValueError(f"file not found: {source}")
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise SourceTooLarge(path.stat().st_size)
    raw = path.read_text(encoding="utf-8", errors="replace")
    check_source_size(raw)
    is_html = path.suffix.lower() in (".html", ".htm", ".xhtml")
    return raw, str(path), is_html, ""


def _ingest_llm():
    """The configured formation backend, or ``None`` when none is available.

    Appendix C.6's key-point pass is optional by the card, so this returns
    ``None`` unless a backend actually answers ``available()``: the Hermes
    auxiliary client when the host is importable, else an OpenAI-compatible
    endpoint configured by ``ENTROPICMEM_LLM_BASE_URL``/``..._MODEL``. Nothing
    here reads the host's ``config.yaml`` — the provider does that for the
    session paths, and ``ingest --no-llm`` is this command's own switch.
    """
    try:
        from em.formation.llm import FormationLLM, select_backend
    except Exception:  # a broken optional import must not break ingest
        return None
    try:
        backend = select_backend("auto")
        if not backend.available():
            return None
        return FormationLLM(backend)
    except Exception:
        return None


# ── subcommand: ingest-pile ─────────────────────────────────────────────────

def cmd_ingest_pile(args) -> int:
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    index = VaultIndex(index_path)
    d = Path(args.dir)
    if not d.is_dir():
        print(f"Error: not a directory: {d}", file=sys.stderr)
        return 1
    files = [str(f) for f in d.rglob("*") if f.suffix in (".md", ".txt", ".html", ".json")]
    if not files:
        print(f"No readable files found in {d}")
        return 0

    domain = args.domain or "Knowledge"
    print(f"Ingesting {len(files)} sources from {d}")

    all_titles = []
    for f in files:
        with open(f, encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
        p = Path(f)
        title = vault.sanitize(p.stem)
        all_titles.append(title)
        key_points = [line.strip() for line in text.split("\n") if line.strip() and len(line.strip()) > 20][:10]
        links = [f"- [[{t}]]" for t in all_titles if t != title][:10]
        lit_body = (
            f"**Source:** {f}\n\n"
            f"## Key Points\n"
            + "\n".join(f"- {pt[:200]}" for pt in key_points)
            + "\n\n## Links\n"
            + "\n".join(links)
            + "\n"
        )
        lit_path = vault.write_note("inbox", f"Lit - {title}", lit_body, tags=["literature","pile-ingested","auto-ingested"], source=str(f), domain=domain, note_type="literature")
        lit_note = vault.read_note(lit_path)
        index.upsert_note(lit_note)
        index.upsert_edges_for_note(vault, lit_note)

    index.close()
    print(f"Done: {len(files)} literature notes with cross-references (domain: {domain})")
    return 0


# ── subcommand: moc ─────────────────────────────────────────────────────────

def cmd_moc(args) -> int:
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    index = VaultIndex(index_path)
    domains = [args.domain] if args.domain else vault.get_domains()
    for domain in domains:
        # One contained resolution for both the read and the write. A folder
        # that escapes the vault is refused here, before anything is written.
        try:
            domain_dir = vault.resolve_path(domain)
            notes = vault.list_notes(folder=domain)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            index.close()
            return 2
        domain_dir.mkdir(exist_ok=True)
        lines = [
            "---",
            f'title: "{domain} — Map of Content"',
            'type: "index"',
            f'created: "{date.today().isoformat()}"',
            f'domain: "{domain}"',
            'source: "agent"',
            'agent: true',
            '---',
            '',
            f"# {domain} — Map of Content",
            "",
            "> Auto-generated MOC.",
            f"> Generated: {date.today().isoformat()}",
            "",
            "## Notes",
            "",

            ]
        for rel in notes:
            note = vault.read_note(rel)
            lines.append(f"- [[{note.title}]] — {note.note_type}")
        (domain_dir / "Index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for rel in notes:
            text = (vault.root / rel).read_text(encoding="utf-8")
            if "## Links" not in text:
                text += f"\n\n## Links\n- [[{domain}/Index]]\n"
            elif f"[[{domain}/Index]]" not in text:
                text = text.replace("## Links", f"## Links\n- [[{domain}/Index]]")
            (vault.root / rel).write_text(text, encoding="utf-8")
            note = vault.read_note(rel)
            index.upsert_note(note)
            index.upsert_edges_for_note(vault, note)
        print(f"  {domain}: {len(notes)} notes indexed + backlinks added")
    index.close()
    print(f"MOC rebuilt for {len(domains)} domain(s).")
    return 0


# ── subcommand: research ────────────────────────────────────────────────────

def cmd_research(args) -> int:
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    q = args.query
    brief = (
        f"# Research: {q}\n\n"
        f"> Agent-driven research brief (created {date.today().isoformat()}).\n"
        f"> Run web_search for the query below, fetch 2-4 top sources with\n"
        f"> web_extract, synthesize into this note, and link related notes.\n\n"
        f"## Query\n{q}\n\n"
        f"## Sources\n_Add findings here after web_search._\n\n"
        f"## Key Findings\n_Add synthesized findings here._\n\n"
        f"## Links\n- [[Wiki-Cache]]\n"
    )
    path = vault.write_note("inbox", f"Research - {q[:40]}", brief, tags=["literature","research"], note_type="literature", source="agent", domain="Knowledge")
    index = VaultIndex(index_path)
    note = vault.read_note(path)
    index.upsert_note(note)
    index.close()
    print(f"Research brief: {path}")
    print("NEXT: agent runs web_search then web_extract, appends findings.")
    return 0


# ── subcommand: graph ─────────────────────────────────────────────────────

def cmd_graph(args) -> int:
    vault_path, index_path = _resolve_env()
    index = VaultIndex(index_path)

    if args.graph_command == "export":
        out_dir = Path(args.output_dir).resolve()
        fmt = args.format
        domain = args.domain or None
        min_imp = args.min_importance
        max_n = args.max_nodes

        entity_graph = None
        if getattr(args, "entities", False):
            if fmt not in ("json", "html"):
                print(
                    "Error: --entities is only supported for --format html or json.",
                    file=sys.stderr,
                )
                return 2
            entity_graph = load_entity_graph(
                _memory_db_path(),
                scope_profile=DEFAULT_PROFILE,
                scope=getattr(args, "scope", "owner"),
            )

        if fmt == "json":
            export_json(
                index, out_dir / "graph.json",
                domain=domain, min_importance=min_imp, max_nodes=max_n,
                include_bodies=getattr(args, "include_bodies", True),
                entity_graph=entity_graph,
            )
            print(f"Exported: {out_dir / 'graph.json'}")
        elif fmt == "dot":
            export_dot(index, out_dir / "graph.dot", domain=domain, min_importance=min_imp, max_nodes=max_n)
            print(f"Exported: {out_dir / 'graph.dot'}")
        elif fmt == "html":
            export_html(
                index, out_dir / "graph.html",
                domain=domain, min_importance=min_imp, max_nodes=max_n,
                vault_root=vault_path,
                include_bodies=getattr(args, "include_bodies", True),
                entity_graph=entity_graph,
            )
            print(f"Exported: {out_dir / 'graph.html'}")
            print(f"Open with: file://{out_dir / 'graph.html'}")
        elif fmt == "canvas":
            export_canvas(index, out_dir / "graph.canvas", domain=domain, min_importance=min_imp, max_nodes=max_n)
            print(f"Exported: {out_dir / 'graph.canvas'}")

        if entity_graph is not None:
            if entity_graph.available:
                print(
                    f"Entities: {len(entity_graph.entities)} nodes, "
                    f"{len(entity_graph.relations)} relations "
                    f"(profile {DEFAULT_PROFILE!r}, "
                    f"scope {entity_graph.scope!r})"
                )
            else:
                print(f"Entities: not loaded ({entity_graph.reason})")
    elif args.graph_command == "serve":
        out_dir = Path(args.dir).resolve()
        if not (out_dir / "graph.html").exists():
            print(f"Error: graph.html not found in {out_dir}. Run 'graph export' first.", file=sys.stderr)
            index.close()
            return 1
        # EM-114: loopback-only unless ENTROPICMEM_GRAPH_EXPOSE=1, Host
        # allowlist, CSP, and only graph.html/graph.json are served.
        from graph_static import is_loopback_host, make_server

        port = args.port
        bind = getattr(args, "bind", "127.0.0.1") or "127.0.0.1"
        index.close()
        try:
            httpd = make_server(out_dir, bind, port)
        except PermissionError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 2
        host, actual_port = httpd.server_address[:2]
        shown = f"[{host}]" if ":" in str(host) else host
        if not is_loopback_host(bind):
            print("Warning: serving WITHOUT authentication on a non-loopback address "
                  "(ENTROPICMEM_GRAPH_EXPOSE=1).", file=sys.stderr)
        print(f"Serving graph at http://{shown}:{actual_port}/graph.html (Ctrl+C to stop)")
        try:
            with httpd:
                httpd.serve_forever()
        except KeyboardInterrupt:
            print()
        return 0
    elif args.graph_command == "show":
        # Phase 10: graph-aware note connections (unified graph_edges table)
        import sqlite3 as _sqlite

        from graph_query import get_connected_notes, graph_stats, init_graph_schema

        db_path = index_path  # reuse the index DB
        conn = _sqlite.connect(str(db_path))
        init_graph_schema(conn)
        stats = graph_stats(conn)
        if stats["total_links"] == 0:
            print("Link graph is empty. Run 'entropicmem index rebuild' to reindex notes and edges.")
            conn.close()
            index.close()
            return 0
        result = get_connected_notes(conn, args.target, depth=args.depth)
        conn.close()
        if result["outgoing"]:
            print(f"Outgoing links from [[{args.target}]]:")
            for t in sorted(result["outgoing"]):
                print(f"  -> [[{t}]]")
        if result["incoming"]:
            print(f"Incoming links to [[{args.target}]]:")
            for t in sorted(result["incoming"]):
                print(f"  <- [[{t}]]")
        if not result["outgoing"] and not result["incoming"]:
            print(f"No connections found for [[{args.target}]].")
    else:
        print("Usage: entropicmem graph export|serve|show", file=sys.stderr)
        index.close()
        return 1

    index.close()
    return 0


# ── subcommand: project ──────────────────────────────────────────────────

def cmd_memory(args) -> int:
    if args.memory_command == "upgrade":
        # Chunk 52: handled BEFORE the handler's own Vault/VaultIndex/engine
        # constructions — the upgrade opens the store itself (read-only for
        # --status, the migrator for the real act), and a v2 engine or index
        # constructed over the file first would write to it and hold locks
        # the migration must not compete with.
        return _cmd_memory_upgrade(args)
    if args.memory_command == "project":
        # Guarded before any path is resolved: building a Vault/VaultIndex for a
        # command that is about to refuse would create directories for nothing.
        _refuse_on_v3("memory project")
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    index = VaultIndex(index_path)
    engine = _engine()

    if args.memory_command == "project":
        r = engine.project_to_vault(vault, index, limit=500)
        print(f"Memory project: {r['created']} created, {r['updated']} updated, {r['skipped']} skipped")
        index.close()
        engine.close()
        return 0
    elif args.memory_command == "stats":
        s = engine.stats()
        print(f"Memory DB: {s['db_path']}")
        print(f"Facts: {s['fact_count']}")
        print(f"Domains: {s['domains']}")
        engine.close()
        return 0
    elif args.memory_command == "list":
        domain = getattr(args, "domain", None)
        limit = getattr(args, "limit", 50)
        facts = engine.list_facts(domain=domain, limit=limit)
        for f in facts:
            preview = f.content.replace("\n", " ")[:120]
            print(f"{f.id}\t{f.domain}\t{preview}")
        engine.close()
        return 0
    elif args.memory_command == "reindex":
        r = engine.rebuild_fts()
        print(
            f"FTS rebuilt: {r['fts_before']} -> {r['fts_after']} rows "
            f"({r['facts']} facts)"
        )
        engine.close()
        return 0
    else:
        print("Usage: entropicmem memory project|stats|list|reindex|upgrade", file=sys.stderr)
        engine.close()
        return 1



# ── subcommand: recall ───────────────────────────────────────────────────

def cmd_recall(args) -> int:
    if getattr(args, "related", None):
        _refuse_on_v3("recall --related")
    if getattr(args, "scope", "own") in ("shared", "all"):
        _refuse_on_v3("recall --scope")
    engine = _engine()

    # Sprint A: graph-neighbor recall via the triples table
    related_id = getattr(args, "related", None)
    if related_id:
        try:
            related_id = validate_entropic_id(related_id)
        except ValueError as e:
            print(f"Error: {e}", file=sys.stderr)
            engine.close()
            return 1
        results = engine.recall_related(related_id, top_k=args.top_k)
        if not results:
            print("No related facts.")
            engine.close()
            return 0
        for r in results:
            preview = r.content.replace("\n", " ")
            print(f"[{r.id}] ({r.domain}) imp={r.importance:.2f} {preview}")
        engine.close()
        return 0

    if not args.query:
        print("Error: query required (or use --related FACT_ID)", file=sys.stderr)
        engine.close()
        return 1

    # Sprint A: agent reflection layer over the recalled set
    if getattr(args, "reflect", False):
        data = engine.recall_for_agent(args.query, top_k=args.top_k, domain=args.domain)
        print(json.dumps(data, indent=2))
        engine.close()
        return 0

    if getattr(args, "recall_type", "fact") == "episodic":
        episodes = engine.recall_episodes(
            args.query,
            from_date=getattr(args, "since", None),
            to_date=getattr(args, "until", None),
            limit=args.top_k,
        )
        if not episodes:
            print("No matching episodes.")
            engine.close()
            return 0
        for ep in episodes:
            when = (ep.get("start_ts") or ep.get("created_at") or "?").split("T")[0]
            print(f"[{ep['episode_id']}] ({when}) imp={ep.get('importance', 0.5):.2f} {ep['title']}")
            summary = ep["summary"].replace("\n", " ")
            print(f"    {summary[:160]}")
        engine.close()
        return 0

    scope = getattr(args, "scope", "own")
    if scope in ("shared", "all"):
        results = engine.recall(args.query, top_k=args.top_k, domain=args.domain, scope=scope)
    elif EMBEDDER_AVAILABLE:
        results = engine.recall_hybrid(args.query, top_k=args.top_k, domain=args.domain)
    else:
        results = engine.recall(args.query, top_k=args.top_k, domain=args.domain)
    if not results:
        print("No matching facts.")
        engine.close()
        return 0
    for r in results:
        preview = r.content.replace("\n", " ")
        print(f"[{r.id}] ({r.domain}) imp={r.importance:.2f} {preview}")
    engine.close()
    return 0


# ── subcommand: remember ─────────────────────────────────────────────────

def cmd_remember(args) -> int:
    vault_path, index_path = _resolve_env()
    vault = Vault(vault_path)
    domain = args.domain or "Knowledge"
    tags = args.tags.split(",") if args.tags else ["durable", "agent"]
    title = Vault.make_title(args.fact) or "Fact"
    from em.vault.notes import note_body

    body = note_body(args.fact, domain)
    engine = _engine()
    eid = engine.remember(content=args.fact, title=title, domain=domain, tags=tags, source="agent")
    path = vault.write_note(domain, title, body, tags=tags, domain=domain, frontmatter={"entropic_id": eid})
    index = VaultIndex(index_path)
    note = vault.read_note(path)
    index.upsert_note(note)
    index.upsert_edges_for_note(vault, note)
    index.close()
    engine.close()
    print(f"Remembered: {eid}")
    print(f"Vault note: {path}")
    return 0


# ── subcommand: forget (vault-only) ─────────────────────────────────────────

def cmd_forget(args) -> int:
    vault_path, index_path = _resolve_env()
    try:
        eid = validate_entropic_id(args.entropic_id)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    from em.vault.notes import remove_notes_for_memory

    engine = _engine()
    fact = None
    try:
        fact = engine.get_fact(eid)
    except Exception:
        fact = None
    try:
        engine.forget(eid, confirm=bool(getattr(args, "confirm", False)))
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        engine.close()
        return 1
    except Exception as e:
        print(f"Error: {type(e).__name__}: {e}", file=sys.stderr)
        engine.close()
        return 1
    outcome = remove_notes_for_memory(
        vault_path=vault_path,
        index_db=index_path,
        entropic_ids=[eid, getattr(fact, "id", "")],
        content=getattr(fact, "content", "") or "",
        domain=getattr(fact, "domain", "Knowledge") or "Knowledge",
    )
    for kept in outcome["kept"]:
        print(f"Vault note kept (edited by a person): {kept}")
    if outcome["removed"]:
        for rel in outcome["removed"]:
            print(f"Forgot vault note: {rel}")
    elif not outcome["kept"]:
        print(f"No vault note for id {eid} (memory engine updated if present)")
    engine.close()
    return 0


# ── subcommand: extract (Phase 8: auto-extraction) ───────────────────────────

def cmd_extract(args) -> int:
    """Extract facts from conversation text using heuristic patterns (no LLM needed)."""
    engine = _engine()
    # Read from stdin if no text argument
    if args.text:
        text = args.text
    else:
        text = sys.stdin.read().strip()
    if not text:
        print("No text provided. Pipe conversation text or pass --text.", file=sys.stderr)
        engine.close()
        return 1

    extracted = engine.extract_and_store(
        user_text=text,
        assistant_text="",
        session_id=args.session_id or "cli",
        source=args.source or "auto_extracted",
        min_confidence=args.min_confidence,
    )
    engine.close()

    if not extracted:
        print("No facts extracted.")
        return 0

    print(f"Extracted {len(extracted)} fact(s):")
    for f in extracted:
        print(f"  [{f['domain']}] {f['content'][:80]}... (imp={f['importance']}, id={f['id']})")
    return 0


def cmd_reinforce(args) -> int:
    """Boost a fact's access count and timestamp."""
    try:
        eid = validate_entropic_id(args.entropic_id)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    engine = _engine()
    found = engine.reinforce(eid)
    engine.close()
    if found:
        print(f"Reinforced: {eid}")
    else:
        print(f"Fact not found: {eid}", file=sys.stderr)
        return 1
    return 0


def cmd_patch_core(args) -> int:
    """Surgically update Core Memory (Persona.md or User Profile).

    Delegates to CoreMemory (vault.py) — single source of truth for
    Core Memory file creation, reading, and patching.
    """
    vault_path, _ = _resolve_env()
    core = CoreMemory(vault_path)

    if not args.patch:
        # Read-only mode
        content = core.persona if args.target == "persona" else core.user_profile
        target_name = "Persona" if args.target == "persona" else "User_Profile"
        print(f"=== Core/{target_name}.md ===")
        print(content)
        return 0

    success = core.patch(
        target=args.target,
        old_text=args.patch,
        new_text=args.replacement or "",
    )
    if not success:
        target_name = "Persona" if args.target == "persona" else "User_Profile"
        print(f"Patch text not found in Core/{target_name}.md", file=sys.stderr)
        return 1

    target_name = "Persona" if args.target == "persona" else "User_Profile"
    print(f"Patched Core/{target_name}.md")
    return 0


def cmd_check_deps(args) -> int:
    """Report optional dependency status."""
    print("[EntropicMem deps]")
    print(f"  Core:        OK (Python {sys.version_info.major}.{sys.version_info.minor}, stdlib)")
    print(f"  sentence-tf: {'INSTALLED' if EMBEDDER_AVAILABLE else 'NOT INSTALLED  -> semantic re-rank disabled'}")
    # The v3 selection order, read from the module that makes the choice, so
    # this report cannot drift from what `embeddings.backend: auto` does.
    from em.embeddings.backends import SELECTION_ORDER, select_backend

    chosen = select_backend("auto", env=dict(os.environ))
    for name in SELECTION_ORDER:
        present = select_backend(name, env=dict(os.environ)).name == name
        if name == "openai_compat":  # an endpoint, not a package
            state = "CONFIGURED" if present else "NOT CONFIGURED  -> set ENTROPICMEM_EMBEDDINGS_BASE_URL"
        else:
            state = "INSTALLED" if present else "NOT INSTALLED"
        print(f"  {name + ':':<24}{state}")
    if chosen.name == "none":
        print("  auto would use: none  -> recall is lexical (install an optional extra, "
              "or set ENTROPICMEM_EMBEDDINGS_BASE_URL)")
    else:
        print(f"  auto would use: {chosen.name}")
    has_graphviz = shutil.which("dot") is not None
    print(f"  graphviz:    {'INSTALLED' if has_graphviz else 'NOT INSTALLED  -> DOT export disabled'}")
    print(f"  Version:     {__version__}")
    return 0


# ── subcommand: embed (Phase 7) ──────────────────────────────────────────────

def _configured_embedding_model() -> str:
    try:
        _, loaded = _doctor_config()
        if loaded is not None:
            return str(loaded.config.embeddings.model or "")
    except Exception:
        pass
    try:
        from em.config import Config

        return str(Config().embeddings.model or "")
    except Exception:
        return ""


def _rebuild_v3_embeddings() -> int:
    """Delete the configured model's vectors and queue a fresh backfill."""
    from em.store.db import Store
    from em.store.jobs import JobQueue

    path = _memory_db_path()
    model = _configured_embedding_model()
    if not model:
        print("Error: no embeddings model configured.", file=sys.stderr)
        return 1
    store = Store(str(path))
    try:
        with store.transaction() as conn:
            cur = conn.execute("DELETE FROM embeddings WHERE model=?", (model,))
            removed = int(cur.rowcount or 0)
            job_id = JobQueue(conn).enqueue(
                "embed_backfill",
                {"model": model},
                dedupe_key=f"embed_backfill:{model}",
                requeue_finished=True,
            )
    finally:
        store.close()
    print(
        f"Embedding rebuild: removed {removed} vector row(s) for {model}; "
        f"queued embed_backfill ({job_id})."
    )
    return 0


def cmd_embed(args) -> int:
    """Rebuild or report embedding coverage."""
    if args.rebuild and _store_is_v3():
        return _rebuild_v3_embeddings()
    engine = _engine()
    if args.rebuild:
        result = engine.rebuild_embeddings()
        print(f"Embedding rebuild: {result['embedded']}/{result['total']} embedded, "
              f"{result.get('errors', 0)} errors")
    else:
        stats = engine.embedding_stats()
        if not stats.get("available", False):
            print(f"Embeddings: {stats.get('message', 'not available')}")
        else:
            print(f"Embeddings: {stats['embedded_facts']}/{stats['total_facts']} "
                  f"({stats['coverage_pct']}%) — model: {stats['model']}")
    engine.close()
    return 0


# ── subcommand: timeline (Phase 8) ───────────────────────────────────────────

def cmd_episode(args) -> int:
    """Episodic memory: add / list / stats (v2.2.0 G1)."""
    engine = _engine()
    cmd = getattr(args, "episode_command", None)
    if cmd == "add":
        linked = [f.strip() for f in (args.linked_fact_ids or "").split(",") if f.strip()]
        eid = engine.add_episode(
            title=args.title,
            summary=args.summary,
            start_ts=args.start_ts,
            end_ts=args.end_ts,
            source_session=args.source_session,
            linked_fact_ids=linked,
            importance=args.importance,
            domain=args.domain,
            source=args.source,
        )
        print(f"Episode added: {eid}")
        engine.close()
        return 0
    if cmd == "list":
        episodes = engine.list_episodes(
            from_date=args.from_date, to_date=args.to_date,
            domain=args.domain, limit=args.limit,
        )
        if not episodes:
            print("No episodes in range.")
        for ep in episodes:
            when = (ep.get("start_ts") or ep.get("created_at") or "?").split("T")[0]
            print(f"[{ep['episode_id']}] ({when}) imp={ep.get('importance', 0.5):.2f} {ep['title']}")
            summary = ep["summary"].replace("\n", " ")
            print(f"    {summary[:160]}")
        engine.close()
        return 0
    if cmd == "stats":
        stats = engine.episode_stats()
        print(f"Episodes: {stats['total']}")
        for domain, count in stats["by_domain"].items():
            print(f"  {domain}: {count}")
        engine.close()
        return 0
    print("Usage: entropicmem episode add|list|stats", file=sys.stderr)
    engine.close()
    return 1


def cmd_triple(args) -> int:
    """Knowledge triples: extract / list / stats / neighbors / path / inconsistencies (v2.2.0 G2)."""
    _refuse_on_v3("triple")
    engine = _engine()
    cmd = getattr(args, "triple_command", None)
    if cmd == "extract":
        count = extract_triples_from_engine(engine)
        print(f"Triple extraction: {count} new triples written")
        engine.close()
        return 0
    if cmd == "stats":
        stats = engine.triple_stats()
        print(f"Triples: {stats['total']} (distinct subjects: {stats['distinct_subjects']})")
        for source, count in stats["by_source"].items():
            print(f"  {source}: {count}")
        engine.close()
        return 0
    if cmd == "neighbors":
        triples = engine.triple_neighbors(args.entity)
        if not triples:
            print(f"No relations found for: {args.entity}")
        for t in triples:
            direction = "->" if t["subject"] == args.entity else "<-"
            other = t["object"] if t["subject"] == args.entity else t["subject"]
            print(f"  {args.entity} {direction} {t['predicate']} {other} (conf={t['confidence']:.2f})")
        engine.close()
        return 0
    if cmd == "path":
        path = engine.triple_path(args.start, args.end)
        if not path:
            print(f"No path from '{args.start}' to '{args.end}'")
        for i, t in enumerate(path):
            print(f"  {i + 1}. {t['subject']} --{t['predicate']}--> {t['object']}")
        engine.close()
        return 0
    if cmd == "inconsistencies":
        issues = engine.triple_inconsistencies()
        if not issues:
            print("No conflicting relations found.")
        for issue in issues:
            print(f"  {issue['subject']} --{issue['predicate']}--> {issue['objects']} ({issue['n_objects']} variants)")
        engine.close()
        return 0
    if cmd == "list":
        triples = engine.list_triples(
            subject=args.subject, predicate=args.predicate,
            object_=args.object, source=args.source, limit=args.limit,
        )
        if not triples:
            print("No triples match.")
        for t in triples:
            print(f"  {t['subject']} --{t['predicate']}--> {t['object']} (src={t['source']}, conf={t['confidence']:.2f})")
        engine.close()
        return 0
    print("Usage: entropicmem triple extract|list|stats|neighbors|path|inconsistencies", file=sys.stderr)
    engine.close()
    return 1


def cmd_timeline(args) -> int:
    """Show facts in chronological order within a date range."""
    engine = _engine()
    facts = engine.timeline(
        from_date=args.from_date,
        to_date=args.to_date,
        domain=args.domain,
        limit=args.limit,
    )
    if not facts:
        print("No facts in the specified range.")
        engine.close()
        return 0
    for f in facts:
        preview = f.content.replace("\n", " ")[:100]
        print(f"[{f.created_at[:10]}] ({f.domain}) {preview}")
    engine.close()
    return 0


# ── subcommand: security (Phase 11) ─────────────────────────────────────────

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


# ── subcommand: export / import (Phase 11.2; EM-113 hardening) ──────────────

MANIFEST_VERSION = 2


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
            for p in sorted(vault_path.rglob("*")):
                if not p.is_file() or p.is_symlink():
                    continue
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
                    target = vault_path / name[len("vault/"):]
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

# ── subcommand: history (Phase 11.3) ────────────────────────────────────────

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


# ── subcommand: consolidate (M2) ───────────────────────────────────────────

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


# ── main ────────────────────────────────────────────────────────────────────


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


#: One doctor line: (status, check name, detail).
_DoctorCheck = tuple[str, str, str]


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

            backend_path = Path(__file__).resolve().parent.parent / "_backend.py"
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
