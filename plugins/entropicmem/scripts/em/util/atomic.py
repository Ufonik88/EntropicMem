"""One atomic file replace for the whole tree.

The tree had three writers of the same shape with three different policies,
so the helper parameterises exactly the parts they disagree on:

* **mode** — ``None`` keeps the target's existing mode (a user file keeps the
  permissions its owner gave it; ``mkstemp``'s 0600 stands for a new file);
  an int forces that mode (an encryption artefact is private, always).
* **fsync** — ``False`` for files whose loss is recoverable from a copy or a
  regeneration; ``True`` for artefacts that are the only copy of something.
* **newline / encoding** — the vault writer must not translate line endings
  on a Windows vault, so it passes ``newline=""``; the default follows
  ``open()``.

The temp file lives in the destination directory (the rename never crosses a
filesystem), and any failure unlinks it before re-raising: a failed write
leaves the original untouched and no debris beside it.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path
from typing import Optional, Union

from .fsperm import chmod_posix

__all__ = ["atomic_write"]


def atomic_write(
    target: Union[str, "os.PathLike[str]"],
    data: Union[str, bytes],
    *,
    mode: Optional[int] = None,
    fsync: bool = False,
    encoding: str = "utf-8",
    newline: Optional[str] = None,
) -> None:
    """Replace *target* with *data* in one rename.

    *data* as ``bytes`` is written binary (``encoding`` is ignored); as ``str``
    it is written with *encoding* and *newline*. The caller owns any
    precondition on the parent directory.
    """
    target = Path(target)
    fd, temp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        if isinstance(data, (bytes, bytearray)):
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                if fsync:
                    handle.flush()
                    os.fsync(handle.fileno())
        else:
            with os.fdopen(fd, "w", encoding=encoding, newline=newline) as handle:
                handle.write(data)
                if fsync:
                    handle.flush()
                    os.fsync(handle.fileno())
        if mode is not None:
            chmod_posix(temp_name, mode)
        elif target.exists():
            # mkstemp creates 0600; keep whatever mode the file already had.
            chmod_posix(temp_name, target.stat().st_mode & 0o7777)
        Path(temp_name).replace(target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise
