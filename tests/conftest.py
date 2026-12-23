"""Conftest for smart context tests."""
import contextvars
import os
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Add paths
sys.path.insert(0, str(Path(__file__).parent.parent / "plugins" / "entropicmem" / "scripts"))
# harness fakes (FakeHost) must be importable from any test dir, not only
# when tests/harness happens to be collected first
sys.path.insert(0, str(Path(__file__).parent / "harness"))

# Mock the agent.memory_provider module before importing plugin.  The real
# host's ``spawn_context_thread`` returns a real, *unstarted* thread bound to
# the caller's context; keeping that behaviour here lets the v3 prefetch
# service (default-on since 3.1.0) actually run its worker in provider tests.
mock_memory_provider = MagicMock()
sys.modules["agent"] = MagicMock()
sys.modules["agent.memory_provider"] = mock_memory_provider
mock_memory_provider.MemoryProvider = type("MemoryProvider", (), {})


def _spawn_context_thread(target, *, name=None, daemon=True, args=(), kwargs=None):
    ctx = contextvars.copy_context()
    return threading.Thread(
        target=lambda: ctx.run(target, *args, **(kwargs or {})),
        name=name,
        daemon=daemon,
    )


mock_memory_provider.spawn_context_thread = _spawn_context_thread


# ── the suite is hermetic against the environment (the P0c host's Finding 1) ─
# A plugin-serving gateway exports ENTROPICMEM_VAULT_PATH / _INDEX_DB /
# _MEMORY_DB / _SHADOW_V3 / _SHADOW_LOG (the 2026-10-30 incident: Hermes's
# gateway exported all five, and provider.py's env-path source outranks every
# config a test writes — so any provider a test builds resolved to the live
# store paths). Measured there with those values exported: 51 env-caused
# failures in tests/unit, zero store writes. This fixture scrubs the five
# names before each test's provider init; tests that deliberately set one of
# them (env dicts, monkeypatch.setenv) run after this and are unaffected.
# ENTROPICMEM_PRIVACY_DIGESTS_FILE / _REQUIRE_PRIVACY_DIGESTS / _INTERNAL_DIR
# are deliberately NOT scrubbed — tests read those by contract.

_EM_PATH_ENV_VARS = (
    "ENTROPICMEM_VAULT_PATH",
    "ENTROPICMEM_INDEX_DB",
    "ENTROPICMEM_MEMORY_DB",
    "ENTROPICMEM_SHADOW_V3",
    "ENTROPICMEM_SHADOW_LOG",
)


@pytest.fixture(autouse=True)
def _hermetic_entropicmem_env():
    scrubbed = {
        name: os.environ.pop(name)
        for name in _EM_PATH_ENV_VARS
        if name in os.environ
    }
    yield
    os.environ.update(scrubbed)


# ── the graph server's search bucket is per process (EM-606) ────────────────
# /api/search is rate limited in the server module itself, which is imported
# once per pytest session — so without this reset one test's searches would
# spend the next test's tokens. The bucket is replaced with a fresh one; the
# module is only touched when a test has already imported it, so this adds no
# fastapi dependency to the suite.

@pytest.fixture(autouse=True)
def _fresh_graph_search_bucket():
    mod = sys.modules.get("graph_server.server")
    if mod is not None:
        mod._SEARCH_LIMITER = mod.TokenBucket(mod.SEARCH_RATE_PER_SECOND)
    yield


# ── shared host-harness fixtures (EM-003) — visible to every test dir ────────
# Previously these lived only in tests/harness/conftest.py, which silently
# broke tests/regressions (strict xfail swallowed the setup errors, so the
# harness-based regression tests never actually ran).

def _write_home_config(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        "plugins:\n"
        "  entropicmem:\n"
        f"    vault_path: {home / 'entropicmem' / 'vault'}\n"
        f"    index_db: {home / 'entropicmem' / 'index.db'}\n"
        f"    memory_db: {home / 'entropicmem' / 'memory.db'}\n",
        encoding="utf-8",
    )


@pytest.fixture()
def home_a(tmp_path):
    """Fake HERMES_HOME for profile A, with plugin config pointing inside it."""
    home = tmp_path / "homeA"
    _write_home_config(home)
    return home


@pytest.fixture()
def home_b(tmp_path):
    """Second fake HERMES_HOME: same process, different profile."""
    home = tmp_path / "homeB"
    _write_home_config(home)
    return home


@pytest.fixture()
def make_provider():
    """Factory: fresh EntropicMem provider instance (constructor config is test-only)."""
    from plugins.entropicmem import EntropicMemMemoryProvider

    def _make(config=None):
        return EntropicMemMemoryProvider(config=dict(config or {}))

    return _make
