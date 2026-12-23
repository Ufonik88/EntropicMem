"""The core-memory block is cached by the core files' stat, not rebuilt per call.

`_core_memory_block()` runs several times a turn (the system prompt, the
prefetch path and the changed-core delta), and each build read both core files,
screened them for injection and truncated them. The cache must miss on any
file change and never leak the guest's Persona-only view from an owner build.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import em.config as em_config  # noqa: E402
import em.provider.prefetch_mixin as provider_module  # noqa: E402
from em_internal.vault import CoreMemory  # noqa: E402


class _Host:
    def ensure_scripts_on_path(self, path):
        return None


def _provider(vault: Path):
    from plugins.entropicmem import EntropicMemMemoryProvider

    provider = EntropicMemMemoryProvider(config={})
    provider._vault_path = vault
    provider._scripts_dir = SCRIPTS
    provider._typed_config = em_config.Config()
    provider._config = {"core_memory_enabled": True}
    provider._host = _Host()
    provider._is_guest = lambda: False
    return provider


def _count_screens(monkeypatch):
    calls = []
    real = provider_module._screen_for_injection

    def counting(text):
        calls.append(1)
        return real(text)

    monkeypatch.setattr(provider_module, "_screen_for_injection", counting)
    return calls


def test_the_block_is_built_once_while_the_core_files_are_unchanged(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    CoreMemory(vault)
    provider = _provider(vault)
    calls = _count_screens(monkeypatch)

    first = provider._core_memory_block()
    second = provider._core_memory_block()
    assert first and first == second
    assert len(calls) == 1, "the second call must hit the cache"


def test_editing_a_core_file_invalidates_the_cache(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    core = CoreMemory(vault)
    provider = _provider(vault)
    calls = _count_screens(monkeypatch)

    before = provider._core_memory_block()
    persona = core.core_dir / "Persona.md"
    persona.write_text(persona.read_text(encoding="utf-8") + "\n## New rule\nBe kind.\n", encoding="utf-8")
    after = provider._core_memory_block()
    assert after != before
    assert "Be kind." in after
    assert len(calls) == 2


def test_a_guest_never_reads_the_owners_cached_block(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    core = CoreMemory(vault)
    profile = core.core_dir / "User_Profile.md"
    profile.write_text("# User Profile\n\n## Facts\nThe owner lives in Cape Town.\n", encoding="utf-8")
    provider = _provider(vault)
    _count_screens(monkeypatch)

    owner = provider._core_memory_block()
    assert "Cape Town" in owner
    provider._is_guest = lambda: True
    guest = provider._core_memory_block()
    assert "Cape Town" not in guest, "the guest view must not reuse the owner's block"
