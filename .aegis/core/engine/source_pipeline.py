"""WP-02 / WP-11 — Source Manifest integration into the unified engine.

Wires the (previously standalone) Source Adapter / Source Gate into
``run_governance`` so a trusted PR run is grounded in a verified source snapshot:

    begin_source_scan    -> pre-scan Source Manifest (trusted source_root)
    [real checkers run]  -> scheduler binds a trusted ``source_integrity`` block
    finalize_source_scan -> post-scan Manifest + pre/post consistency +
                            F1 full-PR-identity enforcement +
                            F2 expected-checker completeness +
                            per-checker Source Gate identity verification +
                            F3 scan-coverage assessment -> a Source Gate outcome

The Source Gate outcome is injected into the gate aggregation as a REQUIRED
synthetic checker, so an untrusted source snapshot (TOCTOU mutation, foreign /
replayed / zero-scan artifact, manifest mismatch, missing identity / checker /
artifact) actually changes the final Gate (BLOCKED/UNKNOWN) — it is not a
decorative source-gate.json.

Local single-root mode (source_root == project_root) is INACTIVE: the historical
working-tree behavior is preserved unchanged (no source gate added).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .artifact import _runtime_base
from .coverage import verify_scan_coverage, primary_applicable_paths
from .registry import full_registry, is_adopted
from .result import CheckerOutcome, GateState
from .source_adapter import assess_source_scan, build_source_manifest
from .source_gate import verify_source_artifact

# The six source-scanning checkers (scan the untrusted PR source_root). The five
# governance checkers (business/contract/debt/arch-role/exception) stay on the
# trusted governance root and are NOT part of the source-scan coverage contract.
SOURCE_CHECKER_IDS = ("arch", "mapper", "asset", "health", "quality", "security")

SOURCE_GATE_CHECKER_ID = "source-gate"

# WP-11 F1: every one of these trusted identity fields is mandatory in PR mode.
_REQUIRED_PR_IDENTITY_FIELDS = (
    "trusted_core_sha", "base_sha", "head_sha", "repository_id",
    "pr_number", "workflow_run_id", "run_attempt")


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
        # WP-12: a Source Gate with nothing to govern (every expected source checker
        # legitimately SKIPPED, no issues) is itself SKIPPED and non-applicable, so
        # it never manufactures a false PASS nor drags an applicable governance PASS.
        # BLOCKED / PASS stay required + applicable (they change the final gate).
        return CheckerOutcome(
            checker_id=SOURCE_GATE_CHECKER_ID, state=self.state,
            required=True, applicable=(self.state != GateState.SKIPPED),
            findings_count=0, blocking_count=0,
            reason=("; ".join(self.issues) if self.issues else None),
            run_id=run_id, project_id=project_id,
            execution_status=("COMPLETED" if self.state == GateState.PASS
                              else "SKIPPED" if self.state == GateState.SKIPPED
                              else "BLOCKED"))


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
    issues: List[str] = []

    # WP-11 F1: in PR dual-root mode the FULL trusted PR identity is mandatory.
    # Missing / invalid identity is BLOCKED; None is never a reason to skip a check.
    if not trusted_pr.get("present"):
        issues.append("PR_IDENTITY_MISSING")
    elif not trusted_pr.get("ok"):
        issues.append("PR_IDENTITY_INVALID")
    for fld in _REQUIRED_PR_IDENTITY_FIELDS:
        if not trusted_pr.get(fld):
            issues.append(f"PR_IDENTITY_FIELD_MISSING:{fld}")
    # Empty-string expectations (never None) so verify_source_artifact always
    # enforces identity rather than skipping a missing field.
    head_sha = trusted_pr.get("head_sha") or ""
    pr_number = trusted_pr.get("pr_number") or ""
    base_sha = trusted_pr.get("base_sha") or ""
    repository_id = trusted_pr.get("repository_id") or ""
    trusted_core_sha = trusted_pr.get("trusted_core_sha") or ""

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

    # WP-12: a trusted Source Manifest is mandatory in PR mode. A structurally
    # missing manifest (no file list) is BLOCKED — never an empty-scope PASS. A
    # genuinely empty source tree (file_count == 0) stays fail-closed (WP-05
    # SOURCE_EMPTY); a per-checker EMPTY scope (tree has files, none in scope) is
    # handled below as a legitimate SKIPPED.
    if not isinstance(pre_manifest.get("files"), list):
        issues.append("SOURCE_MANIFEST_MISSING")
    if pre_manifest.get("file_count", 0) == 0:
        issues.append("SOURCE_EMPTY")

    reg = full_registry()
    runtime = _runtime_base(config.project_root)
    om = {o.checker_id: o for o in outcomes}
    executed = {o.checker_id for o in outcomes
                if o.applicable and o.state != GateState.SKIPPED}
    technology = getattr(config, "technology", {}) or {}
    adopted_domains = getattr(getattr(config, "governance", None),
                              "adopted_domains", None)
    # WP-11 F2: the EXPECTED source-checker set is derived from the trusted
    # registry + real technology/adoption applicability — NOT from the produced
    # outcomes. Deleting an outcome / artifact / registry entry can no longer
    # shrink the required set and manufacture a PASS.
    expected: List[str] = []
    for cid in SOURCE_CHECKER_IDS:
        spec = reg.get(cid)
        if spec is None:
            issues.append(f"REGISTRY_ENTRY_MISSING:{cid}")
            continue
        if not spec.applicable(technology):
            continue
        if (spec.adopted_registry_relpath is not None
                and not is_adopted(spec, config.project_root, adopted_domains)):
            continue
        expected.append(cid)
    coverage: Dict[str, Any] = {}

    real_executed = False
    for cid in expected:
        spec = reg.get(cid)
        assert spec is not None
        outcome = om.get(cid)
        # WP-12: trusted PRIMARY applicable scope, recomputed from the trusted
        # manifest (never from the outcome). Empty => the checker legitimately
        # SKIPs; non-empty => it MUST really run and produce a verified artifact.
        trusted_applicable = primary_applicable_paths(cid, pre_manifest)
        trusted_empty_skip = (
            not trusted_applicable and outcome is not None
            and outcome.state == GateState.SKIPPED
            and outcome.reason == "EMPTY_SOURCE_SCOPE")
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
            expected_base_sha=base_sha,
            expected_repository_id=repository_id,
            expected_trusted_core_sha=trusted_core_sha,
            expected_runtime_root=runtime)
        integrity = art.get("source_integrity") or {}
        scan_count = integrity.get("checker_scan_count")
        if scan_count is None:
            scan_count = art.get("scan_count", 0)
        # Manifest-level trust assessment (empty source / containment / read
        # errors). The coarse whole-manifest ZERO_SCAN is delegated to the
        # scope-aware coverage contract below so an empty applicable scope can
        # legitimately SKIP instead of being false-blocked.
        scan = assess_source_scan(pre_manifest, int(scan_count or 0))
        # WP-03 / WP-11 F3: trusted scan-coverage contract (mandatory paths /
        # subset / scope / traversal / symlink / zero-scan), distinct from the
        # manifest file_count.
        cov = verify_scan_coverage(cid, art, pre_manifest)
        coverage[cid] = {
            "artifact_present": artifact is not None,
            "source_gate_ok": sg["ok"],
            "source_gate_status": sg["status"],
            "source_gate_reasons": [r["code"] for r in sg["reasons"]
                                    if r["code"] != "ZERO_SCAN"],
            "scan_ok": scan["ok"],
            "scan_status": scan["status"],
            "scan_reasons": [r["code"] for r in scan["reasons"]
                             if r["code"] != "ZERO_SCAN"],
            "coverage_ok": cov["ok"],
            "coverage_status": cov["status"],
            "coverage_reasons": [r["code"] for r in cov["reasons"]],
            "applicable_count": cov["applicable_count"],
            "covered_count": cov["covered_count"],
            "uncovered_count": cov["uncovered_count"],
            "primary_applicable_count": len(trusted_applicable),
            "empty_source_scope": trusted_empty_skip,
            "checker_scan_count": scan_count,
            "manifest_file_count": pre_manifest.get("file_count", 0),
            "outcome_state": outcome.state if outcome else "MISSING",
        }
        if trusted_empty_skip:
            # Legitimate empty-source-scope SKIP: the trusted manifest proves this
            # checker has no applicable files. No execution / artifact is required
            # and no ZERO_SCAN is raised. Manifest-level trust failures still surface.
            for r in scan["reasons"]:
                if r["code"] == "ZERO_SCAN":
                    continue
                issues.append(f"{cid}:SCAN_{r['code']}")
            continue
        # Non-empty scope (or an untrustworthy SKIPPED claim): full verification.
        for r in sg["reasons"]:
            if r["code"] == "ZERO_SCAN":
                continue  # scope-aware coverage contract is the zero-scan authority
            issues.append(f"{cid}:{r['code']}")
        for r in scan["reasons"]:
            if r["code"] == "ZERO_SCAN":
                continue  # scope-aware coverage contract is the zero-scan authority
            issues.append(f"{cid}:SCAN_{r['code']}")
        for r in cov["reasons"]:
            issues.append(f"{cid}:COV_{r['code']}")
        # F2: every expected checker with a non-empty scope must have a real
        # executed outcome + artifact; deleting either cannot manufacture a SKIP.
        if outcome is None:
            issues.append(f"REQUIRED_OUTCOME_MISSING:{cid}")
        elif trusted_applicable and outcome.state == GateState.SKIPPED:
            # WP-12: a checker may not self-declare SKIPPED while the trusted
            # manifest still lists applicable files (forged EMPTY_SOURCE_SCOPE or
            # an unauthorized skip). BLOCKED. Checked before the generic
            # not-executed signal so the precise self-skip reason is surfaced.
            issues.append(f"REQUIRED_CHECKER_SELF_SKIPPED:{cid}")
        elif cid not in executed:
            issues.append(f"REQUIRED_CHECKER_MISSING:{cid}")
        else:
            real_executed = True
        if artifact is None:
            issues.append(f"REQUIRED_ARTIFACT_MISSING:{cid}")

    if issues:
        state = GateState.BLOCKED
    elif real_executed:
        state = GateState.PASS
    else:
        # WP-12: every expected source checker legitimately SKIPPED (empty scope).
        # The Source Gate is explicitly SKIPPED — never a manufactured PASS. The
        # final gate is then decided by the remaining applicable governance items.
        state = GateState.SKIPPED
    return SourceGateOutcome(
        active=True, state=state, issues=issues,
        manifest_digest=pre_manifest.get("manifest_digest", ""),
        file_count=pre_manifest.get("file_count", 0),
        pre_post_consistent=consistent, coverage=coverage)
