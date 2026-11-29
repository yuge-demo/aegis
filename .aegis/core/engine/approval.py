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
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .risk import RiskTier
from ..finding.identity import canonical_json
from ..loader import RegistryParseError, load_yaml_file
from . import approval_crypto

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
    # R1-B: detached Ed25519 credential from a trusted approval endpoint. The
    # engine verifies it against a trusted PUBLIC key; the executing AI agent
    # holds no private key and therefore cannot forge a HUMAN approval.
    signature: str = ""
    signer_key_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "applicant": self.applicant, "owner": self.owner, "scope": self.scope,
            "reason": self.reason, "risk": self.risk, "compensation": self.compensation,
            "approver": self.approver, "review_condition": self.review_condition,
            "approver_principal": self.approver_principal, "approved_at": self.approved_at,
            "project_id": self.project_id, "task_id": self.task_id, "expires_at": self.expires_at,
            "signature": self.signature, "signer_key_id": self.signer_key_id,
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


# R1-B: the exact binding a trusted approval endpoint signs. It covers the
# project, task, action, scope, risk, the human approver identity and the
# validity window — so a credential cannot be replayed onto a different action.
APPROVAL_SIGNING_FIELDS = (
    "applicant", "owner", "scope", "reason", "risk", "compensation",
    "approver", "review_condition", "approver_principal", "approved_at",
    "project_id", "task_id", "expires_at",
)


def approval_signing_payload(record: ApprovalRecord, action: str) -> bytes:
    data = record.to_dict()
    payload = {f: data.get(f) for f in APPROVAL_SIGNING_FIELDS}
    payload["action"] = action
    return canonical_json(payload).encode("utf-8")


def issue_signed_approval(record: ApprovalRecord, action: str,
                          seed_hex: str, key_id: str) -> ApprovalRecord:
    """Approval-endpoint helper: attach a detached Ed25519 signature.

    Only a holder of the private ``seed_hex`` can produce a valid signature; the
    governance engine never possesses it (it holds only the public trust anchor).
    """
    sig = approval_crypto.sign_hex(approval_signing_payload(record, action), seed_hex)
    return replace(record, signature=sig, signer_key_id=key_id)


def load_trust_store(path: Any) -> Dict[str, str]:
    """Load trusted approver PUBLIC keys (key_id -> hex) from a trust anchor.

    A missing or unparseable trust store yields an empty mapping, so no signature
    can verify (fail-closed). The store holds public keys only — never seeds.
    """
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        data = load_yaml_file(p)
    except (RegistryParseError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    raw = data.get("trusted_approvers") or data.get("keys") or {}
    out: Dict[str, str] = {}
    if isinstance(raw, dict):
        for kid, v in raw.items():
            if isinstance(v, str) and v:
                out[str(kid)] = v
            elif isinstance(v, dict) and v.get("public_key"):
                out[str(kid)] = str(v["public_key"])
    return out


def validate_approval(record: Optional[ApprovalRecord],
                      requirement: ApprovalRequirement,
                      acting_principal: str = AI_PRINCIPAL,
                      now: Optional[float] = None,
                      trust_store: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Validate an approval against a requirement. Fail-closed.

    Returns {satisfied, issues}. A missing record, missing fields, an AI
    approver for a high-risk action, or an AI self-approval all fail. When
    ``requirement.bind`` is set, the record must also match the project, task,
    risk tier and scope, carry valid approved_at/expires_at timestamps, be
    unexpired, AND carry a detached Ed25519 signature that verifies against a
    trusted public key (``trust_store``). A plain field declaration — even
    ``approver_principal=HUMAN`` — is never sufficient proof of human approval.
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
        ts = now if now is not None else time.time()
        if not record.approved_at:
            issues.append("APPROVAL_FIELD_MISSING:approved_at")
        elif _parse_ts(record.approved_at) is None:
            issues.append("APPROVAL_TIMESTAMP_INVALID:approved_at")
        if str(record.risk).upper() != requirement.tier:
            issues.append("APPROVAL_RISK_MISMATCH")
        if requirement.scope and record.scope != requirement.scope:
            issues.append("APPROVAL_SCOPE_MISMATCH")
        if requirement.project_id and record.project_id != requirement.project_id:
            issues.append("APPROVAL_PROJECT_MISMATCH")
        if requirement.task_id and record.task_id != requirement.task_id:
            issues.append("APPROVAL_TASK_MISMATCH")
        # R1-B: an explicit, valid, unexpired validity window is mandatory.
        if not record.expires_at:
            issues.append("APPROVAL_FIELD_MISSING:expires_at")
        else:
            exp = _parse_ts(record.expires_at)
            if exp is None:
                issues.append("APPROVAL_TIMESTAMP_INVALID:expires_at")
            elif exp < ts:
                issues.append("APPROVAL_EXPIRED")
        # R1-B: a verifiable human credential is mandatory. No trusted signature
        # => no execution, regardless of how complete the JSON fields look.
        if not record.signature or not record.signer_key_id:
            issues.append("APPROVAL_SIGNATURE_MISSING")
        else:
            pub = (trust_store or {}).get(record.signer_key_id)
            if not pub:
                issues.append("APPROVAL_UNTRUSTED_SIGNER")
            elif not approval_crypto.verify_hex(
                    approval_signing_payload(record, requirement.action),
                    record.signature, pub):
                issues.append("APPROVAL_SIGNATURE_INVALID")
    return {"satisfied": not issues, "issues": issues}
