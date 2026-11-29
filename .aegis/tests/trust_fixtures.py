"""Shared R1-B TRUST ROOT test fixtures (issuer keypair + external trust/ledger).

The private seed stands in for the independent Approval Issuer; the engine/verifier
only ever receives the PUBLIC key via an EXTERNAL trust root, plus a protected
consumption ledger outside the project workspace. Helpers build fully-valid signed
credentials (dynamic UTC time window, real change digest, unique approval_id/nonce)
so positive tests satisfy the hardened bind=True contract, and negatives can mutate
exactly one bound aspect.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core.engine import approval_crypto
from core.engine.approval import ApprovalRecord, issue_signed_approval
from core.engine.approval_trust import ApprovalLedger, TrustRoot, compute_attestation

# RFC 8032 vector-1 seed (public test vector, NOT a credential).
SEED = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
KEY_ID = "trust-root-human-key"
PUB = approval_crypto.publickey(bytes.fromhex(SEED)).hex()


def iso_utc(offset_seconds: float = 0.0) -> str:
    dt = datetime.fromtimestamp(time.time() + offset_seconds, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def valid_fields(project_id: str = "secproj", task_id: str = "T1",
                 scope: str = "module:x", risk: str = "HIGH", **kw) -> dict:
    base = dict(
        applicant="ai-agent", owner="lead", scope=scope, reason="r", risk=risk,
        compensation="c", approver="human-lead", review_condition="30d",
        approver_principal="HUMAN", project_id=project_id, task_id=task_id,
        approved_at=iso_utc(-60), expires_at=iso_utc(3600),
        change_digest="chg1:valid", approval_id="ap-" + uuid.uuid4().hex,
        nonce="nc-" + uuid.uuid4().hex,
    )
    base.update(kw)
    return base


def signed_valid(seed: str = SEED, key_id: str = KEY_ID,
                 action: str = "governance:full", **kw) -> ApprovalRecord:
    return issue_signed_approval(ApprovalRecord(**valid_fields(**kw)), action, seed, key_id)


def fresh_ledger() -> ApprovalLedger:
    """A protected ledger backed by a temp file OUTSIDE any project workspace."""
    return ApprovalLedger(Path(tempfile.mkdtemp(prefix="hermes-trust-ledger-")) / "ledger.json")


def trust_root(keys: dict | None = None, revoked=()) -> TrustRoot:
    return TrustRoot(dict(keys if keys is not None else {KEY_ID: PUB}),
                     "test-external", True, tuple(revoked))


def trust_env(keys: dict | None = None, ledger_path=None) -> dict:
    """Env standing in for a TRUSTED RUNNER injection (F1).

    Emits an attested Trust Provider bundle (keys + source identity + run id +
    ledger reference) with an HMAC keyed by a protected runner secret, so
    run_governance's load_trust_context verifies a genuine trusted source. The
    legacy AEGIS_APPROVAL_TRUST_ROOT key is kept for the low-level primitive test.
    """
    keys = keys if keys is not None else {KEY_ID: PUB}
    approvers = {k: {"public_key": v} for k, v in keys.items()}
    env = {"AEGIS_APPROVAL_TRUST_ROOT": json.dumps({"trusted_approvers": approvers})}
    bundle = {
        "trusted_approvers": approvers,
        "revoked_approval_ids": [],
        "source_identity": "test-trusted-runner",
        "trusted_run_id": "run-" + uuid.uuid4().hex,
        "ledger_path": str(ledger_path) if ledger_path is not None else "",
    }
    secret = "***"  # stands in for a CI protected runner secret
    env["AEGIS_TRUST_PROVIDER"] = json.dumps(bundle)
    env["AEGIS_TRUST_RUNNER_SECRET"] = secret
    env["AEGIS_TRUST_PROVIDER_ATTESTATION"] = compute_attestation(bundle, secret)
    if ledger_path is not None:
        env["AEGIS_APPROVAL_LEDGER"] = str(ledger_path)
    return env
