"""WP-03 — trusted checker scan-coverage contract verification."""

from __future__ import annotations

import unittest

from core.engine.coverage import (applicable_paths, verify_scan_coverage,
                                  CHECKER_SCOPE_SUFFIXES)


def _manifest(paths):
    return {"file_count": len(paths),
            "files": [{"path": p, "sha256": "x", "size": 1} for p in paths]}


class TestCoverageContract(unittest.TestCase):
    def test_scope_differs_per_checker(self):
        m = _manifest(["A.java", "B.xml", "C.sql", "D.py", "E.png"])
        arch = applicable_paths("arch", m)
        asset = applicable_paths("asset", m)
        security = applicable_paths("security", m)
        self.assertIn("A.java", arch)
        self.assertNotIn("C.sql", arch)
        self.assertIn("C.sql", asset)
        self.assertIn("D.py", security)
        self.assertNotIn("E.png", security)  # binary out of source-checker scope
        # different checkers legitimately cover different sets
        self.assertNotEqual(set(arch), set(asset))

    def test_clean_subset_passes(self):
        m = _manifest(["A.java", "B.java"])
        art = {"scanned_paths": ["A.java", "B.java"], "scanned_count": 2}
        r = verify_scan_coverage("arch", art, m)
        self.assertTrue(r["ok"], r["reasons"])
        self.assertEqual(r["covered_count"], 2)
        self.assertEqual(r["applicable_count"], 2)

    def test_path_traversal_blocked(self):
        m = _manifest(["A.java"])
        art = {"scanned_paths": ["../escape.java", "A.java"], "scanned_count": 2}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "SCAN_PATH_TRAVERSAL" for x in r["reasons"]))

    def test_absolute_path_blocked(self):
        m = _manifest(["A.java"])
        art = {"scanned_paths": ["/etc/passwd"], "scanned_count": 1}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "SCAN_PATH_TRAVERSAL" for x in r["reasons"]))

    def test_not_in_manifest_blocked(self):
        m = _manifest(["A.java"])
        art = {"scanned_paths": ["A.java", "GHOST.java"], "scanned_count": 2}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "SCAN_PATH_NOT_IN_MANIFEST" for x in r["reasons"]))

    def test_symlink_blocked(self):
        m = {"file_count": 2, "files": [
            {"path": "A.java", "sha256": "x", "size": 1},
            {"path": "L.java", "sha256": "y", "size": 1, "symlink": True}]}
        art = {"scanned_paths": ["A.java", "L.java"], "scanned_count": 2}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "SCAN_PATH_SYMLINK" for x in r["reasons"]))

    def test_zero_scan_blocked(self):
        m = _manifest(["A.java", "B.java"])
        art = {"scanned_paths": [], "scanned_count": 0}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "ZERO_SCAN" for x in r["reasons"]))

    def test_zero_scan_count_only_blocked(self):
        # no paths reported, but a non-empty applicable scope scanned 0 -> fail
        m = _manifest(["A.java"])
        art = {"source_integrity": {"checker_scan_count": 0}}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "ZERO_SCAN" for x in r["reasons"]))

    def test_count_mismatch_blocked(self):
        m = _manifest(["A.java", "B.java"])
        art = {"scanned_paths": ["A.java"], "scanned_count": 5}
        r = verify_scan_coverage("arch", art, m)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["code"] == "SCAN_COUNT_MISMATCH" for x in r["reasons"]))

    def test_empty_applicable_scope_not_zero_scan(self):
        # WP-11 F3: asset scope now includes test code (.java); use a file type
        # outside every asset suffix so the applicable scope is genuinely empty.
        m = _manifest(["A.txt"])
        art = {"scanned_paths": [], "scanned_count": 0}
        r = verify_scan_coverage("asset", art, m)
        self.assertTrue(r["ok"], r["reasons"])
        self.assertEqual(r["applicable_count"], 0)
        self.assertEqual(r["status"], "SKIPPED")

    def test_partial_coverage_surfaced_not_blocked(self):
        m = _manifest(["A.java", "B.java", "C.java"])
        art = {"scanned_paths": ["A.java"], "scanned_count": 1}
        r = verify_scan_coverage("arch", art, m)
        # partial coverage is normal (checkers cover different subsets): recorded
        # for visibility but NOT a blocking reason.
        self.assertEqual(r["uncovered_count"], 2)
        self.assertTrue(r["ok"], r["reasons"])


if __name__ == "__main__":
    unittest.main()