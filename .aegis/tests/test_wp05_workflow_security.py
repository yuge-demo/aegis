"""WP-05 FINAL — Trusted workflow security boundary tests.

Covers the P0 fix (untrusted PR code must never enter the trusted job):
  * trusted-gate checks out a PROTECTED core ref/SHA, never the PR merge ref;
  * no default (ref-less) checkout in the trusted job;
  * agent job has no secrets / no protected environment;
  * the trusted job never executes PR source (scripts/config from trusted core);
  * PR files cannot override the trusted core (isolated data dir);
  * runner secret never enters public artifacts;
  * trigger is pull_request (not pull_request_target) + protected environment,
    so an unauthorized workflow edit cannot grant itself trust;
  * fail-closed trusted-source guard (REAL local subprocess in a git repo);
  * missing Trusted Runner => HIGH/CRITICAL BLOCKED (REAL engine subprocess).

These are additive; the 1628 historical tests are preserved unchanged.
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
WORKFLOW = AEGIS / "runners" / "github-actions" / "aegis-trusted-approval.yml"
GUARD = AEGIS / "runners" / "github-actions" / "verify-trusted-source.sh"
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
    """Checkouts that land in the trusted workspace (not the isolated PR dir)."""
    return [s for s in _checkout_steps(job)
            if s.get("with", {}).get("path") != "pr-source-data"]


class TestWorkflowSecurityBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        cls.gate = cls.data["jobs"]["trusted-gate"]
        cls.agent = cls.data["jobs"]["agent"]

    def test_trusted_core_checkout_pins_protected_ref(self):
        cores = _core_checkouts(self.gate)
        self.assertTrue(cores, "trusted job must checkout a trusted core")
        for s in cores:
            ref = s.get("with", {}).get("ref", "")
            self.assertIn("AEGIS_TRUSTED_CORE_REF", ref,
                          "trusted core must pin the protected ref/SHA variable")

    def test_no_default_pr_merge_checkout_in_trusted_job(self):
        # Every checkout in the trusted job must specify an explicit ref; a
        # ref-less actions/checkout under pull_request defaults to the PR merge.
        for s in _checkout_steps(self.gate):
            self.assertTrue(s.get("with", {}).get("ref"),
                            "trusted-job checkout must not default to PR merge ref")
        # The core checkout specifically must not reference the PR.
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
                self.assertNotIn(bad, run,
                                 f"trusted job must not execute PR source: {bad}")
        # Executed scripts/config come from the trusted workspace core.
        gate_step = [s for s in self.gate["steps"]
                     if s.get("name", "").startswith("Gate")][0]
        self.assertIn(".aegis/scripts/aegis.py", gate_step["run"])
        self.assertIn("--config .aegis/aegis-project.yaml", gate_step["run"])

    def test_pr_cannot_override_trusted_core(self):
        # PR source is isolated to its own data dir; the core ref is protected.
        pr_checkouts = [s for s in _checkout_steps(self.gate)
                        if s.get("with", {}).get("path") == "pr-source-data"]
        self.assertTrue(pr_checkouts, "PR source must be fetched into an isolated dir")
        for s in pr_checkouts:
            self.assertIn("pull_request", s["with"]["ref"])
        for s in _core_checkouts(self.gate):
            self.assertNotIn("pull_request", s["with"]["ref"])

    def test_runner_secret_absent_from_public_artifacts(self):
        # Agent publishes only agent-out/ (public); no trust dir, no secret.
        uploads = [s for s in self.agent["steps"]
                   if str(s.get("uses", "")).startswith("actions/upload-artifact")]
        self.assertTrue(uploads)
        for s in uploads:
            self.assertEqual(s["with"]["path"], "agent-out/")
        self.assertNotIn("AEGIS_TRUST_DIR", yaml.dump(self.agent))
        self.assertNotIn("secrets.", yaml.dump(self.agent))
        # Secret expression appears only in the trusted job, from the store.
        self.assertIn("secrets.AEGIS_TRUST_RUNNER_SECRET", yaml.dump(self.gate))

    def test_trigger_pull_request_not_target(self):
        on = self.data.get("on", self.data.get(True))
        self.assertIn("pull_request", on)
        self.assertNotIn("pull_request_target", on)

    def test_trusted_job_protected_environment_secret_from_store(self):
        self.assertEqual(self.gate["environment"], "aegis-trusted")
        gate_step = [s for s in self.gate["steps"]
                     if s.get("name", "").startswith("Gate")][0]
        secret = gate_step["env"]["AEGIS_TRUST_RUNNER_SECRET"]
        self.assertIn("secrets.", secret)  # from store, not a hardcoded literal


class TestTrustedSourceGuard(unittest.TestCase):
    """REAL local execution of the fail-closed guard in a throwaway git repo."""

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
