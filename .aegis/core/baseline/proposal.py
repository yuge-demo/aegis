"""Approval-gated Baseline lifecycle PROPOSE -> REVIEW -> APPROVE -> APPLY (WP-02 / P2-E.3).

This module is ADDITIVE on top of the read-only P2-E.2 baseline subsystem. It reuses
(and never rebuilds) the existing infrastructure:

  * io.compute_content_digest / finalize_snapshot / snapshot_to_yaml / load_baseline
  * provenance.seal_new_baseline (AD-09 strict new-baseline seal)
  * lifecycle.compare (read-only Compare Engine) — via core.engine.baseline_stage
  * engine.approval (ApprovalRecord / ApprovalRequirement / validate_approval) and
    engine.approval_trust (attested TrustRoot + protected ApprovalLedger, F1).

Hard invariants honoured here (task card WP-02 + assessment anchors):
  A. PROPOSE preserves the ORIGINAL scan evidence verbatim (raw + extensions) and
     never auto-classifies findings as historical; identity is the frozen afid1
     identity from core.finding (no re-derivation).
  B. REVIEW supports reject / adjust / regenerate; every adjustment leaves a record.
  C. APPROVE reuses the Approval Verifier; the credential binds project_id,
     baseline_id, proposal_digest, scope, approver and a time window. An AI
     principal can NEVER approve a baseline (fail-closed).
  D. APPLY only writes a formal baseline from a validly-approved proposal: atomic
     write, prior versions preserved (rollback chain), approval + source-artifact
     evidence recorded, duplicate apply prevented, failure never corrupts the
     existing baseline.
  E. COMPARE stays strictly read-only (zero writes to the formal baseline); the
     additive EXPANDED / UNCHANGED view is surfaced by baseline_stage, never by
     mutating the frozen TRANSITION_* constants.
  AD-2: init is the first-propose special case (still approval-gated for write).
  AD-7: legacy unstable identities are surfaced as UNKNOWN for human review, never
     silently dropped or auto-merged; legacy baselines are never auto-upgraded.

Frozen modules (core.finding/*, the four checkers, gate-check, project schema /
loader / models) are NOT modified. No git commit/push. YAML safety reuses
core.loader hardening (safe_load, python-tag / duplicate-key / recursive-alias
rejection, utf-8-sig BOM tolerance).
"""
from __future__ import annotations

import dataclasses
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .. import loader as loader_mod
from ..models import _freeze_container_fields, thaw
from ..finding.identity import canonical_json
from ..finding.model import (
    CanonicalFinding, IDENTITY_VERSION, QUALITY_EXACT, QUALITY_DERIVED,
    QUALITY_AMBIGUOUS, QUALITY_UNKNOWN, CHECKER_IDS,
)
from . import schema as bschema
from .model import (
    BASELINE_FORMAT, BASELINE_SCHEMA_VERSION, AEGIS_VERSION,
    BaselineMetadata, ScanProvenance, SnapshotFinding, FindingHistoryEntry,
    BaselineHistory, BaselineSnapshot, BaselineIssue, BaselineLoadResult,
    LOAD_OK, LOAD_MISSING, LOAD_LEGACY, _plain,
)
from .io import (
    compute_content_digest, finalize_snapshot, snapshot_to_yaml, load_baseline,
)
from .provenance import seal_new_baseline
from ..engine.approval import (
    ApprovalRecord, ApprovalRequirement, validate_approval,
    AI_PRINCIPAL, HUMAN_PRINCIPAL,
)
from ..engine.approval_trust import (
    TrustRoot, ApprovalLedger, ApprovalPolicy, LedgerError,
)
from ..engine.runtime_paths import runtime_dir, BACKUPS_ROOT, RUNS_ROOT

# --------------------------------------------------------------------------- #
# Proposal format identity + lifecycle states (additive; TRANSITION_* untouched).
# --------------------------------------------------------------------------- #
PROPOSAL_FORMAT = "aegis-baseline-proposal"
PROPOSAL_SCHEMA_VERSION = 1

STATE_PROPOSED = "PROPOSED"
STATE_REVIEWED = "REVIEWED"
STATE_APPROVED = "APPROVED"
STATE_APPLIED = "APPLIED"
STATE_REJECTED = "REJECTED"

# Formal-baseline governance states surfaced by the engine compare stage (card F).
BASELINE_NOT_INITIALIZED = "NOT_INITIALIZED"
BASELINE_UNAPPROVED_PENDING = "UNAPPROVED_PENDING"
BASELINE_FORMAL = "FORMAL"
BASELINE_CORRUPT_OR_MISMATCHED = "CORRUPT_OR_MISMATCHED"
BASELINE_LEGACY_REQUIRES_MIGRATION = "LEGACY_REQUIRES_MIGRATION"
BASELINE_DISABLED = "DISABLED"
BASELINE_PARTIAL_SCAN = "PARTIAL_SCAN"
BASELINE_NOT_COMPARABLE = "NOT_COMPARABLE"

# Additive compare VIEW labels (card E). The frozen engine keeps MODIFIED /
# EXISTING; this mapping surfaces EXPANDED / UNCHANGED without breaking either.
VIEW_EXPANDED = "EXPANDED"
VIEW_UNCHANGED = "UNCHANGED"

# The single action a baseline approval credential authorizes.
BASELINE_APPROVAL_ACTION = "baseline:apply"

PROPOSAL_LOAD_OK = "OK"
PROPOSAL_LOAD_MISSING = "MISSING"
PROPOSAL_LOAD_EMPTY = "EMPTY"
PROPOSAL_LOAD_CORRUPT = "CORRUPT"
PROPOSAL_LOAD_DIGEST_MISMATCH = "DIGEST_MISMATCH"
PROPOSAL_LOAD_PROJECT_MISMATCH = "PROJECT_MISMATCH"
PROPOSAL_LOAD_INVALID_STRUCTURE = "INVALID_STRUCTURE"

_RELIABLE_QUALITIES = (QUALITY_EXACT, QUALITY_DERIVED)
_SECURITY_HINTS = ("security", "sql_injection", "injection", "auth", "xss",
                   "secret", "credential", "vuln")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _issue(code: str, field_: str, message: str,
           category: str = bschema.STRUCTURE) -> BaselineIssue:
    return BaselineIssue(category=category, code=code, field=field_, message=message)


# --------------------------------------------------------------------------- #
# Proposal models (frozen + deep-immutable, mirror baseline.model conventions).
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProposalFinding:
    """One current-scan finding projected into a proposal, preserving the ORIGINAL
    evidence verbatim (raw / extensions) plus display anchors. No lifecycle /
    historical classification is stored here (card A: never auto-historical)."""
    finding_id: Optional[str]
    identity_version: str
    identity_quality: str
    checker_id: str
    rule_id: Optional[str]
    finding_kind: str
    module_id: Optional[str]
    file: Optional[str]
    line: Optional[int]
    symbol: Optional[str]
    method: Optional[str]
    sql_id: Optional[str]
    semantic_anchor: Any
    severity: Optional[str]
    classification: Optional[str]
    operation: Optional[str]
    target_entity: Optional[str]
    evidence_digest: Optional[str]
    evidence_status: str
    evidence: Any
    relocation_fingerprint: Optional[str]
    source_artifact: Optional[str]
    profile: Optional[str]
    raw: Any = field(default_factory=dict)
    extensions: Any = field(default_factory=dict)

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class ReviewAdjustment:
    """An auditable review action. Adjustments MUST leave a record (card B)."""
    action: str                     # reject | adjust | regenerate | review | mark
    actor: str
    timestamp: str
    reason: str = ""
    finding_id: Optional[str] = None
    field_name: Optional[str] = None
    old_value: Any = None
    new_value: Any = None

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class BaselineProposal:
    """A PROPOSED formal baseline, generated from a trusted real scan. The
    proposal_digest seals the reviewed content (findings + provenance + stats);
    state / review metadata / approval are NOT part of that digest so an approval
    binds exactly the reviewed change set (card C)."""
    project_id: str
    baseline_id: str
    source_run_id: str
    scan_id: Optional[str]
    scan_timestamp: Optional[str]
    scan_scope: Optional[str]
    profiles: tuple
    module_coverage: tuple
    checker_versions: Any
    checker_execution_status: Any
    artifact_digests: Any
    config_digest: Optional[str]
    ruleset_digest: Optional[str]
    source_commit: Optional[str]
    working_tree_fingerprint: Optional[str]
    findings: tuple                 # tuple[ProposalFinding, ...]
    statistics: Any
    created_at: str
    state: str = STATE_PROPOSED
    review_adjustments: tuple = ()  # tuple[ReviewAdjustment, ...]
    review_notes: Any = field(default_factory=dict)
    approval: Any = None            # ApprovalRecord.to_dict() once APPROVED
    applied_baseline_digest: Optional[str] = None
    updated_at: Optional[str] = None
    proposal_digest: Optional[str] = None

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def content_body(self) -> dict:
        """The immutable reviewed content the proposal_digest / approval bind."""
        return {
            "project_id": self.project_id,
            "baseline_id": self.baseline_id,
            "source_run_id": self.source_run_id,
            "scan_id": self.scan_id,
            "scan_timestamp": self.scan_timestamp,
            "scan_scope": self.scan_scope,
            "profiles": list(self.profiles),
            "module_coverage": list(self.module_coverage),
            "checker_versions": thaw(self.checker_versions),
            "checker_execution_status": thaw(self.checker_execution_status),
            "artifact_digests": thaw(self.artifact_digests),
            "config_digest": self.config_digest,
            "ruleset_digest": self.ruleset_digest,
            "source_commit": self.source_commit,
            "working_tree_fingerprint": self.working_tree_fingerprint,
            "findings": [f.to_dict() for f in self.findings],
            "statistics": thaw(self.statistics),
        }

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class ProposalLoadResult:
    status: str
    proposal: Optional[BaselineProposal]
    issues: tuple = ()

    @property
    def ok(self) -> bool:
        return self.status == PROPOSAL_LOAD_OK and self.proposal is not None and not self.issues

    def to_dict(self) -> dict:
        return {"status": self.status, "ok": self.ok,
                "proposal": self.proposal.to_dict() if self.proposal else None,
                "issues": [i.to_dict() for i in self.issues]}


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


# --------------------------------------------------------------------------- #
# PROPOSE — build a proposal from real, normalized scan findings.
# --------------------------------------------------------------------------- #
def proposal_finding_from_canonical(cf: CanonicalFinding, *,
                                    profile: Optional[str] = None,
                                    source_artifact: Optional[str] = None) -> ProposalFinding:
    """Project a canonical finding into a proposal finding, preserving the original
    raw evidence + extensions verbatim (lossless) and the afid1 identity unchanged."""
    lk = dict(cf.identity.logical_key) if cf.identity.logical_key is not None else {}
    return ProposalFinding(
        finding_id=cf.identity.finding_id,
        identity_version=cf.identity.identity_version,
        identity_quality=cf.identity.identity_quality,
        checker_id=cf.identity.checker_id,
        rule_id=cf.classification.rule_id,
        finding_kind=cf.classification.finding_kind,
        module_id=cf.classification.module_id,
        file=cf.location.file, line=cf.location.line, symbol=cf.location.symbol,
        method=cf.location.method, sql_id=cf.location.sql_id,
        semantic_anchor=lk.get("semantic_anchor") or {},
        severity=cf.classification.severity,
        classification=cf.classification.classification,
        operation=cf.classification.operation,
        target_entity=lk.get("target_entity"),
        evidence_digest=cf.evidence.evidence_digest,
        evidence_status=cf.evidence.evidence_status,
        evidence=cf.evidence.evidence,
        relocation_fingerprint=cf.relocation_fingerprint,
        source_artifact=source_artifact or cf.evidence.source_artifact,
        profile=profile,
        raw=cf.raw, extensions=cf.extensions,
    )


def _statistics(findings: Tuple[ProposalFinding, ...]) -> dict:
    by_checker: Dict[str, int] = {}
    by_severity: Dict[str, int] = {}
    by_quality: Dict[str, int] = {}
    unknown = 0
    for f in findings:
        by_checker[f.checker_id] = by_checker.get(f.checker_id, 0) + 1
        sev = f.severity or "UNSPECIFIED"
        by_severity[sev] = by_severity.get(sev, 0) + 1
        by_quality[f.identity_quality] = by_quality.get(f.identity_quality, 0) + 1
        if f.finding_id is None or f.identity_quality not in _RELIABLE_QUALITIES:
            unknown += 1
    return {
        "total": len(findings),
        "by_checker": dict(sorted(by_checker.items())),
        "by_severity": dict(sorted(by_severity.items())),
        "by_identity_quality": dict(sorted(by_quality.items())),
        "identity_uncertain_count": unknown,
    }


def review_categorize(proposal: BaselineProposal,
                      existing: Optional[BaselineSnapshot] = None) -> dict:
    """Human REVIEW viewing buckets (card B): all / high-risk / duplicate /
    uncertain / already-fixed / security-needs-separate-handling. Read-only."""
    def ref(f: ProposalFinding) -> dict:
        return {"finding_id": f.finding_id, "checker_id": f.checker_id,
                "rule_id": f.rule_id, "file": f.file, "severity": f.severity,
                "identity_quality": f.identity_quality}

    all_refs = [ref(f) for f in proposal.findings]
    high_risk, uncertain, security = [], [], []
    seen_ids: Dict[str, int] = {}
    seen_keys: Dict[str, int] = {}
    for f in proposal.findings:
        sev = (f.severity or "").upper()
        cls = (f.classification or "").upper()
        if sev in ("HIGH", "CRITICAL", "BLOCK") or cls in ("BLOCK", "CRITICAL"):
            high_risk.append(ref(f))
        if f.finding_id is None or f.identity_quality not in _RELIABLE_QUALITIES:
            uncertain.append(ref(f))
        blob = " ".join(str(x).lower() for x in
                        (f.checker_id, f.rule_id, f.finding_kind, f.classification))
        if any(h in blob for h in _SECURITY_HINTS):
            security.append(ref(f))
        if f.finding_id:
            seen_ids[f.finding_id] = seen_ids.get(f.finding_id, 0) + 1
        key = canonical_json({"c": f.checker_id, "r": f.rule_id, "file": f.file,
                              "a": thaw(f.semantic_anchor)})
        seen_keys[key] = seen_keys.get(key, 0) + 1
    duplicate = [ref(f) for f in proposal.findings
                 if (f.finding_id and seen_ids.get(f.finding_id, 0) > 1)]
    already_fixed: List[dict] = []
    if existing is not None:
        current_ids = {f.finding_id for f in proposal.findings if f.finding_id}
        for sf in existing.findings:
            if sf.finding_id and sf.finding_id not in current_ids:
                already_fixed.append({"finding_id": sf.finding_id,
                                      "checker_id": sf.checker_id, "file": sf.file,
                                      "note": "resolved-in-scan; needs approval before deletion"})
    return {
        "all": all_refs,
        "high_risk": high_risk,
        "duplicate": duplicate,
        "uncertain": uncertain,
        "already_fixed": already_fixed,
        "security_separate": security,
        "counts": {"all": len(all_refs), "high_risk": len(high_risk),
                   "duplicate": len(duplicate), "uncertain": len(uncertain),
                   "already_fixed": len(already_fixed),
                   "security_separate": len(security)},
    }


def build_proposal(*, project_id: str, baseline_id: str, source_run_id: str,
                   scan_id: Optional[str], scan_timestamp: Optional[str],
                   scan_scope: Optional[str], profiles: Any, module_coverage: Any,
                   checker_versions: Any, checker_execution_status: Any,
                   artifact_digests: Any, config_digest: Optional[str],
                   ruleset_digest: Optional[str], source_commit: Optional[str],
                   working_tree_fingerprint: Optional[str],
                   findings: Tuple[ProposalFinding, ...],
                   existing: Optional[BaselineSnapshot] = None) -> BaselineProposal:
    """Generate a PROPOSED baseline from real scan findings. Never marks findings
    historical; identity uncertainty is preserved (AD-7), not auto-merged."""
    findings = tuple(findings)
    stats = _statistics(findings)
    proposal = BaselineProposal(
        project_id=project_id, baseline_id=baseline_id, source_run_id=source_run_id,
        scan_id=scan_id, scan_timestamp=scan_timestamp, scan_scope=scan_scope,
        profiles=tuple(sorted(set(profiles or ()))),
        module_coverage=tuple(sorted(set(module_coverage or ()))),
        checker_versions=dict(checker_versions or {}),
        checker_execution_status=dict(checker_execution_status or {}),
        artifact_digests=dict(artifact_digests or {}),
        config_digest=config_digest, ruleset_digest=ruleset_digest,
        source_commit=source_commit, working_tree_fingerprint=working_tree_fingerprint,
        findings=findings, statistics=stats, created_at=_now_iso(),
        state=STATE_PROPOSED,
    )
    notes = review_categorize(proposal, existing)
    proposal = dataclasses.replace(proposal, review_notes=notes)
    return finalize_proposal(proposal)


def compute_proposal_digest(proposal: BaselineProposal) -> str:
    return compute_content_digest(proposal.content_body())


def finalize_proposal(proposal: BaselineProposal) -> BaselineProposal:
    return dataclasses.replace(proposal, proposal_digest=compute_proposal_digest(proposal))


# --------------------------------------------------------------------------- #
# Proposal YAML I/O — reuses core.loader hardening (single safe-YAML owner).
# --------------------------------------------------------------------------- #
def proposal_to_yaml(proposal: BaselineProposal) -> str:
    yaml = loader_mod.yaml
    sealed = finalize_proposal(proposal)
    out = {"format": PROPOSAL_FORMAT, "schema_version": PROPOSAL_SCHEMA_VERSION}
    out.update(sealed.to_dict())
    return yaml.safe_dump(out, sort_keys=False, allow_unicode=True)


def _proposal_finding_from_dict(d: dict) -> ProposalFinding:
    return ProposalFinding(
        finding_id=d.get("finding_id"), identity_version=d.get("identity_version", IDENTITY_VERSION),
        identity_quality=d.get("identity_quality", QUALITY_UNKNOWN),
        checker_id=d.get("checker_id", ""), rule_id=d.get("rule_id"),
        finding_kind=d.get("finding_kind", ""), module_id=d.get("module_id"),
        file=d.get("file"), line=d.get("line"), symbol=d.get("symbol"),
        method=d.get("method"), sql_id=d.get("sql_id"),
        semantic_anchor=d.get("semantic_anchor") or {}, severity=d.get("severity"),
        classification=d.get("classification"), operation=d.get("operation"),
        target_entity=d.get("target_entity"), evidence_digest=d.get("evidence_digest"),
        evidence_status=d.get("evidence_status", "UNKNOWN"), evidence=d.get("evidence"),
        relocation_fingerprint=d.get("relocation_fingerprint"),
        source_artifact=d.get("source_artifact"), profile=d.get("profile"),
        raw=d.get("raw") or {}, extensions=d.get("extensions") or {},
    )


def _adjustment_from_dict(d: dict) -> ReviewAdjustment:
    return ReviewAdjustment(
        action=d.get("action", ""), actor=d.get("actor", ""),
        timestamp=d.get("timestamp", ""), reason=d.get("reason", ""),
        finding_id=d.get("finding_id"), field_name=d.get("field_name"),
        old_value=d.get("old_value"), new_value=d.get("new_value"),
    )


def proposal_from_dict(raw: dict) -> BaselineProposal:
    findings = tuple(_proposal_finding_from_dict(f) for f in (raw.get("findings") or []))
    adjustments = tuple(_adjustment_from_dict(a) for a in (raw.get("review_adjustments") or []))
    return BaselineProposal(
        project_id=raw.get("project_id", ""), baseline_id=raw.get("baseline_id", ""),
        source_run_id=raw.get("source_run_id", ""), scan_id=raw.get("scan_id"),
        scan_timestamp=raw.get("scan_timestamp"), scan_scope=raw.get("scan_scope"),
        profiles=tuple(raw.get("profiles") or ()),
        module_coverage=tuple(raw.get("module_coverage") or ()),
        checker_versions=raw.get("checker_versions") or {},
        checker_execution_status=raw.get("checker_execution_status") or {},
        artifact_digests=raw.get("artifact_digests") or {},
        config_digest=raw.get("config_digest"), ruleset_digest=raw.get("ruleset_digest"),
        source_commit=raw.get("source_commit"),
        working_tree_fingerprint=raw.get("working_tree_fingerprint"),
        findings=findings, statistics=raw.get("statistics") or {},
        created_at=raw.get("created_at", ""), state=raw.get("state", STATE_PROPOSED),
        review_adjustments=adjustments, review_notes=raw.get("review_notes") or {},
        approval=raw.get("approval"), applied_baseline_digest=raw.get("applied_baseline_digest"),
        updated_at=raw.get("updated_at"), proposal_digest=raw.get("proposal_digest"),
    )


def load_proposal(path: Any, *, expected_project_id: Optional[str] = None,
                  project_root: Optional[str] = None) -> ProposalLoadResult:
    """Read + validate a proposal YAML. Read-only; distinct failure outcomes."""
    yaml = loader_mod.yaml
    if yaml is None:
        return ProposalLoadResult(PROPOSAL_LOAD_CORRUPT,
                                  None, (_issue("YAML_DEPENDENCY_MISSING", "$", "PyYAML required"),))
    p = Path(os.path.abspath(str(path)))
    if project_root is not None:
        root = Path(os.path.normpath(str(project_root)))
        if not Path(os.path.normpath(str(p))).is_relative_to(root):
            return ProposalLoadResult(PROPOSAL_LOAD_CORRUPT, None,
                                      (_issue("GOVERNANCE_PATH_ESCAPE", "proposal_path",
                                              "proposal escapes project root", bschema.PATH),))
    if not p.is_file():
        return ProposalLoadResult(PROPOSAL_LOAD_MISSING, None,
                                  (_issue("PROPOSAL_NOT_FOUND", "$", f"not found: {p}", "ENVIRONMENT"),))
    try:
        text = p.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return ProposalLoadResult(PROPOSAL_LOAD_CORRUPT, None,
                                  (_issue("PROPOSAL_READ_ERROR", "$", str(exc), "ENVIRONMENT"),))
    if text.strip() == "":
        return ProposalLoadResult(PROPOSAL_LOAD_EMPTY, None,
                                  (_issue("PROPOSAL_EMPTY", "$", "empty proposal"),))
    try:
        loader_mod._check_recursive_aliases(text)
        loader_mod._check_duplicate_keys(text)
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return ProposalLoadResult(PROPOSAL_LOAD_CORRUPT, None,
                                  (_issue("PROPOSAL_PARSE_ERROR", "$", str(exc)),))
    if not isinstance(raw, dict):
        return ProposalLoadResult(PROPOSAL_LOAD_INVALID_STRUCTURE, None,
                                  (_issue("NOT_A_MAPPING", "$", "proposal must be a mapping"),))
    if raw.get("format") != PROPOSAL_FORMAT:
        return ProposalLoadResult(PROPOSAL_LOAD_INVALID_STRUCTURE, None,
                                  (_issue("PROPOSAL_FORMAT_INVALID", "format", "not a baseline proposal"),))
    try:
        proposal = proposal_from_dict(raw)
    except (TypeError, ValueError, KeyError) as exc:
        return ProposalLoadResult(PROPOSAL_LOAD_INVALID_STRUCTURE, None,
                                  (_issue("PROPOSAL_STRUCTURE_INVALID", "$", str(exc)),))
    if expected_project_id and proposal.project_id != expected_project_id:
        return ProposalLoadResult(PROPOSAL_LOAD_PROJECT_MISMATCH, None,
                                  (_issue("PROPOSAL_PROJECT_MISMATCH", "project_id",
                                          f"{proposal.project_id} != {expected_project_id}"),))
    stored = proposal.proposal_digest
    recomputed = compute_proposal_digest(proposal)
    if not stored or stored != recomputed:
        return ProposalLoadResult(PROPOSAL_LOAD_DIGEST_MISMATCH, proposal,
                                  (_issue("PROPOSAL_DIGEST_MISMATCH", "proposal_digest",
                                          "proposal content digest does not match its seal"),))
    return ProposalLoadResult(PROPOSAL_LOAD_OK, proposal, ())


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomic write: temp file in the same dir + fsync + os.replace. A failure
    leaves any existing file at ``path`` untouched (card D: no corruption)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-prop-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


def save_proposal(proposal: BaselineProposal, path: Any) -> BaselineProposal:
    sealed = finalize_proposal(proposal)
    _atomic_write_text(Path(path), proposal_to_yaml(sealed))
    return sealed


# --------------------------------------------------------------------------- #
# REVIEW — reject / adjust / regenerate / submit, each leaving a record (card B).
# --------------------------------------------------------------------------- #
def submit_review(proposal: BaselineProposal, *, actor: str,
                  reason: str = "") -> BaselineProposal:
    if proposal.state not in (STATE_PROPOSED, STATE_REVIEWED):
        raise ValueError(f"cannot submit review from state {proposal.state}")
    adj = ReviewAdjustment(action="review", actor=actor, timestamp=_now_iso(), reason=reason)
    return finalize_proposal(dataclasses.replace(
        proposal, state=STATE_REVIEWED,
        review_adjustments=proposal.review_adjustments + (adj,), updated_at=_now_iso()))


def reject_proposal(proposal: BaselineProposal, *, actor: str,
                    reason: str = "") -> BaselineProposal:
    adj = ReviewAdjustment(action="reject", actor=actor, timestamp=_now_iso(), reason=reason)
    return finalize_proposal(dataclasses.replace(
        proposal, state=STATE_REJECTED, approval=None,
        review_adjustments=proposal.review_adjustments + (adj,), updated_at=_now_iso()))


_ADJUSTABLE_FIELDS = {"severity", "classification", "module_id", "file", "rule_id",
                      "finding_kind", "operation", "profile"}


def adjust_proposal(proposal: BaselineProposal, *, actor: str,
                    adjustments: List[dict]) -> BaselineProposal:
    """Apply content adjustments to proposal findings, leaving an auditable record.
    A content change re-seals the digest (invalidating any prior approval) and
    returns the proposal to PROPOSED so it must be re-reviewed / re-approved."""
    if proposal.state in (STATE_APPLIED, STATE_REJECTED):
        raise ValueError(f"cannot adjust from state {proposal.state}")
    by_id = {f.finding_id: i for i, f in enumerate(proposal.findings) if f.finding_id}
    findings = list(proposal.findings)
    records: List[ReviewAdjustment] = []
    for a in adjustments:
        fid = a.get("finding_id")
        fname = a.get("field")
        if fname not in _ADJUSTABLE_FIELDS:
            raise ValueError(f"field not adjustable: {fname}")
        if fid not in by_id:
            raise ValueError(f"finding_id not in proposal: {fid}")
        idx = by_id[fid]
        old = findings[idx]
        new_val = a.get("value")
        records.append(ReviewAdjustment(
            action="adjust", actor=actor, timestamp=_now_iso(),
            reason=a.get("reason", ""), finding_id=fid, field_name=fname,
            old_value=getattr(old, fname), new_value=new_val))
        findings[idx] = dataclasses.replace(old, **{fname: new_val})
    new = dataclasses.replace(
        proposal, findings=tuple(findings), state=STATE_PROPOSED, approval=None,
        review_adjustments=proposal.review_adjustments + tuple(records),
        updated_at=_now_iso())
    new = dataclasses.replace(new, statistics=_statistics(new.findings))
    new = dataclasses.replace(new, review_notes=review_categorize(new))
    return finalize_proposal(new)


# --------------------------------------------------------------------------- #
# APPROVE — reuse the Approval Verifier; AI can never approve (card C).
# --------------------------------------------------------------------------- #
def baseline_requirement(proposal: BaselineProposal) -> ApprovalRequirement:
    return ApprovalRequirement(
        tier="HIGH", action=BASELINE_APPROVAL_ACTION,
        scope=f"baseline:{proposal.baseline_id}",
        project_id=proposal.project_id, task_id=proposal.baseline_id, bind=True)


def approve_proposal(proposal: BaselineProposal, *, approval: ApprovalRecord,
                     acting_principal: str, trust_root: Optional[TrustRoot],
                     ledger: Optional[ApprovalLedger],
                     policy: Optional[ApprovalPolicy] = None,
                     now: Optional[float] = None) -> Tuple[BaselineProposal, tuple]:
    """Validate a trusted HUMAN approval bound to this proposal. Returns
    (updated_proposal, issues). On any issue the proposal is unchanged (fail-closed).
    An AI acting principal is rejected outright — APPROVE is a human act."""
    if proposal.state not in (STATE_PROPOSED, STATE_REVIEWED):
        return proposal, (f"BASELINE_PROPOSAL_STATE_INVALID:{proposal.state}",)
    if acting_principal == AI_PRINCIPAL:
        return proposal, ("BASELINE_AI_APPROVE_FORBIDDEN",)
    if approval is None:
        return proposal, ("APPROVAL_MISSING",)
    if approval.approver_principal == AI_PRINCIPAL or approval.approver == AI_PRINCIPAL:
        return proposal, ("AI_CANNOT_APPROVE_BASELINE",)
    req = baseline_requirement(proposal)
    res = validate_approval(approval, req, acting_principal, now=now,
                            trust_root=trust_root, ledger=ledger,
                            expected_change_digest=proposal.proposal_digest or "",
                            policy=policy)
    if not res["satisfied"]:
        return proposal, tuple(res["issues"])
    adj = ReviewAdjustment(action="approve", actor=approval.approver, timestamp=_now_iso(),
                           reason=approval.reason)
    updated = finalize_proposal(dataclasses.replace(
        proposal, state=STATE_APPROVED, approval=approval.to_dict(),
        review_adjustments=proposal.review_adjustments + (adj,), updated_at=_now_iso()))
    return updated, ()


# --------------------------------------------------------------------------- #
# APPLY — atomic, version-preserving, approval-gated formal write (card D).
# --------------------------------------------------------------------------- #
def _snapshot_finding_from_proposal(pf: ProposalFinding, *, first_seen: Optional[str],
                                    last_seen: Optional[str]) -> SnapshotFinding:
    return SnapshotFinding(
        finding_id=pf.finding_id, identity_version=pf.identity_version,
        identity_quality=pf.identity_quality, checker_id=pf.checker_id,
        rule_id=pf.rule_id, finding_kind=pf.finding_kind, module_id=pf.module_id,
        file=pf.file, semantic_anchor=pf.semantic_anchor, severity=pf.severity,
        classification=pf.classification, first_seen=first_seen, last_seen=last_seen,
        evidence_digest=pf.evidence_digest, evidence_status=pf.evidence_status,
        target_entity=pf.target_entity, operation=pf.operation, profile=pf.profile,
        relocation_fingerprint=pf.relocation_fingerprint,
    )


def _history_entry_from_snapshot(sf: SnapshotFinding, *, resolved_at: str,
                                 resolved_revision: int) -> FindingHistoryEntry:
    return FindingHistoryEntry(
        finding_id=sf.finding_id or "", identity_version=sf.identity_version,
        identity_quality=sf.identity_quality, checker_id=sf.checker_id,
        rule_id=sf.rule_id, finding_kind=sf.finding_kind, module_id=sf.module_id,
        file=sf.file, semantic_anchor=sf.semantic_anchor, severity=sf.severity,
        classification=sf.classification, evidence_digest=sf.evidence_digest,
        evidence_status=sf.evidence_status, first_seen=sf.first_seen,
        last_seen=sf.last_seen, resolved_at=resolved_at,
        resolved_revision=resolved_revision, profile=sf.profile,
        relocation_fingerprint=sf.relocation_fingerprint,
    )


def _version_dir(project_root: Any, project_id: str, baseline_id: str) -> Path:
    return runtime_dir(project_root, f"{BACKUPS_ROOT}/baseline/{project_id}/{baseline_id}")


def list_baseline_versions(project_root: Any, project_id: str, baseline_id: str) -> List[Path]:
    d = _version_dir(project_root, project_id, baseline_id)
    if not d.is_dir():
        return []
    return sorted(d.glob("rev-*.yaml"))


def apply_proposal(proposal: BaselineProposal, *, baseline_path: Any,
                   project_root: Any, acting_principal: str = AI_PRINCIPAL,
                   trust_root: Optional[TrustRoot] = None,
                   ledger: Optional[ApprovalLedger] = None,
                   policy: Optional[ApprovalPolicy] = None,
                   project_name: str = "",
                   now: Optional[float] = None) -> ApplyResult:
    """Write the formal baseline from a validly-approved proposal. Atomic; prior
    versions preserved; approval + source-artifact evidence recorded; duplicate
    apply prevented; any failure leaves the existing baseline intact."""
    bp = Path(os.path.abspath(str(baseline_path)))
    root = Path(os.path.abspath(str(project_root)))
    if proposal.applied_baseline_digest:
        return ApplyResult(False, ("BASELINE_ALREADY_APPLIED",))
    if proposal.state != STATE_APPROVED:
        return ApplyResult(False, (f"BASELINE_NOT_APPROVED:{proposal.state}",))
    if not proposal.approval:
        return ApplyResult(False, ("BASELINE_APPROVAL_EVIDENCE_MISSING",))
    record = ApprovalRecord.from_dict(proposal.approval)
    req = baseline_requirement(proposal)
    res = validate_approval(record, req, acting_principal, now=now,
                            trust_root=trust_root, ledger=ledger,
                            expected_change_digest=proposal.proposal_digest or "",
                            policy=policy)
    if not res["satisfied"]:
        return ApplyResult(False, tuple(res["issues"]))
    if ledger is not None and ledger.available and ledger.is_consumed(record.approval_id, record.nonce):
        return ApplyResult(False, ("BASELINE_ALREADY_APPLIED", "APPROVAL_ALREADY_CONSUMED"))

    # Existing baseline: only MISSING (new) or OK (update) may be applied over.
    # Legacy / corrupt baselines are never auto-overwritten (AD-7 / card D).
    existing = load_baseline(bp, expected_project_id=proposal.project_id, project_root=str(root))
    if existing.status not in (LOAD_MISSING, LOAD_OK):
        return ApplyResult(False, (f"BASELINE_EXISTING_{existing.status}",))

    now_iso = _now_iso()
    old = existing.snapshot
    if old is not None:
        revision = old.metadata.baseline_revision + 1
        parent_digest = old.content_digest
        old_by_id = {f.finding_id: f for f in old.findings if f.finding_id}
        new_ids = {f.finding_id for f in proposal.findings if f.finding_id}
        history_entries = list(old.finding_history)
        for sf in old.findings:
            if sf.finding_id and sf.finding_id not in new_ids:
                history_entries.append(_history_entry_from_snapshot(
                    sf, resolved_at=now_iso, resolved_revision=revision))
        snap_findings = []
        for pf in proposal.findings:
            prior = old_by_id.get(pf.finding_id) if pf.finding_id else None
            first_seen = prior.first_seen if prior else proposal.scan_timestamp
            snap_findings.append(_snapshot_finding_from_proposal(
                pf, first_seen=first_seen or proposal.scan_timestamp,
                last_seen=proposal.scan_timestamp))
    else:
        revision = 1
        parent_digest = None
        history_entries = []
        snap_findings = [_snapshot_finding_from_proposal(
            pf, first_seen=proposal.scan_timestamp, last_seen=proposal.scan_timestamp)
            for pf in proposal.findings]

    metadata = BaselineMetadata(
        format=BASELINE_FORMAT, schema_version=BASELINE_SCHEMA_VERSION,
        project_id=proposal.project_id, project_name=project_name or proposal.project_id,
        baseline_id=proposal.baseline_id, baseline_revision=revision,
        created_at=now_iso, source_commit=proposal.source_commit,
        config_digest=proposal.config_digest, ruleset_digest=proposal.ruleset_digest,
        aegis_version=AEGIS_VERSION)
    provenance = ScanProvenance(
        scan_id=proposal.scan_id, scan_timestamp=proposal.scan_timestamp,
        source_commit=proposal.source_commit,
        working_tree_fingerprint=proposal.working_tree_fingerprint,
        checker_versions=dict(proposal.checker_versions or {}),
        checker_execution_status=dict(proposal.checker_execution_status or {}),
        scan_scope=proposal.scan_scope, profiles=tuple(proposal.profiles),
        module_coverage=tuple(proposal.module_coverage),
        artifact_digests=dict(proposal.artifact_digests or {}))
    history = BaselineHistory(
        baseline_revision=revision, parent_digest=parent_digest,
        approved_at=record.approved_at, approved_by=record.approver,
        approval_reason=record.reason,
        change_summary=f"apply proposal {proposal.proposal_digest}")
    snapshot = BaselineSnapshot(
        metadata=metadata, scan_provenance=provenance,
        findings=tuple(snap_findings), finding_history=tuple(history_entries),
        history=history)
    sealed, seal_issues = seal_new_baseline(
        snapshot, config_digest=proposal.config_digest,
        ruleset_digest=proposal.ruleset_digest,
        artifact_digests=dict(proposal.artifact_digests or {}))
    if seal_issues or sealed is None:
        return ApplyResult(False, tuple(seal_issues) or ("BASELINE_SEAL_FAILED",))

    # Single-use consumption BEFORE the write: a failed/interrupted write burns the
    # credential (fail-closed) but never corrupts the existing baseline.
    if ledger is not None and ledger.available:
        try:
            ledger.consume(record.approval_id, record.nonce, BASELINE_APPROVAL_ACTION,
                           proposal.proposal_digest or "", record.approver,
                           now if now is not None else time.time())
        except LedgerError as exc:
            return ApplyResult(False, (f"APPROVAL_LEDGER_WRITE_FAILED:{exc.code}",))

    # Preserve the prior version (rollback chain) BEFORE the atomic replace.
    backup_path = None
    if bp.is_file():
        vdir = _version_dir(root, proposal.project_id, proposal.baseline_id)
        vdir.mkdir(parents=True, exist_ok=True)
        old_rev = old.metadata.baseline_revision if old else 0
        backup_path = vdir / f"rev-{old_rev}.yaml"
        if not backup_path.exists():
            _atomic_write_text(backup_path, bp.read_text(encoding="utf-8-sig"))

    try:
        _atomic_write_text(bp, snapshot_to_yaml(sealed))
    except OSError as exc:
        return ApplyResult(False, (f"BASELINE_WRITE_FAILED:{exc}",),
                           baseline_path=str(bp))

    # Record approval + source-artifact evidence (runtime state, preserved).
    evidence_path = None
    try:
        edir = runtime_dir(root, f"{RUNS_ROOT}/baseline-apply")
        edir.mkdir(parents=True, exist_ok=True)
        evidence_path = edir / f"{proposal.baseline_id}-rev{revision}.yaml"
        ev = {
            "baseline_id": proposal.baseline_id, "baseline_revision": revision,
            "project_id": proposal.project_id, "proposal_digest": proposal.proposal_digest,
            "baseline_digest": sealed.content_digest, "parent_digest": parent_digest,
            "applied_at": now_iso, "approval": record.to_dict(),
            "source_artifact_digests": dict(proposal.artifact_digests or {}),
            "source_run_id": proposal.source_run_id, "scan_id": proposal.scan_id,
        }
        _atomic_write_text(evidence_path, loader_mod.yaml.safe_dump(
            ev, sort_keys=False, allow_unicode=True))
    except OSError:
        evidence_path = None  # evidence write is best-effort; baseline is already sealed

    return ApplyResult(
        True, (), baseline_revision=revision, baseline_digest=sealed.content_digest,
        parent_digest=parent_digest,
        backup_path=str(backup_path) if backup_path else None,
        evidence_path=str(evidence_path) if evidence_path else None,
        baseline_path=str(bp))


def mark_applied(proposal: BaselineProposal, result: ApplyResult) -> BaselineProposal:
    if not result.ok:
        return proposal
    adj = ReviewAdjustment(action="apply", actor="system", timestamp=_now_iso(),
                           reason=f"revision {result.baseline_revision}")
    return finalize_proposal(dataclasses.replace(
        proposal, state=STATE_APPLIED, applied_baseline_digest=result.baseline_digest,
        review_adjustments=proposal.review_adjustments + (adj,), updated_at=_now_iso()))


# --------------------------------------------------------------------------- #
# Rollback — restore a preserved prior version as a NEW revision (anchor 2).
# --------------------------------------------------------------------------- #
def proposal_from_snapshot(snapshot: BaselineSnapshot, *, baseline_id: str,
                           source_run_id: str) -> BaselineProposal:
    """Re-propose an existing formal snapshot (used for rollback). Identity and
    semantic evidence are preserved verbatim from the approved historical record."""
    findings = tuple(ProposalFinding(
        finding_id=sf.finding_id, identity_version=sf.identity_version,
        identity_quality=sf.identity_quality, checker_id=sf.checker_id,
        rule_id=sf.rule_id, finding_kind=sf.finding_kind, module_id=sf.module_id,
        file=sf.file, line=None, symbol=None, method=None, sql_id=None,
        semantic_anchor=sf.semantic_anchor, severity=sf.severity,
        classification=sf.classification, operation=sf.operation,
        target_entity=sf.target_entity, evidence_digest=sf.evidence_digest,
        evidence_status=sf.evidence_status, evidence={},
        relocation_fingerprint=sf.relocation_fingerprint,
        source_artifact=None, profile=sf.profile, raw={}, extensions={},
    ) for sf in snapshot.findings)
    prov = snapshot.scan_provenance
    return build_proposal(
        project_id=snapshot.project_id, baseline_id=baseline_id,
        source_run_id=source_run_id, scan_id=prov.scan_id,
        scan_timestamp=prov.scan_timestamp, scan_scope=prov.scan_scope,
        profiles=prov.profiles, module_coverage=prov.module_coverage,
        checker_versions=prov.checker_versions,
        checker_execution_status=prov.checker_execution_status,
        artifact_digests=prov.artifact_digests,
        config_digest=snapshot.metadata.config_digest,
        ruleset_digest=snapshot.metadata.ruleset_digest,
        source_commit=prov.source_commit,
        working_tree_fingerprint=prov.working_tree_fingerprint,
        findings=findings)


def rollback_baseline(project_root: Any, baseline_path: Any, *, project_id: str,
                      baseline_id: str, target_revision: int,
                      approval: ApprovalRecord, acting_principal: str,
                      trust_root: Optional[TrustRoot], ledger: Optional[ApprovalLedger],
                      policy: Optional[ApprovalPolicy] = None,
                      project_name: str = "", now: Optional[float] = None) -> ApplyResult:
    """Restore a preserved prior version as a new revision, approval-gated. The
    current version is itself preserved before the restore (no history deleted)."""
    vdir = _version_dir(project_root, project_id, baseline_id)
    target = vdir / f"rev-{target_revision}.yaml"
    if not target.is_file():
        return ApplyResult(False, (f"BASELINE_VERSION_NOT_FOUND:{target_revision}",))
    loaded = load_baseline(target, expected_project_id=project_id, project_root=str(project_root))
    if not loaded.ok or loaded.snapshot is None:
        return ApplyResult(False, (f"BASELINE_VERSION_{loaded.status}",))
    proposal = proposal_from_snapshot(loaded.snapshot, baseline_id=baseline_id,
                                      source_run_id=f"rollback-{target_revision}")
    approved, issues = approve_proposal(
        proposal, approval=approval, acting_principal=acting_principal,
        trust_root=trust_root, ledger=ledger, policy=policy, now=now)
    if issues:
        return ApplyResult(False, issues)
    return apply_proposal(approved, baseline_path=baseline_path, project_root=project_root,
                          acting_principal=acting_principal, trust_root=trust_root,
                          ledger=ledger, policy=policy, project_name=project_name, now=now)


# --------------------------------------------------------------------------- #
# Legacy migration REVIEW (AD-7 / §11): never auto-upgrade; surface UNKNOWN.
# --------------------------------------------------------------------------- #
def legacy_migration_review(legacy_raw: Any) -> dict:
    """Produce a human REVIEW list for a legacy 0.3.0-draft baseline. Old unstable
    identities (legacy arch_edge_id) are marked UNKNOWN — never silently dropped
    or auto-merged. This performs NO write and NO auto-upgrade."""
    items: List[dict] = []
    sections = {}
    if isinstance(legacy_raw, dict):
        sections = legacy_raw.get("sections") or legacy_raw.get("data") or {}
    if isinstance(sections, dict):
        for name, body in sections.items():
            entries = body if isinstance(body, list) else (
                body.get("findings") if isinstance(body, dict) else None)
            if not isinstance(entries, list):
                continue
            for e in entries:
                if not isinstance(e, dict):
                    continue
                legacy_id = e.get("arch_edge_id") or e.get("id") or e.get("edge_id")
                items.append({
                    "legacy_id": legacy_id,
                    "section": name,
                    "file": e.get("file") or e.get("path"),
                    "identity_quality": QUALITY_UNKNOWN,
                    "transition": "UNKNOWN",
                    "review": "human-review-required",
                    "reason": "legacy unstable identity (arch_edge_id); not auto-matched (AD-7)",
                    "raw": e,
                })
    return {
        "status": "LEGACY_REQUIRES_MIGRATION",
        "auto_upgraded": False,
        "items": items,
        "unknown_count": len(items),
        "note": "legacy baseline is never auto-upgraded; every unstable identity is "
                "surfaced as UNKNOWN for human review (AD-7)",
    }


# --------------------------------------------------------------------------- #
# Additive compare VIEW mapping (card E) — frozen TRANSITION_* are untouched.
# --------------------------------------------------------------------------- #
def transition_view(transition: str) -> str:
    """Map the frozen engine transitions to the card's additive view labels:
    MODIFIED -> EXPANDED, EXISTING -> UNCHANGED; all others surface verbatim."""
    from .model import TRANSITION_MODIFIED, TRANSITION_EXISTING
    if transition == TRANSITION_MODIFIED:
        return VIEW_EXPANDED
    if transition == TRANSITION_EXISTING:
        return VIEW_UNCHANGED
    return transition


def comparison_view(comparison: Any) -> dict:
    """Project a ComparisonResult into the additive view (NEW / EXISTING / EXPANDED /
    RESOLVED / UNCHANGED / REOPENED / UNKNOWN / NOT_COMPARABLE) + view counts.
    Read-only; never mutates the comparison or the formal baseline."""
    transitions = [t.to_dict() for t in comparison.finding_transition]
    view_counts: Dict[str, int] = {}
    for t in transitions:
        v = transition_view(t["transition"])
        t["view"] = v
        view_counts[v] = view_counts.get(v, 0) + 1
    return {
        "scan_state": comparison.scan_state,
        "baseline_acceptance_state": comparison.baseline_acceptance_state,
        "transitions": transitions,
        "view_counts": dict(sorted(view_counts.items())),
        "unresolved_scope": [u.to_dict() for u in comparison.unresolved_scope],
        "comparison_warnings": list(comparison.comparison_warnings),
        "moved_candidates": thaw(comparison.moved_candidates),
        "counts": thaw(comparison.counts),
    }