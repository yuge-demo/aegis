"""WP-02 — Source Manifest integration into the unified engine.

Wires the (previously standalone) Source Adapter / Source Gate into
``run_governance`` so a trusted PR run is grounded in a verified source snapshot:

    begin_source_scan    -> pre-scan Source Manifest (trusted source_root)
    [real checkers run]  -> scheduler binds a trusted ``source_integrity`` block
    finalize_source_scan -> post-scan Manifest + F3 pre/post consistency +
                            per-checker Source Gate identity verification +
                            scan-coverage assessment -> a Source Gate outcome

The Source Gate outcome is injected into the gate aggregation as a REQUIRED
synthetic checker, so an untrusted source snapshot (TOCTOU mutation, foreign /
replayed / zero-scan artifact, manifest mismatch) actually changes the final
Gate (BLOCKED/UNKNOWN) — it is not a decorative source-gate.json.

Local single-root mode (source_root == project_root) is INACTIVE: the historical
working-tree behavior is preserved unchanged (no source gate added).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .artifact import _runtime_base
from .coverage import verify_scan_coverage
from .registry import full_registry
from .result import CheckerOutcome, GateState
from .source_adapter import assess_source_scan, build_source_manifest
from .source_gate import verify_source_artifact

# The six source-scanning checkers (scan the untrusted PR source_root). The five
# governance checkers (business/contract/debt/arch-role/exception) stay on the
# trusted governance root and are NOT part of the source-scan coverage contract.
SOURCE_CHECKER_IDS = ("arch", "mapper", "asset", "health", "quality", "security")

SOURCE_GATE_CHECKER_ID = "source-gate"


def is_pr_mode(config: Any) -> bool:
    """True when an explicit untrusted source_root differs from the trusted
    governance root (the trusted PR execution mode). A missing/empty source_root
    is the historical local single-root mode (inactive)."""
    sr = getattr(config, "source_root", None)
    pr = getattr(config, "project_root", None)
    if not sr or not pr:
        return False
    try:
        return Path(sr).resolve() != Path(pr).resolve()
    except (OSError, ValueError):
        return True  # fail-closed: an unresolvable root is treated as PR mode


def begin_source_scan(config: Any) -> Optional[Dict[str, Any]]:
    """Pre-scan snapshot of the trusted source_root (a manifest dict). None in
    local mode. WP-05: full ordinary-file manifest (no suffix whitelist) so binary
    resources / project assets are not silently omitted."""
    if not is_pr_mode(config):
        return None
    return build_source_manifest(config.source_root, all_files=True)


def _snapshot_consistency(pre: Dict[str, Any], post: Dict[str, Any]) -> List[str]:
    """WP-05 F3: detect file deletion / addition / permission-mode mutation between
    the pre- and post-scan snapshots. Content mutation is caught separately by the
    manifest-digest comparison. A plain stat check cannot prove absence of TOCTOU;
    any detected change refuses a trusted PASS (fail-closed)."""
    issues: List[str] = []
    pre_files = {f["path"]: f for f in pre.get("files", [])}
    post_files = {f["path"]: f for f in post.get("files", [])}
    deleted = sorted(set(pre_files) - set(post_files))
    added = sorted(set(post_files) - set(pre_files))
    if deleted:
        issues.append("SOURCE_FILE_DELETED:" + ",".join(deleted[:10]))
    if added:
        issues.append("SOURCE_FILE_ADDED:" + ",".join(added[:10]))
    mode_changed = sorted(
        p for p in set(pre_files) & set(post_files)
        if pre_files[p].get("mode") is not None
        and pre_files[p].get("mode") != post_files[p].get("mode"))
    if mode_changed:
        issues.append("SOURCE_MODE_CHANGED:" + ",".join(mode_changed[:10]))
    return issues


@dataclass
class SourceGateOutcome:
    active: bool
    state: str
    issues: List[str] = field(default_factory=list)
    manifest_digest: str = ""
    file_count: int = 0
    pre_post_consistent: bool = True
    coverage: Dict[str, Any] = field(default_factory=dict)

    def to_evidence(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "state": self.state,
            "issues": list(self.issues),
            "manifest_digest": self.manifest_digest,
            "file_count": self.file_count,
            "pre_post_consistent": self.pre_post_consistent,
            "coverage": self.coverage,
        }

    def to_outcome(self, run_id: str, project_id: str) -> CheckerOutcome:
        return CheckerOutcome(
            checker_id=SOURCE_GATE_CHECKER_ID, state=self.state,
            required=True, applicable=True,
            findings_count=0, blocking_count=0,
            reason=("; ".join(self.issues) if self.issues else None),
            run_id=run_id, project_id=project_id,
            execution_status="COMPLETED" if self.state == GateState.PASS else "BLOCKED")


def _read_artifact(runtime: Path, relpath: Optional[str]) -> Optional[Dict[str, Any]]:
    if not relpath:
        return None
    p = runtime / relpath
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def finalize_source_scan(config: Any, run_id: str,
                         outcomes: List[CheckerOutcome],
                         pre_manifest: Optional[Dict[str, Any]],
                         *, trusted_pr: Optional[Dict[str, Any]] = None
                         ) -> SourceGateOutcome:
    """Post-scan verification + Source Gate. Inactive (PASS) in local mode."""
    if pre_manifest is None:
        return SourceGateOutcome(active=False, state=GateState.PASS)

    trusted_pr = trusted_pr or {}
    head_sha = trusted_pr.get("head_sha") or None
    pr_number = trusted_pr.get("pr_number") or None
    issues: List[str] = []

    # F3 / WP-05: re-snapshot and require pre/post identity. Any mutation during
    # the scan window means we cannot prove what was scanned -> fail-closed.
    post_manifest = build_source_manifest(config.source_root, all_files=True)
    consistent = (pre_manifest.get("manifest_digest") == post_manifest.get("manifest_digest"))
    if not consistent:
        issues.append("SOURCE_TOCTOU_MUTATION")
    structure_issues = _snapshot_consistency(pre_manifest, post_manifest)
    if structure_issues:
        consistent = False
        issues.extend(structure_issues)

    reg = full_registry()
    runtime = _runtime_base(config.project_root)
    om = {o.checker_id: o for o in outcomes}
    executed = [o.checker_id for o in outcomes
                if o.applicable and o.state != GateState.SKIPPED]
    # WP-08: only APPLICABLE source checkers are required. Unadopted governance
    # domains (quality/security when not adopted) are legitimately SKIPPED, not
    # missing — requiring them would block every normal core-four run.
    applicable_source = [cid for cid in SOURCE_CHECKER_IDS
                         if om.get(cid) is not None and om[cid].applicable]
    coverage: Dict[str, Any] = {}

    for cid in applicable_source:
        spec = reg.get(cid)
        if spec is None:
            continue
        outcome = om.get(cid)
        artifact = _read_artifact(runtime, spec.artifact_relpath)
        art = artifact or {}
        # Source Gate identity verification against the trusted pre-scan manifest.
        sg = verify_source_artifact(
            art, pre_manifest,
            expected_source_commit_sha=head_sha,
            expected_source_root=config.source_root,
            expected_run_id=run_id,
            expected_project_id=config.project_id,
            expected_pr_number=pr_number,
            trusted_core_root=config.project_root,
            expected_base_sha=trusted_pr.get("base_sha") or None,
            expected_repository_id=trusted_pr.get("repository_id") or None,
            expected_trusted_core_sha=trusted_pr.get("trusted_core_sha") or None,
            expected_runtime_root=_runtime_base(config.project_root))
        integrity = art.get("source_integrity") or {}
        scan_count = integrity.get("checker_scan_count")
        if scan_count is None:
            scan_count = art.get("scan_count", 0)
        # Scan-coverage assessment (no zero-scan masquerading as success).
        scan = assess_source_scan(pre_manifest, int(scan_count or 0))
        # WP-03: trusted scan-coverage contract (subset / traversal / symlink /
        # zero-scan / applicable-scope), distinct from the manifest file_count.
        cov = verify_scan_coverage(cid, art, pre_manifest)
        coverage[cid] = {
            "artifact_present": artifact is not None,
            "source_gate_ok": sg["ok"],
            "source_gate_status": sg["status"],
            "source_gate_reasons": [r["code"] for r in sg["reasons"]],
            "scan_ok": scan["ok"],
            "scan_status": scan["status"],
            "scan_reasons": [r["code"] for r in scan["reasons"]],
            "coverage_ok": cov["ok"],
            "coverage_reasons": [r["code"] for r in cov["reasons"]],
            "applicable_count": cov["applicable_count"],
            "covered_count": cov["covered_count"],
            "uncovered_count": cov["uncovered_count"],
            "checker_scan_count": scan_count,
            "manifest_file_count": pre_manifest.get("file_count", 0),
            "outcome_state": outcome.state if outcome else "MISSING",
        }
        for r in sg["reasons"]:
            issues.append(f"{cid}:{r['code']}")
        for r in scan["reasons"]:
            issues.append(f"{cid}:SCAN_{r['code']}")
        for r in cov["reasons"]:
            issues.append(f"{cid}:COV_{r['code']}")

    # (5) all required (applicable) source checkers must have executed.
    missing = [c for c in applicable_source if c not in executed]
    if missing:
        issues.append("REQUIRED_CHECKER_MISSING:" + ",".join(missing))

    state = GateState.BLOCKED if issues else GateState.PASS
    return SourceGateOutcome(
        active=True, state=state, issues=issues,
        manifest_digest=pre_manifest.get("manifest_digest", ""),
        file_count=pre_manifest.get("file_count", 0),
        pre_post_consistent=consistent, coverage=coverage)