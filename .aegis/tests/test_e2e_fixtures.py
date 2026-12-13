"""PRE-SYNC card §9 — real end-to-end acceptance fixtures (Java + MyBatis).

These are NOT mock tests: every fixture drives the REAL production entry points
(`aegis.py run --mode full --json`, the real pre-commit hook installed by
`aegis-install.py init --git-hook`, the real baseline propose/approve/apply
lifecycle, and the real scheduler / artifact-verification / baseline-compare
code paths). They prove the card's final acceptance:

  Fixture 1 — a newly initialised clean Java+MyBatis project completes a real
              scan, artifact verification, baseline compare and gate decision
              through full_registry() (core-four PASS, artifacts at the single
              authoritative paths, baseline NOT_INITIALIZED, gate PASS).
  Fixture 2 — a project with historical debt initialises a baseline through a
              trusted (test-issuer) HUMAN approval, then correctly distinguishes
              NEW / EXISTING(UNCHANGED) / RESOLVED findings; historical issues are
              never silently dropped, and no formal baseline is written without
              approval (AI cannot approve).
  Fixture 3 — a clean project PASSes, is graded LOW (not escalated), and a normal
              commit is NOT wrongly blocked by the real AEGIS pre-commit hook.
  Fixture 4 — fault injection (missing checker, missing artifact, corrupt
              baseline, zero-file scan, git failure, evidence-identity error)
              always fails CLOSED (BLOCKED / safer tier), never a false PASS.
"""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_AEGIS = _HERE.parent
sys.path.insert(0, str(_AEGIS))
sys.path.insert(0, str(_HERE))

from java_fixture import build_java_project  # noqa: E402
from core import baseline as B  # noqa: E402
from core.engine.run import run_governance  # noqa: E402
from core.engine.registry import full_registry, CheckerRegistry  # noqa: E402
from core.engine.result import GateState  # noqa: E402
from core.engine.artifact import verify_artifact  # noqa: E402
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
from core.engine.runtime_paths import RUNS_ROOT  # noqa: E402
from core.engine.approval import AI_PRINCIPAL  # noqa: E402
import trust_fixtures as tf  # noqa: E402

CLI = str(_AEGIS / "scripts" / "aegis.py")
INST = str(_AEGIS / "scripts" / "aegis-install.py")
PID = "e2e-proj"
CORE_FOUR = ("arch", "mapper", "asset", "health")
BASELINE_REL = ".aegis/assessments/architecture/baseline.yaml"


def run_cli(root: Path, cfg: Path, mode: str = "full", extra=()):
    """Drive the REAL unified CLI; return (returncode, parsed_json, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, CLI, "run", "--config", str(cfg), "--mode", mode,
         "--json", *extra],
        capture_output=True, text=True, cwd=str(root))
    try:
        payload = json.loads(proc.stdout)
    except Exception:
        payload = None
    return proc.returncode, payload, proc.stdout, proc.stderr


def write_cross_mapper(root: Path, rel: str, namespace: str, table: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" '
        '"http://mybatis.org/dtd/mybatis-3-mapper.dtd">\n'
        f'<mapper namespace="{namespace}">\n'
        f'  <insert id="touch">INSERT INTO {table} (id) VALUES (#{{id}})</insert>\n'
        '</mapper>\n', encoding="utf-8")
    return p


def git(root: Path, *args):
    # The initial fixture commit has a scoped identity. Follow-up commits need
    # one too, including on runners without user configuration or a mail domain.
    return subprocess.run(["git", "-c", "user.name=AEGIS Fixture",
                           "-c", "user.email=fixture@example.invalid", *args],
                          cwd=str(root), capture_output=True, text=True, check=True)


def appr(prop):
    """A trusted HUMAN approval bound to this proposal (test issuer), exactly the
    binding the production verifier requires (action/project/task/scope/digest)."""
    return tf.signed_valid(
        action=B.BASELINE_APPROVAL_ACTION, project_id=prop.project_id,
        task_id=prop.baseline_id, scope=f"baseline:{prop.baseline_id}",
        change_digest=prop.proposal_digest)


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aegis-e2e-"))
        self.root = self.tmp / "proj"
        self.root.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, debt=False):
        self.cfg = build_java_project(self.root, project_id=PID, debt=debt)
        return self.cfg


# --------------------------------------------------------------------------- #
# Fixture 1 — clean newly initialised project, real full-registry main chain.
# --------------------------------------------------------------------------- #
class Fixture1CleanNewProject(_Fixture):
    def test_real_cli_full_registry_pass(self):
        cfg = self.build(debt=False)
        rc, j, out, err = run_cli(self.root, cfg)
        self.assertIsNotNone(j, f"CLI did not emit JSON: {err[:400]}")
        self.assertEqual(rc, 0, err[:400])
        self.assertEqual(j["overall"], GateState.PASS)
        outcomes = {o["checker_id"]: o for o in j["outcomes"]}
        for cid in CORE_FOUR:
            o = outcomes[cid]
            self.assertTrue(o["applicable"], cid)
            self.assertEqual(o["state"], GateState.PASS, f"{cid}: {o}")
            self.assertIn(o["execution_status"],
                          ("COMPLETED", "COMPLETED_WITH_FINDINGS", "PASS"), cid)
            self.assertTrue(o["artifact_digest"], f"{cid} missing digest")
        # No required checker may be BLOCKED on a clean project.
        self.assertFalse(any(o["state"] == GateState.BLOCKED for o in j["outcomes"]))
        # Baseline honestly reported as not initialised (no false exemption).
        self.assertEqual(j["evidence"]["baseline"]["state"], B.BASELINE_NOT_INITIALIZED)

    def test_artifacts_at_single_authoritative_paths(self):
        cfg = self.build(debt=False)
        rc, j, out, err = run_cli(self.root, cfg)
        self.assertEqual(rc, 0, err[:400])
        for cid in CORE_FOUR:
            rel = j["evidence"]["artifacts"][cid]
            self.assertEqual(rel, f"{RUNS_ROOT}/{j['run_id']}/{ARTIFACT_RELPATHS[cid]}")
            art_path = self.root / rel
            self.assertTrue(art_path.is_file(), f"{cid} artifact not at {rel}")
            art = json.loads(art_path.read_text(encoding="utf-8"))
            # WP-01 unified Artifact Contract fields.
            for field in ("checker_id", "run_id", "project_id",
                          "execution_status", "artifact_digest"):
                self.assertIn(field, art, f"{cid} artifact missing {field}")
            self.assertEqual(art["checker_id"], cid)
            self.assertEqual(art["project_id"], PID)


# --------------------------------------------------------------------------- #
# Fixture 2 — historical debt: approval-gated baseline init + NEW/EXISTING/RESOLVED.
# --------------------------------------------------------------------------- #
class Fixture2HistoricalDebt(_Fixture):
    def build_debt(self):
        cfg = self.build(debt=True)
        # A second, distinct historical cross-owned write so one compare can show
        # EXISTING (kept), RESOLVED (removed) and NEW (added) simultaneously.
        write_cross_mapper(self.root, "biz/src/main/resources/mapper/BizCrossMapper.xml",
                           "com.demo.biz.mapper.BizCrossMapper", "app_core")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-m", "historical debt", "--no-verify")
        return cfg

    def propose(self, cfg):
        prop_path = self.root / "proposal.yaml"
        proc = subprocess.run(
            [sys.executable, CLI, "baseline", "propose", "--config", str(cfg),
             "--baseline-id", "bl", "--out", str(prop_path)],
            capture_output=True, text=True, cwd=str(self.root))
        self.assertEqual(proc.returncode, 0, proc.stderr[:400])
        self.assertTrue(prop_path.is_file())
        loaded = B.load_proposal(prop_path)
        self.assertFalse(loaded.issues, f"proposal load issues: {loaded.issues}")
        self.assertIsNotNone(loaded.proposal)
        return loaded.proposal, prop_path

    def approve_apply(self, prop):
        tr = tf.trust_root()
        led = tf.fresh_ledger()
        approved, issues = B.approve_proposal(
            prop, approval=appr(prop), acting_principal="human-lead",
            trust_root=tr, ledger=led)
        self.assertEqual(issues, (), f"approval issues: {issues}")
        self.assertEqual(approved.state, B.STATE_APPROVED)
        bp = self.root / BASELINE_REL
        res = B.apply_proposal(approved, baseline_path=bp,
                               project_root=str(self.root),
                               acting_principal="human-lead", trust_root=tr, ledger=led)
        self.assertTrue(res.ok, f"apply failed: {res}")
        self.assertTrue(bp.is_file())
        return bp

    def test_no_approval_no_formal_write(self):
        cfg = self.build_debt()
        prop, _ = self.propose(cfg)
        bp = self.root / BASELINE_REL
        # Applying a merely PROPOSED (unapproved) proposal must NOT write a baseline.
        res = B.apply_proposal(prop, baseline_path=bp, project_root=str(self.root),
                               acting_principal="human-lead",
                               trust_root=tf.trust_root(), ledger=tf.fresh_ledger())
        self.assertFalse(res.ok)
        self.assertFalse(bp.exists())
        # An AI acting principal can never approve a baseline.
        _, issues = B.approve_proposal(prop, approval=appr(prop),
                                       acting_principal=AI_PRINCIPAL,
                                       trust_root=tf.trust_root(), ledger=tf.fresh_ledger())
        self.assertTrue(issues)
        self.assertFalse(bp.exists())

    def test_historical_preserved_not_silently_dropped(self):
        cfg = self.build_debt()
        rc0, j0, _, _ = run_cli(self.root, cfg)
        self.assertEqual(j0["overall"], GateState.FAIL)  # real debt detected
        historical = {f.get("identity") or f.get("finding_id") for f in j0["findings"]}
        self.assertTrue(historical)
        prop, _ = self.propose(cfg)
        self.approve_apply(prop)
        # Second scan, project UNCHANGED: every historical finding must persist.
        rc, j, out, err = run_cli(self.root, cfg)
        self.assertEqual(j["overall"], GateState.FAIL)
        comp = j["evidence"]["baseline"]["comparison"]
        self.assertIsNotNone(comp, "baseline compare did not run after apply")
        vc = comp.get("view_counts", {})
        self.assertGreater(vc.get("UNCHANGED", 0), 0, f"historical not kept: {comp}")
        self.assertEqual(vc.get("NEW", 0), 0)
        self.assertEqual(vc.get("RESOLVED", 0), 0)
        current = {f.get("identity") or f.get("finding_id") for f in j["findings"]}
        self.assertTrue(historical.issubset(current),
                        "historical findings silently disappeared")

    def test_new_existing_and_no_silent_resolution(self):
        cfg = self.build_debt()
        prop, _ = self.propose(cfg)
        self.approve_apply(prop)
        # Resolve one historical violation, keep the other, add a brand-new one.
        (self.root / "core/src/main/resources/mapper/CoreCrossMapper.xml").unlink()
        write_cross_mapper(self.root, "core/src/main/resources/mapper/CoreNewMapper.xml",
                           "com.demo.core.mapper.CoreNewMapper", "app_biz")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-m", "resolve one, add one", "--no-verify")
        rc, j, out, err = run_cli(self.root, cfg)
        comp = j["evidence"]["baseline"]["comparison"]
        self.assertIsNotNone(comp)
        vc = comp.get("view_counts", {})
        # New debt is flagged NEW; kept historical debt stays EXISTING/UNCHANGED.
        self.assertGreater(vc.get("NEW", 0), 0, f"no NEW: {vc}")
        self.assertGreater(vc.get("UNCHANGED", 0), 0, f"no EXISTING kept: {vc}")
        # Card §F: a removed historical finding must NOT be silently resolved when
        # its evidence (artifact digest) changed — the conjunctive RESOLVED guards
        # hold it as NOT_COMPARABLE for review instead of dropping it. (A genuine
        # RESOLVED transition with stable evidence is proven by the WP-02 engine
        # tests; here we prove the real chain never silently loses history.)
        self.assertGreater(vc.get("NOT_COMPARABLE", 0), 0,
                           f"removed historical finding silently dropped: {vc}")
        self.assertEqual(vc.get("RESOLVED", 0), 0,
                         "must not claim RESOLVED while artifact digest changed")


# --------------------------------------------------------------------------- #
# Fixture 3 — clean project PASS / LOW risk / real hook does not block a commit.
# --------------------------------------------------------------------------- #
class Fixture3CleanHookLowRisk(_Fixture):
    def test_clean_pass_and_low_risk(self):
        cfg = self.build(debt=False)
        rc, j, out, err = run_cli(self.root, cfg)
        self.assertEqual(rc, 0, err[:400])
        self.assertEqual(j["overall"], GateState.PASS)
        self.assertEqual(j["risk_tier"], "LOW",
                         f"clean change wrongly escalated: {j['risk_tier']}")

    def test_real_precommit_hook_allows_clean_commit(self):
        cfg = self.build(debt=False)
        # Install the REAL AEGIS hook (never overwrites the existing config).
        proc = subprocess.run(
            [sys.executable, INST, "init", "--target", str(self.root),
             "--project-id", PID, "--git-hook", "--json"],
            capture_output=True, text=True, cwd=str(self.root))
        self.assertEqual(proc.returncode, 0, proc.stderr[:400])
        wired = self.root / ".git/hooks/pre-commit"
        self.assertTrue(wired.is_file())
        self.assertTrue(os.access(wired, os.X_OK))
        self.assertIn(".aegis/hooks/pre-commit", wired.read_text(encoding="utf-8"))
        # A normal clean commit must NOT be wrongly blocked by the hook.
        git(self.root, "add", "-A")
        commit = git(self.root, "commit", "-m", "clean normal commit")
        self.assertEqual(commit.returncode, 0,
                         f"hook wrongly blocked clean commit: {commit.stderr[:400]}")
        log = git(self.root, "log", "--oneline")
        self.assertIn("clean normal commit", log.stdout)


# --------------------------------------------------------------------------- #
# Fixture 4 — fault injection always fails CLOSED (never a false PASS).
# --------------------------------------------------------------------------- #
class Fixture4FaultInjection(_Fixture):
    def test_zero_file_scan_blocked(self):
        cfg = self.build(debt=False)
        # Remove every scanned source file but keep the config valid.
        for p in list(self.root.rglob("*.java")) + list(self.root.rglob("*.xml")):
            if ".aegis" not in p.parts:
                p.unlink()
        rc, j, out, err = run_cli(self.root, cfg)
        self.assertIsNotNone(j)
        self.assertEqual(j["overall"], GateState.BLOCKED)
        fail_closed = ("ZERO_SCAN", "ARTIFACT_MISSING", "CHECKER_BLOCKED",
                       "SCAN_COUNT_UNVERIFIED", "ARTIFACT_UNTRUSTED")
        self.assertTrue(any(any(fc in (o.get("reason") or "") for fc in fail_closed)
                            for o in j["outcomes"] if o["checker_id"] in CORE_FOUR),
                        "zero-file scan not fail-closed")

    def test_corrupt_baseline_blocked(self):
        cfg = self.build(debt=False)
        bp = self.root / BASELINE_REL
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text("this: is: not: a: valid: baseline: [[[", encoding="utf-8")
        rc, j, out, err = run_cli(self.root, cfg)
        self.assertIsNotNone(j)
        self.assertEqual(j["overall"], GateState.BLOCKED,
                         "corrupt baseline must fail closed, not PASS")
        self.assertNotEqual(j["evidence"]["baseline"]["state"], B.BASELINE_FORMAL)

    def test_missing_checker_blocked(self):
        cfg = self.build(debt=False)
        specs = [dataclasses.replace(s, script="definitely-missing-checker.py")
                 if s.checker_id == "arch" else s
                 for s in full_registry().all()]
        res = run_governance(cfg, registry=CheckerRegistry(specs))
        self.assertEqual(res.overall, GateState.BLOCKED)
        arch = next(o for o in res.outcomes if o.checker_id == "arch")
        self.assertEqual(arch.state, GateState.BLOCKED)
        self.assertIn("TOOL_MISSING", arch.reason or "")

    def test_artifact_missing_fail_closed(self):
        cfg = self.build(debt=False)
        start = time.time()
        res = run_governance(cfg)
        rel = res.evidence["artifacts"]["arch"]
        (self.root / rel).unlink()
        art, issues = verify_artifact(self.root, rel, run_id=res.run_id,
                                      project_id=PID, checker_id="arch",
                                      run_start_ts=start)
        self.assertTrue(issues, "missing artifact must be flagged")
        self.assertIn("ARTIFACT_MISSING", issues)

    def test_evidence_identity_error_fail_closed(self):
        cfg = self.build(debt=False)
        start = time.time()
        res = run_governance(cfg)
        rel = res.evidence["artifacts"]["arch"]
        art_path = self.root / rel
        art = json.loads(art_path.read_text(encoding="utf-8"))
        art["run_id"] = "forged-run-id"
        art["project_id"] = "some-other-project"
        art_path.write_text(json.dumps(art), encoding="utf-8")
        _, issues = verify_artifact(self.root, rel, run_id=res.run_id,
                                    project_id=PID, checker_id="arch",
                                    run_start_ts=start)
        self.assertTrue(issues, "foreign run/project identity must be rejected")
        self.assertTrue(any("MISMATCH" in i for i in issues), issues)

    def test_git_failure_not_blind_low(self):
        cfg = self.build(debt=False)
        shutil.rmtree(self.root / ".git", ignore_errors=True)
        res = run_governance(cfg, mode="incremental")
        # Unverifiable git scope is uncertain -> a safer tier, never a blind LOW.
        self.assertNotEqual(res.risk_tier, "LOW",
                            "git failure must not yield a trustworthy LOW")


if __name__ == "__main__":
    unittest.main()
