"""Unified approval interface (WP-G / WP-H §10).

HIGH and CRITICAL actions require an explicit human approval record before
execution. An AI principal cannot approve its own high-risk exception
(master-exec §WP-G: "AI 不得自行批准自己的高风险例外"). An exception/approval
must carry applicant, owner, scope, reason, risk, compensation, approver and a
review condition — a bare "approved: true" is never sufficient.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from .risk import RiskTier

AI_PRINCIPAL = "AI"
HUMAN_PRINCIPAL = "HUMAN"

REQUIRED_FIELDS = (
    "applicant", "owner", "scope", "reason", "risk",
    "compensation", "approver", "review_condition",
)


@dataclass(frozen=True)
class ApprovalRequirement:
    tier: str
    action: str
    scope: str = ""

    @property
    def required(self) -> bool:
        return self.tier in (RiskTier.HIGH, RiskTier.CRITICAL)


@dataclass(frozen=True)
class ApprovalRecord:
    applicant: str
    owner: str
    scope: str
    reason: str
    risk: str
    compensation: str
    approver: str
    review_condition: str
    approver_principal: str = HUMAN_PRINCIPAL
    approved_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "applicant": self.applicant, "owner": self.owner, "scope": self.scope,
            "reason": self.reason, "risk": self.risk, "compensation": self.compensation,
            "approver": self.approver, "review_condition": self.review_condition,
            "approver_principal": self.approver_principal, "approved_at": self.approved_at,
        }


def approval_required(tier: str) -> bool:
    return tier in (RiskTier.HIGH, RiskTier.CRITICAL)


def validate_approval(record: Optional[ApprovalRecord],
                      requirement: ApprovalRequirement,
                      acting_principal: str = AI_PRINCIPAL) -> Dict[str, Any]:
    """Validate an approval against a requirement. Fail-closed.

    Returns {satisfied, issues}. A missing record, missing fields, an AI
    approver for a high-risk action, or an AI self-approval all fail.
    """
    issues = []
    if not requirement.required:
        return {"satisfied": True, "issues": []}
    if record is None:
        return {"satisfied": False, "issues": ["APPROVAL_MISSING"]}
    data = record.to_dict()
    for f in REQUIRED_FIELDS:
        if not data.get(f):
            issues.append(f"APPROVAL_FIELD_MISSING:{f}")
    if record.approver_principal == AI_PRINCIPAL:
        issues.append("AI_CANNOT_APPROVE_HIGH_RISK")
    if (acting_principal == AI_PRINCIPAL
            and record.approver == record.applicant):
        issues.append("AI_SELF_APPROVAL_FORBIDDEN")
    return {"satisfied": not issues, "issues": issues}