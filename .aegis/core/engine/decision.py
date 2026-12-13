"""Policy decisions for one change. The caller cannot lower the observed risk."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..models import ProjectConfig
from .approval import ApprovalRecord, ApprovalRequirement, validate_approval
from .approval_trust import (ApprovalLedger, LedgerError, TrustRoot,
                             load_approval_policy, load_trust_context)
from .risk import (RiskPolicyError, RiskTier, assess_risk, change_evidence_digest,
                   identify_change_risk, load_risk_policy, resolve_change_evidence)

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChangeAssessment:
    tier: str
    digest: str
    evidence: dict = field(repr=False)
    issues: tuple[str, ...]
    blocked: bool = False


def assess_change(config: ProjectConfig, trusted_pr: dict, *, proposed_tier: str,
                  manual_triggers: Optional[list[str]], changed_files: Optional[list[str]],
                  diff_text: str) -> ChangeAssessment:
    """Bind automatic grading and approval to the same Git and PR evidence."""
    evidence = resolve_change_evidence(config.project_root, changed_files, diff_text,
                                       trusted_pr=trusted_pr)
    digest = change_evidence_digest(evidence)
    identified = identify_change_risk(
        evidence["files"], evidence["diff"], config.modules,
        diff_parts=evidence["diff_parts"],
        verified_local_assertions=evidence.get("verified_local_assertions"))
    triggers = sorted(set(manual_triggers or ()) | set(identified["triggers"]))
    issues = [f"RISK_EVIDENCE:{entry}" for entry in identified["evidence"]]
    issues.append(f"RISK_EVIDENCE_PROVENANCE:{evidence['provenance']}")
    try:
        assessment = assess_risk(proposed_tier, triggers, load_risk_policy(),
                                 uncertain=evidence["uncertain"] or identified["uncertain"])
    except RiskPolicyError as exc:
        _LOG.error("Risk policy blocked assessment (%s)", exc.code)
        issues.append(f"RISK_POLICY_BLOCKED:{exc.code}")
        return ChangeAssessment(RiskTier.HIGH, digest, evidence, tuple(issues), blocked=True)
    issues.extend(f"RISK_FORCED:{trigger}" for trigger in assessment["forced_by"])
    return ChangeAssessment(assessment["effective_tier"], digest, evidence, tuple(issues))


@dataclass(frozen=True)
class ApprovalDecision:
    required: bool
    satisfied: bool
    issues: tuple[str, ...] = ()


def resolve_approval(project_root: Path, requirement: ApprovalRequirement,
                     approval: Optional[ApprovalRecord], principal: str,
                     change: ChangeAssessment) -> ApprovalDecision:
    """Verify and consume a single-use credential against the attested external ledger."""
    if not requirement.required:
        return ApprovalDecision(False, True)
    if change.blocked:
        return ApprovalDecision(True, False, ("APPROVAL_RISK_UNVERIFIED",))
    ctx = load_trust_context(project_root=project_root)
    ledger = ApprovalLedger(ctx.ledger_path, project_root)
    verdict = validate_approval(
        approval, requirement, principal, trust_root=TrustRoot(ctx.keys, ctx.provenance, ctx.ok, ctx.revoked),
        ledger=ledger, expected_change_digest=change.digest, policy=load_approval_policy())
    if not verdict["satisfied"]:
        return ApprovalDecision(True, False, tuple(verdict["issues"]))
    if approval is None or not ledger.available:
        return ApprovalDecision(True, False, ("APPROVAL_LEDGER_UNAVAILABLE",))
    try:
        ledger.consume(approval.approval_id, approval.nonce, requirement.action,
                       change.digest, approval.approver, time.time())
    except LedgerError as exc:
        _LOG.error("Approval ledger refused consumption (%s)", exc.code)
        return ApprovalDecision(True, False, ("APPROVAL_LEDGER_WRITE_FAILED",))
    return ApprovalDecision(True, True)
