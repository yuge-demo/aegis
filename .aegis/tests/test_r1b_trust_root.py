#!/usr/bin/env python3
"""AEGIS v1.1 — FINAL R1-B TRUST ROOT CLOSURE negative tests.

Covers every scenario the independent acceptance required (card §八). The trust
root and the anti-replay/revocation ledger are EXTERNAL (injected via env / a
protected file outside the project); the executing agent holds no private seed and
cannot edit project config to grant itself a trusted approver. Anything that cannot
be verified — missing/corrupt/in-project trust root, unavailable ledger, empty
binding identity, replayed/revoked/consumed credential, bad time window — fails
closed (HIGH/CRITICAL never PASS).
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))
sys.path.insert(0, str(HERE))

import trust_fixtures as tf  # noqa: E402
from core.engine import approval_crypto  # noqa: E402
from core.engine.approval import (  # noqa: E402
    ApprovalRecord, ApprovalRequirement, validate_approval, issue_signed_approval,
)
from core.engine.approval_trust import (  # noqa: E402
    ApprovalLedger, load_trust_root, load_ledger,
)
from core.engine.registry import CheckerRegistry  # noqa: E402
from core.engine.risk import resolve_change_evidence, change_evidence_digest  # noqa: E402
from core.engine.run import run_governance  # noqa: E402

CONFIG = """schema_version: 1
project:
  project_id: secproj
  project_name: secproj
  root: ".."
technology:
  java: {enabled: false}
  mybatis: {enabled: false}
modules:
  - module_id: alpha
    module_path: "alpha"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.demo.alpha
    owned_tables: []
    allowed_dependencies: []
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""


def _req(**kw):
    base = dict(tier="HIGH", action="governance:full", scope="module:x",
                project_id="secproj", task_id="T1", bind=True)
    base.update(kw)
    return ApprovalRequirement(**base)


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = tf.trust_root()
        self.ledger = tf.fresh_ledger()

    def v(self, rec, req=None, **kw):
        return validate_approval(rec, req or _req(),
                                 trust_root=kw.pop("trust_root", self.root),
                                 ledger=kw.pop("ledger", self.ledger), **kw)

    def assertBlocked(self, r, code):
        self.assertFalse(r["satisfied"], r["issues"])
        self.assertIn(code, r["issues"])


class TestPositiveBaseline(_Base):
    def test_fully_valid_external_credential_passes(self):
        r = self.v(tf.signed_valid())
        self.assertTrue(r["satisfied"], r["issues"])


class TestExternalTrustRoot(_Base):
    def test_01_agent_modified_project_key_grants_no_trust(self):
        # Agent edits the PROJECT approval-trust.yaml to its own key and signs with
        # it; the EXTERNAL root still lists only the legit approver -> untrusted.
        attacker_seed = "00" * 32
        attacker_pub = approval_crypto.publickey(bytes.fromhex(attacker_seed)).hex()
        rec = tf.signed_valid(seed=attacker_seed, key_id="agent-key")
        # external root does NOT contain agent-key (project file is irrelevant)
        r = self.v(rec, trust_root=tf.trust_root({tf.KEY_ID: tf.PUB}))
        self.assertBlocked(r, "APPROVAL_UNTRUSTED_SIGNER")

    def test_02_in_project_trust_root_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d)
            f = proj / "approval-trust.yaml"
            f.write_text(f"trusted_approvers:\n  {tf.KEY_ID}:\n    public_key: {tf.PUB}\n")
            root = load_trust_root(
                env={"AEGIS_APPROVAL_TRUST_ROOT_FILE": str(f)}, project_root=proj)
            self.assertFalse(root.ok)
            self.assertEqual(root.provenance, "in-project-rejected")
            self.assertBlocked(self.v(tf.signed_valid(), trust_root=root),
                               "APPROVAL_TRUST_ROOT_UNAVAILABLE")

    def test_03_trust_root_missing(self):
        root = load_trust_root(env={})
        self.assertFalse(root.ok)
        self.assertBlocked(self.v(tf.signed_valid(), trust_root=root),
                           "APPROVAL_TRUST_ROOT_UNAVAILABLE")

    def test_04_trust_root_corrupt(self):
        root = load_trust_root(env={"AEGIS_APPROVAL_TRUST_ROOT": "{not json"})
        self.assertFalse(root.ok)
        self.assertEqual(root.provenance, "corrupt")
        self.assertBlocked(self.v(tf.signed_valid(), trust_root=root),
                           "APPROVAL_TRUST_ROOT_UNAVAILABLE")

    def test_05_unauthorized_public_key_signature(self):
        other_seed = "11" * 32
        rec = tf.signed_valid(seed=other_seed, key_id=tf.KEY_ID)  # claims legit key id
        r = self.v(rec)  # signature won't verify against the legit public key
        self.assertBlocked(r, "APPROVAL_SIGNATURE_INVALID")

    def test_22_private_key_inaccessible_agent_cannot_mint(self):
        # The verifier/trust root exposes PUBLIC keys only, never a seed.
        env = tf.trust_env()
        self.assertNotIn(tf.SEED, env["AEGIS_APPROVAL_TRUST_ROOT"])
        self.assertIn("public_key", env["AEGIS_APPROVAL_TRUST_ROOT"])
        # An agent with some random key cannot produce a trusted credential.
        rec = tf.signed_valid(seed="22" * 32, key_id="random-agent-key")
        self.assertBlocked(self.v(rec), "APPROVAL_UNTRUSTED_SIGNER")

    def test_23_approval_endpoint_unavailable(self):
        # External approval service down => no injected trust root => BLOCKED.
        root = load_trust_root(env={})
        self.assertBlocked(self.v(tf.signed_valid(), trust_root=root),
                           "APPROVAL_TRUST_ROOT_UNAVAILABLE")


class TestBindingIntegrity(_Base):
    def test_06_complete_fields_but_no_signature(self):
        rec = ApprovalRecord(**tf.valid_fields())  # complete, HUMAN, unsigned
        self.assertBlocked(self.v(rec), "APPROVAL_SIGNATURE_MISSING")

    def test_07_empty_task_id(self):
        self.assertBlocked(self.v(tf.signed_valid(task_id="")),
                           "APPROVAL_FIELD_MISSING:task_id")

    def test_08_empty_scope(self):
        self.assertBlocked(self.v(tf.signed_valid(scope=""), _req(scope="")),
                           "APPROVAL_FIELD_MISSING:scope")

    def test_09_empty_change_digest(self):
        self.assertBlocked(self.v(tf.signed_valid(change_digest="")),
                           "APPROVAL_FIELD_MISSING:change_digest")

    def test_10_replay_after_code_change(self):
        rec = tf.signed_valid(change_digest="chg1:reviewed")
        r = self.v(rec, expected_change_digest="chg1:actual-different")
        self.assertBlocked(r, "APPROVAL_CHANGE_MISMATCH")

    def test_11_replay_after_action_change(self):
        rec = tf.signed_valid(action="governance:full")
        self.assertBlocked(self.v(rec, _req(action="governance:quick")),
                           "APPROVAL_SIGNATURE_INVALID")

    def test_12_cross_project_replay(self):
        rec = tf.signed_valid(project_id="secproj")
        self.assertBlocked(self.v(rec, _req(project_id="other")),
                           "APPROVAL_PROJECT_MISMATCH")

    def test_13_cross_task_replay(self):
        rec = tf.signed_valid(task_id="T1")
        self.assertBlocked(self.v(rec, _req(task_id="T2")),
                           "APPROVAL_TASK_MISMATCH")

    def test_wildcard_scope_forbidden(self):
        rec = tf.signed_valid(scope="*")
        self.assertBlocked(self.v(rec, _req(scope="*")),
                           "APPROVAL_SCOPE_WILDCARD_FORBIDDEN")


class TestReplayRevocation(_Base):
    def test_14_duplicate_nonce(self):
        rec = tf.signed_valid()
        self.ledger.consume(rec.approval_id, rec.nonce, "governance:full",
                            rec.change_digest, rec.approver, 0.0)
        # a DIFFERENT approval_id reusing the same nonce is still rejected
        rec2 = tf.signed_valid(nonce=rec.nonce)
        self.assertBlocked(self.v(rec2), "APPROVAL_ALREADY_CONSUMED")

    def test_15_duplicate_approval_id(self):
        rec = tf.signed_valid()
        self.ledger.consume(rec.approval_id, rec.nonce, "governance:full",
                            rec.change_digest, rec.approver, 0.0)
        rec2 = tf.signed_valid(approval_id=rec.approval_id)  # same id, new nonce
        self.assertBlocked(self.v(rec2), "APPROVAL_ALREADY_CONSUMED")

    def test_16_revoked_approval(self):
        rec = tf.signed_valid()
        self.ledger._data["revoked"].append(rec.approval_id)
        self.assertBlocked(self.v(rec), "APPROVAL_REVOKED")

    def test_16b_revoked_via_external_root(self):
        rec = tf.signed_valid()
        root = tf.trust_root(revoked=[rec.approval_id])
        self.assertBlocked(self.v(rec, trust_root=root), "APPROVAL_REVOKED")

    def test_17_consumed_approval(self):
        rec = tf.signed_valid()
        self.assertTrue(self.v(rec)["satisfied"])
        self.ledger.consume(rec.approval_id, rec.nonce, "governance:full",
                            rec.change_digest, rec.approver, 0.0)
        self.assertBlocked(self.v(rec), "APPROVAL_ALREADY_CONSUMED")

    def test_24_verifier_cannot_access_ledger(self):
        unavailable = ApprovalLedger(None)
        self.assertFalse(unavailable.available)
        self.assertBlocked(self.v(tf.signed_valid(), ledger=unavailable),
                           "APPROVAL_LEDGER_UNAVAILABLE")


class TestTimeWindow(_Base):
    def test_18_approved_at_future(self):
        rec = tf.signed_valid(approved_at=tf.iso_utc(3600))
        self.assertBlocked(self.v(rec), "APPROVAL_APPROVED_AT_FUTURE")

    def test_19_expires_before_approved(self):
        rec = tf.signed_valid(approved_at=tf.iso_utc(-60), expires_at=tf.iso_utc(-3600))
        self.assertBlocked(self.v(rec), "APPROVAL_EXPIRY_BEFORE_APPROVAL")

    def test_20_exceeds_max_validity(self):
        rec = tf.signed_valid(approved_at=tf.iso_utc(-60), expires_at=tf.iso_utc(90000))
        self.assertBlocked(self.v(rec), "APPROVAL_VALIDITY_TOO_LONG")

    def test_21_timezone_missing(self):
        rec = tf.signed_valid(approved_at="2026-11-29T00:00:00", expires_at="2030-01-01T00:00:00")
        r = self.v(rec)
        self.assertIn("APPROVAL_TIMEZONE_MISSING:approved_at", r["issues"])
        self.assertFalse(r["satisfied"])

    def test_expired_rejected(self):
        rec = tf.signed_valid(approved_at=tf.iso_utc(-7200), expires_at=tf.iso_utc(-3600))
        self.assertBlocked(self.v(rec), "APPROVAL_EXPIRED")


class TestRunGovernanceTrustRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-trust-run-"))
        (self.tmp / ".aegis").mkdir()
        self.cfg = self.tmp / ".aegis" / "aegis-project.yaml"
        self.cfg.write_text(CONFIG, encoding="utf-8")
        self.empty = CheckerRegistry([])
        import subprocess
        def git(*a):
            subprocess.run(["git", "-C", str(self.tmp), *a], capture_output=True, text=True)
        git("init", "-q")
        git("add", ".aegis/aegis-project.yaml")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        self.ext = Path(tempfile.mkdtemp(prefix="hermes-trust-ext-"))
        self.ledger_path = self.ext / "ledger.json"

    def _run(self, env, **kw):
        with mock.patch.dict(os.environ, env, clear=False):
            return run_governance(self.cfg, registry=self.empty, **kw)

    def _high(self, env, approval=None):
        cf = ["alpha/src/main/java/com/demo/SecurityConfig.java"]
        return self._run(env, changed_files=cf, diff_text="auth",
                         task_id="T1", scope="module:x", approval=approval)

    def test_agent_replaces_project_key_cannot_grant_trust(self):
        # Project file declares an attacker key; external root lists only legit.
        gov = self.tmp / ".aegis" / "governance"
        gov.mkdir(parents=True, exist_ok=True)
        attacker_seed = "33" * 32
        attacker_pub = approval_crypto.publickey(bytes.fromhex(attacker_seed)).hex()
        (gov / "approval-trust.yaml").write_text(
            f"trusted_approvers:\n  agent-key:\n    public_key: {attacker_pub}\n")
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.ledger_path)
        cf = ["alpha/src/main/java/com/demo/SecurityConfig.java"]
        ev = resolve_change_evidence(self.tmp, cf, "auth")
        rec = tf.signed_valid(seed=attacker_seed, key_id="agent-key",
                              change_digest=change_evidence_digest(ev))
        r = self._high(env, approval=rec)
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_UNTRUSTED_SIGNER", r.issues)

    def test_missing_external_root_blocks_high(self):
        # A complete trusted-looking credential is present, but the EXTERNAL trust
        # root is absent (approval endpoint down) -> HIGH stays BLOCKED.
        env = {"AEGIS_APPROVAL_LEDGER": str(self.ledger_path)}
        cf = ["alpha/src/main/java/com/demo/SecurityConfig.java"]
        ev = resolve_change_evidence(self.tmp, cf, "auth")
        rec = tf.signed_valid(change_digest=change_evidence_digest(ev))
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("AEGIS_APPROVAL_TRUST_ROOT", None)
            os.environ.pop("AEGIS_APPROVAL_TRUST_ROOT_FILE", None)
            r = run_governance(self.cfg, registry=self.empty, changed_files=cf,
                               diff_text="auth", task_id="T1", scope="module:x",
                               approval=rec)
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_TRUST_ROOT_UNAVAILABLE", r.issues)

    def test_valid_external_credential_satisfies_high(self):
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.ledger_path)
        cf = ["alpha/src/main/java/com/demo/SecurityConfig.java"]
        ev = resolve_change_evidence(self.tmp, cf, "auth")
        rec = tf.signed_valid(change_digest=change_evidence_digest(ev))
        r = self._high(env, approval=rec)
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertTrue(r.approval_satisfied, r.issues)
        # single-use: the same credential cannot be consumed twice
        r2 = self._high(env, approval=rec)
        self.assertFalse(r2.approval_satisfied)
        self.assertIn("APPROVAL_ALREADY_CONSUMED", r2.issues)


if __name__ == "__main__":
    unittest.main()
