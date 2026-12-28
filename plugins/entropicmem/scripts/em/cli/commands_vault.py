"""Vault, ingest, query, lint, moc, hotcache, research and graph CLI commands."""

# ruff: noqa: E402

from __future__ import annotations

import shutil
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path

# Scripts dir on sys.path for the bare modules (memory_engine, em_internal, ...).
_SCRIPT_DIR = Path(__file__).resolve().parents[2]
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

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
from em_internal.index import VaultIndex  # noqa: E402
from em_internal.retrieval import retrieve_composed  # noqa: E402
from em_internal.vault import (  # noqa: E402
    DEFAULT_DOMAINS,
    Vault,
    hermes_home_path,
)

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

    def backup_existing(dest: Path) -> Path:
        """Keep the current file without overwriting an earlier .bak."""
        backup = dest.with_suffix(dest.suffix + ".bak")
        n = 2
        while backup.exists():
            backup = dest.with_suffix(dest.suffix + f".bak-{n}")
            n += 1
        shutil.copy2(dest, backup)
        return backup

    for filename, content in _SEED_FILES.items():
        dest = vault_path / filename
        if dest.exists() and not args.force:
            skipped.append(filename)
            continue
        if dest.exists():
            backup = backup_existing(dest)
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

    # Template files: like the seed files, an existing template is kept unless
    # --force is given (and then the old one is backed up first).
    tmpl_dir = vault_path / "templates"
    for name, kind in (
        ("permanent.md", "permanent"),
        ("literature.md", "literature"),
        ("moc.md", "moc"),
        ("index.md", "index"),
    ):
        dest = tmpl_dir / name
        label = f"templates/{name}"
        if dest.exists() and not args.force:
            skipped.append(label)
            continue
        if dest.exists():
            backup = backup_existing(dest)
            print(f"  Backed up: {label} -> {backup.name}")
        _write_template(dest, kind)
        created.append(label)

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
