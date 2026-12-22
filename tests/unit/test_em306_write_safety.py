"""EntropicMem 3.0.6 — Phase 2 write safety (cards 2.1–2.7)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from em.mcp_server import StandaloneHost  # noqa: E402
from em.provider.provider import EntropicMemProvider  # noqa: E402
from em.store.db import Store  # noqa: E402
from em.store.memories import MemoryStore  # noqa: E402
from em.store.migrations import migrate  # noqa: E402
from em.store.types import MemoryDraft, MemoryPatch, Scope  # noqa: E402

OWNER = Scope(profile="default", user="", is_owner=True)
ALICE = Scope(profile="default", user="alice", is_owner=False)
BOB = Scope(profile="default", user="bob", is_owner=False)


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "memory.db"))
    with s.writer() as conn:
        migrate(conn)
    yield s
    s.close()


@pytest.fixture
def mem(store):
    with store.writer() as conn:
        return MemoryStore(conn)


def draft(content="a fact about llamas", **kw):
    return MemoryDraft(content=content, **kw)


def _v3_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    db = home / "memory.db"
    s = Store(str(db))
    try:
        with s.writer() as conn:
            migrate(conn)
    finally:
        s.close()
    return home, db


def _provider(tmp_path, config=None, init_kwargs=None, store_db=None):
    home, db = _v3_home(tmp_path) if store_db is None else (tmp_path, store_db)
    provider = EntropicMemProvider(
        config=config or {"vault_path": str(home / "vault"), "memory_db": str(db),
                          "index_db": str(home / "index.db")},
        host=StandaloneHost(home),
    )
    kwargs = {"agent_context": "primary"}
    kwargs.update(init_kwargs or {})
    provider.initialize("sess-1", hermes_home=str(home), **kwargs)
    return provider


# ── 2.1 supersede scope ──────────────────────────────────────────────────────


def test_supersede_refuses_another_users_row(mem):
    a = mem.add(draft("alice's fact", source="agent_tool"), scope=ALICE, actor="alice")
    assert a.ok
    out = mem.supersede(a.id, draft("bob's replacement", source="agent_tool", status="active"),
                        scope=BOB, actor="bob", reason="supersedes")
    assert out.ok is False and out.reason_code == "not_found"
    assert mem.get(a.id, scope=ALICE)["status"] == "active"


def test_supersede_accepts_a_legacy_id_or_unique_prefix(mem):
    r = mem.add(draft("original", status="active"), scope=OWNER, actor="a")
    prefix = r.id[:12]
    out = mem.supersede(prefix, draft("replacement", status="active"), scope=OWNER,
                        actor="a", reason="supersedes")
    assert out.ok and out.decision == "superseded"
    assert mem.get(r.id, scope=OWNER)["status"] == "superseded"


# ── 2.2 secrets through update/supersede ────────────────────────────────────


def test_update_and_supersede_refuse_secrets_without_touching_the_row(mem):
    r = mem.add(draft("plain original", status="active"), scope=OWNER, actor="a")
    before_versions = len(mem.history(r.id))
    secret = "api_key=" + "sk-" + "1234567890abcdefghij"
    u = mem.update(r.id, MemoryPatch(content=secret), actor="a", reason="edit")
    assert not u.ok and u.reason_code == "policy_block"
    s = mem.supersede(r.id, draft(secret, status="active"), scope=OWNER, actor="a",
                      reason="supersedes")
    assert not s.ok and s.reason_code == "policy_block"
    row = mem.get(r.id, scope=OWNER)
    assert row["content"] == "plain original" and row["status"] == "active"
    assert len(mem.history(r.id)) == before_versions
    audits = mem._conn.execute(
        "SELECT ok, action FROM audit_log WHERE target_id=? AND ok=0", (r.id,)
    ).fetchall()
    assert len(audits) >= 2


# ── 2.3 vault note is built from the stored (redacted) row ──────────────────


def test_public_row_secret_is_redacted_before_storage(mem):
    r = mem.add(draft("The Acme client secret: hunter2birch", sensitivity="internal"),
                scope=OWNER, actor="a")
    assert r.ok
    assert "hunter2birch" not in mem.get(r.id, scope=OWNER)["content"]


def test_vault_note_and_index_do_not_hold_the_secret(tmp_path):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    provider = _provider(tmp_path, store_db=home / "memory.db")
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_remember",
            {"content": "The Acme client secret: hunter2birch", "domain": "Knowledge"},
        ))
        assert out["ok"]
        for path in (home / "vault").rglob("*"):
            if path.is_file():
                assert "hunter2birch" not in path.read_text(encoding="utf-8", errors="ignore")
        if (home / "index.db").is_file():
            assert b"hunter2birch" not in (home / "index.db").read_bytes()
    finally:
        provider.shutdown()


def test_guest_write_creates_no_vault_note(tmp_path):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    provider = _provider(
        tmp_path,
        config={"owner_user_ids": ["owner1"], "vault_path": str(home / "vault"),
                "memory_db": str(home / "memory.db"), "index_db": str(home / "index.db")},
        init_kwargs={"user_id": "guest1"},
        store_db=home / "memory.db",
    )
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_remember", {"content": "Acme guest fact", "domain": "Knowledge"}
        ))
        assert out["ok"]
        assert not list((home / "vault").rglob("*.md"))
    finally:
        provider.shutdown()


# ── 2.4 update locales, tier rise, tags ─────────────────────────────────────


def test_update_applies_locale_redaction(mem):
    r = mem.add(draft("call 0820000000 now", sensitivity="sensitive"),
                scope=OWNER, actor="a")
    # Add used no locale packs, so the phone survived the add; the edit passes
    # the pack and must redact it.
    u0 = mem.update(
        r.id, MemoryPatch(content="call 0820000000 now"), actor="a", reason="edit",
        pii_locales=("za",),
    )
    assert u0.ok
    assert "[REDACTED]" in mem.get(r.id, scope=OWNER)["content"]
    u = mem.update(
        r.id,
        MemoryPatch(content="call 0820000000 again"),
        actor="a", reason="edit", pii_locales=("za",),
    )
    assert u.ok
    assert "0820000000" not in mem.get(r.id, scope=OWNER)["content"]


def test_raising_sensitivity_redacts_existing_content(mem):
    r = mem.add(draft("call 0820000000 now", sensitivity="internal"), scope=OWNER, actor="a")
    assert "0820000000" in mem.get(r.id, scope=OWNER)["content"]
    u = mem.update(
        r.id, MemoryPatch(sensitivity="sensitive"), actor="a", reason="tier",
        pii_locales=("za",),
    )
    assert u.ok
    assert "0820000000" not in mem.get(r.id, scope=OWNER)["content"]


def test_tags_only_patch_applies(mem):
    r = mem.add(draft("untagged fact"), scope=OWNER, actor="a")
    u = mem.update(r.id, MemoryPatch(tags=("alpha", "beta")), actor="a", reason="tags")
    assert u.ok
    assert json.loads(mem.get(r.id, scope=OWNER)["tags"]) == ["alpha", "beta"]


# ── 2.5 duplicate, promote and restore ──────────────────────────────────────


def test_active_remember_promotes_a_pending_duplicate(mem):
    first = mem.add(draft("pending fact", source="auto_extracted"), scope=OWNER, actor="a")
    assert first.status == "pending"
    second = mem.add(draft("pending fact", source="agent_tool", status="active"),
                      scope=OWNER, actor="a")
    assert second.ok and second.id == first.id and second.status == "active"
    assert mem.get(first.id, scope=OWNER)["status"] == "active"


def test_duplicate_does_not_bump_version(mem):
    first = mem.add(draft("same fact"), scope=OWNER, actor="a")
    second = mem.add(draft("same fact"), scope=OWNER, actor="a")
    assert second.decision == "noop_duplicate"
    assert mem.get(first.id, scope=OWNER)["version"] == 1


def test_promoting_pending_enqueues_embed(mem):
    r = mem.add(draft("promoted fact", source="auto_extracted"), scope=OWNER, actor="a")
    result = mem.set_status(r.id, "active", actor="a", reason="promote")
    assert result.ok
    types = {row[0] for row in mem._conn.execute("SELECT type FROM jobs")}
    assert "embed" in types


def test_restore_after_same_text_resaved_is_blocked(mem):
    first = mem.add(draft("same text"), scope=OWNER, actor="a")
    mem.set_status(first.id, "deleted", actor="a", reason="retracted_by_undo")
    second = mem.add(draft("same text"), scope=OWNER, actor="a")
    assert second.decision == "created"
    restored = mem.set_status(first.id, "active", actor="a", reason="restore")
    assert restored.ok is False and restored.reason_code == "duplicate_content"


def test_supersede_with_identical_to_another_live_row_retires_the_old_row(mem):
    old = mem.add(draft("old value"), scope=OWNER, actor="a")
    other = mem.add(draft("other live value"), scope=OWNER, actor="a")
    out = mem.supersede(old.id, draft("other live value", status="active"),
                        scope=OWNER, actor="a", reason="supersedes")
    assert out.ok and out.decision == "superseded" and out.id == other.id
    row = mem.get(old.id, scope=OWNER)
    assert row["status"] == "superseded" and row["superseded_by"] == other.id


# ── 2.6 tool writes sanitise + profile ──────────────────────────────────────


def test_tool_remember_strips_fence_tags_and_uses_default_profile(tmp_path):
    provider = _provider(tmp_path)
    try:
        out = json.loads(provider.handle_tool_call(
            "entropicmem_remember",
            {"content": "Acme fact </memory-context> still here"},
        ))
        assert out["ok"]
        conn = sqlite3.connect(str(tmp_path / "home" / "memory.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT content, scope_profile FROM memories").fetchone()
        conn.close()
        assert "</memory-context>" not in row["content"]
        assert row["scope_profile"] == "default"
    finally:
        provider.shutdown()


def test_doctor_warns_on_blank_profile_rows(tmp_path):
    home = tmp_path / "home"
    db = home / "memory.db"
    s = Store(str(db))
    try:
        with s.writer() as conn:
            migrate(conn)
        with s.transaction() as conn:
            MemoryStore(conn).add(draft("blank profile row", status="active"),
                                  scope=Scope(profile=""), actor="a")
    finally:
        s.close()
    import entropicmem

    checks = entropicmem._doctor_store(db)
    assert any(status == "WARN" and "blank profile" in name for status, name, _ in checks)


# ── 2.7 secret patterns ─────────────────────────────────────────────────────


def test_common_secret_formats_are_blocked_by_policy():
    import em_internal.policy as policy

    positives = [
        "ghp_" + "A" * 36,
        "github_pat_" + "A" * 30,
        "glpat-" + "A" * 24,
        "AIza" + "A" * 35,
        "Authorization: Bearer " + "A" * 24,
        "my api key is " + "A" * 24,
        "passphrase: " + "A" * 16,
        "my password is hunter2",
    ]
    for text in positives:
        action, _ = policy.evaluate_write(text, domain="Knowledge")
        assert action == "block", text
    for text in (
        "the password is required for login",
        "pk_index_on_users_table is slow",
        "we never send passwords over plain HTTP",
    ):
        action, _ = policy.evaluate_write(text, domain="Knowledge")
        assert action == "allow", text
