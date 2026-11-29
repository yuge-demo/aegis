"""AEGIS upgrade: additive migration + dry-run + backup + rollback (WP-I).

Contract (ADR-0011):
- DRY-RUN IS THE DEFAULT. ``compute_upgrade`` only reads; nothing is written.
- ``apply_upgrade`` backs up EVERY file it will change (sha256-manifested)
  BEFORE writing, validates the migrated config with the REAL core.loader
  BEFORE committing it, and restores the backup on ANY failure (rollback).
- Migrations are ADDITIVE-ONLY within schema_version 1: they materialize
  schema-defined defaults that are absent (project.root, governance.mode).
  Existing values are never changed, removed or reordered semantically.
  YAML formatting/comments are normalized by the round-trip; the byte-exact
  original is always preserved in the backup (documented trade-off).
- ``rollback`` restores a backup manually (latest by default).

Fault injection: the environment variable AEGIS_INSTALL_FAULT
("after_config_write" | "after_lock_write") raises UpgradeError at the named
point AFTER the backup exists. This is a test-only seam in the spirit of
gate-check.py's fault-injection mode; it proves rollback restores bytes.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..loader import load_config
from .lock import AEGIS_VERSION, lock_path, read_lock, write_lock

try:
    import yaml
except ImportError:  # pragma: no cover - environment without PyYAML
    yaml = None

CONFIG_RELPATH = ".aegis/aegis-project.yaml"
BACKUPS_RELPATH = ".aegis/state/backups"

# Skeleton directories an upgraded project must have (additive, never clobber).
_ENSURE_DIRS = (
    ".aegis/governance/registries",
    ".aegis/assessments/architecture",
)


class UpgradeError(Exception):
    """Controlled upgrade failure. The CLI reports it; apply rolls back."""


def _require_yaml() -> None:
    if yaml is None:
        raise UpgradeError("PyYAML is required for upgrade (install pyyaml)")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


# ---------------------------------------------------------------------------
# Migrations — additive only, schema_version stays 1 (EQ-10).
# ---------------------------------------------------------------------------

def _m001_materialize_defaults(raw: Any) -> Any:
    """Make implicit schema defaults explicit so future bumps have a stable base.

    Only inserts fields the schema defines defaults for, and only when absent:
      project.root      -> ".."      (schema default)
      governance.mode   -> "observe" (schema default)
    Never touches an existing value.
    """
    data = copy.deepcopy(raw)
    if not isinstance(data, dict):
        return data
    project = data.get("project")
    if isinstance(project, dict) and "root" not in project:
        project["root"] = ".."
    gov = data.get("governance")
    if gov is None:
        data["governance"] = {"mode": "observe"}
    elif isinstance(gov, dict) and "mode" not in gov:
        gov["mode"] = "observe"
    return data


MIGRATIONS = (
    {"id": "M-001",
     "description": "materialize absent schema defaults (project.root, governance.mode)",
     "apply": _m001_materialize_defaults},
)


def _dump_yaml(data: Any) -> str:
    assert yaml is not None  # guarded by _require_yaml() in every caller
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True,
                          default_flow_style=False)


# ---------------------------------------------------------------------------
# Plan (read-only)
# ---------------------------------------------------------------------------

def compute_upgrade(target: Any) -> Dict[str, Any]:
    """Read-only upgrade plan. Never writes anything.

    status: NO_CONFIG | INVALID_CONFIG | UP_TO_DATE | CHANGES_PLANNED
    """
    _require_yaml()
    assert yaml is not None  # narrowing for type checkers
    root = Path(target).resolve()
    config = root / CONFIG_RELPATH
    plan: Dict[str, Any] = {"target": str(root), "config": str(config),
                            "aegis_version": AEGIS_VERSION}
    if not config.is_file():
        plan["status"] = "NO_CONFIG"
        plan["message"] = (f"no config at {config}; run "
                           "'aegis-install.py init --target <project>' first")
        return plan

    result = load_config(config)
    if not result.ok:
        plan["status"] = "INVALID_CONFIG"
        plan["issues"] = [i.to_dict() for i in result.issues]
        plan["message"] = ("config is invalid; fix the reported issues before "
                           "upgrading (upgrade never 'repairs' by guessing)")
        return plan

    original_text = config.read_text(encoding="utf-8")
    raw = yaml.safe_load(original_text)
    migrated = raw
    applied: List[str] = []
    for mig in MIGRATIONS:
        new = mig["apply"](migrated)
        if new != migrated:
            applied.append(mig["id"])
        migrated = new
    # Rewrite ONLY when a migration changed data. Formatting/comment
    # normalization alone is never a reason to touch a user's config.
    config_changed = bool(applied)
    migrated_text = _dump_yaml(migrated) if config_changed else original_text

    try:
        lock = read_lock(root)
    except ValueError as exc:
        plan["status"] = "INVALID_LOCK"
        plan["message"] = str(exc)
        return plan
    lock_changed = (lock is None
                    or lock.get("aegis_version") != AEGIS_VERSION
                    or lock.get("config_schema_version") != 1)

    plan.update({
        "config_changed": config_changed,
        "lock_changed": lock_changed,
        "lock_present": lock is not None,
        "migrations_applied": applied,
        "ensure_dirs": [d for d in _ENSURE_DIRS if not (root / d).is_dir()],
        "diff": "".join(difflib.unified_diff(
            original_text.splitlines(keepends=True),
            migrated_text.splitlines(keepends=True),
            fromfile="aegis-project.yaml (current)",
            tofile="aegis-project.yaml (upgraded)")),
        "original_text": original_text,
        "migrated_text": migrated_text,
    })
    plan["status"] = ("CHANGES_PLANNED"
                      if (config_changed or lock_changed or plan["ensure_dirs"])
                      else "UP_TO_DATE")
    return plan


# ---------------------------------------------------------------------------
# Backup / rollback
# ---------------------------------------------------------------------------

def _backup_dir(root: Path) -> Path:
    return root / BACKUPS_RELPATH / f"upgrade-{_now_stamp()}"


def _make_backup(root: Path, files: List[Path]) -> Dict[str, Any]:
    """Copy every file-that-will-change into a fresh backup dir + manifest."""
    bdir = _backup_dir(root)
    bdir.mkdir(parents=True, exist_ok=False)
    entries = []
    for src in files:
        if not src.is_file():
            continue
        dest = bdir / src.name
        shutil.copy2(src, dest)
        entries.append({"path": str(src), "backup": str(dest),
                        "sha256": _sha256(dest)})
    manifest = {
        "backup_format": "aegis-upgrade-backup/1",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "target": str(root),
        "aegis_version_to": AEGIS_VERSION,
        "files": entries,
    }
    (bdir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return {"dir": str(bdir), "manifest": manifest}


def latest_backup(target: Any) -> Optional[Path]:
    """Newest upgrade backup directory for a project (None if none)."""
    root = Path(target).resolve()
    base = root / BACKUPS_RELPATH
    if not base.is_dir():
        return None
    candidates = [d for d in base.iterdir()
                  if d.is_dir() and d.name.startswith("upgrade-")
                  and (d / "manifest.json").is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda d: d.name)


def _restore_backup(root: Path, bdir: Path,
                    created: List[Path]) -> Dict[str, Any]:
    """Restore backed-up files byte-exactly; remove files created by the
    failed apply. Verifies backup integrity (sha256) before restoring."""
    manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
    restored = []
    for entry in manifest["files"]:
        backup = Path(entry["backup"])
        if not backup.is_file():
            raise UpgradeError(f"backup file missing: {backup}")
        if _sha256(backup) != entry["sha256"]:
            raise UpgradeError(f"backup integrity check failed: {backup}")
        dest = Path(entry["path"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup, dest)
        restored.append(entry["path"])
    removed = []
    for path in created:
        if path.is_file():
            path.unlink()
            removed.append(str(path))
    return {"restored": restored, "removed": removed}


def rollback(target: Any, backup: Optional[Any] = None) -> Dict[str, Any]:
    """Manually restore a backup (latest when ``backup`` is None).

    Restores the byte-exact pre-upgrade files. The backup itself is kept.
    """
    root = Path(target).resolve()
    bdir = Path(backup).resolve() if backup is not None else latest_backup(root)
    if bdir is None:
        raise UpgradeError(f"no upgrade backup found under {root / BACKUPS_RELPATH}")
    if not (bdir / "manifest.json").is_file():
        raise UpgradeError(f"not a backup directory (no manifest.json): {bdir}")
    report = _restore_backup(root, bdir, created=[])
    return {"status": "ROLLED_BACK", "backup_dir": str(bdir), **report}


# ---------------------------------------------------------------------------
# Apply (backup -> write -> validate -> commit; rollback on any failure)
# ---------------------------------------------------------------------------

def _fault(point: str) -> None:
    if os.environ.get("AEGIS_INSTALL_FAULT") == point:
        raise UpgradeError(f"injected fault at {point} (AEGIS_INSTALL_FAULT)")


def apply_upgrade(target: Any, plan: Optional[Dict[str, Any]] = None
                  ) -> Dict[str, Any]:
    """Apply the upgrade plan with backup + validate + rollback-on-failure."""
    _require_yaml()
    root = Path(target).resolve()
    if plan is None:
        plan = compute_upgrade(root)
    status = plan["status"]
    if status in ("NO_CONFIG", "INVALID_CONFIG", "INVALID_LOCK"):
        raise UpgradeError(plan.get("message", status))
    if status == "UP_TO_DATE":
        return {"status": "UP_TO_DATE", "target": str(root),
                "aegis_version": AEGIS_VERSION, "backup_dir": None,
                "changed": []}

    config = Path(plan["config"])
    lock = lock_path(root)
    will_change = [config]
    if plan["lock_changed"] and lock.is_file():
        will_change.append(lock)

    backup = _make_backup(root, will_change)
    bdir = Path(backup["dir"])
    created: List[Path] = []
    tmp = config.with_name(config.name + ".aegis-tmp")
    changed: List[str] = []
    try:
        # 1. Write migrated config to a temp file, validate with the REAL
        #    loader, then commit atomically. A bad migration never lands.
        if plan["config_changed"]:
            tmp.write_text(plan["migrated_text"], encoding="utf-8")
            check = load_config(tmp)
            if not check.ok:
                raise UpgradeError(
                    "migrated config failed validation: "
                    + "; ".join(f"[{i.code}] {i.field}" for i in check.issues))
            os.replace(tmp, config)
            changed.append(CONFIG_RELPATH)
        _fault("after_config_write")

        # 2. Refresh the version lock (created files tracked for rollback).
        if plan["lock_changed"]:
            if not lock.is_file():
                created.append(lock)
            write_lock(root, Path(__file__).resolve().parents[2])
            changed.append(".aegis/state/aegis-version.lock")
        _fault("after_lock_write")

        # 3. Additive skeleton completion (directories only).
        for rel in plan["ensure_dirs"]:
            (root / rel).mkdir(parents=True, exist_ok=True)
            changed.append(rel + "/")

        return {"status": "APPLIED", "target": str(root),
                "aegis_version": AEGIS_VERSION, "backup_dir": str(bdir),
                "changed": changed,
                "migrations_applied": plan["migrations_applied"]}
    except Exception as exc:
        # ROLLBACK: restore every backed-up file, remove created files and
        # any leftover temp file. The backup is kept for inspection.
        rollback_report: Dict[str, Any]
        try:
            rollback_report = _restore_backup(root, bdir, created)
        except Exception as restore_exc:  # noqa: BLE001
            rollback_report = {"restore_error": str(restore_exc)}
        if tmp.is_file():
            tmp.unlink()
        return {"status": "ROLLED_BACK", "target": str(root),
                "backup_dir": str(bdir), "error": str(exc),
                "changed": [], **rollback_report}