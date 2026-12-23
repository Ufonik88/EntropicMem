"""Memory, recall, remember/forget/extract, embeddings, episodes and triples CLI commands."""

# ruff: noqa: E402

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

# Scripts dir on sys.path for the bare modules (memory_engine, em_internal, ...).
_SCRIPT_DIR = Path(__file__).resolve().parents[2]
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from em import __version__  # noqa: E402
from em_internal.index import VaultIndex  # noqa: E402
from em_internal.retrieval import EMBEDDER_AVAILABLE  # noqa: E402
from em_internal.vault import (  # noqa: E402
    CoreMemory,
    Vault,
)
from triple_extract import extract_triples_from_engine  # noqa: E402

from .commands_ops import _cmd_memory_upgrade, _doctor_config  # noqa: F401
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
