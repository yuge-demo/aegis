"""F1 — FINAL TRUST BOUNDARY HARDENING: trusted-runner Trust Provider attacks.

The authoritative trust source is an ATTESTED runner injection (HMAC over the
bundle keyed by a protected runner secret) plus source constraints. Every test
here is a NEGATIVE attack that must fail closed (ok=False) except the genuine
trusted-runner injection. Project config / plain agent env vars are never authority.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from core.engine.approval_trust import compute_attestation, load_trust_context
import tests.trust_fixtures as tf

SECRET = "***"


def bundle(keys=None, ledger_path: object = "", source="ci-protected-runner",
           run_id="run-1", revoked=()):
    keys = keys if keys is not None else {tf.KEY_ID: tf.PUB}
    return {
        "trusted_approvers": {k: {"public_key": v} for k, v in keys.items()},
        "revoked_approval_ids": list(revoked),
        "source_identity": source,
        "trusted_run_id": run_id,
        "ledger_path": str(ledger_path),
    }


def attested_env(b, secret=SECRET, file_path=None):
    env = {"AEGIS_TRUST_RUNNER_SECRET": secret,
           "AEGIS_TRUST_PROVIDER_ATTESTATION": compute_attestation(b, secret)}
    if file_path is None:
        env["AEGIS_TRUST_PROVIDER"] = json.dumps(b)
    else:
        env["AEGIS_TRUST_PROVIDER_FILE"] = str(file_path)
    return env


class TestF1TrustProvider(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-f1-proj-"))
        self.ext = Path(tempfile.mkdtemp(prefix="hermes-f1-ext-"))

    def _ctx(self, env):
        return load_trust_context(env, project_root=self.tmp)

    def test_normal_trusted_runner_injection_ok(self):
        lp = self.ext / "ledger.db"
        ctx = self._ctx(attested_env(bundle(ledger_path=lp)))
        self.assertTrue(ctx.ok, ctx.reason)
        self.assertEqual(ctx.keys[tf.KEY_ID], tf.PUB)
        self.assertEqual(ctx.source_identity, "ci-protected-runner")
        self.assertEqual(ctx.trusted_run_id, "run-1")
        self.assertEqual(ctx.ledger_path, str(lp))
        self.assertEqual(ctx.provenance, "trusted-runner")

    def test_trust_source_missing_blocks(self):
        ctx = self._ctx({})
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "absent")

    def test_forged_inline_root_cannot_forge_attestation(self):
        # The runner secret stays PROTECTED (agent cannot read/override it). The
        # agent swaps the inline bundle to its own key, but the attestation still
        # covers the legit bundle -> HMAC mismatch, fail closed.
        attacker_pub = "ab" * 32
        env = attested_env(bundle())  # protected SECRET + valid attestation
        env["AEGIS_TRUST_PROVIDER"] = json.dumps(bundle(keys={"agent-key": attacker_pub}))
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-invalid")
        self.assertNotIn("agent-key", ctx.keys)

    def test_missing_attestation_blocks(self):
        env = {"AEGIS_TRUST_PROVIDER": json.dumps(bundle())}
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-missing")

    def test_agent_replaces_project_pubkey_not_authority(self):
        # A project approval-trust.yaml declaring an attacker key is NOT authority;
        # with no attested runner injection the context fails closed.
        gov = self.tmp / ".aegis" / "governance"
        gov.mkdir(parents=True)
        (gov / "approval-trust.yaml").write_text(
            f"trusted_approvers:\n  agent-key:\n    public_key: {'cd' * 32}\n")
        ctx = self._ctx({})
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.keys, {})

    def test_in_project_provider_file_rejected(self):
        p = self.tmp / "provider.yaml"
        b = bundle()
        p.write_text(json.dumps(b))
        os.chmod(p, 0o600)
        env = attested_env(b, file_path=p)
        env["AEGIS_TRUST_OWNER_UID"] = str(os.geteuid())
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "in-project-rejected")

    def test_world_writable_file_permission_rejected(self):
        p = self.ext / "provider.yaml"
        b = bundle()
        p.write_text(json.dumps(b))
        os.chmod(p, 0o666)  # group/world writable -> agent-modifiable
        env = attested_env(b, file_path=p)
        env["AEGIS_TRUST_OWNER_UID"] = str(os.geteuid())
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "permission-rejected")

    def test_untrusted_owner_rejected(self):
        p = self.ext / "provider.yaml"
        b = bundle()
        p.write_text(json.dumps(b))
        os.chmod(p, 0o600)
        env = attested_env(b, file_path=p)
        env["AEGIS_TRUST_OWNER_UID"] = "0"  # file is owned by the test uid, not root
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "owner-rejected")

    def test_protected_file_source_ok(self):
        p = self.ext / "provider.yaml"
        b = bundle(ledger_path=self.ext / "ledger.db")
        p.write_text(json.dumps(b))
        os.chmod(p, 0o600)
        env = attested_env(b, file_path=p)
        env["AEGIS_TRUST_OWNER_UID"] = str(os.geteuid())
        ctx = self._ctx(env)
        self.assertTrue(ctx.ok, ctx.reason)
        self.assertEqual(ctx.keys[tf.KEY_ID], tf.PUB)

    def test_swapped_ledger_reference_breaks_attestation(self):
        # Agent points the ledger at a store it controls by editing the bundle's
        # ledger_path WITHOUT recomputing the attestation -> HMAC mismatch.
        lp = self.ext / "ledger.db"
        b = bundle(ledger_path=lp)
        env = attested_env(b)
        tampered = dict(b, ledger_path=str(self.tmp / "agent-ledger.db"))
        env["AEGIS_TRUST_PROVIDER"] = json.dumps(tampered)
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-invalid")

    def test_agent_cannot_attest_own_ledger(self):
        # Agent crafts a bundle pointing at its own ledger and guesses an attestation,
        # but the PROTECTED runner secret is unchanged -> it cannot forge a valid HMAC.
        b = bundle(ledger_path=self.tmp / "agent-ledger.db", source="agent")
        env = {"AEGIS_TRUST_RUNNER_SECRET": SECRET,  # protected; agent cannot override
               "AEGIS_TRUST_PROVIDER": json.dumps(b),
               "AEGIS_TRUST_PROVIDER_ATTESTATION": compute_attestation(b, "agent-guess")}
        ctx = self._ctx(env)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-invalid")

    def test_source_unidentified_blocks(self):
        b = bundle(source="", run_id="")
        ctx = self._ctx(attested_env(b))
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "source-unidentified")

    def test_ledger_reference_inside_project_rejected_at_ledger(self):
        # The attested bundle may carry an in-project ledger path; the ledger itself
        # must still refuse a project-workspace store (defence in depth).
        from core.engine.approval_trust import ApprovalLedger
        lp = self.tmp / "ledger.db"
        ctx = self._ctx(attested_env(bundle(ledger_path=lp)))
        self.assertTrue(ctx.ok)  # attestation valid, but...
        led = ApprovalLedger(ctx.ledger_path, self.tmp)
        self.assertFalse(led.available)
        self.assertEqual(led.provenance, "in-project-rejected")


if __name__ == "__main__":
    unittest.main()
