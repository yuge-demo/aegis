"""Atomic publication for local governance records."""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

_LOG = logging.getLogger(__name__)


def atomic_write_text(path: Path, text: str) -> None:
    """Publish only complete UTF-8 files. Never truncate a previous record on failure."""
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Preserve original bytes, including comments, BOM and newline conventions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-aegis-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError as exc:
            _LOG.warning("Temporary record cleanup failed (%s), leaving %s for inspection",
                         type(exc).__name__, tmp)
        raise
