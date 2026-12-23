"""EM-408: the entropicmem CLI surface's shared pieces (stdlib-only).

``parser.py`` is the argparse tree both entry points mount: the standalone
``scripts/entropicmem.py`` and the host-discovered ``plugins/entropicmem/cli.py``
(``hermes entropicmem ...``). 3.1.0 split the command implementations into
``common.py`` (helpers/engine seam), ``commands_vault.py``,
``commands_memory.py`` and ``commands_ops.py``; ``scripts/entropicmem.py`` is
the standalone entry point, dispatch table and compatibility re-export layer.
Modules under ``em.*`` never import the host.
"""
