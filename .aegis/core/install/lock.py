"""AEGIS version lock (WP-I).

The lock records WHICH AEGIS installation adopted a project, so `upgrade` can
compare versions and hooks/CI can locate the AEGIS core (``aegis_home``).

Format: JSON (like the evidence bundle), dependency-free — reading the lock
must work even when PyYAML is absent (that is exactly when doctor is needed).
Location: <project>/.aegis/state/aegis-version.lock

The AEGIS version string is REUSED from core.baseline.model.AEGIS_VERSION
(EQ-05: one authority); this module never invents a second version constant.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from ..baseline.model import AEGIS_VERSION

LOCK_FORMAT = "aegis-version-lock/1"
LOCK_RELPATH = ".aegis/state/aegis-version.lock"


def lock_path(target: Any) -> Path:
    return Path(target) / LOCK_RELPATH


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_lock(target: Any, aegis_home: Any) -> Dict[str, Any]:
    """Write (or refresh) the version lock for a project. Returns the lock.

    ``installed_at`` is preserved across refreshes; ``updated_at`` always
    advances. The caller decides whether overwriting is allowed (init skips
    an existing lock; upgrade refreshes it under backup).
    """
    path = lock_path(target)
    previous = read_lock(target)
    lock: Dict[str, Any] = {
        "lock_format": LOCK_FORMAT,
        "aegis_version": AEGIS_VERSION,
        "config_schema_version": 1,
        "aegis_home": str(Path(aegis_home).resolve()),
        "installed_at": (previous or {}).get("installed_at") or _now(),
        "updated_at": _now(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return lock


def read_lock(target: Any) -> Optional[Dict[str, Any]]:
    """Read the lock. None when absent; ValueError when present but corrupt.

    A corrupt lock is a controlled error (the CLI reports it), never a crash
    and never a silently ignored file.
    """
    path = lock_path(target)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"version lock is unreadable: {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("lock_format") != LOCK_FORMAT:
        raise ValueError(f"version lock has unknown format: {path}")
    return data