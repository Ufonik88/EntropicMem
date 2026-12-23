"""EntropicMem 3.0.6 — Phase 6 retrieval quality (cards 6.1–6.7)."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
for _entry in (str(REPO), str(SCRIPTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from plugins.entropicmem import EntropicMemMemoryProvider  # noqa: E402

from em.clock import short_id  # noqa: E402
from em.facade.engine import V3Engine  # noqa: E402
from em.policy.scopes import ScopeContext  # noqa: E402
from em.provider.prefetch_service import PrefetchService  # noqa: E402
from em.store.db import Store  # noqa: E402
from em.store.embeddings import put_embedding  # noqa: E402
from em.store.memories import MemoryStore  # noqa: E402
from em.store.migrations import migrate  # noqa: E402
from em.store.types import MemoryDraft, Scope  # noqa: E402
from em_internal.vault import CoreMemory  # noqa: E402
from memory_engine import MemoryEngine  # noqa: E402

SESSION = "em306-session"
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"


def _start_thread(target, name):
    thread = threading.Thread(target=target, name=name, daemon=True)
    thread.start()
    return thread


def _home_config(tmp_path: Path, *, memory_db: Path, embeddings=None, jobs=None) -> None:
    path = tmp_path / "entropicmem" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict = {"paths": {"memory_db": str(memory_db)}, "jobs": jobs or {}}
    if embeddings is not None:
        payload["embeddings"] = embeddings
    path.write_text(json.dumps(payload), encoding="utf-8")


def _provider(tmp_path: Path, *, memory_db: Path | None = None, **config):
    provider = EntropicMemMemoryProvider(
        config={"core_memory_enabled": False, "touch_on_inject": False, **config}
    )

    def spawn(target, name):
        threading.Thread(target=target, name=name, daemon=True).start()

    provider._spawn = spawn
    provider.initialize(
        SESSION,
        hermes_home=str(tmp_path),
        agent_context="primary",
        agent_identity="default",
    )
    provider._scripts_dir = SCRIPTS
    if memory_db is not None:
        provider._memory_db = memory_db
        provider._profile_id = "default"
    return provider


def _call(provider, name: str, args: dict) -> dict:
    return json.loads(provider.handle_tool_call(name, args))


# --- 6.1 embeddings affect recall -------------------------------------------


def _patch_backend(monkeypatch, *, model: str = DEFAULT_MODEL, vector=(1.0, 0.0, 0.0)):
    calls: list[str] = []

    class Backend:
        name = "fake"
        default_model = model

        def available(self):
            return True

        def warm(self):
            return None

        def embed(self, texts):
            calls.extend(texts)
            return [list(vector) for _ in texts]

    backend = Backend()
    monkeypatch.setattr(
        "em.embeddings.service.select_backend",
        lambda preference="auto", *, model=None, env=None: backend,
    )
    return calls


def test_provider_search_finds_a_vector_match_with_the_default_model_name(
    tmp_path, monkeypatch
):
    db = tmp_path / "memory.db"
    engine = V3Engine(db)
    cape_town = engine.remember(
        content="The user lives in Cape Town.", domain="Knowledge", importance=0.8
    )
    engine.remember(
        content="The user keeps a red notebook.", domain="Knowledge", importance=0.4
    )
    engine.close()
    store = Store(str(db))
    try:
        with store.transaction() as conn:
            put_embedding(
                conn,
                owner_id=cape_town,
                model=DEFAULT_MODEL,
                vector=[1.0, 0.0, 0.0],
                content_hash="",
                created_at="2026-10-16T00:00:00+00:00",
            )
    finally:
        store.close()
    _home_config(
        tmp_path,
        memory_db=db,
        embeddings={"enabled": True, "backend": "auto", "model": DEFAULT_MODEL},
        jobs={"run_in_primary": False},
    )
    calls = _patch_backend(monkeypatch)
    provider = _provider(tmp_path)
    try:
        payload = _call(
            provider,
            "entropicmem_search",
            {"query": "what city am I based in?", "sources": ["memories"]},
        )
        assert payload["ok"] is True
        assert [row["id"] for row in payload["results"]] == [cape_town]
        assert calls == ["what city am I based in?"]
    finally:
        provider.shutdown()


# --- 6.2 extraction negatives and speaker attribution ------------------------


def _engines(tmp_path):
    v2 = MemoryEngine(str(tmp_path / "v2.db"), profile_id="default", hermes_home=tmp_path)
    v3 = V3Engine(tmp_path / "v3.db")
    return v2, v3


def test_no_engine_inverts_a_negative_preference(tmp_path):
    v2, v3 = _engines(tmp_path)
    try:
        for engine in (v2, v3):
            extracted = engine.extract_and_store(
                user_text="I don't like cilantro. I do not want celery. I never use tabs.",
                session_id="s1",
                promote=False,
            )
            contents = [row["content"] for row in extracted]
            assert not any(c == "Preference: Cilantro." for c in contents)
            assert not any(c == "Preference: Celery." for c in contents)
            assert not any(c == "Preference: Tabs." for c in contents)
            # A positive preference still extracts as before.
            positive = engine.extract_and_store(
                user_text="I prefer dark mode.", session_id="s1", promote=False
            )
            assert "Preference: Dark mode." in [row["content"] for row in positive]
    finally:
        v2.close()
        v3.close()


def test_assistant_only_text_yields_no_extracted_candidates(tmp_path):
    v2, v3 = _engines(tmp_path)
    try:
        for engine in (v2, v3):
            assert engine.extract_and_store(
                user_text="",
                assistant_text="I need more information about the error.",
                session_id="s1",
                promote=False,
            ) == []
            mixed = engine.extract_and_store(
                user_text="I prefer short status updates.",
                assistant_text="I need more information about the error.",
                session_id="s1",
                promote=False,
            )
            contents = [row["content"] for row in mixed]
            assert contents, "the user's own preference is still extracted"
            assert not any("information" in c.lower() for c in contents)
    finally:
        v2.close()
        v3.close()


# --- 6.3 search crowding and late filters -----------------------------------


def test_search_interleaves_episodes_with_many_matching_memories(tmp_path):
    db = tmp_path / "memory.db"
    engine = V3Engine(db)
    for n in range(12):
        engine.remember(content=f"Acme gateway fact number {n}.", domain="Knowledge")
    engine.add_episode(
        title="Gateway rollout episode",
        summary="The Acme gateway rollout happened.",
        source_session="s1",
        episode_id="ep_gateway",
        start_ts="2026-12-01T00:00:00.000Z",
    )
    engine.close()
    _home_config(tmp_path, memory_db=db, jobs={"run_in_primary": False})
    provider = _provider(tmp_path)
    try:
        payload = _call(
            provider,
            "entropicmem_search",
            {"query": "gateway", "limit": 10},
        )
        assert payload["ok"] is True
        kinds = [row["kind"] for row in payload["results"]]
        assert "episode" in kinds, kinds
        assert len(payload["results"]) == 10
    finally:
        provider.shutdown()


def test_time_filtered_search_finds_an_old_episode_behind_thirty_newer_ones(tmp_path):
    db = tmp_path / "memory.db"
    engine = V3Engine(db)
    for n in range(30):
        engine.add_episode(
            title=f"Gateway update {n}",
            summary=f"Gateway routine note {n}.",
            source_session="s1",
            episode_id=f"ep_new_{n}",
            start_ts="2026-12-01T00:00:00.000Z",
        )
    engine.add_episode(
        title="Gateway old milestone",
        summary="Gateway legacy milestone summary.",
        source_session="s1",
        episode_id="ep_old_milestone",
        start_ts="2024-01-15T00:00:00.000Z",
    )
    engine.close()
    _home_config(tmp_path, memory_db=db, jobs={"run_in_primary": False})
    provider = _provider(tmp_path)
    try:
        payload = _call(
            provider,
            "entropicmem_search",
            {
                "query": "gateway",
                "sources": ["episodes"],
                "time_from": "2024-01-01",
                "time_to": "2024-01-31",
            },
        )
        assert payload["ok"] is True
        assert [row["title"] for row in payload["results"]] == ["Gateway old milestone"]
    finally:
        provider.shutdown()


# --- 6.4 newest N shown chronologically -------------------------------------


def _episode_rows(engine):
    for n in range(1, 13):
        engine.add_episode(
            title=f"Session {n}",
            summary=f"Body {n}",
            source_session=f"s{n}",
            episode_id=f"ep_s{n}",
            start_ts=f"2026-01-{n:02d}T00:00:00.000Z",
        )


def test_v2_list_episodes_returns_newest_three_chronologically(tmp_path):
    engine = MemoryEngine(str(tmp_path / "v2.db"))
    try:
        _episode_rows(engine)
        assert [e["title"] for e in engine.list_episodes(limit=3)] == [
            "Session 10", "Session 11", "Session 12",
        ]
    finally:
        engine.close()


def test_v3_list_episodes_returns_newest_three_chronologically(tmp_path):
    engine = V3Engine(tmp_path / "v3.db")
    try:
        _episode_rows(engine)
        assert [e["title"] for e in engine.list_episodes(limit=3)] == [
            "Session 10", "Session 11", "Session 12",
        ]
    finally:
        engine.close()


def test_v2_and_v3_timeline_return_newest_facts_chronologically(tmp_path):
    v2 = MemoryEngine(str(tmp_path / "v2.db"))
    try:
        for n in range(1, 13):
            fid = v2.remember(content=f"Acme timeline fact {n}.")
            v2.db.execute("UPDATE facts SET created_at=? WHERE id=?", (f"2026-01-{n:02d}T00:00:00", fid))
        v2.db.commit()
        assert [f.content for f in v2.timeline(limit=3)] == [
            "Acme timeline fact 10.", "Acme timeline fact 11.", "Acme timeline fact 12.",
        ]
    finally:
        v2.close()
    v3 = V3Engine(tmp_path / "v3.db")
    try:
        for n in range(1, 13):
            v3.remember(content=f"Globex timeline fact {n}.")
        with v3.store.writer() as conn:
            rows = conn.execute("SELECT id FROM memories ORDER BY created_at, rid").fetchall()
            for n, row in enumerate(rows, start=1):
                conn.execute(
                    "UPDATE memories SET created_at=? WHERE id=?",
                    (f"2026-01-{n:02d}T00:00:00", row["id"]),
                )
        assert [f.content for f in v3.timeline(limit=3)] == [
            "Globex timeline fact 10.", "Globex timeline fact 11.", "Globex timeline fact 12.",
        ]
    finally:
        v3.close()


# --- 6.5 stale prefetch state ----------------------------------------------


def _prefetch_store(tmp_path):
    store = Store(str(tmp_path / "memory.db"))
    with store.writer() as conn:
        migrate(conn)
    scope = Scope(profile="default")
    with store.transaction() as conn:
        result = MemoryStore(conn).add(
            MemoryDraft(content="Acme staging port is 9090.", source="agent", status="active"),
            scope=scope,
            actor="tester",
        )
        assert result.ok
        mid = result.id
    return store, scope, mid


def _fixed_retrieval(mid):
    row = SimpleNamespace(pinned=False, text="", scope_user="")
    ranking = SimpleNamespace(owner_type="memory", owner_id=mid, score=0.9, key=("memory", mid))

    def retrieve(conn, **kwargs):
        return SimpleNamespace(
            rankings=[ranking],
            rows={ranking.key: row},
            predecessors={},
            partial=False,
            generators_skipped=(),
        )

    return retrieve


def test_prefetch_dedup_is_per_session_and_scope(tmp_path):
    store, scope, mid = _prefetch_store(tmp_path)
    service = PrefetchService(
        connect=store.reader,
        spawn_thread=lambda target, name: _start_thread(target, name),
        retrieve=_fixed_retrieval(mid),
        token_budget=4000,
    )
    try:
        first = service.prefetch("q one", scope=scope, session_id="s1")
        assert first.injected
        same = service.prefetch("q two", scope=scope, session_id="s1")
        assert not same.injected, "deduped within the same session and scope"
        other_session = service.prefetch("q three", scope=scope, session_id="s2")
        assert other_session.injected, "a new session gets the fact again"
        alice = Scope(profile=scope.profile, user="alice")
        bob = Scope(profile=scope.profile, user="bob")
        assert service.prefetch("q four", scope=alice, session_id="group").injected
        assert service.prefetch("q five", scope=bob, session_id="group").injected, (
            "one author's injection must not hide the fact from another"
        )
    finally:
        service.close()
        store.close()


def test_session_switch_clears_recently_injected_and_resets_the_service(tmp_path):
    provider = _provider(tmp_path)
    try:
        calls = {"reset": 0}
        provider._prefetch_service = SimpleNamespace(
            reset=lambda: calls.__setitem__("reset", calls["reset"] + 1),
            note_write=lambda: None,
        )
        provider._recently_injected = {"mem_1": 3}
        provider.on_session_switch("sess-two", reset=False)
        assert provider._recently_injected == {}
        assert calls["reset"] == 1

        provider._recently_injected = {"mem_2": 4}
        provider.on_session_switch("sess-three", reset=True)
        assert provider._recently_injected == {}
        assert calls["reset"] == 2

        provider._recently_injected = {"mem_3": 5}
        provider.on_session_switch("sess-three", rewound=True)
        assert provider._recently_injected == {"mem_3": 5}
        assert calls["reset"] == 2, "a rewind is the same session"
    finally:
        provider.shutdown()


def test_forget_invalidates_the_v2_prefetch_cache(tmp_path):
    db = tmp_path / "memory.db"
    provider = _provider(tmp_path, memory_db=db)
    try:
        out = _call(provider, "entropicmem_remember", {"content": "The Acme codeword is quasar."})
        assert out["ok"]
        first = provider.prefetch("quasar")
        assert "quasar" in first
        forgotten = _call(provider, "entropicmem_forget", {"id": out["id"]})
        assert forgotten["ok"]
        second = provider.prefetch("quasar")
        assert "quasar" not in second, "the forgotten fact must not come from the cache"
    finally:
        provider.shutdown()


# --- 6.6 core delta baseline ------------------------------------------------


def _seed_core(provider, persona="Persona marker alpha."):
    core = CoreMemory(provider._vault_path)
    (core.core_dir / "Persona.md").write_text(
        f"## Identity\n{persona}", encoding="utf-8"
    )
    (core.core_dir / "User_Profile.md").write_text(
        "## Profile\nProfile body.", encoding="utf-8"
    )
    return core


def test_two_prefetches_without_a_system_prompt_add_no_core_delta(tmp_path):
    provider = _provider(tmp_path, core_memory_enabled=True)
    try:
        core = _seed_core(provider)
        first = provider.prefetch("what do you know about the core memory")
        second = provider.prefetch("what do you know about the core memory style")
        assert "Core Memory changed" not in first
        assert "Core Memory changed" not in second
        core.patch("persona", "Persona marker alpha.", "Persona marker beta.")
        third = provider.prefetch("what do you know about the core memory layout")
        assert "Core Memory changed" in third
        assert "beta" in third
    finally:
        provider.shutdown()


def test_owner_and_guest_core_baselines_are_separate(tmp_path):
    provider = _provider(tmp_path, core_memory_enabled=True)
    try:
        _seed_core(provider)
        provider._state.scope = ScopeContext(profile="default", user="", is_owner=True)
        owner_block = provider.system_prompt_block()
        assert "User Profile" in owner_block
        provider._state.scope = ScopeContext(profile="default", user="guest", is_owner=False)
        assert provider._core_delta_line() == "", (
            "the guest view must not be compared with the owner's baseline"
        )
        assert provider._core_baseline is not None
    finally:
        provider.shutdown()


# --- 6.7 short ids accepted ------------------------------------------------


def test_memory_store_get_accepts_a_short_id_and_refuses_an_ambiguous_suffix(tmp_path):
    store = Store(str(tmp_path / "memory.db"))
    try:
        with store.writer() as conn:
            migrate(conn)
        scope = Scope(profile="default")
        with store.transaction() as conn:
            memories = MemoryStore(conn)
            first = memories.add(
                MemoryDraft(content="Acme short id one.", source="agent", status="active"),
                scope=scope,
                actor="tester",
            )
            second = memories.add(
                MemoryDraft(content="Globex short id two.", source="agent", status="active"),
                scope=scope,
                actor="tester",
            )
            assert first.ok and second.ok
            short = short_id(first.id)
            assert memories.get(short)["id"] == first.id
            assert memories.get(f"m·{short}")["id"] == first.id
            assert memories.get(f"m·{short.lower()}")["id"] == first.id

            suffix = "7Q4F2K9A"
            ambiguous_a = "mem_01" + "A" * 16 + suffix
            ambiguous_b = "mem_01" + "B" * 16 + suffix
            conn.execute("UPDATE memories SET id=? WHERE id=?", (ambiguous_a, first.id))
            conn.execute("UPDATE memories SET id=? WHERE id=?", (ambiguous_b, second.id))
            assert memories.get(suffix) is None
            assert memories.get(f"m·{suffix}") is None
    finally:
        store.close()
