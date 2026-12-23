"""Typed configuration loading, config schema, save_config and identity signature."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List

from ..config import config_schema_fields, load_config, validate_values
from ..util.atomic import atomic_write
from .base import _nest_into
from .hooks import fail_soft
from .identity import default_signature

logger = logging.getLogger("em.provider.provider")


class ConfigMixin:
    """Typed configuration loading, config schema, save_config and identity signature."""

    @fail_soft(fallback=lambda *a, **k: [])
    def get_config_schema(self) -> List[Dict[str, Any]]:
        """EM-407: Appendix A's typed keys — dotted, for the setup wizard.

        The host treats keys as opaque strings and hands them back to
        ``save_config``, which nests each one into ``memory.entropicmem``. The
        legacy flat v2 keys this replaced stay readable: the §3.8 loader maps
        them onto the typed paths, so an existing ``config.yaml`` keeps working.
        """
        host_type = {
            "text": "text",
            "select": "text",
            "bool": "boolean",
            "integer": "integer",
            "number": "number",
            "json": "json",
        }
        items: List[Dict[str, Any]] = []
        for spec in config_schema_fields():
            item: Dict[str, Any] = {
                "key": spec["key"],
                "description": spec["description"],
                "default": spec["default"],
                "type": host_type[spec["kind"]],
            }
            if spec["choices"]:
                item["choices"] = list(spec["choices"])
            if spec["minimum"] is not None:
                item["minimum"] = spec["minimum"]
            if spec["maximum"] is not None:
                item["maximum"] = spec["maximum"]
            items.append(item)
        return items

    @fail_soft  # fail-closed: §4.1 — save_config raises on failure, visible to the setup UI
    def save_config(self, values: Dict[str, Any], hermes_home: str) -> None:
        """Merge-only update of ``memory.entropicmem`` — never clobber anything else.

        EM-407: wizard keys are dotted typed paths (``scope.mode``), nested into
        the preferred ``memory.entropicmem`` block so a save round-trips through
        ``initialize``'s §3.8 loader; legacy flat spellings are accepted the way
        the load path accepts them (units folded the same way). ``memory.provider``,
        sibling plugins and every other section survive untouched.

        Validation happens **before anything touches disk**: every key must be
        one the typed surface reads and every value must meet its rule, and a
        refusal raises ``ValueError`` naming every problem with the file left
        exactly as it was. Unknown keys are refused too — the loader would ignore
        them, and filing a user's setup under a key nothing reads is worse than a
        visible setup error.

        The write is atomic and per-call: a private temp file in the same
        directory, ``Path.replace`` (``os.replace`` underneath — atomic on POSIX
        and Windows), and the temp file removed if anything fails. On Windows a
        destination another process holds open raises ``PermissionError``; the
        original survives and the host sees a failed setup. Two saves racing are
        safe — each writes its own temp file, so no reader ever sees a torn file
        — and the later whole-file replace wins (last-write-wins, not a
        field-level merge of the racing saves).

        A blank ``hermes_home`` is **refused**, not resolved: ``Path("")`` is
        ``Path(".")``, so an unguarded call would merge into whatever
        ``config.yaml`` sits in the process working directory and then rewrite
        that whole file (comments and layout included). The host always passes
        ``str(get_hermes_home())``, which is never blank, so this cannot fire in
        normal use — it is defence in depth, and it fails closed, because
        guessing where to write a user's config is worse than not writing it.
        """
        if not str(hermes_home or "").strip():
            raise ValueError(
                "entropicmem: save_config needs a hermes_home; refusing to write "
                "into the working directory"
            )
        coerced, errors = validate_values(values or {})
        if errors:
            detail = "; ".join(f"{e.key}: {e.message}" for e in errors)
            raise ValueError(f"entropicmem: save_config rejected value(s): {detail}")

        home = Path(hermes_home)
        config_path = home / "config.yaml"
        import yaml

        existing: dict = {}
        if config_path.exists():
            with open(config_path, encoding="utf-8-sig") as f:
                existing = yaml.safe_load(f) or {}
        if not isinstance(existing, dict):
            existing = {}
        memory = existing.setdefault("memory", {})
        if not isinstance(memory, dict):
            memory = {}
            existing["memory"] = memory
        section = memory.get("entropicmem")
        if not isinstance(section, dict):
            section = {}
        for key, value in coerced.items():
            _nest_into(section, str(key), value)
        memory["entropicmem"] = section

        # One private temp per call: concurrent savers cannot share a path (and
        # so cannot tear each other's dump), and a failed write leaves nothing.
        atomic_write(
            config_path,
            yaml.safe_dump(existing, default_flow_style=False, sort_keys=False),
        )

    def _load_typed_config(self) -> None:
        """EM-407: load Appendix A's typed config from §3.8's read order.

        Defaults, then the host's merged view (``plugins.entropicmem``'s legacy
        flat keys and the preferred nested ``memory.entropicmem`` — nested wins
        inside the source), then the dashboard's flat JSON, then
        ``ENTROPICMEM_*`` paths, then the constructor overrides tests use.
        Invalid values are collected on ``self._config_errors`` (the future
        ``doctor`` reads them), logged once per process, and the default — or
        the last valid value — stands. Nothing raises.
        """
        loaded = load_config(
            [
                self._host.load_plugin_config(self._hermes_home) or {},
                self._dashboard_config_source(),
                self._env_path_source(),
            ],
            overrides=self._explicit_config,
        )
        self._typed_config = loaded.config
        self._config_errors = loaded.errors
        # Chunk 51: the profile-patch gate reads the flat dict — sync the
        # typed key into it (the loader folded the legacy spelling), so the
        # gate reads one source of truth and the typed key is no longer inert.
        self._config["core_memory_writable"] = self._typed_config.core.writable_by_agent
        self._sync_provided_config(loaded)
        from ..retrieval.fusion import RankWeights
        from ..retrieval.gate import GateConfig

        cfg = loaded.config
        #: The §3.6 seams the v3 call sites pass into ``retrieve``: built once
        #: here, from the typed config, so every path reads the same numbers.
        self._gate_config = GateConfig(
            min_score=cfg.gate.min_score,
            min_coverage=cfg.gate.min_coverage,
            min_cosine=dict(cfg.gate.min_cosine),
            # None: the cosine support condition is on whenever the provider
            # supplies a query vector (i.e. embeddings are enabled).
            cosine_enabled=None,
        )
        self._rank_weights = RankWeights(
            rrf=cfg.ranking.w_rrf,
            importance=cfg.ranking.w_importance,
            recency=cfg.ranking.w_recency,
            confidence=cfg.ranking.w_confidence,
            feedback=cfg.ranking.w_feedback,
            standard_half_life_days=cfg.ranking.standard_half_life_days,
            volatile_half_life_days=cfg.ranking.volatile_half_life_days,
            standard_floor=cfg.ranking.standard_floor,
        )
        #: EM-703: the injection trust pair, built once beside the gate seams
        #: so every write the provider drives consults the same decision. The
        #: typed loader rejects an invalid member before this point, and the
        #: store's policy evaluation fails any survivor open to ``flag``.
        self._injection_policy = (
            str(cfg.trust.injection_policy_extracted),
            str(cfg.trust.injection_policy_direct),
        )
        if loaded.errors and not getattr(self.__class__, "_config_errors_logged", False):
            self.__class__._config_errors_logged = True
            logger.warning(
                "EntropicMem: %d config value(s) rejected; defaults kept — %s",
                len(loaded.errors),
                "; ".join(f"{e.key}: {e.message}" for e in loaded.errors),
            )

    def _sync_provided_config(self, loaded: Any) -> None:
        """Copy user-provided typed keys onto the flat config the provider reads."""
        cfg = loaded.config
        provided = set(getattr(loaded, "provided", ()) or ())
        for key in provided:
            if key in ("mirror.background_review", "mirror.builtin_memory"):
                mirror = dict(self._config.get("mirror") or {})
                mirror[key.split(".", 1)[1]] = bool(getattr(cfg.mirror, key.split(".", 1)[1]))
                self._config["mirror"] = mirror
                continue
            flat = self._FLAT_TWINS.get(key)
            if flat is None:
                continue
            node: Any = cfg
            for part in key.split("."):
                node = getattr(node, part)
            if key == "scope.mode":
                node = "" if node == "auto" else node
            if isinstance(node, list):
                node = list(node)
            self._config[flat] = node

    def _dashboard_config_source(self) -> Dict[str, Any]:
        """``$HERMES_HOME/entropicmem/config.json`` (flat_json), or ``{}``."""
        path = self._hermes_home / "entropicmem" / "config.json"
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            logger.debug("EntropicMem: dashboard config unreadable: %s", exc)
            return {}
        return data if isinstance(data, dict) else {}

    def _env_path_source(self) -> Dict[str, str]:
        """§3.8's env layer: ``ENTROPICMEM_*`` paths only, and they come last."""
        pairs = (
            ("ENTROPICMEM_VAULT_PATH", "paths.vault_path"),
            ("ENTROPICMEM_MEMORY_DB", "paths.memory_db"),
            ("ENTROPICMEM_INDEX_DB", "paths.index_db"),
        )
        return {key: os.environ[name] for name, key in pairs if os.environ.get(name)}

    @fail_soft(fallback=lambda *a, **k: default_signature())
    def identity_signature(self) -> Dict[str, Any]:
        """§3.5's identity probe: cheap, no DB, safe on an uninitialized instance.

        The host calls it on every inbound message to detect config changes, so
        the config read is cached against the file's ``(path, mtime, size)``
        (:mod:`em.provider.identity`). Only the config file is read — never the
        store, never the environment through this module — and every failure
        mode (missing home, missing or broken config, no PyYAML) degrades to the
        default signature rather than raising.
        """
        home = self._hermes_home
        if home is None:
            home = self._host.hermes_home_from_kwargs({})
        config_path = Path(home) / "config.yaml" if home else None
        return self._identity.signature(config_path)
