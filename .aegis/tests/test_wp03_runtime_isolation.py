"""WP-03 — Runtime Path Registry + runtime-output isolation tests.

Proves AEGIS's own generated runtime output (assessments / evidence / the state
subtree: runs/quarantine/ci/lock/backups) never enters the change-under-review,
while governance config and business source stay in scope. Single authority:
core.engine.runtime_paths. No frozen module is modified.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))

from core.engine import runtime_paths as RP  # noqa: E402
from core.engine.risk import _is_engine_output, resolve_change_evidence  # noqa: E402
from core.engine.artifact import quarantine_artifact  # noqa: E402


class RuntimeExclusion(unittest.TestCase):
    def test_state_subtree_is_runtime_output(self):
        for p in (
            ".aegis/state",
            ".aegis/state/runs/r1/quarantine/phase2.1-scan.json",
            ".aegis/state/ci/last-run.json",
            ".aegis/state/aegis-version.lock",
            ".aegis/state/backups/aegis-project.yaml.bak",
            ".aegis/assessments/architecture/phase2.1-scan.json",
            ".aegis/evidence/bundle.json",
        ):
            self.assertTrue(RP.is_runtime_output(p), p)
            self.assertTrue(_is_engine_output(p), p)

    def test_config_and_business_not_excluded(self):
        for p in (
            ".aegis/governance/registry.yaml",
            ".aegis/policies/risk-tiering.yaml",
            ".aegis/schema/project.schema.yaml",
            ".aegis/ci/aegis-ci.yaml",          # CI workflow TEMPLATE is config
            ".aegis/traces/development-trace.yaml",
            ".aegis/aegis-project.yaml",
            "src/main/java/com/x/Main.java",
            ".aegis/stateful-config.yaml",       # prefix must not over-match
        ):
            self.assertFalse(RP.is_runtime_output(p), p)
            self.assertFalse(_is_engine_output(p), p)

    def test_backslash_normalized(self):
        self.assertTrue(_is_engine_output(".aegis\\state\\runs\\r1\\quarantine\\x.json"))

    def test_change_evidence_filters_runtime_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "src").mkdir()
            (root / "src" / "Main.java").write_text("class Main {}\n")
            ev = resolve_change_evidence(
                root,
                supplied_files=[
                    ".aegis/state/runs/r1/quarantine/x.json",
                    ".aegis/state/aegis-version.lock",
                    ".aegis/assessments/a.json",
                    "src/Main.java",
                ],
                supplied_diff="")
            self.assertIn("src/Main.java", ev["files"])
            self.assertFalse(any(f.startswith(".aegis/state") for f in ev["files"]))
            self.assertFalse(any(f.startswith(".aegis/assessments") for f in ev["files"]))


class QuarantineRegistryPath(unittest.TestCase):
    def test_quarantine_dir_under_state_runs(self):
        d = RP.quarantine_dir("/proj", "run-42")
        self.assertEqual(d, Path("/proj/.aegis/state/runs/run-42/quarantine"))
        self.assertTrue(RP.is_runtime_output(
            str(d.relative_to("/proj")).replace("\\", "/") + "/x.json"))

    def test_quarantine_artifact_lands_in_registry_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rel = ".aegis/assessments/architecture/phase2.1-scan.json"
            src = root / rel
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_text('{"prior": true}')
            dest = quarantine_artifact(root, rel, "run-7")
            assert dest is not None
            self.assertEqual(dest, RP.quarantine_dir(root, "run-7") / "phase2.1-scan.json")
            self.assertTrue(dest.is_file())
            self.assertFalse(src.exists())          # moved aside, not deleted outright
            self.assertTrue(RP.is_runtime_output(
                str(dest.relative_to(root)).replace("\\", "/")))


if __name__ == "__main__":
    unittest.main()
