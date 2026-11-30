"""Baseline COMPARE stage for the unified ``aegis run`` orchestrator (WP-02 §F).

Card-mandated order: real scan -> Artifact verification -> Scan Manifest ->
Baseline Compare -> Finding aggregation -> Gate. The scheduler already performs
the real scan + per-artifact verification; this stage assembles a trusted Scan
Manifest from those verified artifacts, loads the formal baseline, and runs the
READ-ONLY Compare Engine (core.baseline.lifecycle.compare). It never writes the
formal baseline (anchor 5) and never fabricates scan provenance.

Fail-closed semantics (card F):
  * untrusted / incomplete scan evidence  -> BLOCKED (a baseline may never PASS
    on untrusted scan evidence);
  * no baseline                           -> NOT_INITIALIZED + NOT_COMPARABLE
    (historical issues are never presumed exempt);
  * legacy / corrupt / mismatched baseline-> distinct governance state, never
    auto-upgraded (AD-7);
  * a brand-new project with a trusted scan and no baseline is NOT hard-blocked
    by the absence alone (the explicit init flow owns first approval), but the
    comparison is NOT_COMPARABLE so nothing is claimed RESOLVED.

The stage is a NO-OP (DISABLED) when no core-four checker ran (empty registry or
``only`` restricted to non-core domains), so domain-only / unit orchestrator runs
are unaffected. All logic lives here; run.py only inserts the call.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .. import loader as loader_mod
from ..models import thaw
from ..finding.model import CHECKER_IDS, CanonicalFinding
from ..finding.normalizer import normalize_artifact, _artifact_digest
from ..baseline import proposal as P
from ..baseline.io import load_baseline, compute_content_digest
from ..baseline.provenance import compute_config_digest, compute_ruleset_digest
from ..baseline.freshness import (load_scan_bundle, validate_scan_bundle,
                                  COMPLETE_SUCCESS_STATUSES)
from ..baseline.lifecycle import compare
from ..baseline.model import (
    LOAD_OK, LOAD_MISSING, LOAD_LEGACY,
    SCAN_COMPLETE, SCAN_INCOMPLETE, SCAN_NOT_COMPARABLE,
)
from .artifact_paths import ARTIFACT_RELPATHS
from .result import GateState
from .runtime_paths import runtime_dir, RUNS_ROOT

_MANIFEST_FORMAT = "aegis-scan-manifest"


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


def _disabled(reason: str) -> BaselineStageResult:
    return BaselineStageResult(state=P.BASELINE_DISABLED, block=False,
                               issues=(), baseline_status="", freshness_status="")


def _git_provenance(project_root: Path) -> Tuple[str, str]:
    """Real source_commit + a deterministic working-tree fingerprint. Never
    fabricated: no Git / no HEAD => empty => provenance INCOMPLETE (fail-closed)."""
    try:
        head = subprocess.run(["git", "-C", str(project_root), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=15)
        commit = head.stdout.strip() if head.returncode == 0 else ""
        if not commit:
            return "", ""
        st = subprocess.run(["git", "-C", str(project_root), "status", "--porcelain"],
                            capture_output=True, text=True, timeout=15)
        status = st.stdout if st.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return "", ""
    return commit, compute_content_digest({"head": commit, "status": status})


def _read_artifact(project_root: Path, relpath: str) -> Optional[dict]:
    # WP-08: artifacts live under the isolated runtime base (AEGIS_RUNTIME_ROOT),
    # which differs from project_root in dual-root PR mode. Read from there so the
    # baseline finds the verified artifacts the scheduler actually wrote.
    from .artifact import _runtime_base
    try:
        p = _runtime_base(project_root) / relpath
        if not p.is_file():
            return None
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _canonical_exec_status(raw: str, findings_count: int) -> str:
    """Translate a checker's success synonym into the canonical success status the
    freshness contract recognizes. The asset/health checkers report ``PASS`` on a
    successful scan; that is a genuine completion, not a failure. The on-disk
    artifact is NEVER modified — only the manifest's declared status is normalized.
    A non-success status is preserved verbatim so real failures stay fail-closed."""
    if raw in COMPLETE_SUCCESS_STATUSES:
        return raw
    if raw == "PASS":
        return "COMPLETED_WITH_FINDINGS" if findings_count > 0 else "COMPLETED_CLEAN"
    return raw


def _classify_core_outcome(outcome: Any, spec: Any, technology: dict,
                           source_manifest: Any) -> Tuple[str, str]:
    """Classify a core checker outcome for the baseline manifest (WP-13 WP-02).

    Legitimacy is judged by the TRUSTED registry/technology + TRUSTED Source
    Manifest + the scheduler outcome — never by ``outcome.reason`` alone:
      * EXECUTED           — a real scan; an artifact is required.
      * LEGIT_NOT_APPLICABLE — SKIPPED and the registry's technology gate is
        genuinely off (recomputed here, not trusted from the reason string).
      * LEGIT_EMPTY_SOURCE_SCOPE — SKIPPED and the TRUSTED Source Manifest shows
        zero primary applicable paths for this checker (recomputed here).
      * ILLEGAL_SKIP       — SKIPPED for an unverifiable/contradicted reason;
        the caller fails closed (BLOCKED).
    """
    if outcome.state != GateState.SKIPPED:
        return "EXECUTED", ""
    reason = outcome.reason or ""
    if reason == "NOT_APPLICABLE":
        if spec is not None and not spec.applicable(technology):
            return "LEGIT_NOT_APPLICABLE", ""
        return "ILLEGAL_SKIP", "NOT_APPLICABLE claimed but the technology gate applies"
    if reason == "EMPTY_SOURCE_SCOPE":
        if isinstance(source_manifest, dict) and isinstance(source_manifest.get("files"), list):
            from .coverage import primary_applicable_paths
            if not primary_applicable_paths(outcome.checker_id, source_manifest):
                return "LEGIT_EMPTY_SOURCE_SCOPE", ""
            return "ILLEGAL_SKIP", "EMPTY_SOURCE_SCOPE claimed but trusted scope is non-empty"
        return "ILLEGAL_SKIP", "EMPTY_SOURCE_SCOPE unverifiable without a trusted Source Manifest"
    return "ILLEGAL_SKIP", f"unverified skip reason {reason!r}"


def _build_manifest(config: Any, project_root: Path, core_outcomes: list,
                    run_id: str, mode: str,
                    source_manifest: Any = None) -> Tuple[Optional[Path], list]:
    """Assemble a Scan Manifest from the verified core artifacts (runtime state).

    WP-13 WP-02: a checker that is LEGITIMATELY skipped (technology not
    applicable, or an empty trusted source scope) is recorded as SKIPPED with
    ``artifact_required: false`` and is NOT required to have a fictional
    artifact. A skipped checker that cannot be justified (or a required checker
    that never ran / whose artifact is missing) fails closed (BLOCKED).

    Returns (manifest_path, build_issues). Writing the manifest is NOT a write to
    the formal baseline; compare stays strictly read-only w.r.t. the baseline.
    """
    issues: List[str] = []
    rels, digests, versions, statuses = {}, {}, {}, {}
    required: List[str] = []
    skipped: List[str] = []
    checker_states: List[dict] = []
    technology = {
        k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                        else getattr(v, "enabled", False))}
        for k, v in config.technology.items()
    }
    from .registry import full_registry
    specs = {s.checker_id: s for s in full_registry().all()
             if s.checker_id in CHECKER_IDS}
    present = {o.checker_id for o in core_outcomes}
    # A REQUIRED core checker (registry required + technology-applicable) that
    # never produced an outcome is a missing required checker -> fail closed.
    for cid, spec in specs.items():
        if spec.required and spec.applicable(technology) and cid not in present:
            issues.append(f"BASELINE_REQUIRED_CHECKER_MISSING:{cid}")

    for o in core_outcomes:
        c = o.checker_id
        spec = specs.get(c)
        verdict, detail = _classify_core_outcome(o, spec, technology, source_manifest)
        if verdict == "LEGIT_NOT_APPLICABLE":
            skipped.append(c)
            checker_states.append({"checker_id": c, "execution_status": "SKIPPED",
                                   "applicability": "NOT_APPLICABLE",
                                   "skip_reason": "NOT_APPLICABLE",
                                   "artifact_required": False, "artifact_digest": None})
            continue
        if verdict == "LEGIT_EMPTY_SOURCE_SCOPE":
            skipped.append(c)
            checker_states.append({"checker_id": c, "execution_status": "SKIPPED",
                                   "applicability": "EMPTY_SOURCE_SCOPE",
                                   "skip_reason": "EMPTY_SOURCE_SCOPE",
                                   "artifact_required": False, "artifact_digest": None})
            continue
        if verdict == "ILLEGAL_SKIP":
            issues.append(f"BASELINE_CHECKER_SELF_SKIPPED:{c}")
            checker_states.append({"checker_id": c, "execution_status": "SKIPPED",
                                   "applicability": "UNVERIFIED",
                                   "skip_reason": o.reason or "",
                                   "artifact_required": True, "artifact_digest": None})
            continue
        # EXECUTED: a real scan; an artifact is mandatory.
        required.append(c)
        relpath = getattr(o, "artifact", None) or ARTIFACT_RELPATHS.get(c)
        art = _read_artifact(project_root, relpath) if relpath else None
        if art is None:
            issues.append(f"BASELINE_ARTIFACT_MISSING:{c}")
            checker_states.append({"checker_id": c, "execution_status": "MISSING",
                                   "applicability": "APPLICABLE", "skip_reason": None,
                                   "artifact_required": True, "artifact_digest": None})
            continue
        rels[c] = relpath
        digests[c] = _artifact_digest(thaw(art))
        versions[c] = art.get("version") or ""
        statuses[c] = _canonical_exec_status(art.get("execution_status") or "",
                                             getattr(o, "findings_count", 0) or 0)
        checker_states.append({"checker_id": c, "execution_status": statuses[c],
                               "applicability": "APPLICABLE", "skip_reason": None,
                               "artifact_required": True,
                               "artifact_digest": digests[c]})
    commit, wt = _git_provenance(project_root)
    if not commit:
        issues.append("BASELINE_SCAN_PROVENANCE_UNAVAILABLE")
    manifest = {
        "format": _MANIFEST_FORMAT, "schema_version": 2,
        "project_id": config.project_id, "scan_id": run_id,
        "source_commit": commit, "working_tree_fingerprint": wt,
        "scan_timestamp": "", "coverage_complete": (mode == "full"),
        "profiles": list(config.governance.applicable_profiles),
        "module_coverage": [m.module_id for m in config.modules],
        "required_checkers": required,
        "skipped_checkers": skipped,
        "checker_states": checker_states,
        "checker_versions": versions, "checker_execution_status": statuses,
        "artifact_digests": digests, "artifacts": rels,
    }
    mdir = runtime_dir(project_root, f"{RUNS_ROOT}/{run_id}")
    mdir.mkdir(parents=True, exist_ok=True)
    mp = mdir / "scan-manifest.yaml"
    mp.write_text(loader_mod.yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True),
                  encoding="utf-8")
    return mp, issues


def _normalize_current(bundle: Any, config: Any) -> Tuple[list, dict]:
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


def run_baseline_compare(config: Any, project_root: Any, outcomes: list,
                         run_id: str, *, mode: str = "full",
                         only: Optional[list] = None,
                         source_gate: Any = None,
                         source_manifest: Any = None) -> BaselineStageResult:
    """Read-only Baseline Compare stage. See module docstring for fail-closed rules.

    WP-06: ``source_gate`` (the Source Gate outcome) binds the baseline to the
    verified source snapshot. When the Source Gate is active and did not PASS, the
    scan evidence is untrusted: the baseline blocks and withholds every trusted
    lifecycle conclusion (no RESOLVED claim on an unverified source)."""
    root = Path(project_root)
    core_outcomes = [o for o in outcomes if o.checker_id in CHECKER_IDS]
    if not core_outcomes:
        return _disabled("no core checker ran")
    bsettings = (config.governance.checker_settings or {}).get("baseline", {}) or {}
    if bsettings.get("enabled", True) is False:
        return _disabled("baseline disabled by governance policy")

    # Resolve the formal baseline path (governance.baseline_path or canonical default).
    bp_cfg = config.governance.baseline_path
    if bp_cfg:
        bp = Path(bp_cfg)
        if not bp.is_absolute():
            bp = root / bp_cfg
    else:
        bp = root / ".aegis/assessments/architecture/baseline.yaml"

    issues: List[str] = []
    mp, build_issues = _build_manifest(config, root, core_outcomes, run_id, mode,
                                       source_manifest=source_manifest)
    issues.extend(build_issues)
    from .artifact import _runtime_base
    bundle, missues = load_scan_bundle(mp, artifact_dir=_runtime_base(root))
    if bundle is None:
        issues.append("BASELINE_MANIFEST_UNREADABLE")
        issues.extend(f"BASELINE_MANIFEST:{i.code}" for i in missues)
        return BaselineStageResult(state=P.BASELINE_NOT_COMPARABLE, block=True,
                                   issues=tuple(issues), freshness_status=SCAN_NOT_COMPARABLE,
                                   manifest_path=str(mp))
    fr = validate_scan_bundle(bundle, expected_project_id=config.project_id, config=config)
    issues.extend(f"BASELINE_SCAN:{i.code}" for i in missues)

    bres = load_baseline(bp, expected_project_id=config.project_id, project_root=str(root))
    # Aggregate current findings regardless of comparability (Finding aggregation).
    current, norm_results = _normalize_current(bundle, config)
    finding_dicts = _finding_dicts(current)

    # Classify the formal-baseline governance state (card F).
    if bres.status == LOAD_MISSING:
        state = P.BASELINE_NOT_INITIALIZED
    elif bres.status == LOAD_LEGACY or bres.legacy:
        state = P.BASELINE_LEGACY_REQUIRES_MIGRATION
    elif bres.status != LOAD_OK:
        state = P.BASELINE_CORRUPT_OR_MISMATCHED
    else:
        state = P.BASELINE_FORMAL

    untrusted_scan = ((fr.status != SCAN_COMPLETE) or bool(missues)
                      or bool(build_issues))
    # WP-06: a failed Source Gate means the scanned source itself is unverified —
    # the baseline must not yield a trusted PASS / RESOLVED claim on it.
    if (source_gate is not None and getattr(source_gate, "active", False)
            and getattr(source_gate, "state", None) != GateState.PASS):
        untrusted_scan = True
        issues.append("BASELINE_SOURCE_GATE_FAILED")
    legacy_review = None
    if state == P.BASELINE_LEGACY_REQUIRES_MIGRATION:
        # AD-7 / §11: never auto-upgrade; surface UNKNOWN identities for review.
        try:
            raw = loader_mod.yaml.safe_load(bp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, loader_mod.yaml.YAMLError):
            raw = None
        legacy_review = P.legacy_migration_review(raw)
        issues.append("BASELINE_LEGACY_REQUIRES_MIGRATION")

    # Fail-closed gate contribution.
    block = False
    # A valid-but-partial INCREMENTAL scan with NO formal baseline makes no
    # acceptance claim (historical issues are NOT presumed exempt), so it must not
    # wrongly block a normal clean hook commit (card §9 Fixture 3). This exemption
    # is narrow: genuine evidence-integrity failures (missing/corrupt/mismatched
    # artifacts -> build_issues/missues, or NOT_COMPARABLE) always fail closed, and
    # a formal baseline always requires a trusted COMPLETE scan (card §F).
    incremental_partial_no_baseline = (
        mode == "incremental"
        and state == P.BASELINE_NOT_INITIALIZED
        and fr.status == SCAN_INCOMPLETE
        and not missues
        and not build_issues
    )
    if untrusted_scan and not incremental_partial_no_baseline:
        block = True
        issues.append(f"BASELINE_SCAN_UNTRUSTED:{fr.status}")
    if state == P.BASELINE_CORRUPT_OR_MISMATCHED:
        block = True
        issues.append(f"BASELINE_CORRUPT_OR_MISMATCHED:{bres.status}")

    comparison_view = None
    if state == P.BASELINE_FORMAL and not untrusted_scan and bres.snapshot is not None:
        aegis_dir = Path(__file__).resolve().parent.parent.parent
        cur_cfg = compute_config_digest(config)
        cur_ruleset = compute_ruleset_digest(config.governance.applicable_profiles,
                                             aegis_dir=str(aegis_dir))
        cmp = compare(bres.snapshot, tuple(current), freshness=fr, config=config,
                      current_normalization=norm_results,
                      current_config_digest=cur_cfg,
                      current_ruleset_digest=cur_ruleset,
                      current_artifact_digests=thaw(bundle.artifact_digests))
        comparison_view = P.comparison_view(cmp)
        if cmp.unresolved_scope or cmp.counts.get("NOT_COMPARABLE", 0):
            issues.append("BASELINE_COMPARISON_WITHHELD_SCOPE")
    elif state == P.BASELINE_NOT_INITIALIZED:
        issues.append("BASELINE_NOT_INITIALIZED")
        comparison_view = {"scan_state": SCAN_NOT_COMPARABLE,
                           "baseline_acceptance_state": "READ_ONLY_NO_ACCEPTANCE",
                           "transitions": [], "view_counts": {},
                           "note": "no formal baseline; historical issues are NOT presumed exempt"}
    else:
        comparison_view = {"scan_state": fr.status,
                           "baseline_acceptance_state": "READ_ONLY_NO_ACCEPTANCE",
                           "transitions": [], "view_counts": {},
                           "note": "baseline not comparable; no trusted lifecycle conclusion"}

    return BaselineStageResult(
        state=state, block=block, issues=tuple(issues),
        baseline_status=bres.status, freshness_status=fr.status,
        comparison=comparison_view, findings=finding_dicts,
        manifest_path=str(mp), legacy_review=legacy_review)


def propose_from_real_scan(config: Any, *, baseline_id: str, scripts_dir: Any,
                           run_id: Optional[str] = None, timeout: int = 120,
                           only: Optional[list] = None,
                           existing: Any = None) -> Tuple[Any, list]:
    """PROPOSE (card A / AD-2 first-propose init): run the REAL core checkers,
    read their verified artifacts, normalize with the frozen Finding identity, and
    build a Baseline Proposal that preserves the original evidence verbatim. It
    NEVER auto-classifies findings as historical and NEVER writes a formal baseline.
    Returns ``(proposal, issues)``; a missing artifact / provenance is reported, not
    fabricated."""
    from .scheduler import schedule_checkers
    from .registry import default_registry
    from .artifact import new_run_id
    root = Path(config.project_root)
    run_id = run_id or new_run_id()
    technology = {
        k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                        else getattr(v, "enabled", False))}
        for k, v in config.technology.items()
    }
    outcomes = schedule_checkers(default_registry(), Path(scripts_dir), root, technology,
                                 mode="ci", timeout=timeout, only=only, run_id=run_id,
                                 project_id=config.project_id,
                                 adopted_domains=list(config.governance.adopted_domains))
    core = [o for o in outcomes if o.checker_id in CHECKER_IDS]
    commit, wt = _git_provenance(root)
    issues: List[str] = []
    if not commit:
        issues.append("BASELINE_SCAN_PROVENANCE_UNAVAILABLE")
    pfs: List[Any] = []
    versions, statuses, digests = {}, {}, {}
    for o in core:
        c = o.checker_id
        relpath = getattr(o, "artifact", None) or ARTIFACT_RELPATHS.get(c)
        art = _read_artifact(root, relpath) if relpath else None
        if art is None:
            issues.append(f"BASELINE_ARTIFACT_MISSING:{c}")
            continue
        digests[c] = _artifact_digest(thaw(art))
        versions[c] = art.get("version") or ""
        statuses[c] = _canonical_exec_status(art.get("execution_status") or "",
                                             getattr(o, "findings_count", 0) or 0)
        nr = normalize_artifact(c, thaw(art), project_id=config.project_id,
                                project_root=str(root), scan_id=run_id, source_commit=commit)
        for cf in nr.findings:
            pfs.append(P.proposal_finding_from_canonical(cf, source_artifact=relpath))
    aegis_dir = Path(__file__).resolve().parent.parent.parent
    proposal = P.build_proposal(
        project_id=config.project_id, baseline_id=baseline_id,
        source_run_id=run_id, scan_id=run_id, scan_timestamp=P._now_iso(),
        scan_scope="full", profiles=tuple(config.governance.applicable_profiles),
        module_coverage=tuple(m.module_id for m in config.modules),
        checker_versions=versions, checker_execution_status=statuses,
        artifact_digests=digests, config_digest=compute_config_digest(config),
        ruleset_digest=compute_ruleset_digest(config.governance.applicable_profiles,
                                              aegis_dir=str(aegis_dir)),
        source_commit=commit, working_tree_fingerprint=wt,
        findings=tuple(pfs), existing=existing)
    return proposal, issues