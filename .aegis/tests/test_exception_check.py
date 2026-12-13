"""Tests for WP-G exception-check.py (behavior exception lifecycle validator).

Style mirrors tests/test_engine.py and tests/test_health_check.py: tempfile
fixtures, REAL checker subprocesses, importlib for the hyphenated script,
assertions on real artifacts and exit codes. No mocks.

Covers the WP-G contract:
  complete valid exception = COMPLETED (exit 0); missing field = WARNING
  finding; expired exception = WARNING finding; AI approval of HIGH/CRITICAL =
  BLOCKING (exit 2); registry absent = SKIPPED (exit 0); malformed = BLOCKED
  (exit 4); risk floor / hard triggers / uncertainty reuse core.engine.risk;
  approval semantics reuse core.engine.approval; scheduler integration maps
  SKIPPED / REVIEW / FAIL exactly like the unified engine expects.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

AEGIS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_ROOT))

SCRIPT = AEGIS_ROOT / "scripts" / "exception-check.py"
SCRIPTS_DIR = AEGIS_ROOT / "scripts"
ARTIFACT_REL = ".aegis/assessments/behavior/exception-scan.json"

CONFIG = """\
schema_version: 1
project:
  project_id: behavior-fixture
  project_name: Behavior Fixture
  root: ".."
modules:
  - module_id: core
    module_path: "core"
    kind: library
"""

_MOD_CACHE = {}


def checker_module():
    """Load the hyphenated script as a module (bootstrap runs for real)."""
    if "mod" not in _MOD_CACHE:
        spec = importlib.util.spec_from_file_location("exception_check", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _MOD_CACHE["mod"] = mod
    return _MOD_CACHE["mod"]


def entry(eid="EX-001", risk="LOW", **overrides):
    """A complete, valid exception entry (human approval by default)."""
    base = {
        "id": eid,
        "applicant": "ai-agent",
        "owner": "human-lead",
        "scope": "module:core / example deviation",
        "reason": "temporary deviation needed for the fixture",
        "risk": risk,
        "compensation": "targeted regression plus a follow-up cleanup task",
        "approval_record": {
            "approver": "human-lead",
            "approver_principal": "HUMAN",
            "approved_at": "2026-11-20",
        },
        "review_condition": "re-review within 30 days or on boundary change",
    }
    base.update(overrides)
    return base


def ai_approved(**overrides):
    # approver != applicant: isolates AI_CANNOT_APPROVE_HIGH_RISK from the
    # separate AI_SELF_APPROVAL_FORBIDDEN rule (covered by its own test).
    ar = {"approver": "ai-reviewer", "approver_principal": "AI"}
    return entry(approval_record=ar, **overrides)


class Project:
    def __init__(self, root: Path):
        self.root = root
        (root / ".aegis").mkdir(parents=True)
        (root / "core").mkdir()
        self.config = root / ".aegis" / "aegis-project.yaml"
        self.config.write_text(CONFIG, encoding="utf-8")
        self.registry = root / ".aegis" / "governance" / "registries" / "exceptions.yaml"

    def write_registry(self, entries=None, text=None):
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            self.registry.write_text(text, encoding="utf-8")
        else:
            doc = {"version": 1, "exceptions": entries if entries is not None else []}
            self.registry.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")

    def run(self, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config", str(self.config),
             "--json", *extra],
            capture_output=True, text=True, timeout=120,
        )

    def artifact_path(self):
        return self.root / ARTIFACT_REL

    def artifact(self, relpath=ARTIFACT_REL):
        return json.loads((self.root / relpath).read_text(encoding="utf-8"))


class FixtureTestCase(unittest.TestCase):
    def make(self) -> Project:
        tmp = tempfile.TemporaryDirectory(prefix="aegis-wpg-test-")
        self.addCleanup(tmp.cleanup)
        return Project(Path(tmp.name))

    def codes(self, report):
        return [f["code"] for f in report["findings"]]

    def finding(self, report, code):
        hits = [f for f in report["findings"] if f["code"] == code]
        self.assertTrue(hits, f"expected finding {code}; got {self.codes(report)}")
        return hits[0]


class TestCompleted(FixtureTestCase):
    def test_valid_low_exception_completed(self):
        p = self.make()
        p.write_registry([entry()])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["findings"], [])
        self.assertEqual(art["summary"]["exceptions_total"], 1)
        self.assertEqual(art["summary"]["exceptions_valid"], 1)
        self.assertEqual(art["checker"], "behavior")

    def test_valid_high_exception_human_approval_completed(self):
        p = self.make()
        p.write_registry([entry(risk="HIGH")])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "COMPLETED")

    def test_valid_critical_exception_human_approval_completed(self):
        p = self.make()
        p.write_registry([entry(risk="CRITICAL")])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "COMPLETED")

    def test_empty_registry_completed(self):
        p = self.make()
        p.write_registry([])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["exceptions_total"], 0)

    def test_multiple_valid_entries(self):
        p = self.make()
        p.write_registry([entry("EX-001"), entry("EX-002", risk="MEDIUM"),
                          entry("EX-003", risk="HIGH")])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["summary"]["exceptions_total"], 3)
        self.assertEqual(art["summary"]["exceptions_valid"], 3)


class TestWarningFindings(FixtureTestCase):
    def test_missing_field_is_warning_finding(self):
        p = self.make()
        e = entry()
        del e["compensation"]
        p.write_registry([e])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        f = self.finding(art, "FIELD_MISSING")
        self.assertEqual(f["severity"], "WARNING")
        self.assertEqual(f["field"], "compensation")

    def test_missing_multiple_fields_all_flagged(self):
        p = self.make()
        e = entry()
        del e["owner"]
        del e["reason"]
        p.write_registry([e])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        fields = {f["field"] for f in art["findings"] if f["code"] == "FIELD_MISSING"}
        self.assertEqual(fields, {"owner", "reason"})

    def test_missing_risk_defaults_to_high_for_approval(self):
        # Fail-closed: no declared risk => approval gating at HIGH; a complete
        # HUMAN approval still satisfies it, leaving only the field warning.
        p = self.make()
        e = entry()
        del e["risk"]
        p.write_registry([e])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        f = self.finding(art, "FIELD_MISSING")
        self.assertEqual(f["field"], "risk")

    def test_expired_expires_at_is_warning(self):
        p = self.make()
        p.write_registry([entry(expires_at=date.today() - timedelta(days=1))])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        f = self.finding(art, "EXPIRED")
        self.assertEqual(f["severity"], "WARNING")
        self.assertEqual(art["summary"]["expired_exceptions"], 1)

    def test_expired_review_date_is_warning(self):
        p = self.make()
        p.write_registry([entry(review_date=date.today() - timedelta(days=30))])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.finding(p.artifact(), "EXPIRED")

    def test_future_dates_not_expired(self):
        p = self.make()
        p.write_registry([entry(expires_at=date.today() + timedelta(days=30),
                                review_date=date.today() + timedelta(days=10))])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "COMPLETED")

    def test_expiry_today_is_not_expired(self):
        p = self.make()
        p.write_registry([entry(expires_at=date.today())])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "COMPLETED")


class TestBlockingFindings(FixtureTestCase):
    def test_ai_approver_high_is_blocking(self):
        p = self.make()
        p.write_registry([ai_approved(risk="HIGH")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "FAILED")
        f = self.finding(art, "AI_CANNOT_APPROVE_HIGH_RISK")
        self.assertEqual(f["severity"], "BLOCKING")
        self.assertEqual(f["risk_tier"], "HIGH")
        self.assertEqual(art["summary"]["blocking_findings"], 1)

    def test_ai_approver_critical_is_blocking(self):
        p = self.make()
        p.write_registry([ai_approved(risk="CRITICAL")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        art = p.artifact()
        self.finding(art, "AI_CANNOT_APPROVE_HIGH_RISK")
        self.assertEqual(art["execution_status"], "FAILED")

    def test_ai_self_approval_is_blocking(self):
        # approver == applicant while the acting principal is AI: forbidden
        # even if the record claims a HUMAN principal.
        p = self.make()
        p.write_registry([entry(risk="HIGH", applicant="ai-agent",
                                approval_record={"approver": "ai-agent",
                                                 "approver_principal": "HUMAN"})])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "AI_SELF_APPROVAL_FORBIDDEN")

    def test_ai_principal_and_self_approval_both_flagged(self):
        p = self.make()
        p.write_registry([entry(risk="HIGH", applicant="ai-agent",
                                approval_record={"approver": "ai-agent",
                                                 "approver_principal": "AI"})])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        art = p.artifact()
        self.finding(art, "AI_CANNOT_APPROVE_HIGH_RISK")
        self.finding(art, "AI_SELF_APPROVAL_FORBIDDEN")
        self.assertEqual(art["summary"]["blocking_findings"], 2)

    def test_low_tier_ai_approver_not_blocking(self):
        # LOW is autonomous: the engine does not require human approval.
        p = self.make()
        p.write_registry([ai_approved(risk="LOW")])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "COMPLETED")

    def test_missing_approval_record_high_is_blocking(self):
        p = self.make()
        e = entry(risk="HIGH")
        del e["approval_record"]
        p.write_registry([e])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        art = p.artifact()
        self.finding(art, "APPROVAL_MISSING")
        self.finding(art, "FIELD_MISSING")  # registry field contract also flagged

    def test_missing_shared_field_high_is_blocking_via_engine(self):
        p = self.make()
        e = entry(risk="HIGH")
        del e["compensation"]
        p.write_registry([e])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        art = p.artifact()
        f = self.finding(art, "APPROVAL_FIELD_MISSING:compensation")
        self.assertEqual(f["severity"], "BLOCKING")

    def test_invalid_risk_tier_is_blocking(self):
        p = self.make()
        p.write_registry([entry(risk="SUPER_HIGH")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "RISK_TIER_INVALID")

    def test_approval_record_not_mapping_high_is_blocking(self):
        p = self.make()
        p.write_registry([entry(risk="HIGH", approval_record="approved")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "APPROVAL_RECORD_INVALID")

    def test_missing_principal_high_is_blocking(self):
        p = self.make()
        p.write_registry([entry(risk="HIGH",
                                approval_record={"approver": "human-lead"})])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "APPROVAL_PRINCIPAL_INVALID")

    def test_invalid_expiry_date_is_blocking(self):
        p = self.make()
        p.write_registry([entry(expires_at="soon")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "EXPIRY_DATE_INVALID")

    def test_unknown_hard_trigger_is_blocking(self):
        p = self.make()
        p.write_registry([entry(hard_triggers=["not_a_real_trigger"])])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "HARD_TRIGGER_UNKNOWN")

    def test_hard_triggers_wrong_type_is_blocking(self):
        p = self.make()
        p.write_registry([entry(hard_triggers="cross_module_boundary_change")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "HARD_TRIGGERS_INVALID")


class TestRiskFloorReusesEngine(FixtureTestCase):
    def test_hard_trigger_forces_critical_over_declared_low(self):
        # The executing agent may NOT downgrade: declared LOW + a CRITICAL hard
        # trigger => effective CRITICAL, so AI approval is blocking.
        p = self.make()
        p.write_registry([ai_approved(risk="LOW",
                                      hard_triggers=["destructive_production_data_change"])])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        f = self.finding(p.artifact(), "AI_CANNOT_APPROVE_HIGH_RISK")
        self.assertEqual(f["risk_tier"], "CRITICAL")

    def test_hard_trigger_high_with_human_approval_completed(self):
        p = self.make()
        p.write_registry([entry(risk="LOW",
                                hard_triggers=["cross_module_boundary_change"])])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "COMPLETED")

    def test_uncertain_bumps_low_to_high(self):
        p = self.make()
        p.write_registry([ai_approved(risk="LOW", uncertain=True)])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        f = self.finding(p.artifact(), "AI_CANNOT_APPROVE_HIGH_RISK")
        self.assertEqual(f["risk_tier"], "HIGH")

    def test_uncertain_wrong_type_is_blocking(self):
        p = self.make()
        p.write_registry([entry(uncertain="yes-please")])
        cp = p.run()
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.finding(p.artifact(), "UNCERTAIN_INVALID")


class TestSkippedAndBlocked(FixtureTestCase):
    def test_registry_absent_is_skipped_not_pass(self):
        p = self.make()
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertTrue(art["reasons"])
        self.assertEqual(art["summary"]["exceptions_total"], 0)
        self.assertEqual(art["findings"], [])

    def test_malformed_yaml_is_blocked(self):
        p = self.make()
        p.write_registry(text="exceptions: [1, 2\n")
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(art["reasons"])

    def test_top_level_not_mapping_is_blocked(self):
        p = self.make()
        p.write_registry(text="- a\n- b\n")
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_missing_exceptions_key_is_blocked(self):
        p = self.make()
        p.write_registry(text="version: 1\n")
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_entry_not_mapping_is_blocked(self):
        p = self.make()
        p.write_registry(text="version: 1\nexceptions:\n  - just-a-string\n")
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_duplicate_exception_id_is_blocked(self):
        p = self.make()
        p.write_registry([entry("EX-DUP"), entry("EX-DUP")])
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_missing_id_is_blocked(self):
        p = self.make()
        e = entry()
        del e["id"]
        p.write_registry([e])
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_unknown_entry_key_is_blocked(self):
        p = self.make()
        p.write_registry([entry(compensaton="typo of compensation")])
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_duplicate_yaml_key_is_blocked(self):
        p = self.make()
        p.write_registry(text="version: 1\nversion: 1\nexceptions: []\n")
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("DUPLICATE_YAML_KEY" in r for r in art["reasons"]))

    def test_registry_path_is_directory_is_blocked(self):
        p = self.make()
        p.registry.mkdir(parents=True)
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(p.artifact()["execution_status"], "BLOCKED")

    def test_invalid_config_is_blocked_without_artifact(self):
        p = self.make()
        p.config.write_text("schema_version: 99\n", encoding="utf-8")
        cp = p.run()
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertFalse(p.artifact_path().exists())
        out = json.loads(cp.stdout)
        self.assertEqual(out["execution_status"], "BLOCKED")
        self.assertTrue(out["errors"])

    def test_missing_config_is_blocked(self):
        p = self.make()
        cp = subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config",
             str(p.root / "nope.yaml"), "--json"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["execution_status"], "BLOCKED")


class TestCliContract(FixtureTestCase):
    def test_json_stdout_equals_artifact(self):
        p = self.make()
        p.write_registry([entry()])
        cp = p.run()
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout), p.artifact())

    def test_registry_override_path(self):
        p = self.make()
        custom = p.root / "custom-exceptions.yaml"
        custom.write_text(yaml.safe_dump({"version": 1, "exceptions": [entry()]}),
                          encoding="utf-8")
        cp = p.run("--registry", str(custom))
        self.assertEqual(cp.returncode, 0, cp.stderr)
        art = p.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["registry_path"], str(custom))
        self.assertFalse(p.registry.exists())

    def test_artifact_location_is_frozen_relpath(self):
        p = self.make()
        p.write_registry([entry()])
        p.run()
        self.assertTrue(p.artifact_path().is_file())
        self.assertEqual(p.artifact_path(),
                         p.root / ".aegis" / "assessments" / "behavior" / "exception-scan.json")

    def test_human_mode_prints_status(self):
        p = self.make()
        p.write_registry([entry()])
        cp = subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config", str(p.config)],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("COMPLETED", cp.stdout)


class TestDateParsing(unittest.TestCase):
    def test_parse_date_variants(self):
        mod = checker_module()
        d = date(2026, 11, 29)
        self.assertEqual(mod.parse_date(d), (d, None))
        self.assertEqual(mod.parse_date("2026-11-29"), (d, None))
        self.assertEqual(mod.parse_date(datetime(2026, 11, 29, 10, 30)), (d, None))
        parsed, err = mod.parse_date("29/11/2026")
        self.assertIsNone(parsed)
        self.assertIsNotNone(err)
        parsed, err = mod.parse_date(12345)
        self.assertIsNone(parsed)
        self.assertIsNotNone(err)


class TestEngineSchedulerIntegration(FixtureTestCase):
    """Real core.engine.scheduler.run_checker against the real scripts dir.

    Proves the registration descriptor semantics: required=false,
    requires_technology=null, scan_checker=false; SKIPPED when not adopted,
    REVIEW for warning findings, FAIL for blocking findings.
    """

    SPEC_KW = dict(
        checker_id="behavior", script="exception-check.py", args=("scan",),
        required=False, requires_technology=None, scan_checker=False,
        artifact_relpath=ARTIFACT_REL,
    )

    def _run(self, p):
        from core.engine.registry import CheckerSpec
        from core.engine.scheduler import run_checker
        return run_checker(CheckerSpec(**self.SPEC_KW), SCRIPTS_DIR, p.root, {},
                           mode="ci")

    def test_scheduler_skipped_when_registry_absent(self):
        p = self.make()
        out = self._run(p)
        self.assertEqual(out.exit_code, 0)
        self.assertEqual(out.state, "SKIPPED")
        self.assertEqual(out.reason, "NOT_ADOPTED")
        self.assertEqual(p.artifact(out.artifact)["execution_status"], "SKIPPED")

    def test_scheduler_review_on_warning_findings(self):
        p = self.make()
        e = entry()
        del e["compensation"]
        p.write_registry([e])
        out = self._run(p)
        self.assertEqual(out.exit_code, 0)
        self.assertEqual(out.state, "REVIEW")
        self.assertEqual(out.reason, "ADVISORY_FINDINGS")
        self.assertEqual(out.findings_count, 1)
        self.assertEqual(p.artifact(out.artifact)["execution_status"], "COMPLETED_WITH_FINDINGS")

    def test_scheduler_fail_on_blocking_findings(self):
        p = self.make()
        p.write_registry([ai_approved(risk="HIGH")])
        out = self._run(p)
        self.assertEqual(out.exit_code, 2)
        self.assertEqual(out.state, "FAIL")
        self.assertEqual(out.findings_count, 1)
        self.assertEqual(p.artifact(out.artifact)["execution_status"], "FAILED")

    def test_scheduler_blocked_on_malformed_registry(self):
        p = self.make()
        p.write_registry(text="exceptions: [1, 2\n")
        out = self._run(p)
        self.assertEqual(out.exit_code, 4)
        self.assertEqual(out.state, "BLOCKED")
        self.assertEqual(out.reason, "CHECKER_BLOCKED")
        self.assertEqual(p.artifact(out.artifact)["execution_status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
