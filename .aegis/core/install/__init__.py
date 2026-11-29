"""AEGIS Install / Upgrade core (WP-I, ADR-0011).

Leaf package consumed ONLY by scripts/aegis-install.py. It never imports the
engine and is never registered as a checker — install is an adoption entry,
not a scheduled governance check.

Submodules (one capability each, EQ-02):
    scaffold — init: plan + apply a .aegis/ skeleton, skip-if-exists always
    doctor   — environment probes, OK/MISSING per item, never raises
    lock     — AEGIS version lock read/write (JSON, dependency-free)
    upgrade  — additive config migration, dry-run, backup, rollback

Config validation is DELEGATED to core.loader / core.validator (EQ-05 single
authority); nothing here re-implements schema or semantic validation.
"""

from .lock import LOCK_RELPATH, read_lock, write_lock
from .scaffold import InitError, init_project, slugify
from .doctor import doctor
from .upgrade import (
    UpgradeError,
    apply_upgrade,
    compute_upgrade,
    latest_backup,
    rollback,
)

__all__ = [
    "LOCK_RELPATH", "read_lock", "write_lock",
    "InitError", "init_project", "slugify",
    "doctor",
    "UpgradeError", "apply_upgrade", "compute_upgrade", "latest_backup", "rollback",
]