"""WP-04 — Artifact <-> Source Gate unified identity binding + containment."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

from core.engine.source_adapter import build_source_manifest, scan_integrity_block
from core.engine.source_gate import verify_source_artifact

HEAD = "a" * 40
BASE = "b" * 40
CORE = "c" * 40
REPO = "123456"
PR = "42"


def _setup(tmp):
    base = Path(tmp)
    src = base / "pr-source"
    core = base / "trusted-core"
    src.mkdir()
    core.mkdir()
    (src / "A.java").write_text("class A {}\n", encoding="utf-8")
    return src, core


def _integrity(src, manifest, **over):
    kw: Dict[str, Any] = dict(trusted_core_sha=CORE, source_commit_sha=HEAD, source_root=str(src),
              project_id="proj-x", manifest=manifest, scan_count=1,
              scan_status="COMPLETED", repository_id=REPO, base_sha=BASE, pr_number=PR)
    kw.update(over)
    return scan_integrity_block(**kw)


def _artifact(integrity):
    return {"run_id": "run-1", "project_id": "proj-x", "checker_id": "arch",
            "source_integrity": integrity}


def _verify(art, manifest, src, core, **over):
    kw: Dict[str, Any] = dict(expected_source_commit_sha=HEAD, expected_source_root=str(src),
              expected_run_id="run-1", expected_project_id="proj-x",
              expected_pr_number=PR, trusted_core_root=str(core),
              expected_base_sha=BASE, expected_repository_id=REPO,
              expected_trusted_core_sha=CORE)
    kw.update(over)
    return verify_source_artifact(art, manifest, **kw)


class TestArtifactBinding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src, self.core = _setup(self.tmp.name)
        self.manifest = build_source_manifest(self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def _codes(self, r):
        return {x["code"] for x in r["reasons"]}

    def test_full_identity_passes(self):
        art = _artifact(_integrity(self.src, self.manifest))
        r = _verify(art, self.manifest, self.src, self.core)
        self.assertTrue(r["ok"], r["reasons"])

    def test_base_sha_mismatch_blocks(self):
        art = _artifact(_integrity(self.src, self.manifest, base_sha="f" * 40))
        r = _verify(art, self.manifest, self.src, self.core)
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "BLOCKED")
        self.assertIn("BASE_SHA_MISMATCH", self._codes(r))

    def test_repository_mismatch_blocks(self):
        art = _artifact(_integrity(self.src, self.manifest, repository_id="999"))
        r = _verify(art, self.manifest, self.src, self.core)
        self.assertIn("REPOSITORY_MISMATCH", self._codes(r))
        self.assertEqual(r["status"], "BLOCKED")

    def test_trusted_core_sha_mismatch_blocks(self):
        art = _artifact(_integrity(self.src, self.manifest, trusted_core_sha="d" * 40))
        r = _verify(art, self.manifest, self.src, self.core)
        self.assertIn("TRUSTED_CORE_SHA_MISMATCH", self._codes(r))

    def test_missing_base_sha_blocks(self):
        art = _artifact(_integrity(self.src, self.manifest, base_sha=None))
        r = _verify(art, self.manifest, self.src, self.core)
        self.assertIn("BASE_SHA_MISSING", self._codes(r))

    def test_scanned_core_subdirectory_blocks(self):
        # source_root is a SUBDIRECTORY of the trusted core -> must be caught
        sub = self.core / "sub"
        sub.mkdir()
        (sub / "A.java").write_text("class A {}\n", encoding="utf-8")
        m = build_source_manifest(sub)
        art = _artifact(_integrity(sub, m))
        r = verify_source_artifact(art, m, expected_source_root=str(sub),
                                   trusted_core_root=str(self.core))
        self.assertIn("SCANNED_TRUSTED_CORE", self._codes(r))

    def test_source_contains_core_blocks(self):
        # source_root is an ANCESTOR of the trusted core (overlap) -> caught
        m = build_source_manifest(self.core.parent)
        art = _artifact(_integrity(self.core.parent, m))
        r = verify_source_artifact(art, m, trusted_core_root=str(self.core))
        self.assertIn("SCANNED_TRUSTED_CORE", self._codes(r))

    def test_runtime_overlap_blocks(self):
        art = _artifact(_integrity(self.src, self.manifest))
        # runtime root placed INSIDE the scan target -> contamination risk
        r = _verify(art, self.manifest, self.src, self.core,
                    expected_runtime_root=str(self.src / "runtime"))
        self.assertIn("SOURCE_RUNTIME_OVERLAP", self._codes(r))
        self.assertEqual(r["status"], "BLOCKED")

    def test_path_traversal_manifest_escape_blocks(self):
        m = dict(self.manifest)
        m["files"] = [{"path": "../escape.java", "sha256": "x", "size": 1}]
        art = _artifact(_integrity(self.src, self.manifest))
        r = _verify(art, m, self.src, self.core)
        self.assertIn("SOURCE_ROOT_ESCAPE", self._codes(r))

    def test_additive_historical_caller_unchanged(self):
        # no new expected_* params -> historical verification path intact
        art = _artifact(_integrity(self.src, self.manifest))
        r = verify_source_artifact(art, self.manifest,
                                   expected_source_commit_sha=HEAD,
                                   expected_run_id="run-1",
                                   expected_project_id="proj-x")
        self.assertTrue(r["ok"], r["reasons"])


if __name__ == "__main__":
    unittest.main()