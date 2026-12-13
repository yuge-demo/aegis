"""Production run, independent path inventory, automatic trace and retention."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.engine.run import run_governance
from core.engine.runtime_paths import RUNS_ROOT
from core.engine.coverage import verify_scan_coverage
from tests.java_fixture import build_java_project

CLI = Path(__file__).resolve().parents[1] / "scripts/aegis.py"


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = build_java_project(self.root)
        self.runs = self.root / RUNS_ROOT

    def history(self, *args):
        p = subprocess.run([sys.executable, str(CLI), "history", "--config", str(self.cfg),
                            "--json", *args], text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_real_targets_and_private_trace(self):
        result = run_governance(self.cfg, task_id="review-8", diff_text="private-diff-do-not-log")
        self.assertEqual(result.overall, "PASS", result.issues)
        cov = result.evidence["coverage"]
        self.assertEqual({k: v["expected"] for k, v in cov.items()},
                         {"arch": 7, "mapper": 2, "asset": 5, "health": 7})
        for row in cov.values():
            self.assertEqual(row["covered"], row["expected"])
            self.assertTrue(row["complete"])
        path = self.root / result.evidence["development_trace"]
        self.assertEqual(path.parent, self.runs / result.run_id)
        trace = json.loads(path.read_text())
        self.assertEqual(trace["task_id"], "review-8")
        self.assertEqual(trace["verification_evidence"]["run_id"], result.run_id)
        self.assertNotIn("private-diff-do-not-log", path.read_text())
        self.assertNotIn(str(self.root), path.read_text())
        self.assertIsNone(self.history()["runs"][0]["debt"])

    def test_checkout_under_build_does_not_disable_real_mapper_roots(self):
        config = build_java_project(self.root / "build/backend")
        result = run_governance(config, jobs=2)
        self.assertEqual(result.evidence["coverage"]["mapper"]["covered"], 2)
        self.assertEqual(result.overall, "PASS", result.issues)

    def test_duplicate_evidence_cannot_cover_a_second_file(self):
        result = verify_scan_coverage("arch", {"scanned_count": 2, "scanned_paths": ["A.java"] * 2},
                                      {"files": [{"path": "A.java"}, {"path": "B.java"}]})
        self.assertFalse(result["ok"])
        self.assertEqual(result["covered_count"], 1)

    def test_omission_blocks_even_if_scan_count_matches(self):
        from core.engine.scheduler import verify_artifact
        def omit(*args, **kw):
            report, errors = verify_artifact(*args, **kw)
            if kw.get("checker_id") == "arch":
                report["scanned_paths"].pop()
                report["scanned_count"] -= 1
            return report, errors
        with patch("core.engine.scheduler.verify_artifact", side_effect=omit):
            result = run_governance(self.cfg)
        self.assertEqual(result.overall, "BLOCKED")
        self.assertEqual(result.evidence["coverage"]["arch"]["missing"], 1)

    def test_retention_is_reversible_and_skips_unfinished_and_symlinks(self):
        first, second = [run_governance(self.cfg, only=["business"]) for _ in range(2)]
        (self.runs / "active").mkdir()
        (self.runs / "baseline-apply").mkdir()
        (self.runs / "alias").symlink_to(self.runs / first.run_id, target_is_directory=True)
        candidate = self.history("archive", "--keep", "1")
        self.assertEqual(candidate["selected"], [first.run_id])
        self.assertEqual(len(self.history()["runs"]), 2)
        self.history("archive", "--keep", "1", "--apply")
        self.assertEqual([r["run_id"] for r in self.history()["runs"]], [second.run_id])
        self.assertEqual(len(self.history("--all")["runs"]), 2)
        self.assertTrue((self.runs / first.run_id / "development-trace.json").is_file())
        self.history("restore", "--run-id", first.run_id, "--apply")
        self.assertEqual(len(self.history()["runs"]), 2)
        self.assertEqual(list((self.runs / "active").iterdir()), [])

    def test_corrupt_or_foreign_trace_does_not_count(self):
        r = run_governance(self.cfg, only=["business"])
        trace = self.runs / r.run_id / "development-trace.json"
        trace.write_text("{")
        bad = self.history()
        self.assertEqual(bad["runs"], [])
        self.assertEqual(bad["invalid"], 1)

    def test_scope_history_accepts_old_traces_and_isolates_bad_coverage(self):
        result = run_governance(self.cfg, only=["business"])
        trace = self.runs / result.run_id / "development-trace.json"
        record = json.loads(trace.read_text())
        record["coverage"] = {"asset": {"complete": True}}
        trace.write_text(json.dumps(record))
        self.assertNotIn("test_scope_gaps", self.history()["runs"][0])
        for invalid in (None, {"asset": []}, {"asset": {"test_scope_gaps": {"m": "PASS"}}}):
            record["coverage"] = invalid
            trace.write_text(json.dumps(record))
            self.assertEqual(self.history()["invalid"], 1)

    def test_concurrent_run_creation_is_not_a_source_mutation(self):
        from core.engine import risk
        for run_root in (self.root, self.root / "alternate"):
            real = risk._snapshot_manifest

            def publish(*args):
                dest = run_root / RUNS_ROOT / "other-run" / "development-trace.json"
                dest.parent.mkdir(parents=True)
                dest.write_text("{}")
                return real(*args)

            with patch.dict(os.environ, AEGIS_RUNTIME_ROOT=str(run_root)):
                before = risk.resolve_change_evidence(self.root)
                with patch.object(risk, "_snapshot_manifest", side_effect=publish):
                    during = risk.resolve_change_evidence(self.root)
                after = risk.resolve_change_evidence(self.root)
                self.assertFalse(during["uncertain"])
                self.assertEqual(risk.change_evidence_digest(before), risk.change_evidence_digest(after))
                self.assertEqual(after["files"], [])

    def test_real_mid_scan_edits_still_make_approval_uncertain(self):
        from core.engine import risk
        real = risk._snapshot_manifest
        def change(*args):
            (self.root / "new.txt").write_text("actual project change")
            return real(*args)
        with patch.object(risk, "_snapshot_manifest", side_effect=change):
            self.assertTrue(risk.resolve_change_evidence(self.root)["uncertain"])

    def test_timeout_does_not_erase_expected_scope(self):
        from core.engine.scheduler import _CheckerRun
        real = _CheckerRun.invoke

        def timeout(run, spec, cmd, directory):
            if spec.checker_id == "health":
                raise subprocess.TimeoutExpired(cmd, 1)
            return real(run, spec, cmd, directory)
        with patch.object(_CheckerRun, "invoke", timeout):
            result = run_governance(self.cfg, jobs=4)
        self.assertEqual(result.overall, "BLOCKED")
        row = self.history()["runs"][0]
        self.assertEqual((row["covered"], row["expected"]), (14, 21))

    def test_generic_export_cannot_overwrite_another_trace(self):
        result = run_governance(self.cfg, only=["business"])
        path = self.root / result.evidence["development_trace"]
        before = path.read_bytes()
        p = subprocess.run([sys.executable, str(CLI), "run", "--only", "business",
                            "--config", str(self.cfg), "--evidence", str(path)], capture_output=True)
        self.assertEqual(p.returncode, 3)
        self.assertEqual(path.read_bytes(), before)

    def test_trace_failure_never_reports_success(self):
        with patch("core.engine.history.atomic_write_text", side_effect=OSError("full")):
            result = run_governance(self.cfg, only=["business"])
        self.assertEqual(result.overall, "BLOCKED")
        self.assertIn("TRACE_WRITE_FAILED", result.issues)
        self.assertNotIn("development_trace", result.evidence)
