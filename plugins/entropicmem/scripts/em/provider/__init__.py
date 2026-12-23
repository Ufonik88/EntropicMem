"""Hermes provider package (S4).

``render.py`` holds the renderer, ``hooks.py`` the ``fail_soft`` wrapper and
budgets, ``state.py`` the per-session ``ProviderState``, and ``provider.py`` the
§4.1 surface table plus ``EntropicMemProvider``. 3.1.0 split the implementation
by responsibility: ``base.py`` (``ProviderHost``/defaults), ``config_mixin.py``,
``prefetch_mixin.py``, ``lifecycle_mixin.py`` and ``tools.py`` (the nine-tool
surface); ``provider.py`` composes them and re-exports the public names.

Stdlib-only, like the rest of ``em``: nothing here imports the Hermes host
or reads ``em/config.py``.
"""
