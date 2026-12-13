"""R1 — risk identification + human approval closed loop (FINAL ACCEPTANCE FIX).

Proves: automatic change-risk identification maps to risk-tiering.yaml; the
policy is fail-closed (missing/corrupt/duplicate/unknown-tier/illegal-proposal/
unknown-trigger all error, never a trustworthy LOW); the executing agent cannot
lower risk; HIGH/CRITICAL need a valid HUMAN approval bound to project/task/tier/
scope and unexpired; AI self-approval and forged/stale/mismatched records are
rejected. Legacy assess_risk/validate_approval contracts stay intact.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AEGIS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS))

from core.engine import risk as risk_mod  # noqa: E402
from core.engine import approval_crypto  # noqa: E402
from core.engine.risk import (  # noqa: E402
    RiskTier, RiskPolicyError, assess_risk, load_risk_policy,
    identify_change_risk, validate_policy,
)
from core.engine.approval import (  # noqa: E402
    ApprovalRecord, ApprovalRequirement, validate_approval,
    issue_signed_approval, AI_PRINCIPAL, HUMAN_PRINCIPAL,
)
from core.engine.registry import CheckerRegistry  # noqa: E402
from core.engine.run import run_governance  # noqa: E402
from core.engine.result import GateState  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trust_fixtures as tf  # noqa: E402
from core.engine.approval_trust import ApprovalLedger  # noqa: E402
from core.engine.risk import resolve_change_evidence, change_evidence_digest  # noqa: E402

# R1-B: a test approval-endpoint keypair. The engine trusts only the PUBLIC key;
# the private seed stands in for the trusted human approval endpoint.
TEST_SEED = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
TEST_KEY_ID = "test-human-key"
TEST_PUB = approval_crypto.publickey(bytes.fromhex(TEST_SEED)).hex()
TEST_TRUST = {TEST_KEY_ID: TEST_PUB}

CONFIG = """schema_version: 1
project:
  project_id: r1proj
  project_name: r1proj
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
  - module_id: beta
    module_path: "beta"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.demo.beta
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
                approved_at="2026-11-29T00:00:00Z", project_id="r1proj",
                task_id="T1")
    base.update(kw)
    return ApprovalRecord(**base)


def _bind_req(**kw):
    base = dict(tier="HIGH", action="governance:full", scope="module:x",
                project_id="r1proj", task_id="T1", bind=True)
    base.update(kw)
    return ApprovalRequirement(**base)


def _signed_rec(action="governance:full", **kw):
    """A complete, validly-signed HUMAN credential (trusted-endpoint issued)."""
    kw.setdefault("expires_at", "2030-01-01T00:00:00Z")
    rec = _rec(**kw)
    return issue_signed_approval(rec, action, TEST_SEED, TEST_KEY_ID)


class TestRiskGradingR1(unittest.TestCase):
    def setUp(self):
        self.policy = load_risk_policy()

    def test_low_no_trigger(self):
        self.assertEqual(assess_risk("LOW", [], self.policy)["effective_tier"], "LOW")

    def test_agent_low_cannot_lower_high_trigger(self):
        r = assess_risk("LOW", ["authentication_or_authorization_semantics"], self.policy)
        self.assertEqual(r["effective_tier"], "HIGH")
        self.assertFalse(r["downgraded"])

    def test_critical_trigger(self):
        r = assess_risk("LOW", ["destructive_production_data_change"], self.policy)
        self.assertEqual(r["effective_tier"], "CRITICAL")

    def test_illegal_proposed_tier_blocked(self):
        with self.assertRaises(RiskPolicyError):
            assess_risk("SUPER", [], self.policy)

    def test_unknown_trigger_blocked(self):
        with self.assertRaises(RiskPolicyError):
            assess_risk("LOW", ["not_a_real_trigger"], self.policy)

    def test_uncertain_upgrades(self):
        self.assertEqual(assess_risk("LOW", [], self.policy, uncertain=True)["effective_tier"], "HIGH")


class TestPolicyFailClosed(unittest.TestCase):
    def _write(self, text):
        d = tempfile.mkdtemp()
        p = Path(d) / "risk-tiering.yaml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_missing_policy_blocked(self):
        with self.assertRaises(RiskPolicyError):
            load_risk_policy(Path(tempfile.mkdtemp()) / "nope.yaml")

    def test_corrupt_yaml_blocked(self):
        with self.assertRaises(RiskPolicyError):
            load_risk_policy(self._write("hard_triggers: [unclosed\n"))

    def test_duplicate_key_blocked(self):
        with self.assertRaises(RiskPolicyError):
            load_risk_policy(self._write("hard_triggers:\n  high: [a]\n  high: [b]\n"))

    def test_unknown_tier_blocked(self):
        with self.assertRaises(RiskPolicyError):
            load_risk_policy(self._write("hard_triggers:\n  banana: [x]\n"))

    def test_empty_policy_blocked(self):
        with self.assertRaises(RiskPolicyError):
            load_risk_policy(self._write("{}\n"))

    def test_empty_policy_never_low(self):
        self.assertIn("RISK_POLICY_EMPTY", validate_policy({}))
        with self.assertRaises(RiskPolicyError):
            assess_risk("LOW", [], {})


class TestIdentifyChangeRisk(unittest.TestCase):
    def test_internal_amount_edit_in_admin_controller_is_not_a_hard_trigger(self):
        path = "ruoyi-admin/src/main/java/com/demo/BudgetSummaryController.java"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                "@@ -1,2 +1,2 @@\n @GetMapping(\"/list\")\n"
                "-row.put(\"budgetYearAmount\", gross);\n"
                "+row.put(\"budgetYearAmount\", net);\n")
        self.assertEqual(identify_change_risk([path], diff)["triggers"], [])

    def test_doc_examples_are_not_operations(self):
        path = "docs/security-contract.md"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                "@@ -0,0 +1 @@\n+Review DROP TABLE and @PreAuthorize examples.\n")
        self.assertEqual(identify_change_risk([path], diff)["triggers"], [])

    def test_changed_controller_annotation_keeps_contract_trigger(self):
        path = "src/main/java/com/demo/BudgetSummaryController.java"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                "@@ -1 +1 @@\n-@GetMapping(\"/old\")\n+@GetMapping(\"/new\")\n")
        self.assertIn("public_contract_breaking_change",
                      identify_change_risk([path], diff)["triggers"])

    @staticmethod
    def _script_diff(path, hunk):
        return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n" + hunk

    _STATIC_SCRIPT = """const fs = require('fs')
const path = require('path')
const assert = require('assert')
function read(file) {
  if (!fs.existsSync(file)) {
    throw new Error('missing input')
  }
  return fs.readFileSync(file, 'utf8')
}
function assertIncludes(source, fragment, message) {
  if (!source.includes(fragment)) {
    throw new Error(message)
  }
}
function assertMatches(source, pattern, message) {
  if (!pattern.test(source)) {
    throw new Error(message)
  }
}
const sourcePath = path.resolve(__dirname, 'fixture.txt')
const controller = read(sourcePath)
"""

    def _staged_script_risk(self, before, after, supplemental=None):
        path = "ruoyi-ui/scripts/test-operating-import.js"
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
                return subprocess.check_output(["git", *args], cwd=directory, env=env, text=True)

            git("init", "-q")
            script = Path(directory) / path
            script.parent.mkdir(parents=True)
            script.write_text(before, encoding="utf-8")
            git("add", path)
            git("-c", "user.email=test@example.test", "-c", "user.name=Test", "commit", "-qm", "baseline")
            script.write_text(after, encoding="utf-8")
            git("add", path)
            diff = git("diff", "--cached", "--no-ext-diff", "--no-textconv")
            evidence = resolve_change_evidence(directory, [path], diff if supplemental is None else supplemental)
            return identify_change_risk(
                evidence["files"], evidence["diff"], diff_parts=evidence["diff_parts"],
                verified_local_assertions=evidence.get("verified_local_assertions"),
            )["triggers"]

    def test_static_contract_test_literals_are_not_production_changes(self):
        before = self._STATIC_SCRIPT + (
            "assertMatches(\n"
            "  controller,\n"
            r"  /@PreAuthorize\(\"@ss\.hasRole\('eco'\)\"\)\s*@PostMapping\(\"\/old\"\)/," "\n"
            "  'compare controller text'\n"
            ")\n"
            "assertIncludes(controller, 'CREATE TABLE budget_record', 'old fixture')\n")
        after = self._STATIC_SCRIPT + (
            "assertMatches(\n"
            "  controller,\n"
            r"  /@PreAuthorize\(\"@ss\.hasPermi\('import'\)\"\)\s*@PostMapping\(\"\/new\"\)/," "\n"
            "  'compare controller text'\n"
            ")\n"
            "assertIncludes(controller, '@RequestParam(\"file\")', 'upload contract')\n")
        self.assertEqual(self._staged_script_risk(before, after), [])

    def test_node_assert_match_can_reference_controller_annotations(self):
        before = self._STATIC_SCRIPT
        after = before + (
            r"assert.match(controller, /@GetMapping\(\"\/list\"\)\s*@PreAuthorize/, 'list permission')" "\n")
        self.assertEqual(self._staged_script_risk(before, after), [])

    def test_unknown_or_changed_assertion_binding_never_suppresses_risk(self):
        before = self._STATIC_SCRIPT
        expectation = "assertIncludes(controller, '@PreAuthorize', 'permission')\n"
        after = before.replace("source.includes(fragment)", "compare(source, fragment)") + expectation
        self.assertIn("authentication_or_authorization_semantics", self._staged_script_risk(before, after))
        imported_assert = before.replace("require('assert')", "require('./custom')") + (
            "assert.match(controller, /@PreAuthorize/, 'permission')\n")
        self.assertIn("authentication_or_authorization_semantics",
                      self._staged_script_risk(before, imported_assert))

    def test_verified_assertions_do_not_hide_new_sql_or_critical_flags(self):
        before = self._STATIC_SCRIPT
        after = before + (
            "assertIncludes(controller, 'CREATE TABLE budget_record', 'new DDL fixture')\n"
            "assertIncludes(controller, '@PreAuthorize(\"permitAll\")', 'permission')\n")
        self.assertIn("data_integrity_or_transaction_invariant", self._staged_script_risk(before, after))
        self.assertIn("disabling_security_control", self._staged_script_risk(before, after))

    def test_supplemental_diff_is_not_covered_by_local_source_proof(self):
        before = self._STATIC_SCRIPT
        after = before + "assertIncludes(controller, '@PreAuthorize', 'permission')\n"
        self.assertIn(
            "authentication_or_authorization_semantics",
            self._staged_script_risk(before, after, supplemental="\n@PreAuthorize(\"@ss.hasRole('changed')\")\n"),
        )

    def test_changed_production_controller_is_detected_alongside_static_test(self):
        test = "ruoyi-ui/scripts/test-operating-import.js"
        impl = "src/main/java/BudgetController.java"
        diff = self._script_diff(test,
            "@@ -0,0 +1 @@\n+assertIncludes(controller, '@GetMapping', 'list contract')\n")
        diff += self._script_diff(impl,
            "@@ -1 +1 @@\n-@PreAuthorize(\"@ss.hasRole('viewer')\")\n+@PreAuthorize(\"@ss.hasRole('owner')\")\n")
        self.assertIn("authentication_or_authorization_semantics",
                      identify_change_risk([test, impl], diff)["triggers"])

    def test_assertion_filter_leaves_critical_and_executable_changes_visible(self):
        path = "ruoyi-ui/scripts/test-operating-import.js"
        for line, trigger in [
            ("db.execute('CREATE TABLE budget_record')", "data_integrity_or_transaction_invariant"),
            ("assertIncludes(schema, 'CREATE TABLE budget_record', 'new fixture')",
             "data_integrity_or_transaction_invariant"),
            ("assertIncludes(source, '@PreAuthorize(\"permitAll\")', 'permission')",
             "disabling_security_control"),
            ("assertIncludes(loadController(), '@GetMapping', 'list contract')",
             "public_contract_breaking_change"),
            ("  /@GetMapping/,", "public_contract_breaking_change"),
        ]:
            with self.subTest(line=line):
                diff = self._script_diff(path, "@@ -0,0 +1 @@\n+" + line + "\n")
                self.assertIn(trigger, identify_change_risk([path], diff)["triggers"])

    def test_assertion_filter_does_not_apply_outside_node_regression_scripts(self):
        line = "assertIncludes(controller, '@PreAuthorize', 'permission')"
        path = "ruoyi-ui/src/service.js"
        patch = self._script_diff(path, "@@ -0,0 +1 @@\n+" + line + "\n")
        for diff in (line, patch):
            with self.subTest(raw=(diff == line)):
                self.assertIn("authentication_or_authorization_semantics",
                              identify_change_risk([path], diff)["triggers"])

    def test_generated_scan_text_does_not_grade_the_source_change(self):
        path = ".aegis/assessments/security/security-scan.json"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                '@@ -0,0 +1 @@\n+{"secret_count": 0, "reason": "CREATE TABLE DDL"}\n')
        self.assertEqual(identify_change_risk([], diff)["triggers"], [])

    def test_raw_supplied_risk_remains_a_floor_with_structured_git_input(self):
        patch = "diff --git a/notes.md b/notes.md\n--- a/notes.md\n+++ b/notes.md\n@@ -0,0 +1 @@\n+note\n"
        supplied = "GRANT SELECT ON budget TO reporting_role;"
        risk = identify_change_risk(["notes.md"], patch + supplied,
                                    diff_parts=(patch, supplied))
        self.assertIn("broad_live_privilege_change", risk["triggers"])

    def test_auth_surface(self):
        r = identify_change_risk(["src/main/java/com/demo/SecurityConfig.java"], "")
        self.assertIn("authentication_or_authorization_semantics", r["triggers"])

    def test_destructive_sql(self):
        r = identify_change_risk(["db/V1__drop.sql"], "DROP TABLE fa_asset;")
        self.assertIn("destructive_production_data_change", r["triggers"])

    def test_removed_destructive_sql_is_not_introduced_destruction(self):
        # fd94af4 regression: renaming a mapper delete statement REMOVED the old
        # `delete from` line; grading the removed line forced CRITICAL.
        path = "ruoyi-system/src/main/resources/mapper/budget/SysBudgetFormulaMapper.xml"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                "@@ -1 +1 @@\n-delete from bud_budget_formula where budget_formula_id = #{budgetFormulaId}\n"
                "+<select id=\"selectFormulaForUpdate\"/>\n")
        self.assertNotIn("destructive_production_data_change",
                         identify_change_risk([path], diff)["triggers"])

    def test_added_destructive_sql_still_triggers(self):
        path = "db/cleanup.sql"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                "@@ -0,0 +1 @@\n+DELETE FROM bud_budget_formula WHERE status = '9';\n")
        self.assertIn("destructive_production_data_change",
                      identify_change_risk([path], diff)["triggers"])

    def test_parser_token_variable_is_not_auth_surface(self):
        # fd94af4 regression: `String token :` loop vars and toLong(token) in the
        # formula parser matched the bare `token` auth keyword.
        path = "ruoyi-system/src/main/java/com/ruoyi/budget/SysBudgetFormulaServiceImpl.java"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                '@@ -0,0 +3 @@\n+for (String token : formula.getSourceSubjectIds().split(","))\n'
                "+Long id = toLong(token);\n+parseTokens(tokenType);\n")
        self.assertNotIn("authentication_or_authorization_semantics",
                         identify_change_risk([path], diff)["triggers"])

    def test_secret_assignment_keeps_auth_trigger(self):
        path = "src/main/resources/application-prod.yml"
        diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                "@@ -0,0 +1 @@\n+password: changeme123\n")
        self.assertIn("authentication_or_authorization_semantics",
                      identify_change_risk([path], diff)["triggers"])

    def test_contract_surface(self):
        r = identify_change_risk(["src/main/java/com/demo/api/AssetController.java"], "")
        self.assertIn("public_contract_breaking_change", r["triggers"])

    def test_dependency_upgrade(self):
        r = identify_change_risk(["pom.xml"], "<version>2.0.0</version>")
        self.assertIn("major_runtime_or_dependency_upgrade", r["triggers"])

    def test_security_disable(self):
        r = identify_change_risk([], "http.csrf().disable();")
        self.assertIn("disabling_security_control", r["triggers"])

    def test_no_evidence_uncertain(self):
        self.assertTrue(identify_change_risk(None, "")["uncertain"])

    def test_empty_changeset_not_uncertain(self):
        r = identify_change_risk([], "")
        self.assertFalse(r["uncertain"])
        self.assertEqual(r["triggers"], [])


class TestApprovalBinding(unittest.TestCase):
    def test_valid_bound_human_approval(self):
        # R1-B TRUST ROOT: external trust root + protected ledger + full binding.
        r = validate_approval(tf.signed_valid(project_id="r1proj"), _bind_req(),
                              trust_root=tf.trust_root(), ledger=tf.fresh_ledger())
        self.assertTrue(r["satisfied"], r["issues"])

    def test_ai_approver_rejected(self):
        r = validate_approval(_rec(approver_principal=AI_PRINCIPAL), _bind_req())
        self.assertFalse(r["satisfied"])
        self.assertIn("AI_CANNOT_APPROVE_HIGH_RISK", r["issues"])

    def test_ai_self_approval_rejected(self):
        r = validate_approval(_rec(applicant="ai-agent", approver="ai-agent",
                                   approver_principal=HUMAN_PRINCIPAL), _bind_req())
        self.assertIn("AI_SELF_APPROVAL_FORBIDDEN", r["issues"])

    def test_risk_mismatch_rejected(self):
        r = validate_approval(_rec(risk="LOW"), _bind_req(tier="HIGH"))
        self.assertIn("APPROVAL_RISK_MISMATCH", r["issues"])

    def test_scope_mismatch_rejected(self):
        r = validate_approval(_rec(scope="module:other"), _bind_req(scope="module:x"))
        self.assertIn("APPROVAL_SCOPE_MISMATCH", r["issues"])

    def test_project_mismatch_rejected(self):
        r = validate_approval(_rec(project_id="other"), _bind_req(project_id="r1proj"))
        self.assertIn("APPROVAL_PROJECT_MISMATCH", r["issues"])

    def test_task_mismatch_rejected(self):
        r = validate_approval(_rec(task_id="T2"), _bind_req(task_id="T1"))
        self.assertIn("APPROVAL_TASK_MISMATCH", r["issues"])

    def test_expired_rejected(self):
        r = validate_approval(_rec(expires_at="2020-01-01T00:00:00Z"), _bind_req())
        self.assertIn("APPROVAL_EXPIRED", r["issues"])

    def test_missing_approved_at_rejected(self):
        r = validate_approval(_rec(approved_at=None), _bind_req())
        self.assertIn("APPROVAL_FIELD_MISSING:approved_at", r["issues"])

    def test_forged_missing_fields_rejected(self):
        r = validate_approval(_rec(reason="", compensation=""), _bind_req())
        self.assertFalse(r["satisfied"])

    def test_legacy_contract_preserved(self):
        # bind=False keeps original semantics: risk/scope not cross-checked.
        legacy = ApprovalRequirement("CRITICAL", "x")
        rec = ApprovalRecord(applicant="ai-agent", owner="lead", scope="module:x",
                             reason="r", risk="HIGH", compensation="c",
                             approver="human-lead", review_condition="30d",
                             approver_principal=HUMAN_PRINCIPAL)
        self.assertTrue(validate_approval(rec, legacy)["satisfied"])


class TestRunGovernanceR1(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / ".aegis").mkdir()
        self.cfg = self.tmp / ".aegis" / "aegis-project.yaml"
        self.cfg.write_text(CONFIG, encoding="utf-8")
        self.empty = CheckerRegistry([])
        # R1-A: a real Git baseline so change scope is verifiable (a clean tree
        # plus supplied evidence is trusted; no baseline would force UNKNOWN/HIGH).
        def git(*a):
            subprocess.run(["git", "-C", str(self.tmp), *a],
                           capture_output=True, text=True)
        git("init", "-q")
        git("add", ".aegis/aegis-project.yaml")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        # R1-B: trust anchor (public key only) the engine verifies approvals against.
        gov = self.tmp / ".aegis" / "governance"
        gov.mkdir(parents=True, exist_ok=True)
        (gov / "approval-trust.yaml").write_text(
            f"trusted_approvers:\n  {TEST_KEY_ID}:\n    public_key: {TEST_PUB}\n",
            encoding="utf-8")
        # R1-B TRUST ROOT: the project file above is only a declaration; the
        # AUTHORITATIVE trust root + anti-replay ledger are injected EXTERNALLY
        # (outside the project workspace), exactly as CI/protected storage would.
        self.ext = Path(tempfile.mkdtemp(prefix="hermes-trust-ext-"))
        self.ledger_path = self.ext / "ledger.json"
        self._env = mock.patch.dict(
            os.environ, tf.trust_env({TEST_KEY_ID: TEST_PUB}, self.ledger_path))
        self._env.start()
        self.addCleanup(self._env.stop)
        self.addCleanup(shutil.rmtree, self.ext, ignore_errors=True)

    def _run(self, **kw):
        return run_governance(self.cfg, registry=self.empty, **kw)

    def test_low_benign_autonomous(self):
        r = self._run(changed_files=["README.md"], diff_text="fix typo")
        self.assertEqual(r.risk_tier, "LOW")
        self.assertFalse(r.approval_required)

    def test_git_change_evidence_keeps_unicode_path(self):
        name = "经营性预算 核对.md"
        (self.tmp / name).write_text("read only\n", encoding="utf-8")
        ev = resolve_change_evidence(self.tmp)
        self.assertIn(name, ev["files"])
        entry = next(row for row in ev["manifest"] if row["path"] == name)
        self.assertEqual(entry["status"], "untracked")
        self.assertNotIn(entry["sha256"], ("absent", "unreadable"))

    def test_high_auto_blocks_unapproved(self):
        r = self._run(changed_files=["alpha/src/main/java/com/demo/SecurityConfig.java"],
                      diff_text="@PreAuthorize changed")
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertTrue(r.approval_required)
        self.assertFalse(r.approval_satisfied)
        self.assertEqual(r.overall, GateState.BLOCKED)
        self.assertEqual(r.to_dict()["exit_code"], 4)
        self.assertEqual(r.evidence["overall_gate"], GateState.BLOCKED)
        self.assertEqual(r.evidence["governance"]["final_overall"], GateState.BLOCKED)

    def test_high_with_bound_approval_satisfied(self):
        cf = ["alpha/src/main/java/com/demo/SecurityConfig.java"]
        # The credential binds the REAL change digest computed from evidence.
        ev = resolve_change_evidence(self.tmp, cf, "auth")
        rec = tf.signed_valid(key_id=TEST_KEY_ID, project_id="r1proj", scope="module:x",
                              risk="HIGH", task_id="T1",
                              change_digest=change_evidence_digest(ev))
        r = self._run(changed_files=cf, diff_text="auth", task_id="T1",
                      scope="module:x", approval=rec)
        self.assertEqual(r.risk_tier, "HIGH")
        self.assertTrue(r.approval_satisfied, r.issues)

    def test_agent_low_actual_high_wins(self):
        r = self._run(proposed_tier="LOW",
                      changed_files=["alpha/src/main/java/com/demo/SecurityConfig.java"],
                      diff_text="auth")
        self.assertEqual(r.risk_tier, "HIGH")

    def test_critical_irreversible_requires_human(self):
        r = self._run(changed_files=["db/x.sql"], diff_text="DROP DATABASE prod;")
        self.assertEqual(r.risk_tier, "CRITICAL")
        self.assertTrue(r.approval_required)
        self.assertFalse(r.approval_satisfied)

    def test_missing_policy_blocked(self):
        with mock.patch.object(risk_mod, "_POLICY_PATH",
                               Path(tempfile.mkdtemp()) / "absent.yaml"):
            r = self._run(changed_files=["README.md"], diff_text="x")
        self.assertEqual(r.overall, GateState.BLOCKED)
        self.assertTrue(any(i.startswith("RISK_POLICY_BLOCKED") for i in r.issues))


if __name__ == "__main__":
    unittest.main()
