"""WP-01 — Unified Checker Artifact Contract.

Proves there is ONE authoritative artifact path per checker: the registry
declaration, the production script's write constant and the canonical map are
the SAME string; paths are containment-checked; the former mis-declarations are
recognised as legacy, never silently read. A real arch-check subprocess writes
its artifact at the registry path and passes identity/freshness/integrity verify
(no mocked path).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

AEGIS = Path(__file__).resolve().parent.parent
if str(AEGIS) not in sys.path:
    sys.path.insert(0, str(AEGIS))

from core.engine.artifact_paths import (  # noqa: E402
    ARTIFACT_RELPATHS, LEGACY_DECLARED_RELPATHS, ASSESSMENTS_ROOT,
    artifact_relpath, validate_relpath,
)
from core.engine.registry import full_registry, default_registry  # noqa: E402
from core.engine import artifact as art  # noqa: E402

# script filename -> checker_id (the registry's own mapping).
SCRIPT_CHECKER = {
    "arch-check.py": "arch", "mapper-check.py": "mapper",
    "asset-check.py": "asset", "health-check.py": "health",
    "arch-role-check.py": "arch_role", "business-check.py": "business",
    "contract-check.py": "contract", "quality-check.py": "quality",
    "debt-check.py": "debt", "security-check.py": "security",
    "exception-check.py": "behavior",
}


def _load_script(filename):
    path = AEGIS / "scripts" / filename
    spec = importlib.util.spec_from_file_location(f"wp01_{filename[:-3]}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RegistryMapConsistency(unittest.TestCase):
    def test_every_registry_path_equals_map(self):
        for spec in full_registry().all():
            self.assertEqual(spec.artifact_relpath,
                             ARTIFACT_RELPATHS[spec.checker_id],
                             spec.checker_id)

    def test_core_four_paths_are_real_production_names(self):
        self.assertEqual(artifact_relpath("arch"),
                         ".aegis/assessments/architecture/phase2.1-scan.json")
        self.assertEqual(artifact_relpath("asset"),
                         ".aegis/assessments/architecture/phase3-asset-gate.json")
        self.assertEqual(artifact_relpath("health"),
                         ".aegis/assessments/architecture/phase4-health-gate.json")
        self.assertEqual(artifact_relpath("mapper"),
                         ".aegis/assessments/architecture/p3c-scan.json")

    def test_every_script_write_constant_equals_map(self):
        for filename, cid in SCRIPT_CHECKER.items():
            mod = _load_script(filename)
            self.assertEqual(mod.ARTIFACT_RELPATH, ARTIFACT_RELPATHS[cid],
                             f"{filename} write path diverges from registry")

    def test_legacy_declarations_are_not_authoritative(self):
        for cid, legacy in LEGACY_DECLARED_RELPATHS.items():
            self.assertNotEqual(legacy, ARTIFACT_RELPATHS[cid])
            self.assertNotIn(legacy, ARTIFACT_RELPATHS.values())


class Containment(unittest.TestCase):
    def test_valid_path_normalizes(self):
        self.assertEqual(
            validate_relpath(".aegis/assessments/architecture/phase2.1-scan.json"),
            ".aegis/assessments/architecture/phase2.1-scan.json")

    def test_traversal_rejected(self):
        for bad in ("../evil.json", ".aegis/assessments/../../evil.json",
                    ".aegis/assessments/architecture/../../../x.json"):
            with self.assertRaises(ValueError):
                validate_relpath(bad)

    def test_absolute_rejected(self):
        with self.assertRaises(ValueError):
            validate_relpath("/etc/passwd")

    def test_outside_assessments_rejected(self):
        for bad in ("etc/passwd", ".aegis/state/runs/x.json", "src/Main.java"):
            with self.assertRaises(ValueError):
                validate_relpath(bad)

    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            validate_relpath("")

    def test_write_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(art.ArtifactWriteError):
                art.write_artifact_atomic(Path(tmp), "../evil.json", {"a": 1})

    def test_quarantine_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(art.QuarantineError):
                art.quarantine_artifact(Path(tmp), "../evil.json", "run1")

    def test_verify_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, issues = art.verify_artifact(
                Path(tmp), "../evil.json", run_id="r", project_id="p",
                checker_id="arch", run_start_ts=0.0)
            self.assertIsNone(report)
            self.assertIn("ARTIFACT_PATH_INVALID", issues)


class RealArchArtifactAtRegistryPath(unittest.TestCase):
    """A real arch-check subprocess writes at the registry path and verifies.

    No mocked path: the scheduler-declared relpath is exactly where the real
    script lands its artifact, and identity/freshness/integrity all pass.
    """

    def test_arch_writes_at_registry_path_and_verifies(self):
        from tests.java_fixture import build_java_project
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_java_project(root, project_id="wp01proj")
            spec = default_registry().get("arch")
            run_id = art.new_run_id()
            import time
            start = time.time()
            env = dict(os.environ, AEGIS_RUN_ID=run_id,
                       AEGIS_PROJECT_ID="wp01proj", AEGIS_CHECKER_ID="arch",
                       AEGIS_RUN_START=str(start))
            proc = subprocess.run(
                ["python3", str(AEGIS / "scripts" / "arch-check.py"),
                 "--config", str(root / ".aegis" / "aegis-project.yaml")],
                cwd=str(root), env=env, capture_output=True, text=True, timeout=120)
            target = root / spec.artifact_relpath
            self.assertTrue(target.is_file(),
                            f"arch artifact not at registry path: {proc.stderr}")
            report, issues = art.verify_artifact(
                root, spec.artifact_relpath, run_id=run_id,
                project_id="wp01proj", checker_id="arch", run_start_ts=start)
            self.assertIsNotNone(report)
            self.assertEqual(issues, [], f"verify issues: {issues}")
            self.assertEqual(report["checker_id"], "arch")
            self.assertEqual(report["run_id"], run_id)
            self.assertTrue(report["artifact_digest"])


if __name__ == "__main__":
    unittest.main()
