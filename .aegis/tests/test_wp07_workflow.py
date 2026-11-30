"""WP-07 — Trusted Workflow closure: structural trust properties of the GitHub
Actions workflows. These verify the DESIGN (default-branch authority, env-only
identity injection, isolated source/runtime, upstream-as-data). Remote Actions
execution is a deployment precondition (admin must merge to the default branch)
and is explicitly NOT claimed verified here."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

from core.engine.change_evidence import PR_ENV_KEYS

_REPO = Path(__file__).resolve().parent.parent.parent
_WF = _REPO / ".github" / "workflows"


def _load(name):
    return yaml.safe_load((_WF / name).read_text(encoding="utf-8"))


class TestTrustedWorkflow(unittest.TestCase):
    def setUp(self):
        self.gate = _load("aegis-trusted-gate.yml")
        self.pr = _load("aegis-pr-scan.yml")

    def test_gate_triggered_by_workflow_run(self):
        # workflow_run only fires when the file is on the default branch -> the
        # default-branch authority mechanism the card requires.
        self.assertIn("workflow_run", self.gate[True])  # YAML 'on' parses to True
        wr = self.gate[True]["workflow_run"]
        self.assertIn("AEGIS PR Scan", wr["workflows"])
        self.assertIn("completed", wr["types"])

    def test_gate_checks_out_default_branch_trusted_core(self):
        steps = self.gate["jobs"]["trusted-gate"]["steps"]
        core = next(s for s in steps if s.get("name", "").startswith("Checkout trusted core"))
        self.assertEqual(core["with"]["ref"],
                         "${{ github.event.repository.default_branch }}")

    def test_gate_injects_all_trusted_identity_env_keys(self):
        steps = self.gate["jobs"]["trusted-gate"]["steps"]
        run_step = next(s for s in steps if s.get("name", "").startswith("Run AEGIS trusted gate"))
        env = run_step["env"]
        for key in PR_ENV_KEYS.values():
            self.assertIn(key, env, f"trusted gate must inject {key}")

    def test_source_and_runtime_roots_isolated(self):
        steps = self.gate["jobs"]["trusted-gate"]["steps"]
        run_step = next(s for s in steps if s.get("name", "").startswith("Run AEGIS trusted gate"))
        env = run_step["env"]
        self.assertIn("pr-source", env["AEGIS_SOURCE_ROOT"])
        self.assertIn("aegis-runtime", env["AEGIS_RUNTIME_ROOT"])
        self.assertNotEqual(env["AEGIS_SOURCE_ROOT"], env["AEGIS_RUNTIME_ROOT"])
        # source root is the untrusted PR checkout, not the trusted core
        self.assertNotIn("trusted-core", env["AEGIS_SOURCE_ROOT"])

    def test_gate_only_runs_on_success_upstream(self):
        cond = self.gate["jobs"]["trusted-gate"]["if"]
        self.assertIn("conclusion == 'success'", cond)

    def test_gate_recomputes_diff_via_engine_full_run(self):
        steps = self.gate["jobs"]["trusted-gate"]["steps"]
        run_step = next(s for s in steps if s.get("name", "").startswith("Run AEGIS trusted gate"))
        self.assertIn("aegis.py run --mode full --json", run_step["run"])

    def test_upstream_is_pull_request_not_authority(self):
        # the upstream producer runs on the PR head (untrusted), never workflow_run
        self.assertIn("pull_request", self.pr[True])
        self.assertNotIn("workflow_run", self.pr[True])

    def test_upstream_artifact_is_auxiliary_only(self):
        steps = self.pr["jobs"]["pr-aux"]["steps"]
        upload = next(s for s in steps if "upload-artifact" in str(s.get("uses", "")))
        self.assertEqual(upload["with"]["name"], "pr-aux-data")
        # the gate downloads it as data only (continue-on-error, never authoritative)
        gsteps = self.gate["jobs"]["trusted-gate"]["steps"]
        dl = next(s for s in gsteps if "download-artifact" in str(s.get("uses", "")))
        self.assertEqual(dl["with"]["name"], "pr-aux-data")
        self.assertTrue(dl.get("continue-on-error"))


if __name__ == "__main__":
    unittest.main()