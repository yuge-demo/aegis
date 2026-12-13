"""Serialize formal publication and resume only an authenticated, unfinished write."""
from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

from .. import loader
from ..engine.approval import ApprovalRecord
from ..engine.approval_trust import ApprovalLedger, LedgerError, PublicationIntent
from ..engine.runtime_paths import BASELINE_BACKUPS, BASELINE_LOCK, BASELINE_RECEIPTS, valid_component
from ..storage import atomic_write_bytes, atomic_write_text
from .io import compute_content_digest, load_baseline, snapshot_to_yaml
from .model import BaselineSnapshot

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApplyResult:
    ok: bool
    issues: tuple = ()
    baseline_revision: Optional[int] = None
    baseline_digest: Optional[str] = None
    parent_digest: Optional[str] = None
    backup_path: Optional[str] = None
    evidence_path: Optional[str] = None
    baseline_path: Optional[str] = None

    def to_dict(self) -> dict:
        return {"ok": self.ok, "issues": list(self.issues),
                "baseline_revision": self.baseline_revision,
                "baseline_digest": self.baseline_digest,
                "parent_digest": self.parent_digest,
                "backup_path": self.backup_path, "evidence_path": self.evidence_path,
                "baseline_path": self.baseline_path}


def _checked_path(root: Path, path: Path) -> Path:
    # Compare physical and lexical paths, allowing only aliases of the project root itself.
    relative = path.relative_to(root)
    if not relative.parts or ".." in relative.parts or path.resolve() != root.resolve() / relative:
        raise ValueError("redirected baseline path")
    if path.exists() and not path.is_file():
        raise ValueError("not a regular baseline file")
    return path


def version_dir(root: Path, project_id: str, baseline_id: str) -> Path:
    if not valid_component(project_id) or not valid_component(baseline_id):
        raise ValueError("invalid baseline identifier")
    return root / BASELINE_BACKUPS / project_id / baseline_id


@contextmanager
def publication_lock(root: Path, path: Path) -> Iterator[None]:
    """One formal baseline per project. OS locks disappear on close or process death."""
    _checked_path(root, path)
    lock = _checked_path(root, root / BASELINE_LOCK)
    if path == lock:
        raise ValueError("baseline cannot replace its own lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    # Keep this inode stable across atomic replacements and waiting processes.
    with lock.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _preserve_backup(root: Path, path: Path, formal: Path, current: BaselineSnapshot, *,
                     already_published: bool) -> bool:
    if not path.exists():
        if already_published:
            return False
        atomic_write_bytes(path, formal.read_bytes())
    backup = load_baseline(path, expected_project_id=current.project_id, project_root=str(root))
    expected = current.history.parent_digest if already_published else current.content_digest
    return backup.ok and backup.snapshot.content_digest == expected


def publication_target(path: Path) -> str:
    return compute_content_digest(os.path.normcase(str(path.resolve())))


def publish_baseline(root: Path, path: Path, snapshot: BaselineSnapshot, *,
                     current: Optional[BaselineSnapshot], record: ApprovalRecord,
                     source_run_id: str, ledger: ApprovalLedger, action: str,
                     now: Optional[float], recovery: Optional[PublicationIntent]) -> ApplyResult:
    """Keep approval consumption and intent atomic. Publish the receipt before the snapshot."""
    md = snapshot.metadata
    revision = md.baseline_revision
    target = publication_target(path)
    credential = compute_content_digest(record.to_dict())
    published = current is not None and current.content_digest == snapshot.content_digest
    if recovery and (snapshot.content_digest != recovery.baseline_digest
                     or (recovery.completed and not published)):
        return ApplyResult(False, ("BASELINE_RECOVERY_MISMATCH",))
    backup = None
    if revision > 1:
        folder = version_dir(root, md.project_id, md.baseline_id)
        backup = _checked_path(root, folder / f"rev-{revision-1}.yaml")
        if current is None or not _preserve_backup(root, backup, path, current, already_published=published):
            return ApplyResult(False, ("BASELINE_BACKUP_CONFLICT",))

    evidence = _checked_path(root, root / BASELINE_RECEIPTS /
                             f"{md.baseline_id}-rev{revision}-{credential}.yaml")
    receipt = {
        "event": "BASELINE_APPLY_AUTHORIZED", "baseline_id": md.baseline_id,
        "baseline_revision": revision, "project_id": md.project_id,
        "proposal_digest": record.change_digest, "baseline_digest": snapshot.content_digest,
        "parent_digest": snapshot.history.parent_digest, "authorized_at": md.created_at,
        "approval": record.to_dict(), "source_run_id": source_run_id,
        "source_artifact_digests": dict(snapshot.scan_provenance.artifact_digests),
        "scan_id": snapshot.scan_provenance.scan_id,
    }
    text = loader.yaml.safe_dump(receipt, sort_keys=False, allow_unicode=True)
    if evidence.exists() and (not recovery or evidence.read_text(encoding="utf-8") != text):
        return ApplyResult(False, ("BASELINE_EVIDENCE_CONFLICT",))

    if not recovery:
        ledger.consume(record.approval_id, record.nonce, action, record.change_digest,
                       record.approver, now if now is not None else time.time(),
                       publication=PublicationIntent(target, credential, snapshot.content_digest, md.created_at))

    stage = "EVIDENCE"
    try:
        if not evidence.exists():
            atomic_write_text(evidence, text)
        stage = "WRITE"
        if not published:
            atomic_write_text(path, snapshot_to_yaml(snapshot))
        stage = "CONFIRM"
        if not recovery or not recovery.completed:
            ledger.complete_publication(target, record.approval_id)
    except (OSError, LedgerError) as exc:
        _LOG.error("Baseline %s failed (%s), recovery required", stage, type(exc).__name__)
        return ApplyResult(False, (f"BASELINE_{stage}_FAILED", "BASELINE_RECOVERY_REQUIRED"),
                           baseline_path=str(path))
    return ApplyResult(True, (), revision, snapshot.content_digest, snapshot.history.parent_digest,
                       str(backup) if backup else None, str(evidence), str(path))
