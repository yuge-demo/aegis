#!/usr/bin/env python3
"""AEGIS v1.1 — FINAL SECURITY CLOSURE negative tests (R1-A / R1-B / R2-A / R2-B).

Every scenario the independent acceptance required to be covered negatively:
  R1-A  empty/forged change evidence cannot hide a HIGH/CRITICAL change; the
        auto-risk bypass flag is gone; an unverifiable scope is never a safe LOW.
  R1-B  a complete-but-unsigned HUMAN approval is rejected; invalid/expired
        timestamps, untrusted signer, tampered signature and action/scope/task
        mismatch all fail; only a trusted-endpoint Ed25519 credential passes.
  R2-A  deleting run_id / project_id / checker_id / execution_status /
        artifact_digest (or tampering then deleting the digest) can never PASS.
  R2-B  quarantine failure is explicit and blocks; old artifacts are preserved;
        a scan checker must prove an applicable scan count; status must be legal.

Historical tests are preserved untouched; this file ADDS the closure coverage.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.engine import approval_crypto  # noqa: E402
from core.engine import risk as risk_mod  # noqa: E402
from core.engine.approval import (  # noqa: E402
    ApprovalRecord, ApprovalRequirement, validate_approval,
    issue_signed_approval, approval_signing_payload, load_trust_store,
    AI_PRINCIPAL, HUMAN_PRINCIPAL,
)
from core.engine.artifact import (  # noqa: E402
    QuarantineError, stamp_artifact, verify_artifact, new_run_id,
    quarantine_artifact, LEGAL_EXECUTION_STATUSES,
)
from core.engine.registry import CheckerRegistry, CheckerSpec  # noqa: E402
from core.engine.result import GateState  # noqa: E402
from core.engine.risk import resolve_change_evidence  # noqa: E402
from core.engine.run import run_governance  # noqa: E402
from core.engine.scheduler import run_checker  # noqa: E402

sys.path.insert(0, str(HERE))
import trust_fixtures as tf  # noqa: E402
from core.engine.approval_trust import ApprovalLedger  # noqa: E402

SCRIPTS = AEGIS / "scripts"
REL = ".aegis/assessments/fake/fake-scan.json"

SEED = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
KEY_ID = "closure-human-key"
PUB = approval_crypto.publickey(bytes.fromhex(SEED)).hex()
TRUST = {KEY_ID: PUB}

CONFIG = """schema_version: 1
project:
  project_id: secproj
  project_name: secproj
  root: ".."
technology:
  java: {enabled: true, build_tool: maven}
  mybatis: {enabled: false}
modules:
  - module_id: alpha
    module_path: "alpha"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.demo.alpha
    owned_tables: []
    allowed_dependencies: []
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""


def _rec(**kw):
    base = dict(applicant="ai-agent", owner="lead", scope="module:x", reason="r",
                risk="HIGH", compensation="c", approver="human-lead",
                review_condition="30d", approver_principal=HUMAN_PRINCIPAL,
                approved_at="2026-11-29T00:00:00Z", project_id="secproj",
                task_id="T1", expires_at="2030-01-01T00:00:00Z")
    base.update(kw)
    return ApprovalRecord(**base)


def _req(**kw):
    base = dict(tier="HIGH", action="governance:full", scope="module:x",
                project_id="secproj", task_id="T1", bind=True)
    base.update(kw)
    return ApprovalRequirement(**base)


def _signed(action="governance:full", **kw):
    return issue_signed_approval(_rec(**kw), action, SEED, KEY_ID)


def _git(root, *a):
    return subprocess.run(["git", "-C", str(root), *a],
                          capture_output=True, text=True)


# --------------------------------------------------------------------------- #
# R1-B — trusted HUMAN approval cryptography
# --------------------------------------------------------------------------- #
class TestEd25519Correctness(unittest.TestCase):
    def test_rfc8032_vector1(self):
        seed = bytes.fromhex(SEED)
        pk = approval_crypto.publickey(seed)
        self.assertEqual(pk.hex(),
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = approval_crypto.sign(b"", seed, pk)
        self.assertEqual(sig.hex(),
                         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
                         "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertTrue(approval_crypto.verify(b"", sig, pk))

    def test_rfc8032_vector2(self):
        seed = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
        pk = approval_crypto.publickey(seed)
        msg = bytes.fromhex("72")
        sig = approval_crypto.sign(msg, seed, pk)
        self.assertEqual(sig.hex(),
                         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
                         "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
        self.assertTrue(approval_crypto.verify(msg, sig, pk))

    def test_tampered_signature_rejected(self):
        seed = bytes.fromhex(SEED)
        pk = approval_crypto.publickey(seed)
        sig = bytearray(approval_crypto.sign(b"approval", seed, pk))
        sig[0] ^= 0x01
        self.assertFalse(approval_crypto.verify(b"approval", bytes(sig), pk))

    def test_malformed_inputs_rejected(self):
        self.assertFalse(approval_crypto.verify_hex(b"m", "zz", PUB))
        self.assertFalse(approval_crypto.verify_hex(b"m", "00" * 64, "00" * 32))


class TestTrustedHumanApproval(unittest.TestCase):
    def test_complete_but_unsigned_forged_human_fails(self):
        # THE required negative: every field complete, approver_principal=HUMAN,
        # but no trusted human signature -> MUST fail.
        rec = _rec()  # complete, expires_at future, HUMAN principal, no signature
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertFalse(r["satisfied"])
        self.assertIn("APPROVAL_SIGNATURE_MISSING", r["issues"])

    def test_valid_signed_credential_passes(self):
        # R1-B TRUST ROOT: a fully-bound credential (real change digest, unique
        # approval_id/nonce, valid UTC window) verified against an EXTERNAL trust
        # root + protected ledger passes; project config alone cannot grant it.
        rec = tf.signed_valid(key_id=KEY_ID, project_id="secproj")
        r = validate_approval(rec, _req(), trust_root=tf.trust_root({KEY_ID: PUB}),
                              ledger=tf.fresh_ledger())
        self.assertTrue(r["satisfied"], r["issues"])

    def test_invalid_approved_at_timestamp_fails(self):
        rec = issue_signed_approval(_rec(approved_at="not-a-timestamp"),
                                    "governance:full", SEED, KEY_ID)
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertIn("APPROVAL_TIMESTAMP_INVALID:approved_at", r["issues"])

    def test_invalid_expires_at_timestamp_fails(self):
        rec = issue_signed_approval(_rec(expires_at="garbage"),
                                    "governance:full", SEED, KEY_ID)
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertIn("APPROVAL_TIMESTAMP_INVALID:expires_at", r["issues"])

    def test_missing_expires_at_fails(self):
        rec = issue_signed_approval(_rec(expires_at=None),
                                    "governance:full", SEED, KEY_ID)
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertIn("APPROVAL_FIELD_MISSING:expires_at", r["issues"])

    def test_expired_credential_fails(self):
        rec = issue_signed_approval(_rec(expires_at="2020-01-01T00:00:00Z"),
                                    "governance:full", SEED, KEY_ID)
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertIn("APPROVAL_EXPIRED", r["issues"])
        self.assertFalse(r["satisfied"])

    def test_untrusted_signer_fails(self):
        rec = _signed()  # signed by KEY_ID, but trust store does not contain it
        r = validate_approval(rec, _req(), trust_store={"other-key": PUB})
        self.assertIn("APPROVAL_UNTRUSTED_SIGNER", r["issues"])

    def test_empty_trust_store_fails(self):
        r = validate_approval(_signed(), _req(), trust_store={})
        self.assertIn("APPROVAL_UNTRUSTED_SIGNER", r["issues"])

    def test_tampered_signature_fails(self):
        rec = _signed()
        bad = ("0" if rec.signature[0] != "0" else "1") + rec.signature[1:]
        rec = ApprovalRecord(**{**rec.to_dict(), "signature": bad})
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertIn("APPROVAL_SIGNATURE_INVALID", r["issues"])

    def test_scope_changed_after_signing_fails(self):
        rec = _signed(scope="module:x")
        rec = ApprovalRecord(**{**rec.to_dict(), "scope": "module:other"})
        r = validate_approval(rec, _req(scope="module:other"), trust_store=TRUST)
        self.assertIn("APPROVAL_SIGNATURE_INVALID", r["issues"])

    def test_action_mismatch_fails(self):
        rec = _signed(action="governance:full")
        r = validate_approval(rec, _req(action="governance:quick"), trust_store=TRUST)
        self.assertIn("APPROVAL_SIGNATURE_INVALID", r["issues"])

    def test_task_mismatch_fails(self):
        rec = _signed(task_id="T1")
        r = validate_approval(rec, _req(task_id="T2"), trust_store=TRUST)
        self.assertIn("APPROVAL_TASK_MISMATCH", r["issues"])

    def test_project_mismatch_fails(self):
        rec = _signed(project_id="secproj")
        r = validate_approval(rec, _req(project_id="other"), trust_store=TRUST)
        self.assertIn("APPROVAL_PROJECT_MISMATCH", r["issues"])

    def test_risk_downgrade_fails(self):
        rec = _signed(risk="HIGH")
        r = validate_approval(rec, _req(tier="CRITICAL"), trust_store=TRUST)
        self.assertIn("APPROVAL_RISK_MISMATCH", r["issues"])

    def test_ai_principal_with_signature_still_rejected(self):
        rec = issue_signed_approval(_rec(approver_principal=AI_PRINCIPAL),
                                    "governance:full", SEED, KEY_ID)
        r = validate_approval(rec, _req(), trust_store=TRUST)
        self.assertIn("AI_CANNOT_APPROVE_HIGH_RISK", r["issues"])

    def test_trust_store_loader_public_only(self):
        with tempfile.TemporaryDirectory(prefix="hermes-verify-trust-") as d:
            p = Path(d) / "approval-trust.yaml"
            p.write_text(f"trusted_approvers:\n  {KEY_ID}:\n    public_key: {PUB}\n",
                         encoding="utf-8")
            store = load_trust_store(p)
            self.assertEqual(store.get(KEY_ID), PUB)
            self.assertEqual(load_trust_store(Path(d) / "absent.yaml"), {})


# --------------------------------------------------------------------------- #
# R1-A — automatic risk identification cannot be bypassed
# --------------------------------------------------------------------------- #
class TestAutoRiskCannotBeBypassed(unittest.TestCase):
    def test_cli_no_auto_risk_flag_removed(self):
        import importlib.util
        import inspect
        spec = importlib.util.spec_from_file_location("aegis_cli", SCRIPTS / "aegis.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # run_governance must not accept an auto_risk override at all.
        self.assertNotIn("auto_risk", inspect.signature(run_governance).parameters)
        # the real CLI must reject --no-auto-risk (unknown argument -> SystemExit 2).
        with self.assertRaises(SystemExit) as cm:
            mod.main(["run", "--no-auto-risk"])
        self.assertEqual(cm.exception.code, 2)

    def test_resolve_unions_supplied_with_git(self):
        with tempfile.TemporaryDirectory(prefix="hermes-verify-ev-") as d:
            root = Path(d)
            _git(root, "init", "-q")
            (root / "keep.txt").write_text("base", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "b")
            (root / "SecurityConfig.java").write_text("auth", encoding="utf-8")
            _git(root, "add", "SecurityConfig.java")
            ev = resolve_change_evidence(root, supplied_files=[])  # forged empty
            self.assertIn("SecurityConfig.java", ev["files"])
            self.assertFalse(ev["uncertain"])

    def test_no_git_baseline_is_uncertain(self):
        with tempfile.TemporaryDirectory(prefix="hermes-verify-nogit-") as d:
            ev = resolve_change_evidence(Path(d), supplied_files=["README.md"])
            self.assertTrue(ev["uncertain"])


class TestRunGovernanceEvidence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-verify-secrun-"))
        (self.tmp / ".aegis").mkdir()
        self.cfg = self.tmp / ".aegis" / "aegis-project.yaml"
        self.cfg.write_text(CONFIG, encoding="utf-8")
        self.empty = CheckerRegistry([])
        _git(self.tmp, "init", "-q")
        _git(self.tmp, "add", ".aegis/aegis-project.yaml")
        _git(self.tmp, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")

    def _run(self, **kw):
        return run_governance(self.cfg, registry=self.empty, **kw)

    def test_empty_forged_evidence_cannot_hide_high(self):
        # real HIGH change staged in Git; caller supplies an EMPTY changed-files.
        f = self.tmp / "alpha" / "src" / "main" / "java" / "com" / "demo" / "SecurityConfig.java"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("@PreAuthorize changed", encoding="utf-8")
        _git(self.tmp, "add", ".")
        r = self._run(proposed_tier="LOW", changed_files=[], diff_text="")
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertTrue(r.approval_required)

    def test_low_plus_empty_evidence_cannot_bypass_critical(self):
        f = self.tmp / "db" / "x.sql"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("DROP DATABASE prod;", encoding="utf-8")
        _git(self.tmp, "add", ".")
        r = self._run(proposed_tier="LOW", changed_files=[])
        self.assertEqual(r.risk_tier, "CRITICAL")

    def test_clean_baseline_low_stays_low(self):
        r = self._run(changed_files=["README.md"], diff_text="fix typo")
        self.assertEqual(r.risk_tier, "LOW")
        self.assertFalse(r.approval_required)

    def test_forged_unsigned_human_approval_blocks_high(self):
        f = self.tmp / "alpha" / "src" / "main" / "java" / "com" / "demo" / "SecurityConfig.java"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("auth", encoding="utf-8")
        _git(self.tmp, "add", ".")
        # complete HUMAN-looking record but NO trusted signature, no trust anchor.
        r = self._run(changed_files=["alpha/src/main/java/com/demo/SecurityConfig.java"],
                      task_id="T1", scope="module:x", approval=_rec(project_id="secproj"))
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)


# --------------------------------------------------------------------------- #
# R2-A — mandatory artifact identity / digest
# --------------------------------------------------------------------------- #
class TestArtifactMandatoryIdentity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r2a-")
        self.root = Path(self.tmp.name)
        self.run_id = new_run_id()

    def tearDown(self):
        self.tmp.cleanup()

    def _base(self):
        return stamp_artifact(
            {"execution_status": "COMPLETED", "summary": {"scanned_files": 3},
             "findings": []},
            run_id=self.run_id, project_id="proj", checker_id="fake",
            execution_status="COMPLETED", scanned_files=3)

    def _write_verify(self, report):
        p = self.root / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report), encoding="utf-8")
        return verify_artifact(self.root, REL, run_id=self.run_id,
                               project_id="proj", checker_id="fake",
                               run_start_ts=time.time() - 5)

    def test_valid_artifact_trusted(self):
        _, issues = self._write_verify(self._base())
        self.assertEqual(issues, [])

    def test_delete_run_id_fails(self):
        rep = self._base(); del rep["run_id"]
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_FIELD_MISSING:run_id", issues)

    def test_delete_project_id_fails(self):
        rep = self._base(); del rep["project_id"]
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_FIELD_MISSING:project_id", issues)

    def test_delete_checker_id_fails(self):
        rep = self._base(); del rep["checker_id"]
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_FIELD_MISSING:checker_id", issues)

    def test_delete_execution_status_fails(self):
        rep = self._base(); del rep["execution_status"]
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_FIELD_MISSING:execution_status", issues)

    def test_delete_digest_fails(self):
        rep = self._base(); del rep["artifact_digest"]
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_FIELD_MISSING:artifact_digest", issues)

    def test_tamper_then_delete_digest_fails(self):
        rep = self._base()
        rep["summary"]["scanned_files"] = 999  # tamper
        del rep["artifact_digest"]             # then drop the digest to "hide" it
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_FIELD_MISSING:artifact_digest", issues)

    def test_invalid_execution_status_fails(self):
        rep = self._base()
        rep["execution_status"] = "TOTALLY_BOGUS"
        rep = stamp_artifact(rep, run_id=self.run_id, project_id="proj",
                             checker_id="fake", execution_status="TOTALLY_BOGUS",
                             scanned_files=3)
        _, issues = self._write_verify(rep)
        self.assertIn("ARTIFACT_STATUS_INVALID", issues)

    def test_legal_statuses_accepted(self):
        for status in ("COMPLETED", "COMPLETED_WITH_FINDINGS", "BLOCKED",
                       "UNKNOWN", "SKIPPED", "FAILED", "PASS"):
            self.assertIn(status, LEGAL_EXECUTION_STATUSES)


# --------------------------------------------------------------------------- #
# R2-B — quarantine failure protection + scan-count verification (scheduler)
# --------------------------------------------------------------------------- #
class TestSchedulerClosure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r2b-")
        self.root = Path(self.tmp.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        self.project = self.root / "proj"
        self.project.mkdir()
        shutil.copy(SCRIPTS / "gate-check.py", self.scripts / "gate-check.py")
        self.run_id = new_run_id()

    def tearDown(self):
        self.tmp.cleanup()

    def _spec(self, required=True):
        return CheckerSpec("fake", "fake-check.py", required=required,
                           scan_checker=True, artifact_relpath=REL)

    def _checker(self, body):
        (self.scripts / "fake-check.py").write_text(body, encoding="utf-8")

    def _run(self, required=True, run_id=None):
        return run_checker(self._spec(required), self.scripts, self.project, {},
                           run_id=run_id or self.run_id, run_start_ts=time.time(),
                           project_id="proj")

    def _stamped_writes(self, scanned_expr="3", status="COMPLETED"):
        self._checker(
            "import json,os,sys\n"
            f"sys.path.insert(0, {str(AEGIS)!r})\n"
            "from core.engine.artifact import stamp_artifact\n"
            "os.chdir(os.environ['AEGIS_RUNTIME_ROOT'])\n"
            "os.makedirs('.aegis/assessments/fake',exist_ok=True)\n"
            f"d = {{'execution_status':'{status}','summary':{{'scanned_files':{scanned_expr}}},'findings':[]}}\n"
            "d = stamp_artifact(d, run_id=os.environ['AEGIS_RUN_ID'], project_id='proj',\n"
            "                 checker_id='fake', execution_status=d['execution_status'],\n"
            "                 scanned_files=d['summary'].get('scanned_files'))\n"
            f"open('{REL}','w').write(json.dumps(d))\n"
            "sys.exit(0)\n")

    def test_run_directory_failure_blocks_required(self):
        # The run directory is a file. Never fall back to the existing shared report.
        p = self.project / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self._old()), encoding="utf-8")
        blocker = self.project / ".aegis" / "state" / "runs" / self.run_id
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("i am a file, not a dir", encoding="utf-8")
        self._checker("import sys\nsys.exit(0)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "RUN_DIRECTORY_UNAVAILABLE")
        self.assertIsNone(out.command)
        self.assertTrue(p.exists())  # old artifact NOT deleted

    def test_run_directory_failure_optional_unknown(self):
        p = self.project / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self._old()), encoding="utf-8")
        blocker = self.project / ".aegis" / "state" / "runs" / self.run_id
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("file", encoding="utf-8")
        self._checker("import sys\nsys.exit(0)\n")
        out = self._run(required=False)
        self.assertEqual(out.state, GateState.UNKNOWN)
        self.assertEqual(out.reason, "RUN_DIRECTORY_UNAVAILABLE")
        self.assertIsNone(out.command)

    def _old(self):
        return {"execution_status": "COMPLETED", "summary": {"scanned_files": 3}}

    def test_quarantine_failure_raises_directly(self):
        p = self.project / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8")
        blocker = self.project / ".aegis" / "state" / "runs" / "qrun"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("file", encoding="utf-8")
        with self.assertRaises(QuarantineError):
            quarantine_artifact(self.project, REL, "qrun")

    def test_quarantine_preserves_old_artifact(self):
        p = self.project / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps(self._old())
        p.write_text(original, encoding="utf-8")
        dest = quarantine_artifact(self.project, REL, self.run_id)
        self.assertIsNotNone(dest)
        self.assertEqual(dest.read_text(encoding="utf-8"), original)
        self.assertFalse(p.exists())

    def test_scan_count_missing_blocks(self):
        # scan checker, exit 0, artifact present but NO scanned_files anywhere.
        self._checker(
            "import json,os,sys\n"
            f"sys.path.insert(0, {str(AEGIS)!r})\n"
            "from core.engine.artifact import stamp_artifact\n"
            "os.chdir(os.environ['AEGIS_RUNTIME_ROOT'])\n"
            "os.makedirs('.aegis/assessments/fake',exist_ok=True)\n"
            "d = {'execution_status':'COMPLETED','summary':{},'findings':[]}\n"
            "d = stamp_artifact(d, run_id=os.environ['AEGIS_RUN_ID'], project_id='proj',\n"
            "                 checker_id='fake', execution_status='COMPLETED')\n"
            f"open('{REL}','w').write(json.dumps(d))\n"
            "sys.exit(0)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "SCAN_COUNT_UNVERIFIED")

    def test_zero_scan_blocks(self):
        self._stamped_writes(scanned_expr="0")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "ZERO_SCAN")

    def test_normal_scan_passes(self):
        self._stamped_writes(scanned_expr="3")
        out = self._run()
        self.assertEqual(out.state, GateState.PASS)

    def test_foreign_run_id_blocks(self):
        self._checker(
            "import json,os,sys\n"
            f"sys.path.insert(0, {str(AEGIS)!r})\n"
            "from core.engine.artifact import stamp_artifact\n"
            "os.chdir(os.environ['AEGIS_RUNTIME_ROOT'])\n"
            "os.makedirs('.aegis/assessments/fake',exist_ok=True)\n"
            "d = {'execution_status':'COMPLETED','summary':{'scanned_files':3},'findings':[]}\n"
            "d = stamp_artifact(d, run_id='FOREIGN-RUN', project_id='proj',\n"
            "                 checker_id='fake', execution_status='COMPLETED', scanned_files=3)\n"
            f"open('{REL}','w').write(json.dumps(d))\n"
            "sys.exit(0)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertIn("ARTIFACT_RUN_MISMATCH", out.reason)


if __name__ == "__main__":
    unittest.main()
