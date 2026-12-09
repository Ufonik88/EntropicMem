"""Structural guards for the Orca ADE plugin manifest.

Orca reads only ``orca-plugin.json`` at the repository root, and its
``contributes.mcpServers`` entry is the whole integration. A drifted version,
tag pin or command breaks installation from the Git URL before any memory code
runs. These checks are stdlib-only so they run on the 3.10 CI floor without
Orca installed.
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = ROOT / "plugins" / "entropicmem" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import em  # noqa: E402

_MANIFEST = ROOT / "orca-plugin.json"
_ICON = ROOT / "docs" / "assets" / "orca-icon.png"


def _manifest() -> dict:
    return json.loads(_MANIFEST.read_text(encoding="utf-8"))


def test_the_manifest_is_a_root_level_format_two_plugin() -> None:
    manifest = _manifest()
    assert manifest["manifestVersion"] == 2
    assert manifest["execution"] == "declarative"
    assert manifest["id"] == "entropicmem"
    assert manifest["name"] == "EntropicMem"
    assert manifest["license"] == "MIT"
    assert manifest["engines"]["orca"] == ">=1.4.276"


def test_the_plugin_version_and_mcp_pin_match_the_package() -> None:
    manifest = _manifest()
    assert manifest["version"] == em.__version__, (
        "orca-plugin.json must move with em.__version__ or the tag it pins"
    )
    server = manifest["contributes"]["mcpServers"][0]
    assert server["args"] == [
        "--from",
        f"git+https://github.com/Ufonik88/EntropicMem@v{em.__version__}",
        "entropicmem-mcp",
    ], "the MCP entry must pin the release tag that carries this manifest"


def test_the_plugin_contributes_one_stdio_server_named_entropicmem() -> None:
    servers = _manifest()["contributes"]["mcpServers"]
    assert len(servers) == 1
    server = servers[0]
    assert server["name"] == "entropicmem"
    assert server["command"] == "uvx"
    assert "url" not in server
    assert "env" not in server


def test_the_icon_is_a_square_png_within_orcas_limit() -> None:
    data = _ICON.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "the Orca icon must be a PNG"
    width, height = struct.unpack(">II", data[16:24])
    assert width == height, f"the Orca icon must be square, got {width}x{height}"
    assert width >= 128, "Orca requires at least 128x128"
    assert len(data) <= 256 * 1024, "Orca caps a plugin icon at 256 KB"
