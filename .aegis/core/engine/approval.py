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
from typing import Any, Dict, List, Optional, Tuple

from .risk import RiskTier
from ..finding.identity import canonical_json
from ..loader import RegistryParseError, load_yaml_file
from . import approval_crypto
from .approval_trust import TrustRoot, ApprovalLedger, ApprovalPolicy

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
    # R1-B TRUST ROOT: bind the credential to the real change set and give it a
    # unique, single-use identity so it cannot be replayed across changes/ops.
    change_digest: str = ""
    approval_id: str = ""
    nonce: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "applicant": self.applicant, "owner": self.owner, "scope": self.scope,
            "reason": self.reason, "risk": self.risk, "compensation": self.compensation,
            "approver": self.approver, "review_condition": self.review_condition,
            "approver_principal": self.approver_principal, "approved_at": self.approved_at,
            "project_id": self.project_id, "task_id": self.task_id, "expires_at": self.expires_at,
            "signature": self.signature, "signer_key_id": self.signer_key_id,
            "change_digest": self.change_digest, "approval_id": self.approval_id,
            "nonce": self.nonce,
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


def _parse_ts_aware(value: Any) -> Tuple[Optional[float], Optional[str]]:
    """Strict ISO-8601 parse requiring an explicit timezone (R1-B-03).

    Returns (timestamp, error). A naive timestamp is rejected (``naive``) rather
    than silently assumed UTC — time anomalies must never degrade to a default.
    """
    if not value or not isinstance(value, str):
        return None, "missing"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None, "invalid"
    if dt.tzinfo is None:
        return None, "naive"
    return dt.timestamp(), None


def _is_wildcard(scope: str) -> bool:
    s = (scope or "").strip().lower()
    return "*" in s or s in {"all", "any"}


# R1-B: the exact binding a trusted approval endpoint signs. It covers the
# project, task, action, scope, risk, the real change digest, the human approver
# identity, the validity window and a unique single-use approval_id/nonce — so a
# credential cannot be replayed onto a different action, change or operation.
APPROVAL_SIGNING_FIELDS = (
    "applicant", "owner", "scope", "reason", "risk", "compensation",
    "approver", "review_condition", "approver_principal", "approved_at",
    "project_id", "task_id", "expires_at", "change_digest", "approval_id", "nonce",
)


def approval_signing_payload(record: ApprovalRecord, action: str) -> bytes:
    data = record.to_dict()
    payload = {f: data.get(f) for f in APPROVAL_SIGNING_FIELDS}
    payload["action"] = action
    return canonical_json(payload).encode("utf-8")


def issue_signed_approval(record: ApprovalRecord, action: str,
                          seed_hex: str, key_id: str) -> ApprovalRecord:
    """APPROVAL ISSUER capability (R1-B-05) — NOT a governance-execution tool.

    This belongs to the independent Approval Issuer: the trusted endpoint that
    authenticates the natural person, shows them the real change, collects their
    approval and signs with the private ``seed_hex``. The AEGIS Verifier (and the
    executing AI agent) only ever holds PUBLIC keys and must never call this to
    mint a trusted identity — without the private seed no valid signature can be
    produced. Ed25519 proves the signature came from the seed holder; it does NOT
    by itself prove a real natural person — that authentication is the Issuer's
    responsibility, external to AEGIS.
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
                      trust_store: Optional[Dict[str, str]] = None,
                      trust_root: Optional[TrustRoot] = None,
                      ledger: Optional[ApprovalLedger] = None,
                      expected_change_digest: str = "",
                      policy: Optional[ApprovalPolicy] = None) -> Dict[str, Any]:
    """Validate an approval against a requirement. Fail-closed.

    Returns {satisfied, issues}. A missing record, missing fields, an AI approver
    for a high-risk action, or an AI self-approval all fail.

    Legacy ``bind=False`` callers keep the original field/principal semantics.

    When ``requirement.bind`` is set (the unified run/CLI/Hook/CI path) the record
    must ALSO: match project/task/risk/scope; bind the real ``change_digest``;
    carry a unique single-use ``approval_id``/``nonce``; have an explicit,
    timezone-aware, non-future ``approved_at`` and an ``expires_at`` that is after
    approval, within the policy max lifetime and unexpired; not be revoked or
    already consumed; AND carry a detached Ed25519 signature verifying against an
    EXTERNAL trusted public key (``trust_root``). The external trust root and the
    protected consumption ``ledger`` are mandatory — if either is unavailable the
    approval cannot be verified and HIGH/CRITICAL stay BLOCKED. A plain field
    declaration (even ``approver_principal=HUMAN``) is never proof of human approval.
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
        pol = policy or ApprovalPolicy()
        # R1-B-01: the trust root must come from an EXTERNAL trusted source. A
        # bare in-memory trust_store is accepted only as a test/legacy convenience;
        # run.py injects the external root. Missing/corrupt root => BLOCKED.
        root = trust_root
        if root is None and trust_store is not None:
            root = TrustRoot(dict(trust_store), "provided-store", bool(trust_store), ())
        if root is None or not root.ok or not root.keys:
            issues.append("APPROVAL_TRUST_ROOT_UNAVAILABLE")
        # R1-B-04: a protected ledger is required to verify replay/revocation.
        if ledger is None or not ledger.available:
            issues.append("APPROVAL_LEDGER_UNAVAILABLE")
        # R1-B-02: mandatory non-empty binding identity for HIGH/CRITICAL.
        for f in ("task_id", "scope", "change_digest", "approval_id", "nonce"):
            if not getattr(record, f):
                issues.append(f"APPROVAL_FIELD_MISSING:{f}")
        if not requirement.action:
            issues.append("APPROVAL_ACTION_UNSPECIFIED")
        if _is_wildcard(record.scope) or _is_wildcard(requirement.scope):
            issues.append("APPROVAL_SCOPE_WILDCARD_FORBIDDEN")
        if str(record.risk).upper() != requirement.tier:
            issues.append("APPROVAL_RISK_MISMATCH")
        if requirement.scope and record.scope != requirement.scope:
            issues.append("APPROVAL_SCOPE_MISMATCH")
        if requirement.project_id and record.project_id != requirement.project_id:
            issues.append("APPROVAL_PROJECT_MISMATCH")
        if requirement.task_id and record.task_id != requirement.task_id:
            issues.append("APPROVAL_TASK_MISMATCH")
        # R1-B-02: the approval authorizes exactly the reviewed change set; if the
        # real change differs, the digest no longer matches => re-approve.
        if (expected_change_digest and record.change_digest
                and record.change_digest != expected_change_digest):
            issues.append("APPROVAL_CHANGE_MISMATCH")
        # R1-B-03: strict, timezone-aware, bounded validity window.
        appr_ts, appr_err = _parse_ts_aware(record.approved_at)
        if appr_err == "missing":
            issues.append("APPROVAL_FIELD_MISSING:approved_at")
        elif appr_err == "naive":
            issues.append("APPROVAL_TIMEZONE_MISSING:approved_at")
        elif appr_err == "invalid":
            issues.append("APPROVAL_TIMESTAMP_INVALID:approved_at")
        elif appr_ts is not None and appr_ts > ts + pol.clock_skew_seconds:
            issues.append("APPROVAL_APPROVED_AT_FUTURE")
        exp_ts, exp_err = _parse_ts_aware(record.expires_at)
        if exp_err == "missing":
            issues.append("APPROVAL_FIELD_MISSING:expires_at")
        elif exp_err == "naive":
            issues.append("APPROVAL_TIMEZONE_MISSING:expires_at")
        elif exp_err == "invalid":
            issues.append("APPROVAL_TIMESTAMP_INVALID:expires_at")
        elif exp_ts is not None:
            if appr_ts is not None and exp_ts <= appr_ts:
                issues.append("APPROVAL_EXPIRY_BEFORE_APPROVAL")
            if appr_ts is not None and exp_ts - appr_ts > pol.max_validity_seconds:
                issues.append("APPROVAL_VALIDITY_TOO_LONG")
            if exp_ts < ts:
                issues.append("APPROVAL_EXPIRED")
        # R1-B-04: revocation + single-use consumption (external protected ledger).
        revoked = set(root.revoked) if root is not None else set()
        if record.approval_id and record.approval_id in revoked:
            issues.append("APPROVAL_REVOKED")
        if ledger is not None and ledger.available:
            if ledger.is_revoked(record.approval_id):
                issues.append("APPROVAL_REVOKED")
            if ledger.is_consumed(record.approval_id, record.nonce):
                issues.append("APPROVAL_ALREADY_CONSUMED")
        # R1-B: a verifiable human credential is mandatory. No trusted signature
        # => no execution, regardless of how complete the JSON fields look.
        if not record.signature or not record.signer_key_id:
            issues.append("APPROVAL_SIGNATURE_MISSING")
        else:
            pub = (root.keys if root is not None and root.ok else {}).get(record.signer_key_id)
            if not pub:
                issues.append("APPROVAL_UNTRUSTED_SIGNER")
            elif not approval_crypto.verify_hex(
                    approval_signing_payload(record, requirement.action),
                    record.signature, pub):
                issues.append("APPROVAL_SIGNATURE_INVALID")
    return {"satisfied": not issues, "issues": issues}
