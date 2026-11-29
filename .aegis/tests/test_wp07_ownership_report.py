"""WP-07 — Read-only nested-.aegis ownership reporter tests.

Proves classification (runtime-exhaust vs scaffold), untracked detection, and that
reporting NEVER mutates the tree. The reporter is loaded by path (hyphenated name).
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
_SCRIPT = _AEGIS_DIR / "scripts" / "aegis-ownership-report.py"
_spec = importlib.util.spec_from_file_location("aegis_ownership_report", _SCRIPT)
assert _spec is not None and _spec.loader is not None
OR = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(OR)


def _nested(root, rel, content="{}"):
    p = root / ".aegis" / ".aegis" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return p


class OwnershipReport(unittest.TestCase):
    def test_no_nested(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / ".aegis").mkdir()
            rep = OR.report_nested(Path(td))
            self.assertEqual(rep["nested_aegis_count"], 0)
            self.assertTrue(rep["read_only"])

    def test_runtime_exhaust_untracked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _nested(root, "assessments/contract/contract-scan.json")
            _nested(root, "state/ci/phase5-1.json")
            rep = OR.report_nested(root)
            self.assertEqual(rep["nested_aegis_count"], 1)
            e = rep["nested"][0]
            self.assertEqual(e["classification"], "runtime-exhaust")
            self.assertFalse(e["git_tracked"])
            self.assertFalse(e["has_project_config"])
            self.assertEqual(e["file_count"], 2)
            self.assertIn("LEAVE_UNTOUCHED", e["recommendation"])

    def test_scaffold_classification(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _nested(root, "aegis-project.yaml", "project_id: x\n")
            e = OR.report_nested(root)["nested"][0]
            self.assertEqual(e["classification"], "scaffold")
            self.assertTrue(e["has_project_config"])

    def test_report_is_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = _nested(root, "state/ci/x.json", '{"a":1}')
            before = (f.read_bytes(), f.stat().st_mtime_ns)
            OR.report_nested(root)
            OR.report_nested(root)
            self.assertEqual((f.read_bytes(), f.stat().st_mtime_ns), before)
            self.assertTrue(f.exists())


if __name__ == "__main__":
    unittest.main()
