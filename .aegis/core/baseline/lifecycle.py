"""Finding Lifecycle Compare Engine + RESOLVED guard (AEGIS P2-E.2, task §7/§8/§9).

Read-only comparison of a FORMAL BaselineSnapshot against a current scan's canonical
findings. It computes SCAN comparison states (NEW / EXISTING / MODIFIED / RESOLVED /
REOPENED) and NEVER modifies the formal baseline (task §9): a scan finding RESOLVED
is not the same as the baseline approving its deletion — that approval is P2-E.3.

Identity vs Lifecycle separation (constraint 1): matching is by stable finding_id
only. UNKNOWN / AMBIGUOUS identities are never auto-matched; different finding_ids
are never merged on similar filenames; MOVED only yields CANDIDATE_UNCONFIRMED
pairs (reusing identity.relocation_candidates — never an auto-merge, AD-3).

MODIFIED is driven ONLY by substantive semantic change (evidence_digest /
classification / severity). A line-number shift or unrelated code edit does not
change the semantic evidence digest (aev1 strips line prefixes), so it cannot alone
produce MODIFIED (task §7).

RESOLVED is the highest-priority invariant (task §8): it requires ALL eight guards
to hold for the finding's own checker/module/profile scope. Any incompleteness
yields NOT_COMPARABLE / UNKNOWN — never a fabricated RESOLVED.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Optional

from ..models import _freeze_container_fields, thaw
from ..finding.identity import relocation_candidates
from ..finding.model import (
    CanonicalFinding, IDENTITY_VERSION, QUALITY_EXACT, QUALITY_DERIVED,
)
from .freshness import COMPLETE_SUCCESS_STATUSES, FreshnessResult
from .model import (
    BaselineSnapshot, SnapshotFinding, ACCEPTANCE_READ_ONLY,
    SCAN_COMPLETE, SCAN_INCOMPLETE, SCAN_NOT_COMPARABLE,
    TRANSITION_NEW, TRANSITION_EXISTING, TRANSITION_MODIFIED, TRANSITION_RESOLVED,
    TRANSITION_REOPENED, TRANSITION_UNKNOWN, TRANSITION_NOT_COMPARABLE,
)

# A resolved-in-scan finding still needs formal approval before baseline deletion.
ACCEPTANCE_PENDING_APPROVAL = "PENDING_APPROVAL"
_RELIABLE_QUALITIES = (QUALITY_EXACT, QUALITY_DERIVED)


@dataclass(frozen=True)
class FindingTransition:
    finding_id: Optional[str]
    checker_id: str
    module_id: Optional[str]
    rule_id: Optional[str]
    finding_kind: Optional[str]
    transition: str
    scan_state: str
    baseline_acceptance_state: str
    reason: str
    changed_fields: tuple = ()
    evidence_before: Optional[str] = None
    evidence_after: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "finding_id": self.finding_id, "checker_id": self.checker_id,
            "module_id": self.module_id, "rule_id": self.rule_id,
            "finding_kind": self.finding_kind, "transition": self.transition,
            "scan_state": self.scan_state,
            "baseline_acceptance_state": self.baseline_acceptance_state,
            "reason": self.reason, "changed_fields": list(self.changed_fields),
            "evidence_before": self.evidence_before, "evidence_after": self.evidence_after,
        }


@dataclass(frozen=True)
class UnresolvedScope:
    checker_id: str
    module_id: Optional[str]
    profile: Optional[str]
    finding_id: Optional[str]
    reasons: tuple

    def to_dict(self) -> dict:
        return {"checker_id": self.checker_id, "module_id": self.module_id,
                "profile": self.profile, "finding_id": self.finding_id,
                "reasons": list(self.reasons)}


@dataclass(frozen=True)
class ComparisonResult:
    scan_state: str
    baseline_acceptance_state: str
    finding_transition: tuple             # tuple[FindingTransition, ...]
    unresolved_scope: tuple               # tuple[UnresolvedScope, ...]
    comparison_warnings: tuple
    moved_candidates: tuple
    counts: Any

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return {
            "scan_state": self.scan_state,
            "baseline_acceptance_state": self.baseline_acceptance_state,
            "finding_transition": [t.to_dict() for t in self.finding_transition],
            "unresolved_scope": [u.to_dict() for u in self.unresolved_scope],
            "comparison_warnings": list(self.comparison_warnings),
            "moved_candidates": thaw(self.moved_candidates),
            "counts": thaw(self.counts),
        }


def _prov_format_ok(value: Any) -> bool:
    """Loose provenance format check for continuity: a non-empty string. Legacy
    placeholder digests (e.g. 'cfg-A') stay comparable; a wrong type / blank value
    is a format error. (NEW-baseline creation uses the strict 64-hex check in
    core.baseline.provenance.seal_new_baseline — a different, stricter gate.)"""
    return isinstance(value, str) and bool(value.strip())


def _digest_continuity(hist: Any, cur: Any, changed_reason: str,
                       legacy_unverified_reason: str) -> tuple:
    """AD-09 per-dimension digest continuity. Returns blocker reasons (empty = ok).

    both absent -> Legacy Compatibility Path (NOT auto-success; all other guards
    still apply); one absent -> NOT_COMPARABLE; malformed -> PROVENANCE_INVALID;
    mismatch -> changed_reason. The legacy unverified reason name is retained
    alongside CURRENT_PROVENANCE_INCOMPLETE for backward compatibility."""
    if hist is None and cur is None:
        return ()                                   # Legacy Compatibility Path
    if hist is None:
        return ("HISTORICAL_PROVENANCE_INCOMPLETE",)
    if cur is None:
        return ("CURRENT_PROVENANCE_INCOMPLETE", legacy_unverified_reason)
    if not _prov_format_ok(hist) or not _prov_format_ok(cur):
        return ("PROVENANCE_INVALID",)
    if hist != cur:
        return (changed_reason,)
    return ()


def _resolved_guard(sf: SnapshotFinding, freshness: FreshnessResult, config: Any,
                    baseline: BaselineSnapshot, identity_incomplete: frozenset = frozenset(),
                    current_config_digest: Optional[str] = None,
                    current_ruleset_digest: Optional[str] = None,
                    current_artifact_digests: Any = None) -> tuple:
    """The conjunctive RESOLVED guards (task §8 + Batch A BL-01/BL-02 + P2-E.2.2
    BL-06/BL-07/BL-08 + AD-09). Returns
    (ok, reasons). ALL must hold; any failure blocks RESOLVED for this finding's
    own checker/module/profile scope. ``identity_incomplete`` is the set of
    checkers whose CURRENT normalization is not fully complete (BL-01): a checker
    that produced UNKNOWN / ERROR / COLLISION findings or INCOMPLETE provenance
    cannot prove a baseline finding absent — its scope is NOT_COMPARABLE."""
    reasons = []
    checker = sf.checker_id
    comp = freshness.checker_completeness.get(checker) or {}
    comp_reasons = set(comp.get("reasons", ()))
    exec_status = comp.get("execution_status")

    # 8. reliable historical identity (checked first: unreliable => UNKNOWN, not RESOLVED)
    identity_reliable = (sf.finding_id is not None
                         and sf.identity_quality in _RELIABLE_QUALITIES
                         and sf.identity_version == IDENTITY_VERSION)
    if not identity_reliable:
        reasons.append("IDENTITY_NOT_RELIABLE")
    # BL-01: the current scan's normalization for this checker must be fully
    # complete (no UNKNOWN/ERROR/COLLISION, provenance COMPLETE). Otherwise the
    # absent baseline finding might correspond to a non-stable current finding.
    if checker in identity_incomplete:
        reasons.append("CURRENT_NORMALIZATION_INCOMPLETE")
    # 1 + 2. checker executed successfully with a complete-success execution_status
    if "CHECKER_MISSING" in comp_reasons:
        reasons.append("CHECKER_MISSING")
    if exec_status not in COMPLETE_SUCCESS_STATUSES:
        reasons.append(f"EXECUTION_NOT_COMPLETE:{exec_status}")
    # 3. coverage_complete = true
    if "COVERAGE_INCOMPLETE" in comp_reasons:
        reasons.append("COVERAGE_INCOMPLETE")
    # 4. the finding's module was scanned (project-level findings need full coverage)
    if sf.module_id is not None and sf.module_id not in freshness.modules_covered:
        reasons.append("MODULE_NOT_SCANNED")
    # 5. the finding's profile was enabled and completed (BL-07: an empty current
    # profile coverage is incomplete — never interpreted as full coverage).
    if not freshness.profiles_covered:
        reasons.append("PROFILE_NOT_COVERED")
    elif sf.profile is not None and sf.profile not in freshness.profiles_covered:
        reasons.append("PROFILE_NOT_COVERED")
    # 6. ScanManifest consistent with the current scan (no cross-round / project mismatch)
    if freshness.status == SCAN_NOT_COMPARABLE or not freshness.provenance_complete:
        reasons.append("SCAN_MANIFEST_INCONSISTENT")
    # 7. artifact digest verified
    if "ARTIFACT_DIGEST_UNVERIFIED" in comp_reasons:
        reasons.append("ARTIFACT_DIGEST_UNVERIFIED")
    # --- BL-02: verify BOTH the historical (baseline) and current scan side for
    # every dimension. A mismatch / unverifiable continuity blocks RESOLVED. ---
    base_prov = baseline.scan_provenance
    base_md = baseline.metadata
    # (1) checker execution status — historical must also be complete-success.
    hist_exec = (base_prov.checker_execution_status or {}).get(checker)
    if checker not in (base_prov.checker_execution_status or {}):
        reasons.append("NEW_CHECKER_FIRST_ONBOARDING")
    elif hist_exec not in COMPLETE_SUCCESS_STATUSES:
        reasons.append(f"HISTORICAL_EXECUTION_NOT_COMPLETE:{hist_exec}")
    # (2) checker version — BL-06: BOTH historical and current must be known and
    # well-formed; never check only the historical version. A missing/None current
    # version => CURRENT_CHECKER_VERSION_UNKNOWN; wrong type / blank =>
    # CHECKER_VERSION_INVALID. Continuity still requires historical == current.
    hist_version = (base_prov.checker_versions or {}).get(checker)
    cur_version = comp.get("checker_version")
    if not hist_version or not isinstance(hist_version, str):
        reasons.append("HISTORICAL_CHECKER_VERSION_UNKNOWN")
    if cur_version is None:
        reasons.append("CURRENT_CHECKER_VERSION_UNKNOWN")
    elif not isinstance(cur_version, str) or not cur_version.strip():
        reasons.append("CHECKER_VERSION_INVALID")
    if (hist_version and isinstance(hist_version, str)
            and isinstance(cur_version, str) and cur_version.strip()
            and hist_version != cur_version):
        reasons.append("CHECKER_VERSION_CHANGED")
    # (3) module coverage — historical coverage must include the finding's module.
    if not base_prov.module_coverage:
        reasons.append("BASELINE_COVERAGE_UNKNOWN")
    elif sf.module_id is not None and sf.module_id not in base_prov.module_coverage:
        reasons.append("HISTORICAL_MODULE_NOT_COVERED")
    # (4) profile coverage — BL-07: historical profile coverage must be PROVABLE.
    # A missing / empty / wrong-type historical profile list is NEVER treated as
    # full coverage; the target profile must lie inside the historical range.
    hist_profiles = base_prov.profiles
    if (not isinstance(hist_profiles, (tuple, list)) or not hist_profiles
            or any(not isinstance(p, str) for p in hist_profiles)):
        reasons.append("BASELINE_PROFILE_COVERAGE_UNKNOWN")
    elif sf.profile is not None and sf.profile not in hist_profiles:
        reasons.append("HISTORICAL_PROFILE_NOT_COVERED")
    # (5/6/7) provenance digest continuity — BL-08 / AD-09, per dimension:
    #   both absent -> Legacy Compatibility Path (NOT auto-success; every other
    #                  guard still applies); one absent -> NOT_COMPARABLE;
    #   malformed -> PROVENANCE_INVALID; mismatch -> <DIM>_DIGEST_CHANGED.
    # A legacy baseline's missing digests are NEVER auto-computed or back-filled.
    reasons.extend(_digest_continuity(base_md.config_digest, current_config_digest,
                                      "CONFIG_DIGEST_CHANGED", "CONFIG_DIGEST_UNVERIFIED"))
    reasons.extend(_digest_continuity(base_md.ruleset_digest, current_ruleset_digest,
                                      "RULESET_DIGEST_CHANGED", "RULESET_DIGEST_UNVERIFIED"))
    base_ad = (base_prov.artifact_digests or {}).get(checker)
    cur_ad = (current_artifact_digests or {}).get(checker) if current_artifact_digests else None
    reasons.extend(_digest_continuity(base_ad, cur_ad, "ARTIFACT_DIGEST_CHANGED",
                                      "HISTORICAL_ARTIFACT_DIGEST_UNVERIFIED"))
    # (8) finding identity quality is guard #8 above (IDENTITY_NOT_RELIABLE).
    # Scan-scope change vs the project config (task §8 negative).
    if config is not None:
        current_modules = {m.module_id for m in config.modules}
        baseline_modules = set(base_prov.module_coverage)
        if current_modules != baseline_modules:
            reasons.append("SCAN_SCOPE_CHANGED")
    return (not reasons, tuple(reasons))


def _classify_current(cf: CanonicalFinding, baseline: BaselineSnapshot,
                      freshness: FreshnessResult) -> FindingTransition:
    fid = cf.identity.finding_id
    checker = cf.identity.checker_id
    module = cf.classification.module_id
    rule = cf.classification.rule_id
    kind = cf.classification.finding_kind
    scan_state = freshness.status
    if fid is None:
        return FindingTransition(
            finding_id=None, checker_id=checker, module_id=module, rule_id=rule,
            finding_kind=kind, transition=TRANSITION_UNKNOWN, scan_state=scan_state,
            baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
            reason=f"identity_quality={cf.identity.identity_quality}; no stable finding_id, "
                   f"never auto-matched (AD-7)")
    active = baseline.finding_by_id(fid)
    if active is not None:
        changed = []
        if cf.evidence.evidence_digest != active.evidence_digest:
            changed.append("evidence_digest")
        if cf.classification.classification != active.classification:
            changed.append("classification")
        if cf.classification.severity != active.severity:
            changed.append("severity")
        if changed:
            return FindingTransition(
                finding_id=fid, checker_id=checker, module_id=module, rule_id=rule,
                finding_kind=kind, transition=TRANSITION_MODIFIED, scan_state=scan_state,
                baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
                reason="substantive semantic change: " + ", ".join(changed),
                changed_fields=tuple(changed), evidence_before=active.evidence_digest,
                evidence_after=cf.evidence.evidence_digest)
        return FindingTransition(
            finding_id=fid, checker_id=checker, module_id=module, rule_id=rule,
            finding_kind=kind, transition=TRANSITION_EXISTING, scan_state=scan_state,
            baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
            reason="same finding_id; identity and semantic evidence stable")
    if baseline.history_by_id(fid) is not None:
        return FindingTransition(
            finding_id=fid, checker_id=checker, module_id=module, rule_id=rule,
            finding_kind=kind, transition=TRANSITION_REOPENED, scan_state=scan_state,
            baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
            reason="finding_id previously RESOLVED in finding_history; now present again")
    return FindingTransition(
        finding_id=fid, checker_id=checker, module_id=module, rule_id=rule,
        finding_kind=kind, transition=TRANSITION_NEW, scan_state=scan_state,
        baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
        reason="present in current scan; absent from formal baseline")


def _classify_baseline_only(sf: SnapshotFinding, current_ids: set, freshness: FreshnessResult,
                            config: Any, baseline: BaselineSnapshot,
                            identity_incomplete: frozenset = frozenset(),
                            current_config_digest: Optional[str] = None,
                            current_ruleset_digest: Optional[str] = None,
                            current_artifact_digests: Any = None) -> tuple:
    """Return (FindingTransition, Optional[UnresolvedScope]) for a baseline finding
    absent from the current reliable scan. RESOLVED only if all guards hold."""
    ok, reasons = _resolved_guard(sf, freshness, config, baseline, identity_incomplete,
                                  current_config_digest, current_ruleset_digest,
                                  current_artifact_digests)
    if ok:
        tr = FindingTransition(
            finding_id=sf.finding_id, checker_id=sf.checker_id, module_id=sf.module_id,
            rule_id=sf.rule_id, finding_kind=sf.finding_kind, transition=TRANSITION_RESOLVED,
            scan_state=SCAN_COMPLETE, baseline_acceptance_state=ACCEPTANCE_PENDING_APPROVAL,
            reason="absent from a complete, fresh, scope-matching scan; all 8 RESOLVED guards "
                   "hold. Formal baseline deletion still requires P2-E.3 approval.")
        return tr, None
    transition = TRANSITION_UNKNOWN if "IDENTITY_NOT_RELIABLE" in reasons else TRANSITION_NOT_COMPARABLE
    tr = FindingTransition(
        finding_id=sf.finding_id, checker_id=sf.checker_id, module_id=sf.module_id,
        rule_id=sf.rule_id, finding_kind=sf.finding_kind, transition=transition,
        scan_state=freshness.status, baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
        reason="RESOLVED guards not satisfied: " + ", ".join(reasons))
    scope = UnresolvedScope(checker_id=sf.checker_id, module_id=sf.module_id, profile=sf.profile,
                            finding_id=sf.finding_id, reasons=reasons)
    return tr, scope


def _moved_candidates(baseline: BaselineSnapshot, current: tuple) -> tuple:
    """Reuse the authoritative relocation algorithm (EQ-05). Baseline findings are
    projected into the minimal view it expects; candidates are CANDIDATE_UNCONFIRMED
    only — never merged, never rewriting an id (AD-3)."""
    before = [
        SimpleNamespace(
            relocation_fingerprint=sf.relocation_fingerprint,
            location=SimpleNamespace(file=sf.file),
            identity=SimpleNamespace(finding_id=sf.finding_id, checker_id=sf.checker_id,
                                     project_id=baseline.project_id),
        )
        for sf in baseline.findings if sf.relocation_fingerprint
    ]
    after = [cf for cf in current if cf.relocation_fingerprint]
    return relocation_candidates(before, after)


def _nonstable_transitions(current_normalization: Any, freshness: FreshnessResult) -> tuple:
    """BL-01: surface every non-stable current finding (UNKNOWN / COLLISION / ERROR)
    as an explicit UNKNOWN transition so it is NEVER silently discarded. These carry
    no stable finding_id and are never auto-matched (AD-7); they also mark their
    checker's normalization incomplete, blocking RESOLVED for that scope."""
    out = []
    for checker, nr in (current_normalization or {}).items():
        for rec in getattr(nr, "unknowns", ()) or ():
            out.append(FindingTransition(
                finding_id=None, checker_id=checker, module_id=None, rule_id=None,
                finding_kind=None, transition=TRANSITION_UNKNOWN, scan_state=freshness.status,
                baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
                reason=f"current normalization UNKNOWN (not silently dropped): "
                       f"{getattr(rec, 'reason', 'unrecognized finding')}"))
        for rec in getattr(nr, "collisions", ()) or ():
            out.append(FindingTransition(
                finding_id=None, checker_id=checker, module_id=None, rule_id=None,
                finding_kind=None, transition=TRANSITION_UNKNOWN, scan_state=freshness.status,
                baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
                reason=f"current normalization COLLISION (not silently dropped): "
                       f"{getattr(rec, 'collision_type', 'identity collision')}"))
        for rec in getattr(nr, "errors", ()) or ():
            out.append(FindingTransition(
                finding_id=None, checker_id=checker, module_id=None, rule_id=None,
                finding_kind=None, transition=TRANSITION_UNKNOWN, scan_state=freshness.status,
                baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
                reason=f"current normalization ERROR (not silently dropped): "
                       f"{getattr(rec, 'code', 'error')}"))
    return tuple(out)


def compare(baseline: BaselineSnapshot, current: tuple, *, freshness: FreshnessResult,
            config: Any = None, current_normalization: Any = None,
            current_config_digest: Optional[str] = None,
            current_ruleset_digest: Optional[str] = None,
            current_artifact_digests: Any = None) -> ComparisonResult:
    """Read-only lifecycle compare. ``current`` is a tuple of CanonicalFinding from
    the trusted scan bundle. The formal baseline is never mutated (task §9).

    BL-01: ``current_normalization`` (mapping checker_id -> NormalizationResult)
    carries the FULL normalization outcome — including UNKNOWN / ERROR / COLLISION
    findings and INCOMPLETE provenance — so non-stable findings are surfaced (never
    silently dropped) and a checker whose normalization is not fully complete cannot
    yield RESOLVED for its baseline findings."""
    current = tuple(current)
    transitions = []
    unresolved = []
    warnings = []

    identity_incomplete = frozenset(
        c for c, nr in (current_normalization or {}).items() if not nr.is_complete)

    current_ids = {cf.identity.finding_id for cf in current if cf.identity.finding_id is not None}
    for cf in current:
        transitions.append(_classify_current(cf, baseline, freshness))
    for sf in baseline.findings:
        if sf.finding_id is not None and sf.finding_id in current_ids:
            continue
        tr, scope = _classify_baseline_only(sf, current_ids, freshness, config, baseline,
                                            identity_incomplete, current_config_digest,
                                            current_ruleset_digest, current_artifact_digests)
        transitions.append(tr)
        if scope is not None:
            unresolved.append(scope)

    # BL-01: non-stable current findings are reported, not discarded.
    nonstable = _nonstable_transitions(current_normalization, freshness)
    transitions.extend(nonstable)
    if nonstable:
        warnings.append(f"{len(nonstable)} current non-stable finding(s) "
                        f"(UNKNOWN/COLLISION/ERROR) surfaced; their checker scope cannot RESOLVE")
    if identity_incomplete:
        warnings.append("current normalization incomplete for checker(s): "
                        f"{sorted(identity_incomplete)}; RESOLVED withheld for those scopes")

    moved = _moved_candidates(baseline, current)
    if freshness.status != SCAN_COMPLETE:
        warnings.append(f"scan_state={freshness.status}; lifecycle conclusions are partial "
                        f"and RESOLVED is blocked for incomplete scopes")
    unknown_count = sum(1 for cf in current if cf.identity.finding_id is None)
    if unknown_count:
        warnings.append(f"{unknown_count} current finding(s) have UNKNOWN/AMBIGUOUS identity; "
                        f"not auto-matched (AD-7)")
    if moved:
        warnings.append(f"{len(moved)} MOVED candidate(s) require human confirmation; "
                        f"never auto-merged (AD-3)")
    if any("BASELINE_COVERAGE_UNKNOWN" in u.reasons for u in unresolved):
        warnings.append("baseline historical coverage is unknown for some scopes; "
                        "RESOLVED withheld")

    counts = {}
    for tr in transitions:
        counts[tr.transition] = counts.get(tr.transition, 0) + 1
    transitions.sort(key=lambda t: (t.checker_id, str(t.finding_id), t.transition))
    return ComparisonResult(
        scan_state=freshness.status, baseline_acceptance_state=ACCEPTANCE_READ_ONLY,
        finding_transition=tuple(transitions), unresolved_scope=tuple(unresolved),
        comparison_warnings=tuple(warnings), moved_candidates=moved, counts=counts)