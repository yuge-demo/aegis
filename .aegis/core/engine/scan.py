"""Build a verified core scan for both baseline comparison and proposals."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

from .. import loader
from ..baseline.freshness import FreshnessResult, ScanBundle, validate_scan_bundle
from ..finding.normalizer import _artifact_digest
from ..models import ProjectConfig
from ..storage import atomic_write_text
from .artifact import run_artifact_relpath, runtime_base, verify_artifact
from .artifact_paths import ARTIFACT_RELPATHS
from .change_evidence import git_provenance as _git_provenance
from .planning import scope_skip_reason
from .registry import default_registry
from .result import CheckerOutcome, GateState
from .runtime_paths import run_directory

_LOG = logging.getLogger(__name__)


def _canonical_exec_status(raw: str, findings_count: int) -> str:
    if raw == "PASS":
        return "COMPLETED_WITH_FINDINGS" if findings_count else "COMPLETED_CLEAN"
    return raw


@dataclass(frozen=True)
class CoreScan:
    bundle: ScanBundle
    freshness: FreshnessResult
    issues: tuple[str, ...]
    manifest_path: Optional[Path]


def _verified_report(root: Path, project_id: str, run_id: str,
                     outcome: CheckerOutcome, issues: list[str]) -> Optional[dict]:
    """A fresh hash alone cannot prove this was the scheduler's verified artifact."""
    cid = outcome.checker_id
    path = run_artifact_relpath(run_id, ARTIFACT_RELPATHS[cid])
    # The scheduler checked the mtime. Recheck identity and bind to its exact digest.
    report, errors = verify_artifact(root, path, run_id=run_id, project_id=project_id,
                                     checker_id=cid, run_start_ts=0)
    if report is None:
        issues.append(f"BASELINE_ARTIFACT_MISSING:{cid}")
    if (errors or not report or outcome.artifact != path or outcome.run_id != run_id
            or outcome.project_id != project_id
            or outcome.artifact_digest != report.get("artifact_digest")
            or outcome.state not in (GateState.PASS, GateState.REVIEW, GateState.FAIL)):
        issues.append(f"BASELINE_ARTIFACT_UNTRUSTED:{cid}")
        return None
    return report


def _write_manifest(root: Path, bundle: ScanBundle, states: list[dict]) -> Path:
    """Persist the v2 manifest as an audit record, never as a second scan input."""
    directory = run_directory(runtime_base(root), bundle.scan_id)
    path = directory / "scan-manifest.yaml"
    manifest = bundle.to_dict()
    manifest.update({
        "format": "aegis-scan-manifest", "schema_version": 2,
        "skipped_checkers": [s["checker_id"] for s in states if not s["artifact_required"]],
        "checker_states": states,
        "artifacts": {cid: ARTIFACT_RELPATHS[cid] for cid in bundle.artifacts},
    })
    atomic_write_text(path, loader.yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True))
    return path


def collect_core_scan(config: ProjectConfig, root: Path, outcomes: Sequence[CheckerOutcome],
                      run_id: str, *, mode: str = "full", source_manifest: Optional[dict] = None,
                      source_before: Optional[tuple[str, str]] = None,
                      persist_manifest: bool = False) -> CoreScan:
    """Collect once. Recompute legitimate skips using the trusted, unfiltered registry."""
    issues: list[str] = []
    reports, versions, statuses, digests = {}, {}, {}, {}
    required, states = [], []
    registry = default_registry()
    present = {o.checker_id for o in outcomes}
    owns_run = bool(outcomes) and all(
        o.run_id == run_id and o.project_id == config.project_id
        and o.reason != "RUN_DIRECTORY_UNAVAILABLE" for o in outcomes)
    if not owns_run:
        issues.append("BASELINE_RUN_UNOWNED")
    for spec in registry.all():
        if spec.required and spec.applicable(config.technology) and spec.checker_id not in present:
            issues.append(f"BASELINE_REQUIRED_CHECKER_MISSING:{spec.checker_id}")

    for outcome in outcomes:
        cid = outcome.checker_id
        spec = registry.get(cid)
        if spec is None:
            continue
        state = {"checker_id": cid, "execution_status": "MISSING", "applicability": "APPLICABLE",
                 "skip_reason": None, "artifact_required": True, "artifact_digest": None}
        states.append(state)
        if outcome.state == GateState.SKIPPED:
            reason = scope_skip_reason(spec, config.technology, source_manifest)
            verified = reason is not None and outcome.reason == reason
            state.update(execution_status="SKIPPED", skip_reason=outcome.reason or "",
                         applicability=reason if verified else "UNVERIFIED", artifact_required=not verified)
            if not verified:
                issues.append(f"BASELINE_CHECKER_SELF_SKIPPED:{cid}")
            continue
        required.append(cid)
        if not owns_run:
            continue
        report = _verified_report(root, config.project_id, run_id, outcome, issues)
        if report is None:
            continue
        reports[cid] = report
        versions[cid] = report.get("version") or ""
        statuses[cid] = _canonical_exec_status(report["execution_status"], outcome.findings_count)
        # Manifest digests cover the entire signed-off report including its own stamp.
        digests[cid] = _artifact_digest(report)
        state.update(execution_status=statuses[cid], artifact_digest=digests[cid])

    # Dual-root scans already have a trusted PR identity and a pre/post-verified manifest.
    if source_manifest is not None and source_before is not None:
        commit, fingerprint = source_before
    else:
        commit, fingerprint = _git_provenance(root, config.artifact_root)
    if not commit or not fingerprint or (source_before is not None and not all(source_before)):
        issues.append("BASELINE_SCAN_PROVENANCE_UNAVAILABLE")
        fingerprint = ""
    elif source_before is not None and source_before != (commit, fingerprint):
        _LOG.error("Baseline source changed during checker execution")
        issues.append("BASELINE_SOURCE_CHANGED_DURING_SCAN")
        fingerprint = ""
    bundle = ScanBundle(
        project_id=config.project_id, scan_id=run_id, source_commit=commit,
        working_tree_fingerprint=fingerprint, scan_timestamp=datetime.now(timezone.utc).isoformat(),
        coverage_complete=mode == "full", profiles=tuple(config.governance.applicable_profiles),
        module_coverage=tuple(m.module_id for m in config.modules),
        required_checkers=tuple(required), checker_versions=versions,
        checker_execution_status=statuses, artifact_digests=digests, artifacts=reports)
    freshness = validate_scan_bundle(bundle, expected_project_id=config.project_id, config=config)
    issues.extend(f"BASELINE_SCAN:{i.code}" for i in freshness.issues)
    manifest_path = None
    if persist_manifest and not owns_run:
        # A lost reservation or mixed outcome set cannot publish over the real owner.
        issues.append("BASELINE_MANIFEST_WRITE_FAILED")
    elif persist_manifest and fingerprint:
        try:
            manifest_path = _write_manifest(root, bundle, states)
        except (OSError, RuntimeError, ValueError) as exc:
            _LOG.error("Cannot publish scan manifest (%s)", type(exc).__name__)
            issues.append("BASELINE_MANIFEST_WRITE_FAILED")
    return CoreScan(bundle, freshness, tuple(issues), manifest_path)
