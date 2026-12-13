#!/usr/bin/env python3
"""AEGIS v1.1 R2 — unified-engine evidence trustworthiness tests.

Covers every R2-E scenario: stale/missing/corrupt/tampered/foreign artifacts,
write failure, wrong project/run identity, UNKNOWN/BLOCKED execution_status,
zero-file scan, and a normal fresh artifact. Unit tests exercise the production
artifact contract directly; scheduler tests run REAL checker subprocesses with
the production gate-check classifier copied in (single classification authority).
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.engine import GateState, CheckerSpec  # noqa: E402
from core.engine.scheduler import run_checker  # noqa: E402
from core.engine.artifact import (  # noqa: E402
    ArtifactWriteError, finalize_artifact, new_run_id, quarantine_artifact,
    stamp_artifact, verify_artifact,
)

SCRIPTS = AEGIS / "scripts"
REL = ".aegis/assessments/fake/fake-scan.json"


class TestArtifactContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r2-")
        self.root = Path(self.tmp.name)
        self.run_id = new_run_id()

    def tearDown(self):
        self.tmp.cleanup()

    def _stamp(self, **kw):
        base = {"execution_status": "COMPLETED",
                "summary": {"scanned_files": 3}, "findings": []}
        base.update(kw.pop("report", {}))
        return stamp_artifact(base, run_id=kw.get("run_id", self.run_id),
                              project_id=kw.get("project_id", "proj"),
                              checker_id=kw.get("checker_id", "fake"),
                              execution_status=base.get("execution_status"),
                              scanned_files=3)

    def _write(self, report):
        p = self.root / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report), encoding="utf-8")
        return p

    def _verify(self, **kw):
        return verify_artifact(self.root, REL, run_id=kw.get("run_id", self.run_id),
                               project_id=kw.get("project_id", "proj"),
                               checker_id=kw.get("checker_id", "fake"),
                               run_start_ts=kw.get("run_start_ts", time.time() - 5))

    def test_fresh_valid_artifact_trusted(self):
        self._write(self._stamp())
        art, issues = self._verify()
        self.assertEqual(issues, [])
        self.assertEqual(art["run_id"], self.run_id)
        self.assertTrue(art["artifact_digest"].startswith("aart1:"))

    def test_missing_artifact(self):
        art, issues = self._verify()
        self.assertIsNone(art)
        self.assertIn("ARTIFACT_MISSING", issues)

    def test_stale_artifact(self):
        p = self._write(self._stamp())
        old = time.time() - 1000
        os.utime(p, (old, old))
        _, issues = self._verify()
        self.assertIn("ARTIFACT_STALE", issues)

    def test_corrupt_artifact(self):
        p = self.root / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not valid json", encoding="utf-8")
        art, issues = self._verify()
        self.assertIsNone(art)
        self.assertIn("ARTIFACT_CORRUPT", issues)

    def test_wrong_run_id(self):
        self._write(self._stamp())
        _, issues = self._verify(run_id="some-other-run")
        self.assertIn("ARTIFACT_RUN_MISMATCH", issues)

    def test_wrong_project_id(self):
        self._write(self._stamp())
        _, issues = self._verify(project_id="other-project")
        self.assertIn("ARTIFACT_PROJECT_MISMATCH", issues)

    def test_wrong_checker_id(self):
        self._write(self._stamp())
        _, issues = self._verify(checker_id="other-checker")
        self.assertIn("ARTIFACT_CHECKER_MISMATCH", issues)

    def test_tampered_artifact(self):
        report = self._stamp()
        p = self._write(report)
        report["summary"]["scanned_files"] = 999  # modify without re-digesting
        p.write_text(json.dumps(report), encoding="utf-8")
        _, issues = self._verify()
        self.assertIn("ARTIFACT_TAMPERED", issues)

    def test_finalize_stamps_identity_in_place(self):
        report = {"execution_status": "COMPLETED", "summary": {"scanned_files": 2}}
        os.environ["AEGIS_RUN_ID"] = self.run_id
        os.environ["AEGIS_PROJECT_ID"] = "proj"
        os.environ["AEGIS_CHECKER_ID"] = "fake"
        try:
            finalize_artifact(self.root, REL, report, checker_id="fake")
        finally:
            for k in ("AEGIS_RUN_ID", "AEGIS_PROJECT_ID", "AEGIS_CHECKER_ID"):
                os.environ.pop(k, None)
        self.assertEqual(report["run_id"], self.run_id)  # mutated in place
        art, issues = self._verify()
        self.assertEqual(issues, [])
        self.assertEqual(art, report)  # stdout-object == on-disk artifact

    def test_write_failure_raises(self):
        # parent path is a FILE -> mkdir fails -> ArtifactWriteError (fail-closed)
        blocker = self.root / ".aegis" / "assessments"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("i am a file, not a dir", encoding="utf-8")
        with self.assertRaises(ArtifactWriteError):
            finalize_artifact(self.root, REL, {"execution_status": "COMPLETED"},
                              checker_id="fake")

    def test_quarantine_preserves_history(self):
        p = self._write(self._stamp())
        original = p.read_text(encoding="utf-8")
        dest = quarantine_artifact(self.root, REL, self.run_id)
        self.assertFalse(p.exists())          # isolated from the fixed path
        self.assertIsNotNone(dest)
        self.assertEqual(dest.read_text(encoding="utf-8"), original)  # preserved
        self.assertIn("quarantine", str(dest))


class TestSchedulerEvidence(unittest.TestCase):
    """Real subprocess checkers; final Gate state must reflect evidence trust."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r2sched-")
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

    def _run(self, required=True):
        return run_checker(self._spec(required), self.scripts, self.project, {},
                           run_id=self.run_id, run_start_ts=time.time(),
                           project_id="proj")

    def _writes(self, payload_expr, exit_code=0):
        # stub writes a literal artifact dict this run, then exits. R2-A: the
        # artifact is stamped with the production contract (identity + digest) so
        # the ONLY trust issue under test is the intended one (wrong id / zero
        # scan / unknown status), not a missing mandatory field.
        self._checker(
            "import json,os,sys\n"
            f"sys.path.insert(0, {str(AEGIS)!r})\n"
            "from core.engine.artifact import stamp_artifact\n"
            "os.chdir(os.environ['AEGIS_RUNTIME_ROOT'])\n"
            "os.makedirs('.aegis/assessments/fake',exist_ok=True)\n"
            f"d = {payload_expr}\n"
            "d = stamp_artifact(d, run_id=d.get('run_id') or os.environ.get('AEGIS_RUN_ID',''),\n"
            "                 project_id=d.get('project_id','proj'),\n"
            "                 checker_id=d.get('checker_id','fake'),\n"
            "                 execution_status=d.get('execution_status'),\n"
            "                 scanned_files=(d.get('summary') or {}).get('scanned_files'))\n"
            f"open('{REL}','w').write(json.dumps(d))\n"
            f"sys.exit({exit_code})\n")

    def test_stale_old_pass_artifact_never_pass(self):
        # pre-existing old PASS artifact; checker exits 0 without writing.
        p = self.project / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"execution_status": "COMPLETED",
                                 "summary": {"scanned_files": 3}}), encoding="utf-8")
        old = time.time() - 1000
        os.utime(p, (old, old))
        self._checker("import sys\nsys.exit(0)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertIn("ARTIFACT_MISSING", out.reason)  # outside this run, not reused

    def test_checker_fail_with_old_artifact_never_pass(self):
        p = self.project / REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"execution_status": "COMPLETED",
                                 "summary": {"scanned_files": 3}}), encoding="utf-8")
        self._checker("import sys\nsys.exit(2)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)

    def test_exit0_no_artifact_blocked(self):
        self._checker("import sys\nsys.exit(0)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertIn("ARTIFACT_MISSING", out.reason)

    def test_write_failure_warning_then_exit0_blocked(self):
        # the forbidden pattern: WARNING + successful exit, no artifact.
        self._checker("import sys\nprint('WARNING: write failed',file=sys.stderr)\n"
                      "sys.exit(0)\n")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)

    def test_wrong_project_id_blocked(self):
        self._writes("{'run_id':os.environ['AEGIS_RUN_ID'],'project_id':'OTHER',"
                     "'checker_id':'fake','execution_status':'COMPLETED',"
                     "'summary':{'scanned_files':3},'findings':[]}")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertIn("ARTIFACT_PROJECT_MISMATCH", out.reason)

    def test_wrong_run_id_blocked(self):
        self._writes("{'run_id':'WRONG-RUN','project_id':'proj','checker_id':'fake',"
                     "'execution_status':'COMPLETED','summary':{'scanned_files':3},"
                     "'findings':[]}")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertIn("ARTIFACT_RUN_MISMATCH", out.reason)

    def test_execution_status_unknown(self):
        self._writes("{'run_id':os.environ['AEGIS_RUN_ID'],'project_id':'proj',"
                     "'checker_id':'fake','execution_status':'UNKNOWN',"
                     "'summary':{'scanned_files':3},'findings':[]}")
        out = self._run()
        self.assertEqual(out.state, GateState.UNKNOWN)

    def test_execution_status_blocked(self):
        self._writes("{'run_id':os.environ['AEGIS_RUN_ID'],'project_id':'proj',"
                     "'checker_id':'fake','execution_status':'BLOCKED',"
                     "'summary':{'scanned_files':3},'findings':[]}")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)

    def test_zero_scan_blocked(self):
        self._writes("{'run_id':os.environ['AEGIS_RUN_ID'],'project_id':'proj',"
                     "'checker_id':'fake','execution_status':'COMPLETED',"
                     "'summary':{'scanned_files':0},'findings':[]}")
        out = self._run()
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "ZERO_SCAN")

    def test_normal_fresh_artifact_pass(self):
        self._writes("{'run_id':os.environ['AEGIS_RUN_ID'],'project_id':'proj',"
                     "'checker_id':'fake','execution_status':'COMPLETED',"
                     "'summary':{'scanned_files':3},'findings':[]}")
        out = self._run()
        self.assertEqual(out.state, GateState.PASS)
        self.assertEqual(out.run_id, self.run_id)
        self.assertEqual(out.project_id, "proj")
        self.assertIsNotNone(out.started_at)
        self.assertIsNotNone(out.completed_at)

    def test_optional_untrusted_not_pass(self):
        self._checker("import sys\nsys.exit(0)\n")  # no artifact
        out = self._run(required=False)
        self.assertEqual(out.state, GateState.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
