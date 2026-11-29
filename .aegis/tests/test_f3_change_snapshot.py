"""F3 — FINAL TRUST BOUNDARY HARDENING: change_digest binds real file content.

Every effective file (staged / unstaged / untracked / new / deleted / renamed /
binary / mode-changed) enters a per-file content manifest, so changing content
moves the digest. Unreadable files and mid-collection mutation (TOCTOU) make the
snapshot uncertain; Git failure never yields a trustworthy LOW; engine run output
never pollutes the digest; repeated collection of the same state is stable.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.engine import risk
from core.engine.risk import resolve_change_evidence, change_evidence_digest


class TestF3ChangeSnapshot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-f3-"))
        self._perms = []
        subprocess.run(["git", "init", "-q"], cwd=self.tmp, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=self.tmp, capture_output=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=self.tmp, capture_output=True)
        (self.tmp / "base.txt").write_text("base\n")
        self.git("add", "base.txt")
        self.git("commit", "-qm", "init")

    def tearDown(self):
        for p, m in self._perms:
            try:
                os.chmod(p, m)
            except OSError:
                pass

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.tmp), *a],
                              capture_output=True, text=True)

    def digest(self):
        return change_evidence_digest(resolve_change_evidence(self.tmp))

    def test_new_untracked_file_content_changes_digest(self):
        f = self.tmp / "new.txt"
        f.write_text("version one\n")
        d1 = self.digest()
        f.write_text("version two — different content\n")
        d2 = self.digest()
        self.assertNotEqual(d1, d2)

    def test_staged_file_content_changes_digest(self):
        f = self.tmp / "staged.txt"
        f.write_text("v1\n")
        self.git("add", "staged.txt")
        d1 = self.digest()
        f.write_text("v2\n")
        self.git("add", "staged.txt")
        d2 = self.digest()
        self.assertNotEqual(d1, d2)

    def test_unstaged_file_content_changes_digest(self):
        f = self.tmp / "base.txt"
        d1 = self.digest()
        f.write_text("modified working tree\n")
        d2 = self.digest()
        self.assertNotEqual(d1, d2)

    def test_deleted_file_changes_digest(self):
        d1 = self.digest()
        (self.tmp / "base.txt").unlink()
        ev = resolve_change_evidence(self.tmp)
        d2 = change_evidence_digest(ev)
        self.assertNotEqual(d1, d2)
        entry = next(m for m in ev["manifest"] if m["path"] == "base.txt")
        self.assertEqual(entry["status"], "deleted")

    def test_renamed_file_changes_digest(self):
        d1 = self.digest()
        self.git("mv", "base.txt", "renamed.txt")
        ev = resolve_change_evidence(self.tmp)
        d2 = change_evidence_digest(ev)
        self.assertNotEqual(d1, d2)
        self.assertIn("renamed.txt", [m["path"] for m in ev["manifest"]])

    def test_file_mode_change_changes_digest(self):
        d1 = self.digest()
        os.chmod(self.tmp / "base.txt", 0o755)
        self._perms = [(self.tmp / "base.txt", 0o644)]
        d2 = self.digest()
        self.assertNotEqual(d1, d2)

    def test_binary_file_content_changes_digest(self):
        f = self.tmp / "blob.bin"
        f.write_bytes(bytes(range(256)))
        d1 = self.digest()
        f.write_bytes(bytes(range(255, -1, -1)))
        d2 = self.digest()
        self.assertNotEqual(d1, d2)

    def test_unreadable_file_is_uncertain_not_skipped(self):
        f = self.tmp / "secret.txt"
        f.write_text("hidden\n")
        os.chmod(f, 0o000)
        self._perms = [(f, 0o644)]
        ev = resolve_change_evidence(self.tmp)
        self.assertTrue(ev["uncertain"])
        entry = next(m for m in ev["manifest"] if m["path"] == "secret.txt")
        self.assertEqual(entry["sha256"], "unreadable")

    def test_mutation_during_collection_is_uncertain(self):
        (self.tmp / "f.txt").write_text("stable\n")
        calls = {"status": 0}

        def fake_run(cmd, **kw):
            if "rev-parse" in cmd:
                return SimpleNamespace(returncode=0, stdout="true\n")
            if "status" in cmd:
                calls["status"] += 1
                # second (re-check) sample drifts: a new file appeared mid-collection
                out = "?? f.txt\n" if calls["status"] == 1 else "?? f.txt\n?? g.txt\n"
                return SimpleNamespace(returncode=0, stdout=out)
            return SimpleNamespace(returncode=0, stdout="")

        with mock.patch.object(risk.subprocess, "run", side_effect=fake_run):
            ev = resolve_change_evidence(self.tmp)
        self.assertTrue(ev["uncertain"])
        self.assertIn("unstable", ev["provenance"])

    def test_git_failure_never_trustworthy_low(self):
        non_git = Path(tempfile.mkdtemp(prefix="hermes-f3-nogit-"))
        ev = resolve_change_evidence(non_git, ["x.java"], "auth")
        self.assertTrue(ev["uncertain"])
        self.assertEqual(ev["provenance"], "no-trusted-baseline")

    def test_engine_output_does_not_pollute_digest(self):
        (self.tmp / "real.txt").write_text("real change\n")
        d_without = self.digest()
        eng = self.tmp / ".aegis" / "assessments"
        eng.mkdir(parents=True)
        (eng / "run-1.json").write_text('{"engine":"output"}')
        d_with = self.digest()
        self.assertEqual(d_without, d_with)

    def test_repeated_collection_stable_digest(self):
        (self.tmp / "real.txt").write_text("content\n")
        self.assertEqual(self.digest(), self.digest())


if __name__ == "__main__":
    unittest.main()
