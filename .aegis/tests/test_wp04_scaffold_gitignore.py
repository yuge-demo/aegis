"""WP-04 — Scaffold .aegis/.gitignore idempotent, non-clobbering merge tests.

The managed runtime-ignore block is the only section AEGIS owns; user entries are
always preserved, re-running init is a no-op, and a stale managed block is upgraded
in place. Other scaffold files keep their skip-if-exists guarantee.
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

from core.install import scaffold  # noqa: E402

GI = ".aegis/.gitignore"


def _action(report, path):
    return next(a["action"] for a in report["actions"] if a["path"] == path)


class GitignoreMerge(unittest.TestCase):
    def test_init_creates_managed_block(self):
        with tempfile.TemporaryDirectory() as td:
            rep = scaffold.init_project(td, project_id="demo")
            self.assertEqual(_action(rep, GI), "CREATED")
            text = (Path(td) / GI).read_text()
            self.assertIn(scaffold._GITIGNORE_BEGIN, text)
            self.assertIn("state/", text)
            self.assertIn("evidence/", text)
            self.assertNotIn("assessments/", text)   # authoritative home stays tracked

    def test_rerun_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            scaffold.init_project(td, project_id="demo")
            before = (Path(td) / GI).read_text()
            rep2 = scaffold.init_project(td, project_id="demo")
            self.assertEqual(_action(rep2, GI), "UNCHANGED")
            self.assertEqual((Path(td) / GI).read_text(), before)

    def test_user_entries_preserved_on_append(self):
        with tempfile.TemporaryDirectory() as td:
            gi = Path(td) / GI
            gi.parent.mkdir(parents=True, exist_ok=True)
            gi.write_text("# my rules\n*.log\nbuild/\n")
            rep = scaffold.init_project(td, project_id="demo")
            self.assertEqual(_action(rep, GI), "UPDATED")
            text = gi.read_text()
            self.assertIn("*.log", text)
            self.assertIn("build/", text)
            self.assertIn("# my rules", text)
            self.assertIn("state/", text)
            # exactly one managed block
            self.assertEqual(text.count(scaffold._GITIGNORE_BEGIN), 1)

    def test_stale_managed_block_upgraded_user_lines_kept(self):
        with tempfile.TemporaryDirectory() as td:
            gi = Path(td) / GI
            gi.parent.mkdir(parents=True, exist_ok=True)
            gi.write_text(
                "keep-me/\n"
                + scaffold._GITIGNORE_BEGIN + "\nold-entry/\n" + scaffold._GITIGNORE_END + "\n"
                + "also-keep/\n")
            rep = scaffold.init_project(td, project_id="demo")
            self.assertEqual(_action(rep, GI), "UPDATED")
            text = gi.read_text()
            self.assertIn("keep-me/", text)
            self.assertIn("also-keep/", text)
            self.assertNotIn("old-entry/", text)
            self.assertIn("state/", text)
            self.assertEqual(text.count(scaffold._GITIGNORE_BEGIN), 1)

    def test_other_files_never_clobbered(self):
        with tempfile.TemporaryDirectory() as td:
            scaffold.init_project(td, project_id="demo")
            cfg = Path(td) / ".aegis/aegis-project.yaml"
            cfg.write_text("# user-edited config\n")
            rep2 = scaffold.init_project(td, project_id="demo")
            self.assertEqual(_action(rep2, ".aegis/aegis-project.yaml"), "SKIPPED_EXISTS")
            self.assertEqual(cfg.read_text(), "# user-edited config\n")


if __name__ == "__main__":
    unittest.main()
