"""3.1.0 candidate 4: the provider and CLI split by responsibility.

The original ``em/provider/provider.py`` and ``scripts/entropicmem.py`` were
single files holding everything.  They now keep the public entry points,
re-exports and the dispatch/hook surface, while the implementation lives in
coherent modules:

* provider: ``base`` (host seam/defaults), ``config_mixin``, ``prefetch_mixin``,
  ``lifecycle_mixin``, alongside the existing ``tools.py``;
* CLI: ``em/cli/common.py``, ``commands_vault.py``, ``commands_memory.py`` and
  ``commands_ops.py``, with the same ``cmd_*`` names still reachable through
  ``entropicmem`` and the same dispatch routes.

Inventors only; no live store is touched.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
PROVIDER_DIR = SCRIPTS / "em" / "provider"
CLI_DIR = SCRIPTS / "em" / "cli"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _class_methods(path: Path, class_name: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    return {
        node.name
        for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_provider_is_composed_from_the_responsibility_mixins() -> None:
    from em.provider import base, config_mixin, lifecycle_mixin, prefetch_mixin, provider

    cls = next(
        node
        for node in ast.parse((PROVIDER_DIR / "provider.py").read_text(encoding="utf-8")).body
        if isinstance(node, ast.ClassDef) and node.name == "EntropicMemProvider"
    )
    bases = {b.id for b in cls.bases if isinstance(b, ast.Name)}
    assert bases == {"ToolHandlers", "ConfigMixin", "PrefetchMixin", "LifecycleMixin"}

    provider_methods = _class_methods(PROVIDER_DIR / "provider.py", "EntropicMemProvider")
    assert {"initialize", "prefetch", "save_config", "handle_tool_call"} & provider_methods == set()
    assert "_open_engine" in provider_methods
    assert "save_config" in _class_methods(PROVIDER_DIR / "config_mixin.py", "ConfigMixin")
    assert "prefetch" in _class_methods(PROVIDER_DIR / "prefetch_mixin.py", "PrefetchMixin")
    assert "initialize" in _class_methods(
        PROVIDER_DIR / "lifecycle_mixin.py", "LifecycleMixin"
    )

    # Public seams keep their home and identity.
    assert provider.ProviderHost is base.ProviderHost
    assert provider.SMART_CONTEXT_DEFAULTS is base.SMART_CONTEXT_DEFAULTS
    assert provider.HOOK_SURFACE is not None
    assert provider.audit is not None
    assert config_mixin.ConfigMixin is not None
    assert lifecycle_mixin.LifecycleMixin is not None
    assert prefetch_mixin.PrefetchMixin is not None


def test_cli_entry_keeps_the_dispatch_and_reexports_the_commands() -> None:
    import entropicmem

    tree = ast.parse((SCRIPTS / "entropicmem.py").read_text(encoding="utf-8"))
    defined = {
        node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert {"dispatch", "main"} <= defined
    assert not {name for name in defined if name.startswith("cmd_")}, (
        "command handlers belong in em/cli/commands_*.py"
    )

    for module_name, names in {
        "common": ("validate_url", "safe_fetch", "_engine", "_memory_db_path"),
        "commands_vault": ("cmd_init", "cmd_ingest", "cmd_query", "cmd_graph"),
        "commands_memory": ("cmd_memory", "cmd_recall", "cmd_remember", "cmd_embed"),
        "commands_ops": ("cmd_doctor", "cmd_export", "cmd_worker", "cmd_migrate"),
    }.items():
        module = __import__(f"em.cli.{module_name}", fromlist=["*"])
        for name in names:
            assert getattr(entropicmem, name) is getattr(module, name), (
                f"entropicmem.{name} must re-export em.cli.{module_name}.{name}"
            )

    import em.cli.commands_memory as memory_commands

    # Routes resolve through the re-exported handlers.
    assert memory_commands.cmd_episode is entropicmem.cmd_episode
    assert memory_commands.cmd_triple is entropicmem.cmd_triple
    assert entropicmem.__version__
