"""WP-05 FINAL P0-B — Trusted workflow source-isolation tests (workflow_run).

The trusted gate's authority must be independent of the current PR. Architecture:
  * aegis-pr-scan.yml      — `pull_request`, UNTRUSTED agent prep, no secrets /
                             no environment, publishes PUBLIC data only.
  * aegis-trusted-approval.yml — `workflow_run` (default-branch authority), the
                             protected trusted gate. A PR editing workflow text
                             cannot change what runs here (T7.1).

Covers:
  * trusted gate triggers on workflow_run (not pull_request / pull_request_target);
  * trusted core checkout pins the protected ref/SHA, never PR merge;
  * PR source isolated to pr-source-data (data only), ref = workflow_run.head_sha;
  * dual-root: AEGIS_SOURCE_ROOT=pr-source-data, AEGIS_RUNTIME_ROOT isolated;
  * upstream artifact downloaded to an isolated dir + validated as pure data;
  * agent (PR) job has no secrets / no protected environment;
  * runner secret only in the trusted job, from the store;
  * REAL fail-closed guards: trusted-source, workflow_run provenance, artifact data;
  * REAL engine: missing Trusted Runner => HIGH/CRITICAL BLOCKED.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

AEGIS = Path(__file__).resolve().parent.parent
RUNNERS = AEGIS / "runners" / "github-actions"
WORKFLOW = RUNNERS / "aegis-trusted-approval.yml"
PR_SCAN = RUNNERS / "aegis-pr-scan.yml"
GUARD = RUNNERS / "verify-trusted-source.sh"
WR_GUARD = RUNNERS / "verify-workflow-run.sh"
ART_GUARD = RUNNERS / "validate-upstream-artifact.sh"
AEGIS_CLI = AEGIS / "scripts" / "aegis.py"

CONFIG = """schema_version: 1
project:
  project_id: secproj
  project_name: secproj
  root: ".."
technology:
  java: {enabled: false}
  mybatis: {enabled: false}
modules:
  - module_id: alpha
    module_path: "alpha"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.demo.alpha
    owned_tables: []
    allowed_dependencies: []
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""


def _checkout_steps(job):
    return [s for s in job["steps"]
            if str(s.get("uses", "")).startswith("actions/checkout")]


def _core_checkouts(job):
    return [s for s in _checkout_steps(job)
            if s.get("with", {}).get("path") != "pr-source-data"]


def _gate_step(job):
    return [s for s in job["steps"] if s.get("name", "").startswith("Gate")][0]


class TestWorkflowRunBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        cls.gate = cls.data["jobs"]["trusted-gate"]
        cls.pr = yaml.safe_load(PR_SCAN.read_text(encoding="utf-8"))
        cls.agent = cls.pr["jobs"]["agent"]

    def test_trusted_gate_triggers_on_workflow_run(self):
        on = self.data.get("on", self.data.get(True))
        self.assertIn("workflow_run", on)
        self.assertNotIn("pull_request", on)
        self.assertNotIn("pull_request_target", on)
        wr = on["workflow_run"]
        self.assertIn("aegis-pr-scan", wr["workflows"])
        self.assertIn("completed", wr["types"])

    def test_pr_scan_triggers_on_pull_request_not_target(self):
        on = self.pr.get("on", self.pr.get(True))
        self.assertIn("pull_request", on)
        self.assertNotIn("pull_request_target", on)

    def test_trusted_core_checkout_pins_protected_ref(self):
        cores = _core_checkouts(self.gate)
        self.assertTrue(cores)
        for s in cores:
            self.assertIn("AEGIS_TRUSTED_CORE_REF", s.get("with", {}).get("ref", ""))

    def test_no_default_pr_merge_checkout_in_trusted_job(self):
        for s in _checkout_steps(self.gate):
            self.assertTrue(s.get("with", {}).get("ref"))
        for s in _core_checkouts(self.gate):
            self.assertNotIn("pull_request", s["with"]["ref"])

    def test_agent_job_no_secrets_no_environment(self):
        self.assertNotIn("environment", self.agent)
        self.assertNotIn("secrets.", yaml.dump(self.agent))

    def test_trusted_job_never_executes_pr_source(self):
        forbidden = ("pr-source-data/.aegis/scripts", "python3 pr-source-data",
                     "bash pr-source-data", "sh pr-source-data",
                     "./pr-source-data", "source pr-source-data")
        for s in self.gate["steps"]:
            run = s.get("run", "")
            for bad in forbidden:
                self.assertNotIn(bad, run)
        gs = _gate_step(self.gate)
        self.assertIn(".aegis/scripts/aegis.py", gs["run"])
        self.assertIn("--config .aegis/aegis-project.yaml", gs["run"])

    def test_pr_source_isolated_data_dir_workflow_run_head(self):
        pr_checkouts = [s for s in _checkout_steps(self.gate)
                        if s.get("with", {}).get("path") == "pr-source-data"]
        self.assertTrue(pr_checkouts)
        for s in pr_checkouts:
            self.assertIn("workflow_run.head_sha", s["with"]["ref"])
        for s in _core_checkouts(self.gate):
            self.assertNotIn("pull_request", s["with"]["ref"])

    def test_dual_root_scan_and_runtime_isolation(self):
        gs = _gate_step(self.gate)
        self.assertIn("pr-source-data", gs["env"]["AEGIS_SOURCE_ROOT"])
        # runtime root isolated outside the workspace (runner.temp).
        self.assertIn("runner.temp", self.gate["env"]["AEGIS_RUNTIME_ROOT"])

    def test_upstream_artifact_isolated_and_validated(self):
        dl = [s for s in self.gate["steps"]
              if str(s.get("uses", "")).startswith("actions/download-artifact")]
        self.assertTrue(dl)
        for s in dl:
            self.assertIn("workflow_run.id", str(s["with"].get("run-id", "")))
            self.assertIn("runner.temp", str(s["with"].get("path", "")))
        names = [s.get("name", "") for s in self.gate["steps"]]
        self.assertTrue(any("Validate upstream artifact" in n for n in names))
        self.assertTrue(any("Verify workflow_run provenance" in n for n in names))

    def test_runner_secret_absent_from_public_artifacts(self):
        uploads = [s for s in self.agent["steps"]
                   if str(s.get("uses", "")).startswith("actions/upload-artifact")]
        self.assertTrue(uploads)
        for s in uploads:
            self.assertEqual(s["with"]["path"], "agent-out/")
        self.assertNotIn("AEGIS_TRUST_DIR", yaml.dump(self.agent))
        self.assertNotIn("secrets.", yaml.dump(self.agent))
        self.assertIn("secrets.AEGIS_TRUST_RUNNER_SECRET", yaml.dump(self.gate))

    def test_trusted_job_protected_environment_secret_from_store(self):
        self.assertEqual(self.gate["environment"], "aegis-trusted")
        secret = _gate_step(self.gate)["env"]["AEGIS_TRUST_RUNNER_SECRET"]
        self.assertIn("secrets.", secret)


class TestTrustedSourceGuard(unittest.TestCase):
    """REAL local execution of the fail-closed trusted-source guard."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="hermes-wp05-guard-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

        def git(*a):
            subprocess.run(["git", "-C", str(self.repo), *a],
                           capture_output=True, text=True, check=True)

        git("init", "-q")
        (self.repo / "f.txt").write_text("trusted\n", encoding="utf-8")
        git("add", "f.txt")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        self.head = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True).stdout.strip()

    def _run(self, env_extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("AEGIS_TRUST")}
        env.update(env_extra)
        return subprocess.run(["bash", str(GUARD)], cwd=str(self.repo),
                              capture_output=True, text=True, env=env)

    def test_guard_refuses_unset_ref(self):
        p = self._run({"PR_HEAD_SHA": "0" * 40})
        self.assertEqual(p.returncode, 1)
        self.assertIn("AEGIS_TRUST_SOURCE_REFUSED", p.stderr)

    def test_guard_refuses_pr_head(self):
        p = self._run({"AEGIS_TRUSTED_CORE_REF": "main",
                       "PR_HEAD_SHA": self.head})
        self.assertEqual(p.returncode, 1)
        self.assertIn("PR head", p.stderr)

    def test_guard_refuses_pr_merge(self):
        p = self._run({"AEGIS_TRUSTED_CORE_REF": "main",
                       "PR_HEAD_SHA": "0" * 40, "PR_MERGE_SHA": self.head})
        self.assertEqual(p.returncode, 1)
        self.assertIn("PR merge", p.stderr)

    def test_guard_accepts_distinct_trusted_sha(self):
        p = self._run({"AEGIS_TRUSTED_CORE_REF": "main",
                       "PR_HEAD_SHA": "0" * 40, "PR_MERGE_SHA": "1" * 40})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("AEGIS_TRUST_SOURCE_OK", p.stdout)


class TestWorkflowRunGuard(unittest.TestCase):
    """REAL fail-closed workflow_run provenance guard (T6.4)."""

    GOOD = {
        "WR_RUN_ID": "12345", "WR_REPO_ID": "999", "WR_HEAD_SHA": "a" * 40,
        "WR_HEAD_REPO": "org/repo", "WR_CONCLUSION": "success",
        "EXPECTED_REPO_ID": "999", "EXPECTED_REPO": "org/repo",
    }

    def _run(self, **over):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("WR_", "EXPECTED_"))}
        env.update(self.GOOD)
        env.update(over)
        return subprocess.run(["bash", str(WR_GUARD)], capture_output=True,
                              text=True, env=env)

    def test_accepts_valid_provenance(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("AEGIS_WORKFLOW_RUN_OK", p.stdout)

    def test_refuses_empty_run_id(self):
        p = self._run(WR_RUN_ID="")
        self.assertEqual(p.returncode, 1)
        self.assertIn("AEGIS_WORKFLOW_RUN_REFUSED", p.stderr)

    def test_refuses_empty_head_sha(self):
        p = self._run(WR_HEAD_SHA="")
        self.assertEqual(p.returncode, 1)

    def test_refuses_cross_repository(self):
        p = self._run(WR_REPO_ID="111")
        self.assertEqual(p.returncode, 1)
        self.assertIn("repository_id mismatch", p.stderr)

    def test_refuses_fork_head_repository(self):
        p = self._run(WR_HEAD_REPO="attacker/repo")
        self.assertEqual(p.returncode, 1)
        self.assertIn("fork refused", p.stderr)

    def test_refuses_failed_upstream(self):
        p = self._run(WR_CONCLUSION="failure")
        self.assertEqual(p.returncode, 1)
        self.assertIn("conclusion", p.stderr)


class TestUpstreamArtifactGuard(unittest.TestCase):
    """REAL fail-closed upstream-artifact data validation (T6.1 / T7.4)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="hermes-wp05-art-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "changed-files.txt").write_text("a.java\n", encoding="utf-8")
        (self.dir / "change.diff").write_text("diff\n", encoding="utf-8")

    def _run(self):
        return subprocess.run(["bash", str(ART_GUARD), str(self.dir)],
                              capture_output=True, text=True)

    def test_accepts_whitelisted_flat_data(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("AEGIS_UPSTREAM_ARTIFACT_OK", p.stdout)

    def test_refuses_missing_required(self):
        (self.dir / "change.diff").unlink()
        p = self._run()
        self.assertEqual(p.returncode, 1)
        self.assertIn("missing", p.stderr)

    def test_refuses_non_whitelisted_script(self):
        (self.dir / "evil.sh").write_text("#!/bin/sh\necho pwned\n", encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 1)
        self.assertIn("non-whitelisted", p.stderr)

    def test_refuses_symlink(self):
        os.symlink("/etc/passwd", str(self.dir / "link.txt"))
        p = self._run()
        self.assertEqual(p.returncode, 1)
        self.assertIn("symlink", p.stderr)

    def test_refuses_subdirectory(self):
        (self.dir / "nested").mkdir()
        p = self._run()
        self.assertEqual(p.returncode, 1)
        self.assertIn("subdirectory", p.stderr)

    def test_refuses_missing_dir(self):
        p = subprocess.run(["bash", str(ART_GUARD), str(self.dir / "nope")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)


class TestMissingRunnerBlocks(unittest.TestCase):
    """REAL engine subprocess: no Trusted Runner => HIGH/CRITICAL BLOCKED."""

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp(prefix="hermes-wp05-wfsec-"))
        self.addCleanup(shutil.rmtree, self.proj, ignore_errors=True)
        (self.proj / ".aegis").mkdir()
        self.cfg = self.proj / ".aegis" / "aegis-project.yaml"
        self.cfg.write_text(CONFIG, encoding="utf-8")

        def git(*a):
            subprocess.run(["git", "-C", str(self.proj), *a],
                           capture_output=True, text=True)

        git("init", "-q")
        git("add", ".aegis/aegis-project.yaml")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")

    def _run_tier(self, tier):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("AEGIS_TRUST") and k != "AEGIS_APPROVAL_LEDGER"}
        return subprocess.run(
            [sys.executable, str(AEGIS_CLI), "run", "--config", str(self.cfg),
             "--tier", tier],
            cwd=str(self.proj), capture_output=True, text=True, env=env)

    def test_high_blocked_without_trust(self):
        p = self._run_tier("HIGH")
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertIn("REQUIRED_NOT_SATISFIED", p.stdout)

    def test_critical_blocked_without_trust(self):
        p = self._run_tier("CRITICAL")
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertIn("REQUIRED_NOT_SATISFIED", p.stdout)


if __name__ == "__main__":
    unittest.main()