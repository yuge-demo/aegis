"""WP-B business-check tests — real subprocess + artifact read-back.

Style mirrors tests/test_engine.py and tests/test_mapper_check.py:
- every behavioral test runs the REAL scripts/business-check.py as a
  subprocess against a temporary fixture project (tempfile), then reads
  back the machine-readable artifact and asserts on exit codes / statuses;
- pure helpers (registry parse, marker extraction, impact intersection) are
  exercised directly;
- unified-engine consumption is proven with the REAL
  core.engine.scheduler.run_checker + the frozen gate-check.py classifier
  (the scheduler loads the hyphenated gate script via
  importlib.util.spec_from_file_location).

Nothing here depends on a real business project or database.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS_ROOT = HERE.parent
SCRIPT = AEGIS_ROOT / "scripts" / "business-check.py"
EXAMPLE_REGISTRY = AEGIS_ROOT / "governance" / "registries" / "business.yaml"
ARTIFACT_RELPATH = ".aegis/assessments/business/business-scan.json"
REGISTRY_RELPATH = ".aegis/governance/registries/business.yaml"

sys.path.insert(0, str(AEGIS_ROOT))

from core.business import (  # noqa: E402
    extract_transition_markers,
    impacted_invariants,
    normalize_relpath,
    parse_registry,
    path_intersects,
)
from core.engine.registry import CheckerSpec  # noqa: E402
from core.engine.result import GateState  # noqa: E402
from core.engine.scheduler import run_checker  # noqa: E402

CONFIG = """schema_version: 1
project:
  project_id: biz-fixture
  project_name: Business Fixture
  root: ".."
modules:
  - module_id: order
    module_path: "modules/order"
    kind: library
  - module_id: payment
    module_path: "modules/payment"
    kind: library
"""


def registry_yaml(*entries: str) -> str:
    return "schema_version: 1\ninvariants:\n" + "\n".join(entries)


CLEAN_GENERAL = """  - id: BIZ-1
    module: order
    description: Orders are immutable after approval.
    kind: general
    code_paths: ["modules/order/src"]
    test_paths: ["modules/order/tests/test_order.py"]
"""

SM_ENTRY = """  - id: BIZ-SM
    module: order
    description: Order lifecycle.
    kind: state_machine
    code_paths: ["modules/order/src"]
    test_paths: ["modules/order/tests/test_order.py"]
    state_machine:
      states: [DRAFT, SUBMITTED, APPROVED, REJECTED]
      initial: DRAFT
      terminal: [APPROVED, REJECTED]
      transitions:
        - {from: DRAFT, to: SUBMITTED}
        - {from: SUBMITTED, to: APPROVED}
        - {from: SUBMITTED, to: REJECTED}
"""


class Project:
    """Temporary fixture project builder (two library modules)."""

    def __init__(self, pid: str = "biz"):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-verify-wpb-" + pid + "-"))
        (self.tmp / "modules" / "order" / "src").mkdir(parents=True)
        (self.tmp / "modules" / "order" / "tests").mkdir(parents=True)
        (self.tmp / "modules" / "payment" / "src").mkdir(parents=True)
        self.put("modules/order/src/OrderService.java",
                 "package com.example.order;\npublic class OrderService {}\n")
        self.put("modules/order/tests/test_order.py",
                 "def test_order():\n    assert True\n")
        self.put(".aegis/aegis-project.yaml", CONFIG)

    def put(self, rel: str, content: str) -> Path:
        f = self.tmp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
        return f

    def write_registry(self, text: str) -> Path:
        return self.put(REGISTRY_RELPATH, text)

    def run(self, *extra: str):
        cfg = self.tmp / ".aegis" / "aegis-project.yaml"
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config", str(cfg), *extra],
            capture_output=True, text=True, cwd=str(self.tmp), timeout=120,
        )
        art_path = self.tmp / ARTIFACT_RELPATH
        art = json.loads(art_path.read_text(encoding="utf-8")) \
            if art_path.is_file() else None
        return r.returncode, r.stdout, r.stderr, art

    def run_clean(self, entry: str = CLEAN_GENERAL):
        self.write_registry(registry_yaml(entry))
        return self.run()


def finding_ids(art: dict):
    return [f["id"] for f in art["findings"]]


def by_code(art: dict, code: str):
    return [f for f in art["findings"] if code in f["id"]]


class TestParseRegistry(unittest.TestCase):
    """Pure parser tests (structural fail-closed contract)."""

    def test_clean_general_parses(self):
        reg = parse_registry(registry_yaml(CLEAN_GENERAL))
        self.assertTrue(reg.ok, reg.errors)
        self.assertEqual(len(reg.invariants), 1)
        inv = reg.invariants[0]
        self.assertEqual(inv.id, "BIZ-1")
        self.assertEqual(inv.owners, ("order",))
        self.assertEqual(inv.severity, "blocking")  # default

    def test_shipped_example_registry_is_valid(self):
        reg = parse_registry(EXAMPLE_REGISTRY.read_text(encoding="utf-8"))
        self.assertTrue(reg.ok, reg.errors)
        self.assertEqual(len(reg.invariants), 4)
        kinds = {inv.kind for inv in reg.invariants}
        self.assertIn("state_machine", kinds)
        self.assertIn("permission", kinds)
        self.assertIn("transaction_boundary", kinds)
        self.assertIn("ownership", kinds)

    def test_empty_invariants_is_valid(self):
        reg = parse_registry("schema_version: 1\ninvariants: []\n")
        self.assertTrue(reg.ok, reg.errors)
        self.assertEqual(reg.invariants, ())

    def test_malformed_yaml_is_error(self):
        reg = parse_registry("invariants: [unclosed")
        self.assertFalse(reg.ok)
        self.assertEqual(reg.errors[0].code, "REGISTRY_YAML_ERROR")

    def test_duplicate_id_is_error(self):
        reg = parse_registry(registry_yaml(CLEAN_GENERAL, CLEAN_GENERAL))
        self.assertFalse(reg.ok)
        self.assertIn("REGISTRY_DUPLICATE_ID",
                      [e.code for e in reg.errors])

    def test_invalid_kind_is_error(self):
        bad = CLEAN_GENERAL.replace("kind: general", "kind: vibes")
        reg = parse_registry(registry_yaml(bad))
        self.assertIn("REGISTRY_KIND", [e.code for e in reg.errors])

    def test_missing_required_fields_are_errors(self):
        reg = parse_registry(registry_yaml(
            "  - id: BIZ-X\n    kind: general\n"))
        codes = [e.code for e in reg.errors]
        self.assertIn("REGISTRY_SHAPE", codes)  # module + description missing

    def test_state_machine_kind_requires_model(self):
        bad = SM_ENTRY.split("    state_machine:")[0]
        reg = parse_registry(registry_yaml(bad))
        self.assertFalse(reg.ok)
        self.assertIn("REGISTRY_SHAPE", [e.code for e in reg.errors])

    def test_unknown_keys_rejected(self):
        bad = CLEAN_GENERAL + "    test_path: [oops]\n"  # misspelled field
        reg = parse_registry(registry_yaml(bad))
        self.assertIn("REGISTRY_UNKNOWN_KEY", [e.code for e in reg.errors])

    def test_absolute_and_escaping_paths_rejected(self):
        for path in ("/etc/passwd", "../outside.py"):
            bad = CLEAN_GENERAL.replace(
                'test_paths: ["modules/order/tests/test_order.py"]',
                f'test_paths: ["{path}"]')
            reg = parse_registry(registry_yaml(bad))
            self.assertIn("REGISTRY_PATH", [e.code for e in reg.errors], path)

    def test_module_list_accepted_as_owners(self):
        multi = CLEAN_GENERAL.replace("module: order",
                                      "module: [order, payment]")
        reg = parse_registry(registry_yaml(multi))
        self.assertTrue(reg.ok, reg.errors)
        self.assertEqual(reg.invariants[0].owners, ("order", "payment"))

    def test_invalid_severity_rejected(self):
        bad = CLEAN_GENERAL + "    severity: loud\n"
        reg = parse_registry(registry_yaml(bad))
        self.assertIn("REGISTRY_SEVERITY", [e.code for e in reg.errors])


class TestMarkerExtraction(unittest.TestCase):
    def test_unscoped_and_scoped_markers_with_lines(self):
        text = (
            "# comment\n"
            "// AEGIS-TRANSITION: DRAFT -> SUBMITTED\n"
            "/* AEGIS-TRANSITION(BIZ-SM): SUBMITTED -> APPROVED */\n"
            "no marker here\n"
        )
        markers = extract_transition_markers(text)
        self.assertEqual(len(markers), 2)
        self.assertIsNone(markers[0].scope)
        self.assertEqual((markers[0].from_state, markers[0].to_state,
                          markers[0].line), ("DRAFT", "SUBMITTED", 2))
        self.assertEqual(markers[1].scope, "BIZ-SM")
        self.assertEqual(markers[1].line, 3)

    def test_non_marker_text_ignored(self):
        self.assertEqual(extract_transition_markers("AEGIS-TRANSITION nope"), [])


class TestImpactHelpers(unittest.TestCase):
    def test_boundary_containment_not_string_prefix(self):
        self.assertTrue(path_intersects("modules/order/src",
                                        "modules/order/src/A.java"))
        self.assertTrue(path_intersects("a/b.py", "a/b.py"))
        self.assertTrue(path_intersects("a/b.py", "a"))  # changed dir entry
        self.assertFalse(path_intersects("modules/order/src",
                                         "modules/order/src2/A.java"))
        self.assertFalse(path_intersects("a/b.py", "a/bc.py"))

    def test_normalize_relpath(self):
        root = Path("/tmp/proj")
        self.assertEqual(normalize_relpath("a/./b.py", root), "a/b.py")
        self.assertEqual(normalize_relpath("/tmp/proj/a/b.py", root), "a/b.py")
        self.assertIsNone(normalize_relpath("/elsewhere/x.py", root))
        self.assertIsNone(normalize_relpath("../escape.py", root))
        self.assertIsNone(normalize_relpath("   ", root))

    def test_impacted_invariants_matches_code_paths_only(self):
        reg = parse_registry(registry_yaml(CLEAN_GENERAL))
        section = impacted_invariants(
            reg.invariants,
            ["modules/order/src/OrderService.java", "modules/payment/src/X.java"],
            Path("/tmp/proj"),
        )
        self.assertEqual(section["impact_count"], 1)
        self.assertEqual(section["impacted_invariants"][0]["id"], "BIZ-1")


class TestBusinessCheckSubprocess(unittest.TestCase):
    """Real CLI subprocess + artifact read-back (shared checker contract)."""

    def test_clean_registry_completed_exit_0(self):
        p = Project()
        rc, out, err, art = p.run_clean()
        self.assertEqual(rc, 0, err)
        self.assertIsNotNone(art)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["findings"], [])
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertEqual(art["summary"]["unknown_count"], 0)
        self.assertEqual(art["summary"]["invariant_count"], 1)
        self.assertGreaterEqual(art["summary"]["scanned_files"], 1)
        self.assertIn("BUSINESS_SCAN: COMPLETED", out)

    def test_invariant_violation_blocking_exit_2(self):
        # Recorded observation outside the allowed set = confirmed violation.
        entry = SM_ENTRY + (
            "    observed_transitions:\n"
            "      - {from: DRAFT, to: APPROVED, source: OrderService.shortcut}\n"
        )
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = by_code(art, "ILLEGAL_TRANSITION")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")
        self.assertEqual(hits[0]["category"], "state_machine")
        self.assertIn("DRAFT->APPROVED", hits[0]["id"])
        self.assertIn("DRAFT->APPROVED", hits[0]["message"])
        self.assertEqual(art["summary"]["blocking_count"], 1)

    def test_illegal_transition_via_code_marker(self):
        p = Project()
        p.put("modules/order/src/OrderService.java",
              "package com.example.order;\n"
              "public class OrderService {\n"
              "  // AEGIS-TRANSITION: DRAFT -> APPROVED\n"
              "}\n")
        p.write_registry(registry_yaml(SM_ENTRY))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        hits = by_code(art, "ILLEGAL_TRANSITION")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["location"]["file"],
                         "modules/order/src/OrderService.java")
        self.assertEqual(hits[0]["location"]["line"], 3)

    def test_legal_marker_and_observation_complete_clean(self):
        p = Project()
        p.put("modules/order/src/OrderService.java",
              "// AEGIS-TRANSITION(BIZ-SM): DRAFT -> SUBMITTED\n")
        entry = SM_ENTRY + (
            "    observed_transitions:\n"
            "      - {from: SUBMITTED, to: REJECTED, source: OrderService.reject}\n"
        )
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["findings"], [])

    def test_terminal_state_outgoing_transition_flagged(self):
        entry = SM_ENTRY.replace(
            "        - {from: SUBMITTED, to: REJECTED}\n",
            "        - {from: SUBMITTED, to: REJECTED}\n"
            "        - {from: APPROVED, to: DRAFT}\n")
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        self.assertTrue(by_code(art, "TERMINAL_TRANSITION"))

    def test_undeclared_state_in_model_flagged(self):
        entry = SM_ENTRY.replace("{from: SUBMITTED, to: APPROVED}",
                                 "{from: SUBMITTED, to: GHOST}")
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        self.assertTrue(by_code(art, "STATE_NOT_DECLARED"))

    def test_duplicate_ownership_is_blocking_violation(self):
        entry = CLEAN_GENERAL.replace("module: order",
                                      "module: [order, payment]")
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        hits = by_code(art, "DUPLICATE_OWNERSHIP")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")
        self.assertEqual(hits[0]["category"], "ownership")
        self.assertEqual(hits[0]["location"]["owners"], ["order", "payment"])

    def test_missing_test_evidence_fail_closed(self):
        entry = CLEAN_GENERAL.replace(
            '    test_paths: ["modules/order/tests/test_order.py"]\n', "")
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        hits = by_code(art, "MISSING_TEST_EVIDENCE")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")
        self.assertNotEqual(art["execution_status"], "COMPLETED")

    def test_doc_only_evidence_does_not_count(self):
        p = Project()
        p.put("docs/rule.md", "# The rule, in prose only.\n")
        entry = CLEAN_GENERAL.replace(
            'test_paths: ["modules/order/tests/test_order.py"]',
            'test_paths: ["docs/rule.md"]')
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        self.assertTrue(by_code(art, "MISSING_TEST_EVIDENCE"))
        doc_hits = by_code(art, "DOC_ONLY_EVIDENCE")
        self.assertEqual(len(doc_hits), 1)
        self.assertEqual(doc_hits[0]["severity"], "advisory")

    def test_declared_evidence_path_missing_is_blocking(self):
        entry = CLEAN_GENERAL.replace(
            'test_paths: ["modules/order/tests/test_order.py"]',
            'test_paths: ["modules/order/tests/test_nonexistent.py"]')
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, err)
        hits = by_code(art, "EVIDENCE_PATH_MISSING")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")

    def test_unknown_owner_is_unknown_exit_3(self):
        entry = CLEAN_GENERAL.replace("module: order", "module: ghost")
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, err)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertEqual(art["summary"]["unknown_count"], 1)
        hits = by_code(art, "UNKNOWN_MODULE")
        self.assertEqual(hits[0]["severity"], "unknown")

    def test_unknown_dominates_blocking_and_nothing_dropped(self):
        entry = CLEAN_GENERAL.replace("module: order", "module: ghost")
        sm_bad = SM_ENTRY + (
            "    observed_transitions:\n"
            "      - {from: DRAFT, to: APPROVED, source: shortcut}\n")
        p = Project()
        p.write_registry(registry_yaml(entry, sm_bad))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, err)  # UNKNOWN dominates confirmed blocking
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertTrue(by_code(art, "UNKNOWN_MODULE"))
        self.assertTrue(by_code(art, "ILLEGAL_TRANSITION"))
        self.assertEqual(art["summary"]["unknown_count"], 1)
        self.assertEqual(art["summary"]["blocking_count"], 1)

    def test_advisory_only_exit_0_with_findings(self):
        entry = CLEAN_GENERAL.replace("module: order",
                                      "module: order\n    severity: advisory")
        entry = entry.replace(
            '    test_paths: ["modules/order/tests/test_order.py"]\n', "")
        p = Project()
        p.write_registry(registry_yaml(entry))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertEqual(art["summary"]["blocking_count"], 0)
        self.assertGreaterEqual(art["summary"]["advisory_count"], 1)
        self.assertTrue(all(f["severity"] == "advisory" for f in art["findings"]))

    def test_registry_absent_is_skipped_exit_0(self):
        p = Project()
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, err)
        self.assertIsNotNone(art)
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertEqual(art["findings"], [])
        self.assertIn("BUSINESS_SCAN: SKIPPED", out)

    def test_malformed_registry_is_blocked_exit_4(self):
        p = Project()
        p.write_registry("invariants: [unclosed")
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, err)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(art["reasons"])
        self.assertIn("REGISTRY_YAML_ERROR", art["reasons"][0])

    def test_duplicate_id_registry_is_blocked(self):
        p = Project()
        p.write_registry(registry_yaml(CLEAN_GENERAL, CLEAN_GENERAL))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, err)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("REGISTRY_DUPLICATE_ID" in r for r in art["reasons"]))

    def test_state_machine_without_model_is_blocked(self):
        p = Project()
        p.write_registry(registry_yaml(SM_ENTRY.split("    state_machine:")[0]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, err)
        self.assertEqual(art["execution_status"], "BLOCKED")

    def test_explicit_registry_missing_is_blocked(self):
        p = Project()
        rc, out, err, art = p.run(
            "--registry", str(p.tmp / "no-such-registry.yaml"))
        self.assertEqual(rc, 4, err)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("REGISTRY_NOT_FOUND" in r for r in art["reasons"]))

    def test_explicit_registry_alternate_location(self):
        p = Project()
        alt = p.put("custom/my-rules.yaml", registry_yaml(CLEAN_GENERAL))
        rc, out, err, art = p.run("--registry", str(alt))
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["invariant_count"], 1)

    def test_json_stdout_equals_artifact(self):
        p = Project()
        p.write_registry(registry_yaml(CLEAN_GENERAL))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), art)

    def test_empty_registry_completes(self):
        p = Project()
        p.write_registry("schema_version: 1\ninvariants: []\n")
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["invariant_count"], 0)

    def test_marker_unknown_invariant_is_unknown(self):
        p = Project()
        p.put("modules/order/src/OrderService.java",
              "// AEGIS-TRANSITION(BIZ-GHOST): DRAFT -> SUBMITTED\n")
        p.write_registry(registry_yaml(SM_ENTRY))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, err)
        self.assertTrue(by_code(art, "MARKER_UNKNOWN_INVARIANT"))
        self.assertEqual(art["execution_status"], "UNKNOWN")

    def test_invalid_config_is_blocked_exit_4(self):
        p = Project()
        p.put(".aegis/aegis-project.yaml", "schema_version: 99\n")
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, err)
        self.assertIsNotNone(art)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("CONFIG" in r for r in art["reasons"]))

    def test_change_impact_lists_intersecting_invariants(self):
        p = Project()
        p.write_registry(registry_yaml(SM_ENTRY))
        cf = p.put("changed.txt",
                   "# git diff --name-only style\n"
                   "modules/order/src/OrderService.java\n"
                   "modules/payment/src/Other.java\n"
                   "modules/order/src2/Trap.java\n")
        rc, out, err, art = p.run("--changed-files", str(cf))
        self.assertEqual(rc, 0, err)  # impact never changes the exit code
        impact = art["impact"]
        self.assertEqual(impact["impact_count"], 1)
        self.assertEqual(impact["impacted_invariants"][0]["id"], "BIZ-SM")
        matched = impact["impacted_invariants"][0]["matched_paths"]
        self.assertEqual(matched, [{"code_path": "modules/order/src",
                                    "changed_file": "modules/order/src/OrderService.java"}])
        self.assertEqual(len(impact["changed_files"]), 3)

    def test_change_impact_informational_alongside_violations(self):
        entry = SM_ENTRY + (
            "    observed_transitions:\n"
            "      - {from: DRAFT, to: APPROVED, source: shortcut}\n")
        p = Project()
        p.write_registry(registry_yaml(entry))
        cf = p.put("changed.txt", "modules/order/src/OrderService.java\n")
        rc, out, err, art = p.run("--changed-files", str(cf))
        self.assertEqual(rc, 2, err)  # blocking violation still dominates
        self.assertEqual(art["impact"]["impact_count"], 1)


class TestEngineConsumption(unittest.TestCase):
    """The REAL unified engine consumes the checker per the shared contract."""

    SPEC = CheckerSpec(
        checker_id="business", script="business-check.py", args=("scan",),
        required=False, requires_technology=None, scan_checker=False,
        artifact_relpath=ARTIFACT_RELPATH,
    )

    def run_engine(self, p: Project):
        return run_checker(
            self.SPEC, scripts_dir=AEGIS_ROOT / "scripts",
            project_root=p.tmp, technology={}, mode="ci", timeout=120,
            project_id="aegis-example",
        )

    def test_absent_registry_skipped_not_adopted(self):
        outcome = self.run_engine(Project())
        self.assertEqual(outcome.state, GateState.SKIPPED)
        self.assertEqual(outcome.reason, "NOT_ADOPTED")
        self.assertEqual(outcome.exit_code, 0)

    def test_clean_pass(self):
        p = Project()
        p.write_registry(registry_yaml(CLEAN_GENERAL))
        outcome = self.run_engine(p)
        self.assertEqual(outcome.state, GateState.PASS)
        self.assertEqual(outcome.findings_count, 0)

    def test_advisory_only_surfaces_review(self):
        entry = CLEAN_GENERAL.replace("module: order",
                                      "module: order\n    severity: advisory")
        entry = entry.replace(
            '    test_paths: ["modules/order/tests/test_order.py"]\n', "")
        p = Project()
        p.write_registry(registry_yaml(entry))
        outcome = self.run_engine(p)
        self.assertEqual(outcome.state, GateState.REVIEW)
        self.assertEqual(outcome.reason, "ADVISORY_FINDINGS")
        self.assertEqual(outcome.exit_code, 0)

    def test_blocking_violation_fails_gate(self):
        entry = CLEAN_GENERAL.replace("module: order",
                                      "module: [order, payment]")
        p = Project()
        p.write_registry(registry_yaml(entry))
        outcome = self.run_engine(p)
        self.assertEqual(outcome.state, GateState.FAIL)
        self.assertEqual(outcome.exit_code, 2)
        self.assertGreaterEqual(outcome.findings_count, 1)

    def test_malformed_registry_blocked(self):
        p = Project()
        p.write_registry("invariants: [unclosed")
        outcome = self.run_engine(p)
        self.assertEqual(outcome.state, GateState.BLOCKED)
        self.assertEqual(outcome.reason, "CHECKER_BLOCKED")
        self.assertEqual(outcome.exit_code, 4)

    def test_unknown_surfaces_unknown(self):
        entry = CLEAN_GENERAL.replace("module: order", "module: ghost")
        p = Project()
        p.write_registry(registry_yaml(entry))
        outcome = self.run_engine(p)
        self.assertEqual(outcome.state, GateState.UNKNOWN)
        self.assertEqual(outcome.reason, "CHECKER_UNKNOWN")
        self.assertEqual(outcome.exit_code, 3)
        self.assertEqual(outcome.unknown_count, 1)


if __name__ == "__main__":
    unittest.main()
