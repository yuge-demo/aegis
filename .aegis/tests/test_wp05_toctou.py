"""WP-05 — full ordinary-file manifest + F3/TOCTOU consistency hardening."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.engine import source_pipeline as sp
from core.engine.source_adapter import build_source_manifest, iter_source_files


def _cfg(src, core):
    return SimpleNamespace(source_root=str(src), project_root=str(core),
                           project_id="proj-x")


class TestFullManifest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.src.mkdir()
        (self.src / "A.java").write_text("class A {}\n", encoding="utf-8")
        (self.src / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.src / "data.bin").write_bytes(b"\x00\x01\x02")

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_manifest_includes_binary_assets(self):
        full = build_source_manifest(self.src, all_files=True)
        paths = {f["path"] for f in full["files"]}
        self.assertIn("logo.png", paths)
        self.assertIn("data.bin", paths)
        self.assertIn("A.java", paths)
        self.assertEqual(full["file_count"], 3)
        self.assertTrue(full["all_files"])
        # every full-manifest entry carries a permission mode
        self.assertTrue(all("mode" in f for f in full["files"]))

    def test_suffix_manifest_excludes_binary_historical(self):
        suffix = build_source_manifest(self.src)  # default historical behavior
        paths = {f["path"] for f in suffix["files"]}
        self.assertIn("A.java", paths)
        self.assertNotIn("logo.png", paths)
        self.assertFalse(suffix["all_files"])
        # historical entries have NO mode field (digest canon preserved)
        self.assertTrue(all("mode" not in f for f in suffix["files"]))

    def test_full_manifest_digest_stable_for_same_content(self):
        a = build_source_manifest(self.src, all_files=True)
        b = build_source_manifest(self.src, all_files=True)
        self.assertEqual(a["manifest_digest"], b["manifest_digest"])

    def test_symlink_file_rejected(self):
        target = self.src / "A.java"
        link = self.src / "link.java"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unsupported on this platform")
        full = build_source_manifest(self.src, all_files=True)
        codes = {e["code"] for e in full["read_errors"]}
        self.assertIn("SOURCE_SYMLINK_FILE", codes)
        self.assertNotIn("link.java", {f["path"] for f in full["files"]})

    def test_skip_dirs_excluded(self):
        (self.src / "node_modules").mkdir()
        (self.src / "node_modules" / "dep.js").write_text("x", encoding="utf-8")
        (self.src / ".git").mkdir()
        (self.src / ".git" / "config").write_text("x", encoding="utf-8")
        full = build_source_manifest(self.src, all_files=True)
        paths = {f["path"] for f in full["files"]}
        self.assertFalse(any(p.startswith("node_modules/") for p in paths))
        self.assertFalse(any(p.startswith(".git/") for p in paths))


class TestSnapshotConsistency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.core = Path(self.tmp.name) / "core"
        self.src.mkdir()
        self.core.mkdir()
        (self.src / "A.java").write_text("class A {}\n", encoding="utf-8")
        (self.src / "B.java").write_text("class B {}\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_mode_change_detected(self):
        pre = build_source_manifest(self.src, all_files=True)
        os.chmod(self.src / "A.java", 0o755)
        post = build_source_manifest(self.src, all_files=True)
        # content digest unchanged (mode is not in the digest canon) ...
        self.assertEqual(pre["manifest_digest"], post["manifest_digest"])
        # ... but the structure check catches the mode mutation
        issues = sp._snapshot_consistency(pre, post)
        self.assertTrue(any(i.startswith("SOURCE_MODE_CHANGED") for i in issues))

    def test_deletion_detected(self):
        pre = build_source_manifest(self.src, all_files=True)
        (self.src / "B.java").unlink()
        post = build_source_manifest(self.src, all_files=True)
        issues = sp._snapshot_consistency(pre, post)
        self.assertTrue(any(i.startswith("SOURCE_FILE_DELETED") for i in issues))

    def test_addition_detected(self):
        pre = build_source_manifest(self.src, all_files=True)
        (self.src / "C.java").write_text("class C {}\n", encoding="utf-8")
        post = build_source_manifest(self.src, all_files=True)
        issues = sp._snapshot_consistency(pre, post)
        self.assertTrue(any(i.startswith("SOURCE_FILE_ADDED") for i in issues))

    def test_clean_snapshot_consistent(self):
        pre = build_source_manifest(self.src, all_files=True)
        post = build_source_manifest(self.src, all_files=True)
        self.assertEqual(sp._snapshot_consistency(pre, post), [])

    def test_mode_only_mutation_blocks_final_gate(self):
        cfg = _cfg(self.src, self.core)
        pre = sp.begin_source_scan(cfg)
        assert pre is not None
        os.chmod(self.src / "A.java", 0o755)  # mode-only change, content identical
        sg = sp.finalize_source_scan(cfg, "run-1", [], pre, trusted_pr={})
        self.assertEqual(sg.state, "BLOCKED")
        self.assertFalse(sg.pre_post_consistent)
        self.assertTrue(any(i.startswith("SOURCE_MODE_CHANGED") for i in sg.issues))


if __name__ == "__main__":
    unittest.main()