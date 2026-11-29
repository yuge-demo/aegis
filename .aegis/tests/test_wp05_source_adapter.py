"""WP-05 FINAL — Source Adapter + Source Gate tests (dual-root scan integrity).

Covers the untrusted-source boundary: manifest determinism, lexical containment,
symlink refusal, empty/zero/read-failure fail-closed, and the artifact<->manifest
Gate including attack scenarios 21-28 from the task card.
"""

import os
import tempfile
import unittest
from pathlib import Path

from core.engine.source_adapter import (
    build_source_manifest, iter_source_files, ensure_within_source,
    assess_source_scan, scan_integrity_block, SourceEscapeError,
    resolve_source_root,
)
from core.engine.source_gate import verify_source_artifact


class SourceAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "A.java").write_text("class A {}\n")
        (self.root / "src" / "B.java").write_text("class B {}\n")
        (self.root / "target").mkdir()
        (self.root / "target" / "Skip.java").write_text("ignored\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_deterministic_and_skips_build_dirs(self):
        m1 = build_source_manifest(self.root)
        m2 = build_source_manifest(self.root)
        self.assertEqual(m1["manifest_digest"], m2["manifest_digest"])
        self.assertEqual(m1["file_count"], 2)
        paths = {e["path"] for e in m1["files"]}
        self.assertEqual(paths, {"src/A.java", "src/B.java"})

    def test_manifest_changes_when_source_changes(self):
        m1 = build_source_manifest(self.root)
        (self.root / "src" / "A.java").write_text("class A { int x; }\n")
        m2 = build_source_manifest(self.root)
        self.assertNotEqual(m1["manifest_digest"], m2["manifest_digest"])

    def test_iter_refuses_symlink_dir(self):
        outside_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_tmp.cleanup)
        outside = Path(outside_tmp.name)
        (outside / "Secret.java").write_text("secret\n")
        link = self.root / "src" / "linkdir"
        try:
            os.symlink(str(outside), str(link), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unsupported")
        files, errors = iter_source_files(self.root)
        self.assertTrue(any(e["code"] == "SOURCE_SYMLINK_DIR" for e in errors))
        self.assertFalse(any("Secret.java" in str(f) for f in files))

    def test_ensure_within_rejects_escape(self):
        with self.assertRaises(SourceEscapeError):
            ensure_within_source(self.root / ".." / "evil.java", self.root)
        ok = ensure_within_source(self.root / "src" / "A.java", self.root)
        self.assertEqual(ok, (self.root / "src" / "A.java"))

    def test_assess_empty_source_blocked(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        m = build_source_manifest(empty)
        res = assess_source_scan(m, scan_count=0)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")

    def test_assess_zero_scan_blocked(self):
        m = build_source_manifest(self.root)
        res = assess_source_scan(m, scan_count=0)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")

    def test_assess_read_failure_unknown(self):
        m = build_source_manifest(self.root)
        m["read_errors"] = [{"code": "SOURCE_READ_FAILED", "detail": "x: boom"}]
        res = assess_source_scan(m, scan_count=2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "UNKNOWN")

    def test_assess_good_scan_completed(self):
        m = build_source_manifest(self.root)
        res = assess_source_scan(m, scan_count=2)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "COMPLETED")


class SourceGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "pr-source"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "A.java").write_text("class A {}\n")
        self.core = Path(self.tmp.name) / "trusted-core"
        self.core.mkdir()
        self.manifest = build_source_manifest(self.root)
        self.integrity = scan_integrity_block(
            trusted_core_sha="c" * 40, source_commit_sha="a" * 40,
            source_root=self.root, project_id="demo", manifest=self.manifest,
            scan_count=1, scan_status="COMPLETED")
        self.artifact = {
            "run_id": "run-1", "project_id": "demo", "checker_id": "arch",
            "source_integrity": self.integrity,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _verify(self, **kw):
        defaults = dict(
            expected_source_commit_sha="a" * 40,
            expected_source_root=self.root,
            expected_run_id="run-1",
            expected_project_id="demo",
            trusted_core_root=self.core,
            required_checkers=["arch"],
            executed_checkers=["arch"],
        )
        defaults.update(kw)
        return verify_source_artifact(self.artifact, self.manifest, **defaults)

    def test_happy_path_passes(self):
        res = self._verify()
        self.assertTrue(res["ok"], res["reasons"])

    def test_sha_mismatch_blocked(self):
        res = self._verify(expected_source_commit_sha="b" * 40)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")
        self.assertTrue(any(r["code"] == "SOURCE_SHA_MISMATCH" for r in res["reasons"]))

    def test_manifest_digest_mismatch_blocked(self):
        self.manifest["manifest_digest"] = "0" * 64
        res = self._verify()
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "MANIFEST_DIGEST_MISMATCH" for r in res["reasons"]))

    def test_scanned_trusted_core_blocked(self):
        self.integrity["source_root"] = str(self.core)
        self.manifest["source_root"] = str(self.core)
        res = self._verify(expected_source_root=self.core, trusted_core_root=self.core)
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "SCANNED_TRUSTED_CORE" for r in res["reasons"]))

    def test_stale_run_id_blocked(self):
        res = self._verify(expected_run_id="run-OLD")
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "ARTIFACT_RUN_MISMATCH" for r in res["reasons"]))

    def test_foreign_pr_blocked(self):
        self.integrity["pr_number"] = "999"
        res = self._verify(expected_pr_number="42")
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "ARTIFACT_PR_MISMATCH" for r in res["reasons"]))

    def test_missing_required_checker_blocked(self):
        res = self._verify(required_checkers=["arch", "mapper"], executed_checkers=["arch"])
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "REQUIRED_CHECKER_MISSING" for r in res["reasons"]))

    def test_zero_scan_blocked(self):
        self.integrity["checker_scan_count"] = 0
        res = self._verify()
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "ZERO_SCAN" for r in res["reasons"]))

    def test_source_root_escape_blocked(self):
        self.manifest["files"].append({"path": "../../etc/passwd", "sha256": "x", "size": 1})
        res = self._verify()
        self.assertFalse(res["ok"])
        self.assertTrue(any(r["code"] == "SOURCE_ROOT_ESCAPE" for r in res["reasons"]))

    def test_read_errors_unknown(self):
        self.manifest["read_errors"] = [{"code": "SOURCE_READ_FAILED", "detail": "x"}]
        res = self._verify()
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
