#!/usr/bin/env python3
"""AEGIS v1.1 R5 — local Hook / CI gate contract tests (code-level).

Verifies the local pre-commit hook invokes the unified engine, reports its
outcomes as advisory, feeds the staged change as risk evidence, and that the
installer never overwrites an existing user hook. Setup errors remain blocking.
Verifies the CI template runs the unified full-domain entry fail-closed with
traceable evidence upload and a stable required-status-check job name.

Hook result handling is tested with a stub aegis.py (deterministic gate codes).
GitHub server-side protection is READ-ONLY reported separately (no auth here).
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.loader import safe_load_yaml  # noqa: E402
from core.install.scaffold import init_project  # noqa: E402

HOOK_TEMPLATE = AEGIS / "templates" / "hooks" / "pre-commit"
CI_TEMPLATE = AEGIS / "templates" / "ci" / "aegis-ci.yaml"
REPO_WORKFLOW = AEGIS.parent / ".github" / "workflows" / "aegis-ci.yml"

CONFIG = """schema_version: 1
project:
  project_id: r5proj
  project_name: r5proj
  root: ".."
technology:
  java: {enabled: false}
  mybatis: {enabled: false}
modules: []
build:
  commands: []
governance:
  mode: observe
"""

STUB = """import os, sys
if "--changed-files" in sys.argv:
    i = sys.argv.index("--changed-files")
    rec = os.environ.get("STUB_RECORD")
    if rec:
        with open(sys.argv[i + 1], encoding="utf-8") as fh:
            open(rec, "w", encoding="utf-8").write(fh.read())
sys.exit(int(os.environ.get("STUB_EXIT", "0")))
"""


class TestHookContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r5hook-")
        self.root = Path(self.tmp.name)
        self.project = self.root / "proj"
        (self.project / ".aegis").mkdir(parents=True)
        (self.project / ".aegis" / "aegis-project.yaml").write_text(
            CONFIG, encoding="utf-8")
        # stub AEGIS core
        self.core = self.root / "core"
        (self.core / "scripts").mkdir(parents=True)
        (self.core / "scripts" / "aegis.py").write_text(STUB, encoding="utf-8")
        # install the real hook template
        hooks = self.project / ".aegis" / "hooks"
        hooks.mkdir(parents=True)
        self.hook = hooks / "pre-commit"
        self.hook.write_text(HOOK_TEMPLATE.read_text(encoding="utf-8"),
                             encoding="utf-8")
        self.hook.chmod(0o755)
        self.record = self.root / "record.txt"
        subprocess.run(["git", "init", "-q"], cwd=self.project,
                       capture_output=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _run_hook(self, stub_exit="0", stage=None, env_extra=None):
        if stage:
            (self.project / stage).write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", stage], cwd=self.project,
                           capture_output=True)
        env = dict(os.environ, AEGIS_HOME=str(self.core),
                   STUB_EXIT=stub_exit, STUB_RECORD=str(self.record))
        if env_extra:
            env.update(env_extra)
        return subprocess.run(["sh", str(self.hook)], cwd=self.project,
                              capture_output=True, text=True, env=env)

    def test_pass_allows_commit(self):
        self.assertEqual(self._run_hook("0").returncode, 0)

    def test_fail_is_visible_but_does_not_block_commit(self):
        proc = self._run_hook("2")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("advisory", proc.stderr)

    def test_blocked_is_advisory(self):
        self.assertEqual(self._run_hook("3").returncode, 0)

    def test_unknown_is_advisory(self):
        # UNKNOWN maps to exit 3 in the unified gate contract
        self.assertEqual(self._run_hook("3").returncode, 0)

    def test_approval_required_is_advisory(self):
        self.assertEqual(self._run_hook("4").returncode, 0)

    def test_advisory_failure_is_not_silent(self):
        proc = self._run_hook("2")
        self.assertIn("2", proc.stderr)

    def test_missing_config_blocks(self):
        (self.project / ".aegis" / "aegis-project.yaml").unlink()
        self.assertEqual(self._run_hook("0").returncode, 1)

    def test_missing_core_blocks(self):
        proc = self._run_hook("0", env_extra={"AEGIS_HOME": str(self.root / "nope")})
        self.assertEqual(proc.returncode, 1)

    def test_feeds_staged_change_as_evidence(self):
        proc = self._run_hook("0", stage="benign.txt")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(self.record.exists())
        self.assertIn("benign.txt", self.record.read_text(encoding="utf-8"))

    def test_git_evidence_failure_blocks_before_the_engine_runs(self):
        proc = self._run_hook("0", env_extra={"GIT_INDEX_FILE": str(self.root)})
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(self.record.exists())


class TestInstallerProtectsUserHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r5inst-")
        self.root = Path(self.tmp.name)
        self.project = self.root / "proj"
        self.project.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.project,
                       capture_output=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_user_hook_never_overwritten(self):
        hookdir = self.project / ".git" / "hooks"
        hookdir.mkdir(parents=True, exist_ok=True)
        userhook = hookdir / "pre-commit"
        userhook.write_text("#!/bin/sh\necho USER HOOK\n", encoding="utf-8")
        result = init_project(self.project, project_id="r5", git_hook=True)
        self.assertEqual(userhook.read_text(encoding="utf-8"),
                         "#!/bin/sh\necho USER HOOK\n")
        actions = {a["path"]: a["action"] for a in result["actions"]}
        self.assertEqual(actions.get(".git/hooks/pre-commit"), "SKIPPED_EXISTS")

    def test_absent_hook_wired_as_delegate(self):
        result = init_project(self.project, project_id="r5", git_hook=True)
        hook = self.project / ".git" / "hooks" / "pre-commit"
        self.assertTrue(hook.is_file())
        self.assertIn(".aegis/hooks/pre-commit", hook.read_text(encoding="utf-8"))
        actions = {a["path"]: a["action"] for a in result["actions"]}
        self.assertEqual(actions.get(".git/hooks/pre-commit"), "CREATED")


class TestCiTemplateContract(unittest.TestCase):
    def setUp(self):
        self.doc = safe_load_yaml(CI_TEMPLATE.read_text(encoding="utf-8"))
        self.steps = self.doc["jobs"]["aegis"]["steps"]

    def _run_steps(self):
        return [s.get("run", "") for s in self.steps if "run" in s]

    def test_workflow_name_stable(self):
        self.assertEqual(self.doc["name"], "AEGIS Governance")

    def test_required_status_check_job_name(self):
        # the required status check must match this stable job id/name
        self.assertIn("aegis", self.doc["jobs"])
        self.assertEqual(self.doc["jobs"]["aegis"]["runs-on"], "ubuntu-latest")

    def test_runs_unified_full_entry(self):
        runs = "\n".join(self._run_steps())
        self.assertIn("aegis.py", runs)
        self.assertIn("--mode full", runs)

    def test_feeds_change_evidence(self):
        runs = "\n".join(self._run_steps())
        self.assertIn("--changed-files", runs)
        self.assertIn("--diff-file", runs)

    def test_uploads_traceable_evidence(self):
        runs = "\n".join(self._run_steps())
        self.assertIn("--evidence", runs)
        upload = [s for s in self.steps
                  if str(s.get("uses", "")).startswith("actions/upload-artifact")]
        self.assertTrue(upload)
        self.assertEqual(upload[0].get("if"), "always()")

    def test_fail_closed_no_continue_on_error(self):
        gov = [s for s in self.steps if "aegis.py" in s.get("run", "")]
        self.assertTrue(gov)
        for s in gov:
            self.assertNotEqual(s.get("continue-on-error"), True)

    def test_repo_self_workflow_parses_and_runs_canonical(self):
        doc = safe_load_yaml(REPO_WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(doc["name"], "AEGIS CI")
        runs = "\n".join(s.get("run", "")
                         for s in doc["jobs"]["unit-tests"]["steps"])
        self.assertIn("unittest discover", runs)


if __name__ == "__main__":
    unittest.main()
