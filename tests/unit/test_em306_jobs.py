"""EntropicMem 3.0.6 — Phase 4 jobs, embeddings, retention and reconcile."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from em.clock import freeze, to_iso, utc_now  # noqa: E402
from em.embeddings.jobs import ensure_embedding_model  # noqa: E402
from em.jobs.registry import build_registry  # noqa: E402
from em.jobs.worker import JobWorker  # noqa: E402
from em.mcp_server import StandaloneHost  # noqa: E402
from em.provider.provider import EntropicMemProvider  # noqa: E402
from em.store.db import Store  # noqa: E402
from em.store.embeddings import put_embedding  # noqa: E402
from em.store.episodes import EpisodeStore  # noqa: E402
from em.store.jobs import JobQueue  # noqa: E402
from em.store.memories import MemoryStore  # noqa: E402
from em.store.migrations import migrate  # noqa: E402
from em.store.types import MemoryDraft, Scope  # noqa: E402
from em.vault.schedule import enqueue_projection  # noqa: E402

OWNER = Scope(profile="default")


def _store(tmp_path):
    path = tmp_path / "memory.db"
    s = Store(str(path))
    with s.writer() as conn:
        migrate(conn)
    return s, path


def _v3_provider(tmp_path, **config):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True, exist_ok=True)
    db = home / "memory.db"
    s = Store(str(db))
    try:
        with s.writer() as conn:
            migrate(conn)
    finally:
        s.close()
    provider = EntropicMemProvider(
        config={"vault_path": str(home / "vault"), "memory_db": str(db),
                "index_db": str(home / "index.db"), **config},
        host=StandaloneHost(home),
    )
    provider.initialize("s4", hermes_home=str(home))
    provider._scripts_dir = SCRIPTS
    provider._profile_id = "default"
    return provider, db


# ── 4.1 finished jobs block their key forever ───────────────────────────────


@pytest.mark.parametrize("final", ["done", "dead"])
def test_requeue_finished_clears_the_old_key_and_inserts_a_new_row(tmp_path, final):
    store, _ = _store(tmp_path)
    try:
        with store.transaction() as conn:
            q = JobQueue(conn)
            first = q.enqueue("demo", {"v": 1}, dedupe_key="k", max_attempts=1)
            job = q.claim("w")
            assert job is not None
            if final == "done":
                assert q.complete(first, "w")
            else:
                assert q.fail(first, "w", "boom") == "dead"
            # Without the flag the finished row still blocks the key.
            assert q.enqueue("demo", {"v": 2}, dedupe_key="k") == first
            # With the flag it is kept as history and a new row is inserted.
            second = q.enqueue("demo", {"v": 3}, dedupe_key="k", requeue_finished=True)
            assert second != first
            old = conn.execute("SELECT status, dedupe_key FROM jobs WHERE id=?", (first,)).fetchone()
            assert old["status"] == final and old["dedupe_key"] is None
            new = conn.execute("SELECT status, dedupe_key, payload FROM jobs WHERE id=?", (second,)).fetchone()
            assert new["status"] == "queued" and new["dedupe_key"] == "k"
            assert json.loads(new["payload"]) == {"v": 3}
    finally:
        store.close()


def test_requeue_finished_mid_run_queues_a_next_key(tmp_path):
    store, _ = _store(tmp_path)
    try:
        with store.transaction() as conn:
            q = JobQueue(conn)
            first = q.enqueue("demo", {}, dedupe_key="k")
            assert q.claim("w").id == first
            second = q.enqueue("demo", {}, dedupe_key="k", requeue_finished=True)
            assert second != first
            row = conn.execute("SELECT dedupe_key, status FROM jobs WHERE id=?", (second,)).fetchone()
            assert row["dedupe_key"] == "k:next" and row["status"] == "queued"
    finally:
        store.close()


def test_twelve_schedule_cycles_keep_projecting(tmp_path):
    store, path = _store(tmp_path)
    root = tmp_path / "vault"
    root.mkdir()
    try:
        for i in range(12):
            with store.transaction() as conn:
                job_id = enqueue_projection(
                    conn, root=root, scope=OWNER, modes=("entities",),
                    now=utc_now(), debounce=-1,
                )
                assert job_id is not None
            worker = JobWorker(
                store, build_registry(path, types=["project_vault"]), worker_id=f"w{i}"
            )
            outcomes = worker.run_until_idle()
            assert [o.status for o in outcomes] == ["done"], (i, outcomes)
        # Every cycle got its own projection row (none blocked by history).
        with store.reader() as conn:
            rows = conn.execute(
                "SELECT status FROM jobs WHERE type='project_vault'"
            ).fetchall()
            assert len(rows) == 12 and all(r["status"] == "done" for r in rows)
    finally:
        store.close()


# ── 4.2 embeddings consent and configured model ─────────────────────────────


def test_disabled_embeddings_registry_never_selects_a_backend(tmp_path, monkeypatch):
    store, path = _store(tmp_path)
    try:
        seen = []

        def fake_select(preference, **kwargs):
            from em.embeddings.backends import NoneBackend

            seen.append(preference)
            return NoneBackend()

        monkeypatch.setattr("em.embeddings.service.select_backend", fake_select)
        reg = build_registry(path, types=["embed", "embed_backfill"], embeddings=None)
        assert reg.get("embed") is not None
        assert reg.get("embed_backfill") is not None
        with store.transaction() as conn:
            ensure_embedding_model(conn, "model-x")
        reg = build_registry(
            path, types=["embed", "embed_backfill"],
            embeddings=SimpleNamespace(enabled=False, backend="auto", model="model-x"),
        )
        outcomes = JobWorker(store, reg, worker_id="w").run_until_idle()
        assert outcomes and all(o.status == "done" for o in outcomes)
        assert seen and set(seen) == {"none"}
    finally:
        store.close()


def test_enabled_embeddings_registry_uses_configured_model(tmp_path, monkeypatch):
    store, path = _store(tmp_path)
    try:
        seen = []

        def fake_select(preference, *, model=None, env=None):
            seen.append((preference, model))
            class _B:
                name = "fake"
                default_model = model
                dim = 2
                def available(self): return True
                def warm(self): pass
                def embed(self, texts): return [[1.0, 0.0] for _ in texts]
            return _B()

        monkeypatch.setattr("em.embeddings.service.select_backend", fake_select)
        reg = build_registry(
            path, types=["embed_backfill"],
            embeddings=SimpleNamespace(enabled=True, backend="sentence_transformers", model="m1"),
        )
        assert seen == [("sentence_transformers", "m1")]
        assert reg.get("embed_backfill") is not None
    finally:
        store.close()


def test_embed_rebuild_works_on_v3_and_requeues_backfill(tmp_path, monkeypatch):
    import entropicmem

    home = tmp_path / "home"
    (home / "entropicmem").mkdir(parents=True)
    (home / "entropicmem" / "config.json").write_text(
        json.dumps({"embeddings.model": "fake-model"}), encoding="utf-8"
    )
    db = home / "entropicmem" / "memory.db"
    store = Store(str(db))
    try:
        with store.writer() as conn:
            migrate(conn)
        with store.transaction() as conn:
            JobQueue(conn).enqueue(
                "embed_backfill", {"model": "fake-model"},
                dedupe_key="embed_backfill:fake-model",
            )
            q = JobQueue(conn)
            jid = q.get_by_key("embed_backfill:fake-model").id
            assert q.claim("w").id == jid
            assert q.complete(jid, "w")
        with store.transaction() as conn:
            put_embedding(
                conn, owner_id="mem_1", model="fake-model", vector=[1.0, 0.0],
                content_hash="h", created_at=to_iso(utc_now()),
            )
    finally:
        store.close()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("ENTROPICMEM_MEMORY_DB", str(db))
    args = SimpleNamespace(rebuild=True)
    assert entropicmem.cmd_embed(args) == 0
    store = Store(str(db))
    try:
        assert store.reader().execute("SELECT COUNT(*) FROM embeddings").fetchone()[0] == 0
        rows = store.reader().execute(
            "SELECT id, status, dedupe_key FROM jobs WHERE type='embed_backfill'"
        ).fetchall()
        assert len(rows) == 2 and sorted(r["status"] for r in rows) == ["done", "queued"]
        keys = {r["status"]: r["dedupe_key"] for r in rows}
        assert keys["queued"] == "embed_backfill:fake-model"
        assert keys["done"] is None, "the finished row keeps history without the key"
    finally:
        store.close()


# ── 4.3 transcript capture and secret removal ───────────────────────────────


def test_transcript_is_not_captured_when_formation_is_off(tmp_path):
    provider, db = _v3_provider(tmp_path, **{"formation.mode": "off"})
    try:
        provider.sync_turn("Acme fact one", "Noted.")
    finally:
        provider.shutdown()
    conn = sqlite3.connect(str(db))
    try:
        assert conn.execute("SELECT COUNT(*) FROM transcript_chunks").fetchone()[0] == 0
    finally:
        conn.close()


def test_transcript_capture_redacts_secrets_and_is_idempotent(tmp_path):
    provider, db = _v3_provider(tmp_path, **{"formation.mode": "session"})
    try:
        provider.sync_turn("my password is hunter2222", "Noted.")
    finally:
        provider.shutdown()
    store = Store(str(db))
    try:
        rows = store.reader().execute(
            "SELECT text FROM transcript_chunks ORDER BY seq"
        ).fetchall()
        texts = [r["text"] for r in rows]
        assert len(texts) == 2
        assert not any("hunter2222" in t for t in texts)
        with store.transaction() as conn:
            ep = EpisodeStore(conn)
            msg = [{"role": "user", "content": "first line"},
                   {"role": "assistant", "content": "second line"}]
            assert ep.upsert_chunks("sess-x", msg, "sync_turn", start_seq=1) == 2
            assert ep.upsert_chunks("sess-x", msg, "sync_turn", start_seq=1) == 0
    finally:
        store.close()


# ── 4.4 maintenance job ─────────────────────────────────────────────────────


def test_maintenance_prunes_chunks_jobs_pending_and_schedules_backup(tmp_path):
    now = datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)
    home = tmp_path / "home"
    home.mkdir()
    db = home / "memory.db"
    s = Store(str(db))
    try:
        with s.writer() as conn:
            migrate(conn)
        with freeze(now):
            with s.transaction() as conn:
                ep = EpisodeStore(conn)
                ep.upsert_chunks("old-session", [{"role": "user", "content": "old line"}], "sync_turn")
                ep.upsert_chunks("keep-session", [{"role": "user", "content": "kept line"}], "sync_turn")
                ep.add_episode(scope=OWNER, kind="session", session_id="keep-session",
                               title="pending", summary="")
                old = to_iso(now - timedelta(days=40))
                conn.execute("UPDATE transcript_chunks SET captured_at=?", (old,))
                # Finished jobs old enough to prune.
                q = JobQueue(conn)
                done = q.enqueue("demo", {}, dedupe_key="old-done")
                job = q.claim("w", types=["demo"])
                assert job is not None and job.id == done
                q.complete(job.id, "w")
                conn.execute(
                    "UPDATE jobs SET updated_at=? WHERE id=?",
                    (to_iso(now - timedelta(days=10)), done),
                )
                # Pending memory past its expires_at.
                ms = MemoryStore(conn)
                pend = ms.add(
                    MemoryDraft(content="old pending", source="auto_extracted",
                                status="pending", pending_reason="extracted"),
                    scope=OWNER, actor="a",
                )
                conn.execute(
                    "UPDATE memories SET pending_expires_at=?, created_at=? WHERE id=?",
                    (to_iso(now - timedelta(days=1)), old, pend.id),
                )
        reg = build_registry(db, types=["maintenance", "backup"])
        # Run the maintenance job only; then separately run the backup it queued.
        with freeze(now):
            with s.transaction() as conn:
                JobQueue(conn).enqueue(
                    "maintenance",
                    {"day": "2026-06-30", "transcript_retention_days": 30,
                     "pending_ttl_days": 30},
                    dedupe_key="maintenance:2026-06-30",
                )
            maint_reg = build_registry(db, types=["maintenance"])
            assert [o.status for o in JobWorker(s, maint_reg, worker_id="w").run_until_idle()] == ["done"]
            with s.reader() as conn:
                chunks = [dict(r) for r in conn.execute(
                    "SELECT session_id, text FROM transcript_chunks"
                )]
                assert [c["session_id"] for c in chunks] == ["keep-session"], chunks
                assert conn.execute(
                    "SELECT status FROM memories WHERE content='old pending'"
                ).fetchone()["status"] == "deleted"
                assert conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE id=?", (done,)
                ).fetchone()[0] == 0
                backup_job = conn.execute(
                    "SELECT status FROM jobs WHERE type='backup' AND dedupe_key='backup:2026-06-30'"
                ).fetchone()
                assert backup_job is not None and backup_job["status"] == "queued"
            assert [o.status for o in JobWorker(s, reg, worker_id="w2").run_until_idle()] >= ["done"]
        backups = list((home / "backups").glob("scheduled-*"))
        assert len(backups) == 1
    finally:
        s.close()


# ── 4.5 worker live path (covered in test_em_worker_cli) ────────────────────


# ── 4.6 /undo turn map ──────────────────────────────────────────────────────


def test_extract_window_maps_sequence_to_turn_and_unknown_to_none(tmp_path):
    store, _ = _store(tmp_path)
    try:
        with store.transaction() as conn:
            EpisodeStore(conn).upsert_chunks(
                "sess-u",
                [
                    {"role": "user", "content": "I prefer Acme tea in the morning."},
                    {"role": "user", "content": "I prefer Globex coffee in the morning."},
                ],
                "sync_turn", start_seq=1,
            )
        payload = {
            "session_id": "sess-u",
            "seq_start": 1,
            "seq_end": 2,
            "scope": {"profile": "default", "user": ""},
            "turn_map": [[2, 5]],  # seq 1 is not covered; seq 2 maps to turn 5
        }
        from em.formation.extract_jobs import make_extract_window_handler

        class Ctx:
            def __init__(self, s): self.store = s
            def heartbeat(self): return True

        paths = make_extract_window_handler()
        paths(SimpleNamespace(payload=payload), Ctx(store))
        with store.reader() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT content, source_turn FROM memories ORDER BY source_turn"
            )]
        by_content = {r["content"]: r["source_turn"] for r in rows}
        assert by_content["I prefer Globex coffee in the morning"] == 5
        assert by_content["I prefer Acme tea in the morning"] is None
    finally:
        store.close()


# ── 4.7 reconcile single-valued verbs ───────────────────────────────────────


def test_reconcile_does_not_supersede_coexisting_preferences():
    from em.formation.reconcile import ADD, SUPERSEDE, decide

    slack = {"content": "My team uses Slack for chat.", "kind": "fact"}
    jira = {"content": "My team uses Jira for tickets.", "kind": "fact"}
    assert decide(jira, [{"id": "m1", **slack}]).decision == ADD
    assert decide({"content": "My team prefers tea."}, [{"id": "m1", "content": "My team prefers coffee."}]).decision == ADD
    assert decide({"content": "The cluster runs on Nomad."}, [{"id": "m1", "content": "The cluster runs on Kubernetes."}]).decision == ADD

    office = {"content": "My office is in Cape Town."}
    old = [{"id": "m1", "content": "My office is in Durban."}]
    assert decide(office, old).decision == SUPERSEDE
    # Pronoun subjects never supersede.
    assert decide({"content": "It is in Cape Town."}, [{"id": "m1", "content": "It is in Durban."}]).decision == ADD
