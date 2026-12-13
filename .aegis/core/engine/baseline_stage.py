"""Read-only baseline comparison and proposal generation from verified core scans."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional

from .. import loader as loader_mod
from ..errors import ConfigValidationError
from ..models import thaw
from ..finding.model import CHECKER_IDS, CanonicalFinding
from ..finding.normalizer import normalize_artifact
from ..baseline import proposal as P
from ..baseline.io import load_baseline
from ..baseline.provenance import compute_config_digest, compute_ruleset_digest
from ..baseline.lifecycle import compare
from ..baseline.model import LOAD_OK, LOAD_MISSING, LOAD_LEGACY, SCAN_INCOMPLETE, SCAN_NOT_COMPARABLE
from .artifact import read_artifact as _read_artifact  # noqa: F401 - legacy report readers
from .execution import execute_checks
from .registry import full_registry
from .result import GateState
from .runtime_paths import formal_baseline_path, valid_component
from .scan import collect_core_scan
from .source_pipeline import SOURCE_CHECKER_IDS, is_pr_mode

_LOG = logging.getLogger(__name__)
_AEGIS_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class BaselineStageResult:
    state: str
    block: bool = False
    issues: tuple = ()
    baseline_status: str = ""
    freshness_status: str = ""
    comparison: Any = None
    findings: tuple = ()            # tuple[dict] — aggregated current findings
    manifest_path: Optional[str] = None
    legacy_review: Any = None

    def to_evidence(self) -> dict:
        return {
            "state": self.state, "block": self.block,
            "baseline_status": self.baseline_status,
            "freshness_status": self.freshness_status,
            "comparison": thaw(self.comparison) if self.comparison is not None else None,
            "findings_count": len(self.findings),
            "manifest_path": self.manifest_path,
            "issues": list(self.issues),
            "legacy_review": thaw(self.legacy_review) if self.legacy_review is not None else None,
        }


def _normalize_current(bundle: Any, config: Any) -> tuple[list, dict]:
    current: List[CanonicalFinding] = []
    norm_results = {}
    for checker, artifact in bundle.artifacts.items():
        nr = normalize_artifact(checker, thaw(artifact), project_id=config.project_id,
                                project_root=str(config.project_root),
                                scan_id=bundle.scan_id, source_commit=bundle.source_commit)
        norm_results[checker] = nr
        current.extend(nr.findings)
    return current, norm_results


def _finding_dicts(findings: list) -> tuple:
    out = []
    for cf in findings:
        out.append({
            "finding_id": cf.identity.finding_id,
            "identity_quality": cf.identity.identity_quality,
            "checker_id": cf.identity.checker_id,
            "rule_id": cf.classification.rule_id,
            "severity": cf.classification.severity,
            "classification": cf.classification.classification,
            "file": cf.location.file,
        })
    return tuple(out)


def _baseline_state(bres: Any) -> str:
    if bres.status == LOAD_MISSING:
        return P.BASELINE_NOT_INITIALIZED
    if bres.status == LOAD_LEGACY or bres.legacy:
        return P.BASELINE_LEGACY_REQUIRES_MIGRATION
    return P.BASELINE_FORMAL if bres.status == LOAD_OK else P.BASELINE_CORRUPT_OR_MISMATCHED


def _comparison_view(config, scan, state, snapshot, current, normalized, issues, trusted):
    if state == P.BASELINE_FORMAL and trusted and snapshot is not None:
        comparison = compare(
            snapshot, tuple(current), freshness=scan.freshness, config=config,
            current_normalization=normalized, current_config_digest=compute_config_digest(config),
            current_ruleset_digest=compute_ruleset_digest(config.governance.applicable_profiles,
                                                          aegis_dir=str(_AEGIS_DIR)),
            current_artifact_digests=thaw(scan.bundle.artifact_digests))
        if comparison.unresolved_scope or comparison.counts.get("NOT_COMPARABLE", 0):
            issues.append("BASELINE_COMPARISON_WITHHELD_SCOPE")
        return P.comparison_view(comparison)
    missing = state == P.BASELINE_NOT_INITIALIZED
    if missing:
        issues.append("BASELINE_NOT_INITIALIZED")
    return {
        "scan_state": SCAN_NOT_COMPARABLE if missing else scan.freshness.status,
        "baseline_acceptance_state": "READ_ONLY_NO_ACCEPTANCE",
        "transitions": [], "view_counts": {},
        "note": ("no formal baseline; historical issues are NOT presumed exempt" if missing
                 else "baseline not comparable; no trusted lifecycle conclusion"),
    }


def run_baseline_compare(config: Any, project_root: Any, outcomes: list,
                         run_id: str, *, mode: str = "full",
                         only: Optional[list] = None,
                         source_gate: Any = None,
                         source_manifest: Any = None,
                         source_before: Optional[tuple[str, str]] = None) -> BaselineStageResult:
    """Compare only a complete, trusted scan. Never write the formal baseline."""
    root = Path(project_root)
    settings = (config.governance.checker_settings or {}).get("baseline", {}) or {}
    if not any(o.checker_id in CHECKER_IDS for o in outcomes) or settings.get("enabled", True) is False:
        return BaselineStageResult(state=P.BASELINE_DISABLED)
    bp = formal_baseline_path(config)
    scan = collect_core_scan(config, root, outcomes, run_id, mode=mode,
                             source_manifest=source_manifest, source_before=source_before,
                             persist_manifest=True)
    issues = list(scan.issues)
    if source_gate is not None and source_gate.active and source_gate.state != GateState.PASS:
        issues.append("BASELINE_SOURCE_GATE_FAILED")
    bres = load_baseline(bp, expected_project_id=config.project_id, project_root=str(root))
    state = _baseline_state(bres)
    current, normalized = _normalize_current(scan.bundle, config)
    trusted = scan.freshness.ok and not issues

    # An incremental hook without a formal baseline may lack full coverage.
    # Missing or untrusted evidence must still block, even in that mode.
    partial = (mode == "incremental" and state == P.BASELINE_NOT_INITIALIZED
               and scan.freshness.status == SCAN_INCOMPLETE and not issues
               and all(tuple(c["reasons"]) == ("COVERAGE_INCOMPLETE",)
                       for c in scan.freshness.checker_completeness.values()))
    block = not (trusted or partial)
    if block:
        issues.append(f"BASELINE_SCAN_UNTRUSTED:{scan.freshness.status}")
    if state == P.BASELINE_CORRUPT_OR_MISMATCHED:
        block = True
        issues.append(f"BASELINE_CORRUPT_OR_MISMATCHED:{bres.status}")

    legacy_review = None
    if state == P.BASELINE_LEGACY_REQUIRES_MIGRATION:
        try:
            raw = loader_mod.yaml.safe_load(bp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, loader_mod.yaml.YAMLError) as exc:
            _LOG.warning("Legacy baseline unreadable (%s), reporting empty migration review",
                         type(exc).__name__)
            raw = None
        legacy_review = P.legacy_migration_review(raw)
        issues.append("BASELINE_LEGACY_REQUIRES_MIGRATION")

    view = _comparison_view(config, scan, state, bres.snapshot, current, normalized, issues, trusted)
    return BaselineStageResult(
        state=state, block=block, issues=tuple(issues), baseline_status=bres.status,
        freshness_status=scan.freshness.status, comparison=view, findings=_finding_dicts(current),
        manifest_path=str(scan.manifest_path) if scan.manifest_path else None,
        legacy_review=legacy_review)


def propose_from_real_scan(config: Any, *, baseline_id: str, scripts_dir: Any,
                           run_id: Optional[str] = None, timeout: int = 120,
                           only: Optional[list] = None, existing: Any = None) -> tuple[Any, list]:
    """A proposal may include real findings, never stale or incomplete evidence."""
    if not valid_component(baseline_id):
        return None, ["BASELINE_ID_INVALID"]
    if existing is None:
        loaded = load_baseline(formal_baseline_path(config), expected_project_id=config.project_id,
                               project_root=str(config.project_root))
        if loaded.status not in (LOAD_MISSING, LOAD_OK):
            return None, [f"BASELINE_EXISTING_{loaded.status}"]
        existing = loaded.snapshot
    if existing and (existing.project_id != config.project_id or existing.metadata.baseline_id != baseline_id):
        return None, ["BASELINE_PARENT_CONFLICT"]
    # PR verification needs all adopted source scanners, even though only core
    # findings belong in the baseline. Domain registries remain project-owned.
    if only is None:
        only = list(SOURCE_CHECKER_IDS if is_pr_mode(config) else CHECKER_IDS)
    try:
        execution = execute_checks(config, full_registry(), Path(scripts_dir),
                                   only=only, timeout=timeout, run_id=run_id)
    except ConfigValidationError as exc:
        _LOG.error("Baseline scan configuration invalidated (%s)", type(exc).__name__)
        return None, [f"BASELINE_CONFIG:{issue.code}" for issue in exc.issues]
    scan = collect_core_scan(config, config.project_root, execution.outcomes, execution.run_id,
                             source_manifest=execution.manifest, source_before=execution.source_before)
    bundle = scan.bundle
    issues = list(scan.issues)
    if execution.source_gate.active and execution.source_gate.state != GateState.PASS:
        issues.append("BASELINE_SOURCE_GATE_FAILED")
    for outcome in execution.outcomes:
        if outcome.checker_id not in CHECKER_IDS and outcome.state in (GateState.UNKNOWN, GateState.BLOCKED):
            issues.append(f"BASELINE_CHECKER_UNTRUSTED:{outcome.checker_id}")
    if not scan.freshness.ok or not bundle.artifacts:
        issues.append(f"BASELINE_SCAN_UNTRUSTED:{scan.freshness.status}")
    if issues:
        return None, issues

    current, _ = _normalize_current(bundle, config)
    paths = {o.checker_id: o.artifact for o in execution.outcomes if o.artifact}
    findings = tuple(P.proposal_finding_from_canonical(
        finding, source_artifact=paths[finding.identity.checker_id])
        for finding in current)
    proposal = P.build_proposal(
        project_id=config.project_id, baseline_id=baseline_id,
        source_run_id=execution.run_id, scan_id=execution.run_id,
        scan_timestamp=bundle.scan_timestamp, scan_scope="full", profiles=bundle.profiles,
        module_coverage=bundle.module_coverage, checker_versions=bundle.checker_versions,
        checker_execution_status=bundle.checker_execution_status, artifact_digests=bundle.artifact_digests,
        config_digest=compute_config_digest(config),
        ruleset_digest=compute_ruleset_digest(bundle.profiles, aegis_dir=str(_AEGIS_DIR)),
        source_commit=bundle.source_commit, working_tree_fingerprint=bundle.working_tree_fingerprint,
        findings=findings, existing=existing)
    return proposal, []
