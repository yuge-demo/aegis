"""Git-level tests for the shared project CI hook."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


HOOK = Path(__file__).resolve().parents[1] / "scripts/aegis-pre-push.py"


class PrePushTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        self.remote = self.root / "remote.git"
        self.hooks = self.root / "hooks"
        self.core = self.root / "governance-core"
        self.repo.mkdir()
        self.hooks.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="CI test", GIT_AUTHOR_EMAIL="ci@example.test",
                        GIT_COMMITTER_NAME="CI test", GIT_COMMITTER_EMAIL="ci@example.test",
                        PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
        self.git("init", "-qb", "main")
        self.git("init", "-q", "--bare", "--initial-branch=unused", str(self.remote))
        self.git("config", "core.hooksPath", str(self.hooks))
        (self.hooks / "pre-push").symlink_to(HOOK)
        (self.repo / ".gitignore").write_text(".aegis/\n", encoding="utf-8")
        (self.repo / "payload.txt").write_text("committed", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.git("remote", "add", "origin", str(self.remote))
        (self.repo / ".aegis/state").mkdir(parents=True)
        (self.repo / ".aegis/state/aegis-version.lock").write_text(
            json.dumps({"lock_format": "aegis-version-lock/1", "aegis_home": str(self.core)}),
            encoding="utf-8",
        )
        (self.core / "scripts").mkdir(parents=True)
        (self.core / "scripts/aegis.py").write_text(
            "import os, sys\n"
            "from pathlib import Path\n"
            "name = sys.argv[sys.argv.index('--changed-files') + 1]\n"
            "assert b'payload.txt\\x00' in Path(name).read_bytes()\n"
            "if not os.getenv('TEST_EMPTY_EVIDENCE'): print('{\"overall\": \"PASS\"}')\n"
            "sys.exit(int(os.getenv('TEST_GOVERNANCE_EXIT', '0')))\n",
            encoding="utf-8",
        )

    def git(self, *args, check=True):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env,
                              check=check, capture_output=True, text=True, timeout=60)

    def configure(self, program="from pathlib import Path; assert Path('payload.txt').read_text() == 'committed'", extra_commands=None):
        config = {
            "schema_version": 1,
            "project": {"project_id": "fixture", "project_name": "Fixture", "root": ".."},
            "modules": [{"module_id": "fixture", "module_path": ".", "kind": "python"}],
            "build": {"commands": [{"id": "project-test", "argv": [sys.executable, "-c", program]}] + (extra_commands or [])},
        }
        (self.repo / ".aegis/aegis-project.yaml").write_text(
            yaml.safe_dump(config), encoding="utf-8",
        )

    def report(self):
        paths = list(self.repo.glob(".aegis/state/ci/pre-push-*/report.json"))
        self.assertEqual(len(paths), 1)
        return json.loads(paths[0].read_text(encoding="utf-8"))

    def test_dirty_checkout_uses_committed_tree_and_the_pinned_governance_core(self):
        self.configure()
        payload = self.repo / "payload.txt"
        payload.write_text("local work in progress", encoding="utf-8")
        result = self.git("push", "origin", "main", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(payload.read_text(encoding="utf-8"), "local work in progress")
        report = self.report()
        self.assertEqual(report["governance_core"], str(self.core))
        self.assertEqual(report["commit"], self.git("rev-parse", "HEAD").stdout.strip())
        self.assertEqual([step["exit_code"] for step in report["steps"]], [0, 0])

    def test_governance_denial_is_reported_but_does_not_stop_ci_or_push(self):
        self.configure()
        self.env["TEST_GOVERNANCE_EXIT"] = "4"
        result = self.git("push", "origin", "main", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.report()
        self.assertEqual([step["exit_code"] for step in report["steps"]], [4, 0])
        self.assertEqual(report["exit_code"], 0)
        self.assertIn(self.git("rev-parse", "HEAD").stdout.strip(), self.git("ls-remote", "origin", "refs/heads/main").stdout)

    def test_build_failure_stops_push(self):
        self.configure("raise SystemExit(7)")
        result = self.git("push", "origin", "main", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([step["exit_code"] for step in self.report()["steps"]], [0, 7])

    def test_missing_governance_evidence_is_reported_and_ci_runs(self):
        self.configure()
        self.env["TEST_EMPTY_EVIDENCE"] = "1"
        result = self.git("push", "origin", "main", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.report()
        self.assertEqual([step["id"] for step in report["steps"]], ["governance", "build-project-test"])
        self.assertEqual(report["steps"][0]["overall"], "UNKNOWN")
        self.assertEqual(report["exit_code"], 0)

    def test_unavailable_governance_installation_does_not_stop_ci(self):
        self.configure()
        (self.core / "scripts/aegis.py").unlink()
        result = self.git("push", "origin", "main", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.report()
        self.assertEqual([step["id"] for step in report["steps"]], ["governance", "build-project-test"])
        self.assertEqual(report["steps"][0]["overall"], "UNKNOWN")
        self.assertTrue(report["steps"][0]["advisory"])

    def test_ci_runs_remaining_commands_and_preserves_failure(self):
        self.configure("raise SystemExit(7)", extra_commands=[
            {"id": "second-check", "argv": [sys.executable, "-c", "print('second check ran')"]},
        ])
        self.env["TEST_GOVERNANCE_EXIT"] = "4"
        result = self.git("push", "origin", "main", check=False)
        self.assertNotEqual(result.returncode, 0)
        report = self.report()
        self.assertEqual([step["exit_code"] for step in report["steps"]], [4, 7, 0])
        self.assertEqual(report["exit_code"], 7)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").stdout, "")

    def test_non_adopted_repo_and_deletion_do_not_run_project_ci(self):
        self.git("push", "origin", "main")
        self.configure("raise SystemExit(7)")
        self.git("push", "origin", "main")
        self.git("push", "origin", ":main")
        self.assertFalse((self.repo / ".aegis/state/ci").exists())


if __name__ == "__main__":
    unittest.main()
