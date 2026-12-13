"""Unified evidence-delivery contract for checker artifacts (R2).

Every checker artifact carries this-run identity (run_id / project_id /
checker_id), timing, an execution_status and a content digest, and is written
atomically. The scheduler reserves an empty directory for each run and
verifies freshness + identity + integrity afterwards, so a stale, missing,
corrupt, tampered or foreign artifact can never produce a trustworthy PASS.

The digest REUSES core.finding.normalizer._artifact_digest (EQ-05 single
authority) — no second hashing scheme. Stamping is ADDITIVE: it never alters the
findings/summary/execution_status keys that gate-check.classify_gate and the
finding normalizer already consume (frozen interfaces preserved).

WP-01: every artifact relpath is normalized + containment-checked against
``.aegis/assessments/`` (core.engine.artifact_paths.validate_relpath) before
write / quarantine / verify. An absolute path or ``..`` traversal is rejected
fail-closed (ArtifactWriteError / QuarantineError / ARTIFACT_PATH_INVALID).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..finding.normalizer import _artifact_digest
from ..storage import atomic_write_text
from .artifact_paths import validate_relpath
from .runtime_paths import RUNS_ROOT, quarantine_dir, run_directory


def _runtime_base(project_root: Any) -> Path:
    """WP-05 FINAL: isolated runtime base for artifacts/evidence/quarantine.

    The trusted runner may inject AEGIS_RUNTIME_ROOT (env ONLY, never PR yaml) to
    keep artifacts out of both the trusted engine dir and the untrusted source
    root. Absent -> project_root (trusted), preserving historical behavior.
    """
    injected = os.environ.get("AEGIS_RUNTIME_ROOT")
    if injected and injected.strip():
        return Path(os.path.normpath(os.path.abspath(injected.strip())))
    return Path(project_root)


def runtime_base(project_root: Any) -> Path:
    """Public authority for WHERE runtime evidence is written/read.

    WP-13 WP-01: every runtime artifact (including legacy compatibility
    artifacts) MUST resolve its base through this single function so dual-root
    PR mode never writes back into the trusted core. Absent AEGIS_RUNTIME_ROOT
    it returns project_root, preserving historical single-root behavior.
    """
    return _runtime_base(project_root)


class ArtifactWriteError(OSError):
    """An artifact could not be durably written (fail-closed → BLOCKED)."""


class QuarantineError(OSError):
    """A standalone caller could not isolate a previous artifact."""


class _ArtifactPathEscape(ValueError):
    """The resolved artifact is outside its designated root."""


# R2-B: the only execution_status values a checker artifact may legally carry.
LEGAL_EXECUTION_STATUSES = frozenset({
    "COMPLETED", "COMPLETED_WITH_FINDINGS", "PASS", "SKIPPED",
    "BLOCKED", "UNKNOWN", "FAILED",
})


def new_run_id() -> str:
    return uuid.uuid4().hex


def run_artifact_relpath(run_id: str, canonical: str) -> str:
    """Runtime-relative reference for an engine outcome. Validate again at the I/O boundary."""
    return f"{RUNS_ROOT}/{run_id}/{canonical}"


def _artifact_target(project_root: Path, relpath: str, run_id: Optional[str]) -> Path:
    """Resolve a standalone path or a run-qualified reference without a fallback."""
    base = runtime_base(project_root)
    if isinstance(relpath, str) and relpath.startswith(RUNS_ROOT + "/"):
        owner, _, relpath = relpath[len(RUNS_ROOT) + 1:].partition("/")
        if run_id is not None and owner != run_id:
            raise ValueError("artifact belongs to another run directory")
        base = run_directory(base, owner)
    path = base / validate_relpath(relpath)
    if not path.resolve().is_relative_to(base.resolve()):
        raise _ArtifactPathEscape("artifact escapes runtime directory")
    return path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_context(checker_id: str = "", project_id: str = "") -> Dict[str, Any]:
    """This-run identity from the scheduler env, or a fresh standalone run.

    A checker invoked outside the unified engine still stamps a self-consistent
    run_id so its artifact is verifiable; it never reuses a previous run's id.
    """
    return {
        "run_id": os.environ.get("AEGIS_RUN_ID") or new_run_id(),
        "project_id": os.environ.get("AEGIS_PROJECT_ID") or project_id,
        "checker_id": os.environ.get("AEGIS_CHECKER_ID") or checker_id,
        "run_start": os.environ.get("AEGIS_RUN_START") or "",
    }


def stamp_artifact(report: Dict[str, Any], *, run_id: str, project_id: str,
                   checker_id: str, execution_status: Optional[str] = None,
                   started_at: Optional[str] = None,
                   completed_at: Optional[str] = None,
                   exit_code: Optional[int] = None,
                   scanned_files: Optional[int] = None) -> Dict[str, Any]:
    """Add this-run identity + content digest to a report (additive)."""
    out = dict(report)
    out["run_id"] = run_id
    out["project_id"] = project_id
    out["checker_id"] = checker_id
    out["started_at"] = started_at or _now_iso()
    out["completed_at"] = completed_at or _now_iso()
    if execution_status is not None:
        out["execution_status"] = execution_status
    if exit_code is not None:
        out["exit_code"] = exit_code
    if scanned_files is not None:
        out.setdefault("summary", {})
        if isinstance(out["summary"], dict):
            out["summary"].setdefault("scanned_files", scanned_files)
    payload = {k: v for k, v in out.items() if k != "artifact_digest"}
    out["artifact_digest"] = _artifact_digest(payload)
    return out


def write_artifact_atomic(project_root: Path, relpath: str,
                          report: Dict[str, Any]) -> Path:
    """Atomically write an artifact (tmp + replace). Raises ArtifactWriteError."""
    try:
        target = _artifact_target(project_root, relpath, report.get("run_id") or "")
    except (OSError, ValueError, RuntimeError) as exc:
        raise ArtifactWriteError(f"invalid artifact path: {exc}") from exc
    try:
        atomic_write_text(target, json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise ArtifactWriteError(f"cannot write artifact {relpath}: {exc}") from exc
    return target


def finalize_artifact(project_root: Path, relpath: str, report: Dict[str, Any],
                      *, checker_id: str, execution_status: Optional[str] = None,
                      scanned_files: Optional[int] = None,
                      exit_code: Optional[int] = None) -> Path:
    """The single contract entry a checker calls to deliver its artifact.

    Stamps this-run identity + digest and writes atomically. A write failure
    raises ArtifactWriteError so the checker maps it to BLOCKED (never a
    WARNING followed by a successful exit).
    """
    ctx = run_context(checker_id, str(report.get("project_id", "")))
    stamped = stamp_artifact(
        report, run_id=ctx["run_id"], project_id=ctx["project_id"],
        checker_id=ctx["checker_id"], execution_status=execution_status,
        exit_code=exit_code, scanned_files=scanned_files)
    # Stamp IN PLACE so the checker's --json stdout (the same report object)
    # equals the on-disk artifact — the frozen "stdout == artifact" contract.
    report.update(stamped)
    return write_artifact_atomic(project_root, relpath, report)


def quarantine_artifact(project_root: Path, relpath: Optional[str],
                        run_id: str) -> Optional[Path]:
    """Move a previous artifact aside (preserve history, never delete).

    Returns the quarantine path, or None when there was nothing to isolate.
    After this, any artifact at the fixed path must have been written this run.
    A failure to isolate raises QuarantineError (R2-B). Scheduled scans
    reserve a new directory and never move standalone reports.
    """
    if not relpath:
        return None
    try:
        relpath = validate_relpath(relpath)
    except ValueError as exc:
        raise QuarantineError(f"invalid artifact path: {exc}") from exc
    base = _runtime_base(project_root)
    src = base / relpath
    if not src.is_file():
        return None
    try:
        dest_dir = quarantine_dir(base, run_id)
        dest = dest_dir / Path(relpath).name
        dest_dir.mkdir(parents=True, exist_ok=True)
        os.replace(src, dest)
    except (OSError, ValueError, RuntimeError) as exc:
        raise QuarantineError(
            f"cannot quarantine artifact {relpath}: {exc}") from exc
    return dest


def read_artifact(project_root: Path, relpath: str) -> Optional[dict]:
    """Read a current or legacy report for display. This alone grants no trust."""
    try:
        path = _artifact_target(project_root, relpath, None)
        report = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RuntimeError):
        return None  # Parse-or-null contract. Verification turns absence into a failure.
    return report if isinstance(report, dict) else None


def verify_artifact(project_root: Path, relpath: Optional[str], *,
                    run_id: str, project_id: str, checker_id: str,
                    run_start_ts: float) -> Tuple[Optional[dict], List[str]]:
    """Verify an artifact is fresh, well-formed, identity-matched and intact.

    Returns (report, issues). Identity, digest and freshness are mandatory.
    Any issue means the evidence is untrustworthy and must not yield PASS.
    """
    if not relpath:
        return None, []
    try:
        p = _artifact_target(project_root, relpath, run_id)
    except _ArtifactPathEscape:
        return None, ["ARTIFACT_PATH_ESCAPE"]
    except (OSError, ValueError, RuntimeError):
        return None, ["ARTIFACT_PATH_INVALID"]
    if not p.is_file():
        return None, ["ARTIFACT_MISSING"]
    issues: List[str] = []
    try:
        if p.stat().st_mtime < run_start_ts - 1.0:
            issues.append("ARTIFACT_STALE")
    except OSError:
        issues.append("ARTIFACT_MISSING")
        return None, issues
    report = read_artifact(project_root, relpath)
    if report is None:
        return None, issues + ["ARTIFACT_CORRUPT"]
    # R2-A: identity fields are MANDATORY. A missing run_id/project_id/checker_id
    # can never silently pass (no `val is not None` skip); each must be present
    # and equal to this run's expected identity.
    for field, expected, code in (
        ("run_id", run_id, "ARTIFACT_RUN_MISMATCH"),
        ("project_id", project_id, "ARTIFACT_PROJECT_MISMATCH"),
        ("checker_id", checker_id, "ARTIFACT_CHECKER_MISMATCH"),
    ):
        val = report.get(field)
        if val is None or val == "":
            issues.append(f"ARTIFACT_FIELD_MISSING:{field}")
        elif expected and val != expected:
            issues.append(code)
    # R2-A/B: execution_status must exist and be a legal status.
    exec_status = report.get("execution_status")
    if exec_status is None or exec_status == "":
        issues.append("ARTIFACT_FIELD_MISSING:execution_status")
    elif not isinstance(exec_status, str) or exec_status not in LEGAL_EXECUTION_STATUSES:
        issues.append("ARTIFACT_STATUS_INVALID")
    if "summary" in report and not isinstance(report["summary"], dict):
        issues.append("ARTIFACT_SUMMARY_INVALID")
    # R2-A: the content digest is MANDATORY. Deleting artifact_digest must not
    # bypass the integrity check — a missing digest is itself a failure.
    digest = report.get("artifact_digest")
    if not digest:
        issues.append("ARTIFACT_FIELD_MISSING:artifact_digest")
    else:
        payload = {k: v for k, v in report.items() if k != "artifact_digest"}
        if _artifact_digest(payload) != digest:
            issues.append("ARTIFACT_TAMPERED")
    return report, issues
