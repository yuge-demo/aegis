"""Unified approval interface (WP-G / WP-H §10, hardened by R1).

HIGH and CRITICAL actions require an explicit human approval record before
execution. An AI principal cannot approve its own high-risk exception
(master-exec §WP-G: "AI 不得自行批准自己的高风险例外"). An exception/approval
must carry applicant, owner, scope, reason, risk, compensation, approver and a
review condition — a bare "approved: true" is never sufficient.

R1 hardening: when a requirement is ``bind=True`` (the unified run/CLI path),
the approval must also match the project, task, risk tier and operation scope,
carry an approved_at, and not be expired. A mismatched, forged or stale record
is rejected. Legacy callers (bind=False) keep the original field/principal
semantics unchanged.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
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
    project_id: str = ""
    task_id: str = ""
    bind: bool = False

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
    project_id: str = ""
    task_id: str = ""
    expires_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "applicant": self.applicant, "owner": self.owner, "scope": self.scope,
            "reason": self.reason, "risk": self.risk, "compensation": self.compensation,
            "approver": self.approver, "review_condition": self.review_condition,
            "approver_principal": self.approver_principal, "approved_at": self.approved_at,
            "project_id": self.project_id, "task_id": self.task_id, "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ApprovalRecord":
        """Build a record from a validated JSON mapping (CLI --approval)."""
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def approval_required(tier: str) -> bool:
    return tier in (RiskTier.HIGH, RiskTier.CRITICAL)


def _parse_ts(value: Any) -> Optional[float]:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, TypeError):
        return None


def validate_approval(record: Optional[ApprovalRecord],
                      requirement: ApprovalRequirement,
                      acting_principal: str = AI_PRINCIPAL,
                      now: Optional[float] = None) -> Dict[str, Any]:
    """Validate an approval against a requirement. Fail-closed.

    Returns {satisfied, issues}. A missing record, missing fields, an AI
    approver for a high-risk action, or an AI self-approval all fail. When
    ``requirement.bind`` is set, the record must also match the project, task,
    risk tier and scope, carry approved_at, and be unexpired.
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

    if requirement.bind:
        if not record.approved_at:
            issues.append("APPROVAL_FIELD_MISSING:approved_at")
        if str(record.risk).upper() != requirement.tier:
            issues.append("APPROVAL_RISK_MISMATCH")
        if requirement.scope and record.scope != requirement.scope:
            issues.append("APPROVAL_SCOPE_MISMATCH")
        if requirement.project_id and record.project_id != requirement.project_id:
            issues.append("APPROVAL_PROJECT_MISMATCH")
        if requirement.task_id and record.task_id != requirement.task_id:
            issues.append("APPROVAL_TASK_MISMATCH")
        ts = now if now is not None else time.time()
        if record.expires_at:
            exp = _parse_ts(record.expires_at)
            if exp is None or exp < ts:
                issues.append("APPROVAL_EXPIRED")
    return {"satisfied": not issues, "issues": issues}
