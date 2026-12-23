"""Shared CLI helpers: validation, path resolution, the single engine seam, and env bootstrap."""

# ruff: noqa: E402

from __future__ import annotations

import os
import sys
from pathlib import Path

# Scripts dir on sys.path for the bare modules (memory_engine, em_internal, ...).
_SCRIPT_DIR = Path(__file__).resolve().parents[2]
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from em_internal.vault import (  # noqa: E402
    hermes_home_path,
    resolve_vault_path,
)

MAX_FETCH_REDIRECTS = 5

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

def _resolve_env() -> tuple[Path, Path]:
    """Resolve vault path and index DB path from env vars or defaults."""
    vault_path = resolve_vault_path()
    index_db = Path(
        os.environ.get("ENTROPICMEM_INDEX_DB",
                        str(hermes_home_path() / "entropicmem" / "index.db"))
    )
    return vault_path, index_db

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
