#!/usr/bin/env python3
"""AEGIS v1.1 WP-H — unified governance engine tests.

Real execution: scheduler tests run REAL checker subprocesses against a temp
scripts dir (the production gate-check.py classifier is copied in, so the
classification authority is the real one, not a reimplementation). Pure-logic
tests exercise the production functions directly. Nothing depends on a business
project; all fixtures are temporary.
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.engine import (  # noqa: E402
    GateState, CheckerOutcome, aggregate_gate, default_registry, CheckerRegistry,
    CheckerSpec, assess_risk, load_risk_policy, validate_approval,
    ApprovalRecord, ApprovalRequirement, AI_PRINCIPAL, HUMAN_PRINCIPAL,
)
from core.engine.scheduler import run_checker, schedule_checkers  # noqa: E402
from core.engine.evidence import build_evidence, make_trace_id  # noqa: E402

SCRIPTS = AEGIS / "scripts"


def _outcome(cid, state, applicable=True, required=True):
    return CheckerOutcome(cid, state, applicable=applicable, required=required)


class TestGateAggregation(unittest.TestCase):
    def test_pass_with_skipped_is_pass(self):
        self.assertEqual(aggregate_gate([_outcome("a", GateState.PASS),
                                         _outcome("b", GateState.SKIPPED, applicable=False)]),
                         GateState.PASS)

    def test_blocked_dominates_pass(self):
        self.assertEqual(aggregate_gate([_outcome("a", GateState.PASS),
                                         _outcome("b", GateState.BLOCKED)]),
                         GateState.BLOCKED)

    def test_fail_dominates_review_and_pass(self):
        self.assertEqual(aggregate_gate([_outcome("a", GateState.PASS),
                                         _outcome("b", GateState.REVIEW),
                                         _outcome("c", GateState.FAIL)]),
                         GateState.FAIL)

    def test_unknown_dominates_review(self):
        self.assertEqual(aggregate_gate([_outcome("a", GateState.REVIEW),
                                         _outcome("b", GateState.UNKNOWN)]),
                         GateState.UNKNOWN)

    def test_all_skipped_is_skipped_not_pass(self):
        self.assertEqual(aggregate_gate([_outcome("a", GateState.SKIPPED, applicable=False)]),
                         GateState.SKIPPED)

    def test_empty_is_skipped(self):
        self.assertEqual(aggregate_gate([]), GateState.SKIPPED)

    def test_review_over_pass(self):
        self.assertEqual(aggregate_gate([_outcome("a", GateState.PASS),
                                         _outcome("b", GateState.REVIEW)]),
                         GateState.REVIEW)


class TestRegistry(unittest.TestCase):
    def test_default_registry_has_core_checkers(self):
        ids = [s.checker_id for s in default_registry().all()]
        self.assertEqual(ids, ["arch", "mapper", "asset", "health"])

    def test_applicability_gated_by_technology(self):
        reg = default_registry()
        tech_off = {"java": {"enabled": False}, "mybatis": {"enabled": False}}
        applicable = [s.checker_id for s in reg.applicable(tech_off)]
        self.assertNotIn("arch", applicable)
        self.assertNotIn("mapper", applicable)
        self.assertIn("asset", applicable)  # always applicable

    def test_duplicate_checker_id_rejected(self):
        reg = CheckerRegistry([CheckerSpec("x", "x.py")])
        with self.assertRaises(ValueError):
            reg.register(CheckerSpec("x", "y.py"))


class TestRiskGrading(unittest.TestCase):
    def setUp(self):
        self.policy = load_risk_policy()

    def test_critical_hard_trigger_forces_critical(self):
        r = assess_risk("LOW", ["destructive_production_data_change"], self.policy)
        self.assertEqual(r["effective_tier"], "CRITICAL")

    def test_high_hard_trigger_forces_high(self):
        r = assess_risk("LOW", ["public_contract_breaking_change"], self.policy)
        self.assertEqual(r["effective_tier"], "HIGH")

    def test_agent_cannot_downgrade_below_trigger(self):
        r = assess_risk("LOW", ["disabling_security_control"], self.policy)
        self.assertEqual(r["effective_tier"], "CRITICAL")
        self.assertFalse(r["downgraded"])

    def test_highest_tier_wins(self):
        r = assess_risk("MEDIUM", ["public_contract_breaking_change",
                                   "irreversible_production_action"], self.policy)
        self.assertEqual(r["effective_tier"], "CRITICAL")

    def test_uncertain_bumps_to_high(self):
        r = assess_risk("LOW", [], self.policy, uncertain=True)
        self.assertEqual(r["effective_tier"], "HIGH")


class TestApproval(unittest.TestCase):
    def _rec(self, **kw):
        base = dict(applicant="ai-agent", owner="lead", scope="module:x",
                    reason="need change", risk="HIGH", compensation="rollback plan",
                    approver="human-lead", review_condition="recheck in 7d",
                    approver_principal=HUMAN_PRINCIPAL)
        base.update(kw)
        return ApprovalRecord(**base)

    def test_low_tier_not_required(self):
        req = ApprovalRequirement("LOW", "x")
        self.assertFalse(req.required)
        self.assertTrue(validate_approval(None, req)["satisfied"])

    def test_high_requires_approval(self):
        req = ApprovalRequirement("HIGH", "x")
        self.assertTrue(req.required)
        self.assertFalse(validate_approval(None, req)["satisfied"])

    def test_human_approval_satisfies(self):
        req = ApprovalRequirement("CRITICAL", "x")
        self.assertTrue(validate_approval(self._rec(), req, AI_PRINCIPAL)["satisfied"])

    def test_ai_cannot_approve_high_risk(self):
        req = ApprovalRequirement("HIGH", "x")
        res = validate_approval(self._rec(approver_principal=AI_PRINCIPAL), req, AI_PRINCIPAL)
        self.assertFalse(res["satisfied"])
        self.assertIn("AI_CANNOT_APPROVE_HIGH_RISK", res["issues"])

    def test_ai_self_approval_forbidden(self):
        req = ApprovalRequirement("HIGH", "x")
        res = validate_approval(self._rec(approver="ai-agent"), req, AI_PRINCIPAL)
        self.assertFalse(res["satisfied"])
        self.assertIn("AI_SELF_APPROVAL_FORBIDDEN", res["issues"])

    def test_missing_fields_fail(self):
        req = ApprovalRequirement("HIGH", "x")
        res = validate_approval(self._rec(compensation=""), req, AI_PRINCIPAL)
        self.assertFalse(res["satisfied"])
        self.assertIn("APPROVAL_FIELD_MISSING:compensation", res["issues"])


class TestSchedulerFailClosed(unittest.TestCase):
    """Real subprocess scheduling against a temp scripts dir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-engine-")
        self.root = Path(self.tmp.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        self.project = self.root / "proj"
        self.project.mkdir()
        # real classifier authority, copied (not reimplemented)
        shutil.copy(SCRIPTS / "gate-check.py", self.scripts / "gate-check.py")

    def tearDown(self):
        self.tmp.cleanup()

    def _spec(self, cid="fake", script="fake-check.py", **kw):
        return CheckerSpec(cid, script, **kw)

    def _write_checker(self, body):
        (self.scripts / "fake-check.py").write_text(body, encoding="utf-8")

    def _scan_stub(self, relpath, scanned):
        # R2-A: stamp a fully-identified, digested artifact this run so the only
        # variable under test is the scan count (zero vs. real), not missing fields.
        aegis = str(Path(__file__).resolve().parent.parent)
        directory = str(Path(relpath).parent)
        return (
            "import json,os,sys\n"
            f"sys.path.insert(0, {aegis!r})\n"
            "from core.engine.artifact import stamp_artifact\n"
            "os.chdir(os.environ['AEGIS_RUNTIME_ROOT'])\n"
            f"os.makedirs({directory!r},exist_ok=True)\n"
            f"d = {{'execution_status':'COMPLETED','summary':{{'scanned_files':{scanned}}},'findings':[]}}\n"
            "d = stamp_artifact(d, run_id=os.environ.get('AEGIS_RUN_ID',''),\n"
            "                 project_id=os.environ.get('AEGIS_PROJECT_ID',''),\n"
            "                 checker_id=os.environ.get('AEGIS_CHECKER_ID','fake'),\n"
            f"                 execution_status='COMPLETED', scanned_files={scanned})\n"
            f"open({relpath!r},'w').write(json.dumps(d))\n"
            "print('FAKE_SCAN: PASS')\nsys.exit(0)\n")

    def test_missing_required_tool_is_blocked(self):
        spec = self._spec(script="does-not-exist.py", required=True)
        out = run_checker(spec, self.scripts, self.project, {})
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "TOOL_MISSING")

    def test_missing_optional_tool_is_skipped(self):
        spec = self._spec(script="does-not-exist.py", required=False)
        out = run_checker(spec, self.scripts, self.project, {})
        self.assertEqual(out.state, GateState.SKIPPED)

    def test_not_applicable_is_skipped(self):
        spec = self._spec(requires_technology="mybatis")
        out = run_checker(spec, self.scripts, self.project, {"mybatis": {"enabled": False}})
        self.assertEqual(out.state, GateState.SKIPPED)
        self.assertFalse(out.applicable)

    def test_zero_scan_never_pass(self):
        # checker exits 0 but reports zero scanned files -> BLOCKED, not PASS.
        # R2: the checker writes its OWN fully-stamped artifact this run.
        rel = ".aegis/assessments/architecture/fake-scan.json"
        self._write_checker(self._scan_stub(rel, 0))
        spec = self._spec(scan_checker=True, artifact_relpath=rel)
        out = run_checker(spec, self.scripts, self.project, {}, project_id="proj")
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "ZERO_SCAN")

    def test_timeout_is_blocked(self):
        self._write_checker("import time\ntime.sleep(5)\n")
        spec = self._spec(required=True)
        out = run_checker(spec, self.scripts, self.project, {}, timeout=1)
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "EXECUTION_TIMEOUT")

    def test_clean_pass_with_files(self):
        # R2: the checker writes its OWN fresh, fully-stamped artifact this run.
        rel = ".aegis/assessments/architecture/fake-scan.json"
        self._write_checker(self._scan_stub(rel, 3))
        spec = self._spec(scan_checker=True, artifact_relpath=rel)
        out = run_checker(spec, self.scripts, self.project, {}, project_id="proj")
        self.assertEqual(out.state, GateState.PASS)


class TestEvidence(unittest.TestCase):
    def test_evidence_has_digest_and_checkers(self):
        with tempfile.TemporaryDirectory(prefix="hermes-verify-ev-") as d:
            cfg = Path(d) / "aegis-project.yaml"
            cfg.write_text("schema_version: 1\n", encoding="utf-8")
            outs = [_outcome("arch", GateState.PASS)]
            ev = build_evidence("proj", "full", cfg, outs, GateState.PASS, "LOW")
            self.assertEqual(ev["schema"], "aegis-evidence/1")
            self.assertTrue(ev["config_digest"])
            self.assertEqual(ev["checkers"][0]["checker_id"], "arch")
            tid = make_trace_id("proj", "full", ev["config_digest"])
            self.assertTrue(tid.startswith("trace-"))


if __name__ == "__main__":
    unittest.main()