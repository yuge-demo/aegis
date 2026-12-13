"""Execution contracts across the public CLI, scheduler and baseline lifecycle."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.engine import CheckerRegistry, CheckerSpec, default_registry, full_registry, run_checker, schedule_checkers
from core.engine.artifact import stamp_artifact
from core.engine.artifact_paths import ARTIFACT_RELPATHS
from core.engine.baseline_stage import propose_from_real_scan, run_baseline_compare
from core.engine.evidence import build_development_trace
from core.engine.run import run_governance
from core.errors import ConfigValidationError
from core.loader import load_config_or_raise
from tests import test_wp12_scheduler_skipped as dual
from tests.java_fixture import build_java_project

AEGIS = Path(__file__).resolve().parents[1]
SCRIPTS = AEGIS / "scripts"


class ProjectExecution(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = build_java_project(self.root)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "aegis.py"), *args],
                              cwd=self.root, capture_output=True, text=True, timeout=60)

    def test_status_json_previews_without_executing(self):
        self.cfg.write_text(self.cfg.read_text() + "  adopted_domains: [business, unknown]\n")
        before = set(self.root.rglob("*"))
        proc = self.cli("status", "--json", "--config", str(self.cfg))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        preview = json.loads(proc.stdout)
        self.assertEqual(preview["project_id"], "javaproj")
        plans = {item["checker_id"]: item for item in preview["checkers"]}
        self.assertEqual(plans["arch"]["action"], "RUN")
        self.assertTrue(plans["business"]["effective_required"])
        self.assertFalse(plans["business"]["required"])
        self.assertEqual(plans["business"]["reason"], "ADOPTED_REGISTRY_MISSING")
        self.assertEqual(plans["unknown"]["action"], "BLOCKED")
        self.assertEqual(plans["security"]["reason"], "NOT_ADOPTED")
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_unadopted_domains_do_not_launch_or_claim_artifacts(self):
        result = run_governance(self.cfg)
        self.assertEqual(result.overall, "PASS", result.issues)
        self.assertEqual(len(result.outcomes), 11)
        self.assertEqual([o.checker_id for o in result.outcomes if o.command],
                         ["arch", "mapper", "asset", "health"])
        for outcome in result.outcomes[4:]:
            self.assertEqual((outcome.state, outcome.reason), ("SKIPPED", "NOT_ADOPTED"))
            self.assertFalse(outcome.applicable)
            self.assertIsNone(outcome.artifact)

    def test_nonstandard_config_reaches_all_scans_and_baseline(self):
        selected = self.cfg.with_name("other config.yaml")
        selected.write_bytes(self.cfg.read_bytes())
        self.cfg.write_text("invalid: [\n")
        for command in ("run", "gate"):
            with self.subTest(command=command):
                proc = self.cli(command, "--config", str(selected), "--json")
                data = json.loads(proc.stdout)
                self.assertEqual(data["overall"], "PASS", data["issues"])
                for item in data["outcomes"][:4]:
                    self.assertTrue(item["command"].endswith(str(selected)), item)
        # Parent and action positions of --config must both work.
        for args in (["--config", str(selected), "propose"], ["propose", "--config", str(selected)]):
            proc = self.cli("baseline", *args)
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
            self.assertEqual(json.loads(proc.stdout)["issues"], [])

    def test_old_mapper_artifact_is_not_evidence_for_disabled_technology(self):
        previous = run_governance(self.cfg)
        prior = self.root / previous.evidence["artifacts"]["mapper"]
        stale = self.root / ARTIFACT_RELPATHS["mapper"]
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_bytes(prior.read_bytes())
        old = stale.read_bytes()
        self.cfg.write_text(self.cfg.read_text().replace("mybatis:\n    enabled: true",
                                                        "mybatis:\n    enabled: false"))
        config = load_config_or_raise(self.cfg)
        self.assertFalse(full_registry().get("mapper").applicable(config.technology))
        proposal, issues = propose_from_real_scan(config, baseline_id="new", scripts_dir=SCRIPTS)
        self.assertEqual(issues, [])
        self.assertEqual(set(proposal.artifact_digests), {"arch", "asset", "health"})
        self.assertNotIn("mapper", proposal.checker_execution_status)
        self.assertEqual(stale.read_bytes(), old)
        self.assertEqual(prior.read_bytes(), old)

    def test_bad_provenance_does_not_overwrite_proposal(self):
        other = self.root.parent
        with tempfile.TemporaryDirectory(dir=other) as clean:
            config = build_java_project(Path(clean), git=False)
            out = Path(clean) / "proposal.yaml"
            out.write_bytes(b"keep this proposal")
            proc = self.cli("baseline", "propose", "--config", str(config), "--out", str(out))
            self.assertNotEqual(proc.returncode, 0)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "BLOCKED")
            self.assertIn("BASELINE_SCAN_PROVENANCE_UNAVAILABLE", report["issues"])
            self.assertEqual(out.read_bytes(), b"keep this proposal")

    def test_replaced_artifact_cannot_be_promoted_by_rehashing(self):
        config = load_config_or_raise(self.cfg)
        outcomes = schedule_checkers(default_registry(), SCRIPTS, self.root, config.technology,
                                     run_id="original", project_id=config.project_id)
        path = self.root / next(o.artifact for o in outcomes if o.checker_id == "arch")
        report = json.loads(path.read_text())
        report["extra"] = "modified after verification"
        for replaced_id in ("original", "different"):
            with self.subTest(replaced_id=replaced_id):
                path.write_text(json.dumps(stamp_artifact(
                    report, run_id=replaced_id, project_id=config.project_id, checker_id="arch")))
                stage = run_baseline_compare(config, self.root, outcomes, "original")
                self.assertTrue(stage.block, stage)
                self.assertIn("BASELINE_ARTIFACT_UNTRUSTED:arch", ";".join(stage.issues))

    def test_trace_reports_actual_changes_and_withholds_raw_diff(self):
        (self.root / "notes.md").write_text("do not copy this text into evidence")
        result = run_governance(self.cfg, only=["business"], diff_text="private change body")
        trace = build_development_trace(result, "test", "codex")
        self.assertEqual(trace["changed_files"], ["notes.md"])
        self.assertEqual(trace["verification_evidence"]["run_id"], result.run_id)
        self.assertNotIn("private change body", json.dumps(result.to_dict()))
        self.assertNotIn("do not copy this text", json.dumps(trace))

    def test_config_changed_by_checker_invalidates_the_run(self):
        script = self.root / "fixture.py"
        script.write_text(
            "from pathlib import Path\nimport sys\n"
            "path = Path(sys.argv[-1])\n"
            "path.write_text(path.read_text().replace('mode: observe', 'mode: enforce'))\n")
        registry = CheckerRegistry([CheckerSpec("fixture", str(script))])
        with self.assertRaisesRegex(ConfigValidationError, "CONFIG_CHANGED_DURING_SCAN"):
            run_governance(self.cfg, registry=registry)

    def test_evidence_publish_failure_preserves_previous_report(self):
        report = self.root / "report.json"
        report.write_text("previous")
        from core.engine.evidence import write_evidence
        with mock.patch("core.storage.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                write_evidence({"overall_gate": "PASS"}, report)
        self.assertEqual(report.read_text(), "previous")
        self.assertFalse(list(self.root.glob(".tmp-aegis-*")))

    def test_failed_evidence_output_does_not_print_success(self):
        proc = self.cli("run", "--only", "business", "--evidence", str(self.root))
        self.assertEqual(proc.returncode, 3)
        self.assertIn("AEGIS_EVIDENCE_ERROR", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("AEGIS_GATE", proc.stdout)

    def test_approval_refusal_is_consistent_across_gate_and_evidence(self):
        path = self.root / ".aegis/evidence/approval.json"
        proc = self.cli("gate", "--tier", "HIGH", "--json", "--evidence", str(path))
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(result["overall"], "BLOCKED")
        self.assertEqual(result["evidence"], json.loads(path.read_text()))
        self.assertEqual(result["evidence"]["governance"]["raw_overall"], "PASS")
        self.assertEqual(result["evidence"]["governance"]["final_overall"], "BLOCKED")
        self.assertEqual(result["evidence"]["approval"],
                         {"required": True, "satisfied": False, "issues": ["APPROVAL_MISSING"]})

    def test_manifest_write_failure_is_blocked(self):
        (self.root / ".aegis" / "state").write_text("cannot create run directory")
        proc = self.cli("run", "--json")
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertIn("BASELINE_MANIFEST_WRITE_FAILED", json.loads(proc.stdout)["issues"])
        self.assertNotIn("Traceback", proc.stderr)


class DualRootExecution(dual._WP12Harness):
    def test_redirected_checkout_and_custom_mapper_roots_are_covered(self):
        from tests.java_fixture import MAPPER_CLEAN, build_java_project, git_init_commit
        custom = {name.replace("src/main/resources/mapper", "db/xml"): text
                  for name, text in MAPPER_CLEAN.items()}
        with mock.patch.dict(MAPPER_CLEAN, custom, clear=True):
            cfg = build_java_project(self.src, project_id="wp12", git=False)
        cfg.write_text(cfg.read_text().replace("src/main/resources/mapper", "db/xml"))
        git_init_commit(self.src)
        config, base, head = self._clone()
        alias = self.base_dir / "checkout-alias"
        alias.symlink_to(self.src, target_is_directory=True)
        env = dict(self._env(base, head), AEGIS_SOURCE_ROOT=str(alias))
        with mock.patch.dict(os.environ, env):
            result = run_governance(config, jobs=4)
        source = result.evidence["source_gate"]
        self.assertEqual(source["state"], "PASS", source["issues"])
        self.assertEqual(source["coverage"]["mapper"]["primary_applicable_count"], 2)
        self.assertEqual(result.evidence["coverage"]["mapper"]["covered"], 2)

    def test_frozen_disabled_technology_and_isolated_manifest(self):
        cfg, base, head = self._build_java()
        cfg.write_text(cfg.read_text().replace("mybatis:\n    enabled: true",
                                               "mybatis:\n    enabled: false"))
        with mock.patch.dict(os.environ, self._env(base, head)):
            result = run_governance(cfg)
        self.assertEqual(self._oc(result.outcomes, "mapper").reason, "NOT_APPLICABLE")
        source = result.evidence["source_gate"]
        self.assertNotIn("mapper", source["coverage"])
        self.assertEqual(source["state"], "PASS", source["issues"])
        manifest = Path(result.evidence["baseline"]["manifest_path"])
        self.assertTrue(manifest.is_relative_to(self.runtime))
        self.assertTrue(manifest.is_file())
        self.assertFalse((self.core / ".aegis/state/runs").exists())


class CheckerProtocol(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()

    def test_classifier_is_a_single_core_function(self):
        spec = importlib.util.spec_from_file_location("legacy", SCRIPTS / "gate-check.py")
        legacy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(legacy)
        self.assertEqual(legacy.classify_gate.__module__, "core.engine.classification")
        self.assertEqual(legacy.classify_gate("health", {"status": "PASS", "output": "[]"}, "ci"),
                         "BLOCKED")
        self.assertEqual(legacy.classify_gate("health", {"status": "PASS", "output": "bad"}, "ci"),
                         "BLOCKED")

    def test_subprocess_does_not_load_a_script_as_a_policy(self):
        (self.scripts / "gate-check.py").write_text("raise AssertionError('wrong authority')")
        (self.scripts / "check.py").write_text("print('NEW_VIOLATION WRITE')")
        outcome = run_checker(CheckerSpec("arch", "check.py"), self.scripts, self.root, {})
        self.assertEqual(outcome.state, "FAIL")

    def test_failed_or_invalid_scan_cannot_pass_with_exit_zero(self):
        relpath = ".aegis/assessments/fixture.json"
        for status, count in (("FAILED", 3), ("COMPLETED", "3"), ("COMPLETED", -1),
                              ("COMPLETED_WITH_FINDINGS", 0), ("COMPLETED", True),
                              ("SKIPPED", 3), (["COMPLETED"], 3)):
            with self.subTest(status=status, count=count):
                (self.scripts / "check.py").write_text(
                    f"import sys\nsys.path.insert(0, {str(AEGIS)!r})\n"
                    "from pathlib import Path\nfrom core.engine.artifact import finalize_artifact\n"
                    f"finalize_artifact(Path.cwd(), {relpath!r}, {{}}, checker_id='fixture', "
                    f"execution_status={status!r}, scanned_files={count!r})\n")
                outcome = run_checker(CheckerSpec("fixture", "check.py", scan_checker=True,
                                                  artifact_relpath=relpath),
                                      self.scripts, self.root, {}, project_id="fixture")
                self.assertEqual(outcome.state, "BLOCKED", outcome)

    def test_legacy_fault_matrix_reports_all_scenarios(self):
        proc = subprocess.run([sys.executable, str(SCRIPTS / "gate-check.py"), "test"],
                              capture_output=True, text=True, cwd=self.root)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("10/10 PASS", proc.stdout)
