"""EntropicMem 3.0.6 — Phase 3 configuration and access (cards 3.1–3.3)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from em.config import load_config  # noqa: E402
from em.facade.engine import V3Engine  # noqa: E402
from em.mcp_server import StandaloneHost  # noqa: E402
from em.policy.scopes import ScopeContext  # noqa: E402
from em.provider import identity  # noqa: E402
from em.provider.provider import EntropicMemProvider  # noqa: E402
from em.retrieval.candidates import scope_sql  # noqa: E402
from em.store.db import Store  # noqa: E402
from em.store.memories import MemoryStore, _in_scope  # noqa: E402
from em.store.migrations import migrate  # noqa: E402
from em.store.types import MemoryDraft, Scope, may_read_owner_only  # noqa: E402


def _v3_home(tmp_path):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    db = home / "memory.db"
    s = Store(str(db))
    try:
        with s.writer() as conn:
            migrate(conn)
    finally:
        s.close()
    return home, db


def _provider(home, init_kwargs=None, config=None):
    provider = EntropicMemProvider(
        config=config or {},
        host=StandaloneHost(home),
    )
    kwargs = {"agent_context": "primary"}
    kwargs.update(init_kwargs or {})
    provider.initialize("sess-306", hermes_home=str(home), **kwargs)
    return provider


# ── 3.1 config loading and wiring ───────────────────────────────────────────


def test_load_config_records_provided_keys_and_parses_json_strings():
    loaded = load_config([
        {
            "scope.owner_user_ids": '["owner1", "owner2"]',
            "scope.guest_hidden_domains": '["People"]',
            "gate.min_cosine": '{"bge-small-en-v1.5": 0.5}',
            "prefetch.enabled": "false",
        }
    ])
    assert loaded.errors == ()
    assert loaded.config.scope.owner_user_ids == ["owner1", "owner2"]
    assert loaded.config.scope.guest_hidden_domains == ["People"]
    assert loaded.config.gate.min_cosine == {"bge-small-en-v1.5": 0.5}
    assert loaded.config.prefetch.enabled is False
    assert set(loaded.provided) == {
        "scope.owner_user_ids",
        "scope.guest_hidden_domains",
        "gate.min_cosine",
        "prefetch.enabled",
    }
    # A default key was not supplied.
    assert "scope.mode" not in loaded.provided


def test_dashboard_json_strings_wire_into_the_provider(tmp_path):
    home, _ = _v3_home(tmp_path)
    (home / "entropicmem").mkdir()
    (home / "entropicmem" / "config.json").write_text(
        json.dumps({
            "scope.owner_user_ids": '["owner1"]',
            "scope.guest_hidden_domains": '["People", "Finance"]',
            "scope.mode": "profile",
            "core.inject_mode": "prefetch",
            "prefetch.enabled": "false",
            "privacy.pii_locales": '["za"]',
            "prefetch.dedup_turns": "3",
            "prefetch.constraint_repeat_turns": "4",
            "mirror.background_review": "true",
            "mirror.builtin_memory": "false",
            "sync.publish_scope": "none",
        }),
        encoding="utf-8",
    )
    provider = _provider(home)
    try:
        assert provider._config["owner_user_ids"] == ["owner1"]
        assert provider._config["guest_hidden_domains"] == ["People", "Finance"]
        assert provider._config["scope_mode"] == "profile"
        assert provider._config["core_inject_mode"] == "prefetch"
        assert provider._config["prefetch_enabled"] is False
        assert provider._config["locale_packs"] == ["za"]
        assert provider._config["prefetch_dedup_turns"] == 3
        assert provider._config["prefetch_constraint_repeat_turns"] == 4
        assert provider._config["mirror"]["background_review"] is True
        assert provider._config["mirror"]["builtin_memory"] is False
        assert provider._config["publish_scope"] == "none"
        assert provider.prefetch("anything at all") == ""
        service = provider._ensure_prefetch_service()
        assert service._dedup_turns == 3
        assert service._constraint_repeat_turns == 4
    finally:
        provider.shutdown()


def test_scope_mode_auto_maps_to_empty_flat_value(tmp_path):
    home, _ = _v3_home(tmp_path)
    (home / "config.json").write_text(
        json.dumps({"scope": {"mode": "auto"}}), encoding="utf-8"
    )
    provider = _provider(home)
    try:
        assert provider._typed_config.scope.mode == "auto"
        assert provider._config["scope_mode"] == ""
    finally:
        provider.shutdown()


@pytest.mark.skipif(importlib.util.find_spec("yaml") is None, reason="PyYAML not installed")
def test_identity_reads_nested_scope_mode(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "plugins:\n  entropicmem:\n    scope:\n      mode: chat\n",
        encoding="utf-8",
    )
    assert identity.read_scope_mode(cfg) == "chat"
    cfg.write_text(
        "plugins:\n  entropicmem:\n    scope:\n      mode: auto\n",
        encoding="utf-8",
    )
    assert identity.read_scope_mode(cfg) is None


# ── 3.2 guest isolation ────────────────────────────────────────────────────


def test_guest_scope_in_profile_mode_cannot_read_owner_only_rows():
    ctx = ScopeContext.from_init_kwargs(
        {"user_id": "guest1", "agent_identity": "p"},
        {"scope_mode": "profile", "owner_user_ids": ["owner1"],
         "guest_hidden_domains": ["People"]},
    )
    scope = ctx.to_scope()
    assert scope.guest is True
    assert scope.user == ""
    assert may_read_owner_only(scope) is False
    assert scope.hidden_domains == ("People",)

    row = {
        "scope_profile": "p", "scope_user": "", "scope_chat": "",
        "visibility": "profile", "sensitivity": "sensitive", "domain": "Knowledge",
    }
    assert _in_scope(row, scope) is False
    clause, params = scope_sql(scope, table="m")
    assert "domain NOT IN" in clause
    assert "People" in params
    assert "sensitivity IN" in clause


def test_owner_scope_has_no_guest_hidden_domains():
    ctx = ScopeContext.from_init_kwargs(
        {"user_id": "owner1", "agent_identity": "p"},
        {"owner_user_ids": ["owner1"], "guest_hidden_domains": ["People"]},
    )
    scope = ctx.to_scope()
    assert scope.guest is False
    assert scope.hidden_domains == ()
    assert may_read_owner_only(scope) is True


def test_guest_tool_search_refuses_notes_and_shared(tmp_path):
    home, _ = _v3_home(tmp_path)
    (home / "vault" / "People").mkdir(parents=True)
    from em_internal.index import VaultIndex
    from em_internal.vault import Vault

    vault = Vault(home / "vault")
    rel = vault.write_note("People", "Secret title", "Acme hidden note body", domain="People")
    idx = VaultIndex(home / "index.db")
    try:
        idx.upsert_note(vault.read_note(rel))
    finally:
        idx.close()
    provider = _provider(
        home,
        init_kwargs={"user_id": "guest1"},
        config={"owner_user_ids": ["owner1"]},
    )
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_search", {"query": "Acme", "sources": ["notes", "shared"]}
        ))
        assert out["results"] == []
        assert any("notes" in w and "guest" in w for w in out.get("warnings", []))
        assert any("shared" in w and "guest" in w for w in out.get("warnings", []))
    finally:
        provider.shutdown()


def test_guest_hidden_domains_applied_to_search_entity_and_stats(tmp_path):
    home, db = _v3_home(tmp_path)
    owner = Scope(profile="default", user="", is_owner=True)
    s = Store(str(db))
    try:
        with s.transaction() as conn:
            ms = MemoryStore(conn)
            hidden = ms.add(
                MemoryDraft(content="Acme People fact in a hidden domain", domain="People"),
                scope=owner, actor="owner",
            ).id
            ms.add(
                MemoryDraft(content="Acme public knowledge fact", domain="Knowledge"),
                scope=owner, actor="owner",
            ).id
            # An entity linked to the hidden-domain memory.
            from em.store.entities import EntityStore

            es = EntityStore(conn)
            ent = es.get_or_create_entity("Acme", scope=owner)
            es.link_memory(hidden, ent, "mention")
    finally:
        s.close()

    provider = _provider(
        home,
        init_kwargs={"user_id": "guest1"},
        config={"owner_user_ids": ["owner1"], "scope_mode": "profile",
                "guest_hidden_domains": ["People"]},
    )
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_search", {"query": "Acme"}
        ))
        contents = [r.get("content", "") for r in out.get("results", [])]
        assert any("public knowledge" in c for c in contents)
        assert not any("hidden domain" in c for c in contents)

        ent_out = json.loads(provider.handle_tool_call(
            "entropicmem_entity", {"name": "Acme"}
        ))
        mem_contents = [m.get("content", "") for m in ent_out.get("memories", [])]
        assert not any("hidden domain" in c for c in mem_contents)

        stats = json.loads(provider.handle_tool_call("entropicmem_stats", {}))
        assert "People" not in stats.get("domains", {})
        assert stats["fact_count"] == 1
    finally:
        provider.shutdown()


# ── 3.3 scope before LIMIT ─────────────────────────────────────────────────


@pytest.fixture
def scoped_engine(tmp_path):
    eng = V3Engine(tmp_path / "memory.db")
    alice = Scope(profile="default", user="alice", is_owner=False)
    bob = Scope(profile="default", user="bob", is_owner=False)
    for i in range(30):
        eng.store.writer().execute(
            "INSERT INTO memories (id, scope_profile, scope_user, scope_chat, visibility,"
            " kind, content, summary, content_hash, domain, tags, status, importance,"
            " confidence, sensitivity, source, created_at, updated_at, token_estimate, version)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"mem_alice{i:02d}", "default", "alice", "", "user", "fact",
                f"Acme budget row {i} zzz-9999", "", f"h_alice_{i}", "Knowledge", "[]",
                "active", 0.5, 0.8, "internal", "agent", "2026-01-01T00:00:00Z",
                "2026-01-01T00:00:00Z", 4, 1,
            ),
        )
    eng.store.writer().execute(
        "INSERT INTO memories (id, scope_profile, scope_user, scope_chat, visibility,"
        " kind, content, summary, content_hash, domain, tags, status, importance,"
        " confidence, sensitivity, source, created_at, updated_at, token_estimate, version)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "mem_bob000", "default", "bob", "", "user", "fact",
            "Acme budget row bob zzz-9999", "", "h_bob", "Knowledge", "[]",
            "active", 0.5, 0.8, "internal", "agent", "2026-01-02T00:00:00Z",
            "2026-01-02T00:00:00Z", 4, 1,
        ),
    )
    yield eng, alice, bob
    eng.close()


def test_scope_filter_runs_before_limit_on_all_four_reads(scoped_engine):
    eng, alice, bob = scoped_engine
    # Bob's one row is behind 30 Alice rows in insertion / recency order.
    b = V3Engine(eng.db_path, scope_user="bob", is_owner=False)
    try:
        recalled = b.recall_with_relevance("budget", top_k=5)
        assert any("bob" in f.content for f in recalled)
        assert all("bob" in f.content or "alice" not in f.content for f in recalled)

        listed = b.list_facts(limit=5)
        assert any("bob" in f.content for f in listed)

        timeline = b.timeline(limit=5)
        assert any("bob" in f.content for f in timeline)
    finally:
        b.close()


def test_stats_are_scoped(scoped_engine):
    eng, alice, bob = scoped_engine
    b = V3Engine(eng.db_path, scope_user="bob", is_owner=False)
    try:
        assert b.stats()["fact_count"] == 1
    finally:
        b.close()
    a = V3Engine(eng.db_path, scope_user="alice", is_owner=False)
    try:
        assert a.stats()["fact_count"] == 30
    finally:
        a.close()
