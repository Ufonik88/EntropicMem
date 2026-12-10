"""`em.util.atomic.atomic_write` — one writer for every atomic file replace.

The three shapes it replaces, each with its own policy:
  * the vault projection (text, ``newline=""``, keep the target's mode),
  * the provider's config save (text, keep the target's mode),
  * the encryption artefacts (bytes, forced 0600, fsync).

So the tests pin the policies apart: mode preserved vs mode forced, bytes vs
text, fsync asked vs not, and no debris on failure.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from em.util.atomic import atomic_write  # noqa: E402


def test_text_is_written_exactly_with_newline_empty(tmp_path):
    target = tmp_path / "note.md"
    target.write_text("old\r\n", encoding="utf-8")
    atomic_write(target, "a\nb\n", newline="")
    assert target.read_bytes() == b"a\nb\n", "newline='' must not translate"


def test_the_default_newline_follows_open_semantics(tmp_path):
    target = tmp_path / "config.yaml"
    atomic_write(target, "a\nb\n")
    expected = f"a{os.linesep}b{os.linesep}".encode()
    assert target.read_bytes() == expected  # os.linesep translation, as open() does


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits; the helper is best-effort elsewhere")
def test_an_existing_targets_mode_is_preserved(tmp_path):
    target = tmp_path / "note.md"
    target.write_text("x", encoding="utf-8")
    os.chmod(target, 0o640)
    atomic_write(target, "y")
    assert stat.S_IMODE(target.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits; the helper is best-effort elsewhere")
def test_a_forced_mode_wins(tmp_path):
    target = tmp_path / "artefact.bin"
    target.write_bytes(b"x")
    os.chmod(target, 0o644)
    atomic_write(target, b"y", mode=0o600)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_bytes_are_written_as_bytes(tmp_path):
    target = tmp_path / "artefact.bin"
    atomic_write(target, b"\x00\xffsecret", mode=0o600, fsync=True)
    assert target.read_bytes() == b"\x00\xffsecret"


def test_a_failed_replace_leaves_no_debris_and_the_original(tmp_path, monkeypatch):
    target = tmp_path / "note.md"
    target.write_text("original", encoding="utf-8")

    def broken(*a, **k):
        raise OSError("disk full")

    # Path.replace is the seam the helper uses (os.replace underneath);
    # patching os.replace directly would only intercept it on 3.12+.
    monkeypatch.setattr(Path, "replace", broken)
    with pytest.raises(OSError):
        atomic_write(target, "new text")
    assert target.read_text(encoding="utf-8") == "original"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["note.md"], "the temp file must be unlinked"


def test_fsync_is_requested_only_when_asked(tmp_path, monkeypatch):
    """Durability is a policy: the artefact writer asks, the user-file writer not."""
    import os as os_module

    calls = []
    real = os_module.fsync
    monkeypatch.setattr(os_module, "fsync", lambda fd: calls.append(fd) or real(fd))
    atomic_write(tmp_path / "plain.md", "x")
    assert calls == [], "the default must not fsync"
    atomic_write(tmp_path / "artifact.bin", b"x", mode=0o600, fsync=True)
    assert len(calls) == 1, "fsync=True must fsync the temp file"


def test_the_newline_mode_reaches_the_handle(tmp_path, monkeypatch):
    """POSIX cannot show the difference, so pin the pass-through itself.

    ``newline=None`` translates on Windows; the vault writer's ``newline=""``
    must reach ``open`` unchanged or a Windows vault round trip rewrites CRLF.
    """
    import os as os_module

    seen = []
    real = os_module.fdopen

    def spy(fd, *a, **k):
        seen.append(k.get("newline", "<default>"))
        return real(fd, *a, **k)

    monkeypatch.setattr(os_module, "fdopen", spy)
    atomic_write(tmp_path / "a.md", "x", newline="")
    atomic_write(tmp_path / "b.md", "x")
    assert seen == ["", None], "the vault's no-translation mode must reach the handle"
