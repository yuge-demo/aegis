"""F1+F2+F3 — FINAL TRUST BOUNDARY HARDENING: combined approval-chain integration.

Real Git change collection -> change_digest -> external human issuance -> attested
Trust Provider verification -> Ed25519 signature verification -> SQLite atomic
consumption -> Gate result. The positive chain satisfies HIGH; breaking ANY single
step keeps HIGH/CRITICAL from PASSing. A gate-consumed credential is replay-blocked
in a genuinely independent process.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.engine.approval_trust import ApprovalLedger, compute_attestation
from core.engine.registry import CheckerRegistry
from core.engine.risk import resolve_change_evidence, change_evidence_digest
from core.engine.run import run_governance
import tests.trust_fixtures as tf
from tests.test_r1b_trust_root import CONFIG

ROOT = str(Path(__file__).resolve().parent.parent)
CF = ["alpha/src/main/java/com/demo/SecurityConfig.java"]

REPLAY_WORKER = r"""
import sys, time
root, ledger_path, approval_id, nonce = sys.argv[1:5]
sys.path.insert(0, root)
from core.engine.approval_trust import ApprovalLedger, LedgerError
led = ApprovalLedger(ledger_path)
if not led.available:
    print("UNAVAILABLE"); sys.exit(0)
try:
    led.consume(approval_id, nonce, "governance:full", "chg1:x", "human", time.time())
    print("OK")
except LedgerError:
    print("ERR")
"""


class TestF123Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-integ-proj-"))
        (self.tmp / ".aegis").mkdir()
        self.cfg = self.tmp / ".aegis" / "aegis-project.yaml"
        self.cfg.write_text(CONFIG, encoding="utf-8")
        self.empty = CheckerRegistry([])

        def git(*a):
            subprocess.run(["git", "-C", str(self.tmp), *a], capture_output=True, text=True)
        git("init", "-q")
        git("add", ".aegis/aegis-project.yaml")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        self.ext = Path(tempfile.mkdtemp(prefix="hermes-integ-ext-"))
        self.ledger_path = self.ext / "ledger.db"

    def _run(self, env, **kw):
        with mock.patch.dict(os.environ, env, clear=False):
            return run_governance(self.cfg, registry=self.empty, **kw)

    def _high(self, env, approval=None):
        return self._run(env, changed_files=CF, diff_text="auth",
                         task_id="T1", scope="module:x", approval=approval)

    def _bound(self):
        ev = resolve_change_evidence(self.tmp, CF, "auth")
        return tf.signed_valid(change_digest=change_evidence_digest(ev))

    def test_full_chain_satisfies_high_then_single_use(self):
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.ledger_path)
        rec = self._bound()
        r = self._high(env, approval=rec)
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertTrue(r.approval_satisfied, r.issues)
        r2 = self._high(env, approval=rec)
        self.assertFalse(r2.approval_satisfied)
        self.assertIn("APPROVAL_ALREADY_CONSUMED", r2.issues)

    def test_forged_provider_blocks_high(self):
        # Agent forges an inline provider it cannot attest -> trust root unavailable.
        b = {"trusted_approvers": {tf.KEY_ID: {"public_key": tf.PUB}},
             "revoked_approval_ids": [], "source_identity": "agent",
             "trusted_run_id": "run-x", "ledger_path": str(self.ledger_path)}
        import json
        env = {"AEGIS_TRUST_PROVIDER": json.dumps(b),
               "AEGIS_TRUST_RUNNER_SECRET": "agent-guess",
               "AEGIS_TRUST_PROVIDER_ATTESTATION": compute_attestation(b, "wrong-secret")}
        r = self._high(env, approval=self._bound())
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_TRUST_ROOT_UNAVAILABLE", r.issues)

    def test_missing_provider_blocks_high(self):
        r = self._high({}, approval=self._bound())
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_TRUST_ROOT_UNAVAILABLE", r.issues)

    def test_wrong_change_digest_blocks_high(self):
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.ledger_path)
        rec = tf.signed_valid(change_digest="chg1:not-the-real-change")
        r = self._high(env, approval=rec)
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_CHANGE_MISMATCH", r.issues)

    def test_bad_signature_blocks_high(self):
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.ledger_path)
        ev = resolve_change_evidence(self.tmp, CF, "auth")
        # signed by an attacker seed but claiming the trusted key_id -> verify fails
        rec = tf.signed_valid(seed="33" * 32, key_id=tf.KEY_ID,
                              change_digest=change_evidence_digest(ev))
        r = self._high(env, approval=rec)
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_SIGNATURE_INVALID", r.issues)

    def test_in_project_ledger_blocks_high(self):
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.tmp / "agent-ledger.db")
        r = self._high(env, approval=self._bound())
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_LEDGER_UNAVAILABLE", r.issues)

    def test_gate_consumed_credential_replay_blocked_in_other_process(self):
        env = tf.trust_env({tf.KEY_ID: tf.PUB}, self.ledger_path)
        rec = self._bound()
        r = self._high(env, approval=rec)
        self.assertTrue(r.approval_satisfied, r.issues)
        # An INDEPENDENT process racing the same credential must be rejected.
        worker = self.ext / "replay.py"
        worker.write_text(REPLAY_WORKER)
        p = subprocess.run(
            [sys.executable, str(worker), ROOT, str(self.ledger_path),
             rec.approval_id, rec.nonce],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(p.stdout.strip(), "ERR", p.stdout + p.stderr)
        led = ApprovalLedger(self.ledger_path)
        self.assertTrue(led.is_consumed(rec.approval_id, rec.nonce))


if __name__ == "__main__":
    unittest.main()
