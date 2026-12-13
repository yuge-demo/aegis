#!/usr/bin/env python3
"""AEGIS WP-05 — Trusted Runner package acceptance tests (card §6).

Genuine assertions against the REAL engine authority (load_trust_context /
run_governance) and the REAL CLI via subprocess — no mocked happy paths:

  * bundle -> HMAC attestation roundtrip verifies (ok=True), inline + file;
  * tampered bundle / wrong secret / missing attestation => ok=False;
  * in-project provider file rejected (runner AND engine);
  * group/world-writable or wrong-owner protected file rejected (runner AND engine);
  * missing Trust Context => HIGH/CRITICAL stay BLOCKED (real fixture project,
    engine API + real `aegis-trusted-runner.py run-local` subprocess exit 4);
  * diagnostics never leak the runner secret or the private seed;
  * protected ledger init checks permission AND owner;
  * local runner end-to-end produces an attested env the engine accepts and a
    signed HIGH approval is consumed exactly once (replay rejected);
  * the GitHub Actions reference workflow keeps agent/runner step isolation.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))
sys.path.insert(0, str(HERE))

import yaml  # noqa: E402

import trust_fixtures as tf  # noqa: E402
from core.trust import runner as tr  # noqa: E402
from core.engine.approval_trust import (  # noqa: E402
    ApprovalLedger, compute_attestation, load_trust_context,
)
from core.engine.registry import CheckerRegistry  # noqa: E402
from core.engine.risk import resolve_change_evidence, change_evidence_digest  # noqa: E402
from core.engine.run import run_governance  # noqa: E402

CLI = AEGIS / "scripts" / "aegis-trusted-runner.py"
WORKFLOW = AEGIS / "runners" / "github-actions" / "aegis-trusted-approval.yml"
PR_SCAN = AEGIS / "runners" / "github-actions" / "aegis-pr-scan.yml"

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

CF = ["alpha/src/main/java/com/demo/SecurityConfig.java"]


def _fixture_project(prefix="hermes-wp05-proj-"):
    """Real fixture project: config + git baseline (same shape as R1-B tests)."""
    proj = Path(tempfile.mkdtemp(prefix=prefix))
    (proj / ".aegis").mkdir()
    cfg = proj / ".aegis" / "aegis-project.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")

    def git(*a):
        subprocess.run(["git", "-C", str(proj), *a], capture_output=True, text=True)

    git("init", "-q")
    git("add", ".aegis/aegis-project.yaml")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return proj, cfg


class _Base(unittest.TestCase):
    def setUp(self):
        self.proj, self.cfg = _fixture_project()
        self.ext = Path(tempfile.mkdtemp(prefix="hermes-wp05-ext-"))
        self.addCleanup(shutil.rmtree, self.proj, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.ext, ignore_errors=True)
        # Stands in for a CI protected runner secret (never a real credential).
        self.secret = "wp05-" + uuid.uuid4().hex
        self.approvers = {tf.KEY_ID: tf.PUB}

    def bundle(self, ledger_path=None, source_identity="wp05-test-runner",
               trusted_run_id=None):
        return tr.generate_bundle(
            self.approvers, source_identity=source_identity,
            trusted_run_id=trusted_run_id or ("run-" + uuid.uuid4().hex),
            ledger_path=ledger_path if ledger_path is not None
            else self.ext / "ledger.db")

    def cli(self, *args, env=None):
        e = dict(os.environ)
        if env:
            e.update(env)
        return subprocess.run([sys.executable, str(CLI), *args],
                              capture_output=True, text=True, env=e, timeout=120)

    def assertNoLeak(self, text):
        self.assertNotIn(self.secret, text)
        self.assertNotIn(tf.SEED, text)


class TestBundleAttestationRoundtrip(_Base):
    def test_inline_roundtrip_verifies(self):
        b = self.bundle()
        env = tr.build_injection_env(b, self.secret)
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertTrue(ctx.ok, ctx.reason)
        self.assertEqual(ctx.provenance, "trusted-runner")
        self.assertEqual(ctx.keys, {tf.KEY_ID: tf.PUB})
        self.assertEqual(ctx.source_identity, "wp05-test-runner")
        self.assertEqual(ctx.ledger_path, str(self.ext / "ledger.db"))

    def test_file_roundtrip_verifies(self):
        b = self.bundle()
        p = tr.write_protected_bundle(b, self.ext / "bundle.json", self.proj)
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        env = tr.build_injection_env(b, self.secret, bundle_file=p,
                                     owner_uid=os.geteuid())
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertTrue(ctx.ok, ctx.reason)
        self.assertEqual(ctx.provenance, "trusted-runner")

    def test_attestation_reuses_engine_compute(self):
        b = self.bundle()
        self.assertEqual(tr.attest_bundle(b, self.secret),
                         compute_attestation(b, self.secret))

    def test_tampered_inline_bundle_rejected(self):
        b = self.bundle()
        env = tr.build_injection_env(b, self.secret)
        data = json.loads(env["AEGIS_TRUST_PROVIDER"])
        data["trusted_approvers"][tf.KEY_ID]["public_key"] = "ab" * 32
        env["AEGIS_TRUST_PROVIDER"] = json.dumps(data)
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-invalid")

    def test_tampered_file_bundle_rejected(self):
        b = self.bundle()
        p = tr.write_protected_bundle(b, self.ext / "bundle.json", self.proj)
        env = tr.build_injection_env(b, self.secret, bundle_file=p,
                                     owner_uid=os.geteuid())
        data = json.loads(p.read_text(encoding="utf-8"))
        data["source_identity"] = "agent-forged"
        p.write_text(json.dumps(data), encoding="utf-8")
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-invalid")

    def test_wrong_secret_rejected(self):
        b = self.bundle()
        env = tr.build_injection_env(b, self.secret)
        env["AEGIS_TRUST_RUNNER_SECRET"] = "agent-guessed-" + uuid.uuid4().hex
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-invalid")

    def test_missing_attestation_or_secret_rejected(self):
        b = self.bundle()
        env = tr.build_injection_env(b, self.secret)
        no_att = dict(env)
        no_att.pop("AEGIS_TRUST_PROVIDER_ATTESTATION")
        ctx = load_trust_context(no_att, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-missing")
        no_sec = dict(env)
        no_sec.pop("AEGIS_TRUST_RUNNER_SECRET")
        ctx = load_trust_context(no_sec, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-missing")

    def test_unattested_agent_env_is_not_trust(self):
        # An agent can set plain env vars, but without the protected secret it
        # cannot produce an attestation => ordinary env is NOT a trust source.
        b = self.bundle()
        env = {"AEGIS_TRUST_PROVIDER": json.dumps(b)}
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "attestation-missing")

    def test_legacy_trust_root_env_is_not_f1_authority(self):
        legacy = {"AEGIS_APPROVAL_TRUST_ROOT": json.dumps(
            {"trusted_approvers": {tf.KEY_ID: {"public_key": tf.PUB}}})}
        ctx = load_trust_context(legacy, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "absent")

    def test_empty_source_identity_rejected(self):
        # Attested but unidentified: the ENGINE must still refuse (fail-closed).
        b = self.bundle()
        b["source_identity"] = ""
        env = {"AEGIS_TRUST_PROVIDER": json.dumps(b),
               "AEGIS_TRUST_RUNNER_SECRET": self.secret,
               "AEGIS_TRUST_PROVIDER_ATTESTATION":
                   compute_attestation(b, self.secret)}
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "source-unidentified")
        with self.assertRaises(tr.TrustRunnerError):
            self.bundle(source_identity="")

    def test_invalid_approvers_rejected(self):
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.generate_bundle({}, source_identity="s", trusted_run_id="r",
                               ledger_path=self.ext / "l.db")
        self.assertEqual(cm.exception.code, tr.BUNDLE_INVALID)
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.generate_bundle({tf.KEY_ID: "zz" * 32}, source_identity="s",
                               trusted_run_id="r", ledger_path=self.ext / "l.db")
        self.assertEqual(cm.exception.code, tr.BUNDLE_INVALID)

    def test_bundle_carries_public_keys_only(self):
        b = self.bundle()
        text = json.dumps(b)
        self.assertNotIn(tf.SEED, text)
        self.assertIn(tf.PUB, text)
        self.assertEqual(b["trusted_approvers"][tf.KEY_ID], {"public_key": tf.PUB})


class TestProtectedStoreChecks(_Base):
    def test_ledger_in_project_rejected(self):
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.init_protected_ledger(self.proj / ".aegis" / "ledger.db", self.proj)
        self.assertEqual(cm.exception.code, tr.LEDGER_IN_PROJECT)

    def test_bundle_in_project_rejected(self):
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.write_protected_bundle(self.bundle(), self.proj / "bundle.json",
                                      self.proj)
        self.assertEqual(cm.exception.code, tr.BUNDLE_IN_PROJECT)

    def test_workdir_in_project_rejected(self):
        wd = self.proj / "wd"
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.prepare_local_run(self.approvers, project_root=self.proj,
                                 workdir=wd, secret=self.secret)
        self.assertEqual(cm.exception.code, tr.WORKDIR_IN_PROJECT)
        self.assertFalse(wd.exists())

    def test_new_protected_dirs_are_private_with_group_writable_umask(self):
        previous = os.umask(0o002)
        try:
            wd = self.ext / "work"
            tr.prepare_local_run(self.approvers, project_root=self.proj,
                                 workdir=wd, secret=self.secret)
            bundle = self.ext / "keys" / "public.json"
            tr.write_protected_bundle(self.bundle(), bundle, self.proj)
            store = self.ext / "journal" / "ledger.db"
            ledger = tr.init_protected_ledger(store, self.proj)
            ledger._close()
            for path in (wd, bundle.parent, store.parent):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        finally:
            os.umask(previous)

    def test_ledger_dir_group_writable_rejected(self):
        d = self.ext / "gw"
        d.mkdir()
        os.chmod(d, 0o777)
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.init_protected_ledger(d / "ledger.db", self.proj)
        self.assertEqual(cm.exception.code, tr.LEDGER_PERMISSION)

    def test_ledger_dir_wrong_owner_rejected(self):
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.init_protected_ledger(self.ext / "wo" / "ledger.db", self.proj,
                                     expected_uid=os.geteuid() + 1)
        self.assertEqual(cm.exception.code, tr.LEDGER_OWNER)

    def test_bundle_dir_wrong_owner_rejected(self):
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.write_protected_bundle(self.bundle(), self.ext / "wo" / "b.json",
                                      self.proj, expected_uid=os.geteuid() + 1)
        self.assertEqual(cm.exception.code, tr.BUNDLE_OWNER)

    def test_existing_group_writable_ledger_file_rejected(self):
        d = self.ext / "ex"
        d.mkdir()
        os.chmod(d, 0o700)
        f = d / "ledger.db"
        f.write_text("", encoding="utf-8")
        os.chmod(f, 0o666)
        with self.assertRaises(tr.TrustRunnerError) as cm:
            tr.init_protected_ledger(f, self.proj)
        self.assertEqual(cm.exception.code, tr.LEDGER_PERMISSION)

    def test_ledger_init_ok_tightens_perms(self):
        led = tr.init_protected_ledger(self.ext / "ok" / "ledger.db", self.proj)
        try:
            self.assertTrue(led.available)
            self.assertEqual(led.provenance, "protected-sqlite")
            assert led.path is not None
            self.assertEqual(stat.S_IMODE(led.path.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(led.path.stat().st_mode), 0o600)
        finally:
            led._close()

    def test_engine_rejects_in_project_provider_file(self):
        # Simulate an agent placing a "trust bundle" INSIDE the project.
        p = self.proj / ".aegis" / "agent-bundle.json"
        p.write_text(json.dumps(self.bundle()), encoding="utf-8")
        env = {"AEGIS_TRUST_PROVIDER_FILE": str(p),
               "AEGIS_TRUST_RUNNER_SECRET": self.secret,
               "AEGIS_TRUST_PROVIDER_ATTESTATION":
                   compute_attestation(self.bundle(), self.secret),
               "AEGIS_TRUST_OWNER_UID": str(os.geteuid())}
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "in-project-rejected")

    def test_engine_rejects_group_writable_provider_file(self):
        b = self.bundle()
        p = tr.write_protected_bundle(b, self.ext / "bundle.json", self.proj)
        os.chmod(p, 0o666)
        env = tr.build_injection_env(b, self.secret, bundle_file=p,
                                     owner_uid=os.geteuid())
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "permission-rejected")

    def test_engine_rejects_wrong_owner_provider_file(self):
        b = self.bundle()
        p = tr.write_protected_bundle(b, self.ext / "bundle.json", self.proj)
        env = tr.build_injection_env(b, self.secret, bundle_file=p,
                                     owner_uid=os.geteuid() + 1)
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertFalse(ctx.ok)
        self.assertEqual(ctx.reason, "owner-rejected")


class TestLocalRunnerEndToEnd(_Base):
    def test_prepare_local_run_env_accepted_by_engine(self):
        setup = tr.prepare_local_run(self.approvers, project_root=self.proj,
                                     secret=self.secret)
        self.addCleanup(shutil.rmtree, setup.workdir, ignore_errors=True)
        ctx = load_trust_context(setup.env, project_root=self.proj)
        self.assertTrue(ctx.ok, ctx.reason)
        self.assertEqual(ctx.provenance, "trusted-runner")
        self.assertTrue(setup.ledger_path.exists())
        self.assertFalse(tr._inside(setup.workdir, self.proj))
        self.assertEqual(stat.S_IMODE(setup.bundle_file.stat().st_mode), 0o600)
        self.assertIn("AEGIS_TRUST_PROVIDER_FILE", setup.env)
        self.assertIn("AEGIS_TRUST_OWNER_UID", setup.env)

    def test_ephemeral_dev_secret_never_touches_disk(self):
        setup = tr.prepare_local_run(self.approvers, project_root=self.proj)
        self.addCleanup(shutil.rmtree, setup.workdir, ignore_errors=True)
        cred = setup.env["AEGIS_TRUST_RUNNER_SECRET"]
        self.assertGreaterEqual(len(cred), 32)
        ctx = load_trust_context(setup.env, project_root=self.proj)
        self.assertTrue(ctx.ok, ctx.reason)
        for f in setup.workdir.rglob("*"):
            if f.is_file():
                self.assertNotIn(cred, f.read_text(encoding="utf-8", errors="ignore"))

    def test_local_run_satisfies_high_and_replay_rejected(self):
        setup = tr.prepare_local_run(self.approvers, project_root=self.proj,
                                     secret=self.secret)
        self.addCleanup(shutil.rmtree, setup.workdir, ignore_errors=True)
        ev = resolve_change_evidence(self.proj, CF, "auth")
        rec = tf.signed_valid(change_digest=change_evidence_digest(ev))
        with mock.patch.dict(os.environ, setup.env, clear=False):
            r = run_governance(self.cfg, registry=CheckerRegistry([]),
                               changed_files=CF, diff_text="auth",
                               task_id="T1", scope="module:x", approval=rec)
            self.assertEqual(r.risk_tier, "HIGH")
            self.assertTrue(r.approval_satisfied, r.issues)
            r2 = run_governance(self.cfg, registry=CheckerRegistry([]),
                                changed_files=CF, diff_text="auth",
                                task_id="T1", scope="module:x", approval=rec)
            self.assertFalse(r2.approval_satisfied)
            self.assertIn("APPROVAL_ALREADY_CONSUMED", r2.issues)


class TestMissingTrustBlocks(_Base):
    """Trust Context missing => HIGH/CRITICAL BLOCKED (fail-closed, real project)."""

    def _strip_trust_env(self):
        for k in list(os.environ):
            if k.startswith("AEGIS_TRUST_") or k.startswith("AEGIS_APPROVAL"):
                os.environ.pop(k, None)

    def test_high_blocked_without_trust_no_approval(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            self._strip_trust_env()
            r = run_governance(self.cfg, registry=CheckerRegistry([]),
                               proposed_tier="HIGH", changed_files=CF,
                               diff_text="auth", task_id="T1", scope="module:x")
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertTrue(r.approval_required)
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_MISSING", r.issues)

    def test_critical_blocked_without_trust_no_approval(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            self._strip_trust_env()
            r = run_governance(self.cfg, registry=CheckerRegistry([]),
                               triggered_hard_triggers=["disabling_security_control"],
                               changed_files=CF, diff_text="auth",
                               task_id="T1", scope="module:x")
        self.assertEqual(r.risk_tier, "CRITICAL")
        self.assertTrue(r.approval_required)
        self.assertFalse(r.approval_satisfied)

    def test_signed_approval_cannot_bypass_missing_trust(self):
        ev = resolve_change_evidence(self.proj, CF, "auth")
        rec = tf.signed_valid(change_digest=change_evidence_digest(ev))
        with mock.patch.dict(os.environ, {}, clear=False):
            self._strip_trust_env()
            r = run_governance(self.cfg, registry=CheckerRegistry([]),
                               changed_files=CF, diff_text="auth",
                               task_id="T1", scope="module:x", approval=rec)
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertFalse(r.approval_satisfied)
        self.assertIn("APPROVAL_TRUST_ROOT_UNAVAILABLE", r.issues)


class TestDiagnosticsSecretSafety(_Base):
    def test_diagnose_ok_never_leaks(self):
        b = self.bundle()
        env = tr.build_injection_env(b, self.secret)
        report = tr.diagnose(env, project_root=self.proj)
        text = json.dumps(report, ensure_ascii=False)
        self.assertNoLeak(text)
        self.assertNotIn(compute_attestation(b, self.secret), text)
        self.assertTrue(report["trust_context"]["ok"])
        self.assertTrue(report["runner_secret"]["present"])
        self.assertTrue(report["attestation"]["present"])

    def test_diagnose_file_facts(self):
        b = self.bundle()
        p = tr.write_protected_bundle(b, self.ext / "bundle.json", self.proj)
        led = tr.init_protected_ledger(self.ext / "ledger.db", self.proj)
        led._close()
        env = tr.build_injection_env(b, self.secret, bundle_file=p,
                                     owner_uid=os.geteuid())
        report = tr.diagnose(env, project_root=self.proj)
        self.assertNoLeak(json.dumps(report, ensure_ascii=False))
        f = report["provider"]["file"]
        self.assertEqual(f["mode"], "0o600")
        self.assertEqual(f["owner_uid"], os.geteuid())
        self.assertFalse(f["inside_project"])
        self.assertFalse(f["group_or_world_writable"])
        self.assertTrue(report["ledger"]["available"])
        self.assertTrue(report["ledger"]["dir"]["writable"])

    def test_diagnose_absent_context(self):
        report = tr.diagnose({}, project_root=self.proj)
        self.assertFalse(report["trust_context"]["ok"])
        self.assertEqual(report["trust_context"]["reason"], "absent")
        self.assertTrue(report["warnings"])

    def test_diagnose_redacts_secret_even_in_paths(self):
        # Defence in depth: a protected value embedded in a reported path is
        # still scrubbed from every string leaf.
        d = self.ext / self.secret
        d.mkdir(mode=0o700)
        b = self.bundle(ledger_path=d / "ledger.db")
        p = tr.write_protected_bundle(b, d / "bundle.json", self.proj)
        env = tr.build_injection_env(b, self.secret, bundle_file=p,
                                     owner_uid=os.geteuid())
        report = tr.diagnose(env, project_root=self.proj)
        text = json.dumps(report, ensure_ascii=False)
        self.assertNotIn(self.secret, text)
        self.assertIn("[REDACTED]", text)
        self.assertTrue(report["trust_context"]["ok"])

    def test_redact_secrets_basic(self):
        out = tr.redact_secrets("before " + self.secret + " after", [self.secret])
        self.assertNotIn(self.secret, out)
        self.assertIn("[REDACTED]", out)
        # trivially short values are not redacted (would corrupt unrelated text)
        self.assertEqual(tr.redact_secrets("abc", ["abc"]), "abc")

    def test_cli_diagnose_subprocess_no_leak(self):
        b = self.bundle()
        env = tr.build_injection_env(b, self.secret)
        proc = self.cli("diagnose", "--project-root", str(self.proj), env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNoLeak(proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["trust_context"]["ok"])
        self.assertEqual(report["trust_context"]["provenance"], "trusted-runner")


class TestCliSubprocess(_Base):
    def test_init_ledger_cli(self):
        proc = self.cli("init-ledger", "--path", str(self.ext / "ledger.db"),
                        "--project-root", str(self.proj))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        info = json.loads(proc.stdout)
        self.assertTrue(info["ok"])
        self.assertEqual(info["provenance"], "protected-sqlite")
        self.assertEqual(info["dir_mode"], "0o700")
        self.assertTrue(Path(info["path"]).exists())

    def test_init_ledger_in_project_cli_exit2(self):
        proc = self.cli("init-ledger", "--path", str(self.proj / "ledger.db"),
                        "--project-root", str(self.proj))
        self.assertEqual(proc.returncode, 2)
        err = json.loads(proc.stderr)
        self.assertEqual(err["code"], tr.LEDGER_IN_PROJECT)

    def test_gen_bundle_cli_public_only(self):
        proc = self.cli("gen-bundle", "--approver", f"{tf.KEY_ID}={tf.PUB}",
                        "--source-identity", "cli-test", "--run-id", "run-1",
                        "--ledger", str(self.ext / "ledger.db"),
                        "--out", str(self.ext / "bundle.json"),
                        "--project-root", str(self.proj))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        info = json.loads(proc.stdout)
        p = Path(info["path"])
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        text = p.read_text(encoding="utf-8")
        self.assertIn(tf.PUB, text)
        self.assertNotIn(tf.SEED, text)

    def test_gen_bundle_without_approvers_usage_error(self):
        proc = self.cli("gen-bundle", "--source-identity", "s", "--run-id", "r",
                        "--ledger", str(self.ext / "l.db"),
                        "--out", str(self.ext / "b.json"),
                        "--project-root", str(self.proj),
                        env={"AEGIS_TRUST_APPROVER_PUBLIC_KEYS": ""})
        self.assertEqual(proc.returncode, 1)

    def test_cli_bundle_attest_roundtrip_accepted_by_engine(self):
        ledger = self.ext / "ledger.db"
        bundle_file = self.ext / "bundle.json"
        att_file = self.ext / "attestation.txt"
        p1 = self.cli("init-ledger", "--path", str(ledger),
                      "--project-root", str(self.proj))
        self.assertEqual(p1.returncode, 0, p1.stderr)
        p2 = self.cli("gen-bundle", "--approver", f"{tf.KEY_ID}={tf.PUB}",
                      "--source-identity", "cli-roundtrip", "--run-id", "run-9",
                      "--ledger", str(ledger), "--out", str(bundle_file),
                      "--project-root", str(self.proj))
        self.assertEqual(p2.returncode, 0, p2.stderr)
        p3 = self.cli("attest", "--bundle", str(bundle_file), "--out", str(att_file),
                      env={"AEGIS_TRUST_RUNNER_SECRET": self.secret})
        self.assertEqual(p3.returncode, 0, p3.stderr)
        self.assertNoLeak(p3.stdout + p3.stderr)
        att = json.loads(p3.stdout)["attestation"]
        b = json.loads(bundle_file.read_text(encoding="utf-8"))
        self.assertEqual(att, compute_attestation(b, self.secret))
        self.assertEqual(att_file.read_text(encoding="utf-8").strip(), att)
        env = {"AEGIS_TRUST_PROVIDER_FILE": str(bundle_file),
               "AEGIS_TRUST_RUNNER_SECRET": self.secret,
               "AEGIS_TRUST_PROVIDER_ATTESTATION": att,
               "AEGIS_TRUST_OWNER_UID": str(os.geteuid()),
               "AEGIS_APPROVAL_LEDGER": str(ledger)}
        ctx = load_trust_context(env, project_root=self.proj)
        self.assertTrue(ctx.ok, ctx.reason)

    def test_attest_without_secret_exit2(self):
        b = self.bundle()
        p = tr.write_protected_bundle(b, self.ext / "bundle.json", self.proj)
        env = {k: v for k, v in os.environ.items()
               if k != "AEGIS_TRUST_RUNNER_SECRET"}
        proc = subprocess.run([sys.executable, str(CLI), "attest",
                               "--bundle", str(p)],
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stderr)["code"], tr.SECRET_MISSING)

    def _change_inputs(self):
        cf_file = self.ext / "changed-files.txt"
        cf_file.write_text("\n".join(CF) + "\n", encoding="utf-8")
        diff_file = self.ext / "change.diff"
        diff_file.write_text("auth", encoding="utf-8")
        return cf_file, diff_file

    def test_run_local_high_without_approval_blocked_exit4(self):
        cf_file, diff_file = self._change_inputs()
        proc = self.cli("run-local", "--config", str(self.cfg),
                        "--project-root", str(self.proj),
                        "--approver", f"{tf.KEY_ID}={tf.PUB}",
                        "--tier", "HIGH",
                        "--changed-files", str(cf_file),
                        "--diff-file", str(diff_file),
                        "--task-id", "T1", "--scope", "module:x",
                        env={"AEGIS_TRUST_RUNNER_SECRET": self.secret})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("AEGIS_APPROVAL: REQUIRED_NOT_SATISFIED", proc.stdout)
        self.assertIn("DEVELOPMENT-VERIFICATION ONLY", proc.stderr)
        self.assertNoLeak(proc.stdout + proc.stderr)

    def test_run_local_with_signed_approval_passes_then_replay_blocked(self):
        cf_file, diff_file = self._change_inputs()
        ev = resolve_change_evidence(self.proj, CF, "auth")
        rec = tf.signed_valid(change_digest=change_evidence_digest(ev))
        approval_file = self.ext / "approval.json"
        approval_file.write_text(json.dumps(rec.to_dict()), encoding="utf-8")
        wd = self.ext / "wd"  # SAME workdir => same ledger across both runs
        base = ["run-local", "--config", str(self.cfg),
                "--project-root", str(self.proj),
                "--approver", f"{tf.KEY_ID}={tf.PUB}",
                "--workdir", str(wd),
                "--tier", "HIGH",
                "--changed-files", str(cf_file),
                "--diff-file", str(diff_file),
                "--task-id", "T1", "--scope", "module:x",
                "--approval", str(approval_file)]
        env = {"AEGIS_TRUST_RUNNER_SECRET": self.secret}
        p1 = self.cli(*base, env=env)
        # A bare fixture has no baseline artifacts, so the overall gate may be
        # BLOCKED for that ORTHOGONAL reason — the approval dimension is what
        # WP-05 asserts here: first run must NOT fail approval (exit 4) and must
        # actually consume the signed approval in the protected ledger.
        self.assertNotEqual(p1.returncode, 4, p1.stdout + p1.stderr)
        self.assertNotIn("APPROVAL_", p1.stdout)
        self.assertIn("DEVELOPMENT-VERIFICATION ONLY", p1.stderr)
        self.assertNoLeak(p1.stdout + p1.stderr)
        led = ApprovalLedger(wd / "ledger.db", self.proj)
        try:
            self.assertTrue(led.available)
            self.assertTrue(led.is_consumed(rec.approval_id, rec.nonce))
        finally:
            led._close()
        p2 = self.cli(*base, env=env)
        self.assertEqual(p2.returncode, 4, p2.stdout + p2.stderr)
        self.assertIn("APPROVAL_ALREADY_CONSUMED", p2.stdout)
        self.assertNoLeak(p2.stdout + p2.stderr)

    def test_run_local_refuses_in_project_workdir(self):
        proc = self.cli("run-local", "--config", str(self.cfg),
                        "--project-root", str(self.proj),
                        "--approver", f"{tf.KEY_ID}={tf.PUB}",
                        "--workdir", str(self.proj / "wd"),
                        env={"AEGIS_TRUST_RUNNER_SECRET": self.secret})
        self.assertEqual(proc.returncode, 2)
        # stderr carries the DEV-ONLY banner first; the JSON error is the last line.
        err = json.loads(proc.stderr.strip().splitlines()[-1])
        self.assertEqual(err["code"], tr.WORKDIR_IN_PROJECT)


class TestWorkflowIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.data = yaml.safe_load(cls.text)

    def test_agent_job_no_environment_no_secrets(self):
        # P0-B: the untrusted agent job lives in the pull_request PR-scan workflow.
        pr = yaml.safe_load(PR_SCAN.read_text(encoding="utf-8"))
        agent = pr["jobs"]["agent"]
        self.assertNotIn("environment", agent)
        self.assertNotIn("secrets.", yaml.dump(agent))

    def test_trusted_job_protected_environment_and_order(self):
        gate = self.data["jobs"]["trusted-gate"]
        self.assertEqual(gate["environment"], "aegis-trusted")
        # P0-B: workflow_run gate has no in-workflow `needs` (upstream is a
        # separate workflow); provenance is validated by the fail-closed guard.
        names = [s.get("name", "") for s in gate["steps"]]
        self.assertTrue(any("ledger" in n for n in names))
        self.assertTrue(any("attestation" in n for n in names))
        self.assertTrue(any(n.startswith("Gate") for n in names))

    def test_least_privilege_permissions(self):
        # actions: read is required to download the upstream run artifact.
        self.assertEqual(self.data["permissions"],
                         {"contents": "read", "actions": "read"})
        for job in self.data["jobs"].values():
            self.assertEqual(job["permissions"],
                             {"contents": "read", "actions": "read"})

    def test_trigger_is_workflow_run_not_pr(self):
        # P0-B: trusted gate authority is the default-branch workflow_run version.
        on = self.data.get("on", self.data.get(True))
        self.assertIn("workflow_run", on)
        self.assertNotIn("pull_request", on)
        self.assertNotIn("pull_request_target", on)

    def test_protected_paths_outside_workspace(self):
        gate = self.data["jobs"]["trusted-gate"]
        self.assertIn("runner.temp", gate["env"]["AEGIS_TRUST_DIR"])
        gate_step = [s for s in gate["steps"]
                     if s.get("name", "").startswith("Gate")][0]
        self.assertIn("AEGIS_TRUST_PROVIDER_FILE", gate_step["env"])
        self.assertIn("secrets.", yaml.dump(gate_step["env"]))


class TestDeliverablesPresent(unittest.TestCase):
    def test_card_deliverables_exist(self):
        for rel in ("core/trust/__init__.py", "core/trust/runner.py",
                    "scripts/aegis-trusted-runner.py",
                    "runners/github-actions/aegis-trusted-approval.yml",
                    "runners/local/README.md", "runners/local/run-local-example.sh",
                    "docs/trusted-runner-manual.md",
                    "tests/test_wp05_trusted_runner.py"):
            self.assertTrue((AEGIS / rel).is_file(), rel)

    def test_manual_dev_only_and_idp_kms_steps(self):
        text = (AEGIS / "docs" / "trusted-runner-manual.md").read_text(encoding="utf-8")
        self.assertIn("DEVELOPMENT-VERIFICATION ONLY", text)
        self.assertIn("UNCONNECTED", text)
        self.assertIn("IdP", text)
        self.assertIn("KMS", text)
        self.assertIn("最小权限", text)
        self.assertIn("步骤隔离", text)


if __name__ == "__main__":
    unittest.main()
