"""A baseline must identify the source scanned, even if Git status didn't change."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.engine import execution
from core.engine.baseline_stage import propose_from_real_scan
from core.engine.run import run_governance
from core.engine.scan import _git_provenance
from core.loader import load_config_or_raise
from tests.java_fixture import build_java_project

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class WorkingTree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = build_java_project(self.root)
        self.src = next((self.root / "core/src/main/java").rglob("*.java"))

    def fingerprint(self):
        commit, digest = _git_provenance(self.root)
        self.assertTrue(commit and digest)
        return digest

    def test_dirty_and_untracked_content_same_status_same_length(self):
        for p in (self.src, self.root / "new dir" / "带 空格.bin"):
            with self.subTest(path=p):
                p.parent.mkdir(exist_ok=True)
                p.write_bytes(b"\x00a\xff")
                first = self.fingerprint()
                p.write_bytes(b"\x00b\xff")
                self.assertNotEqual(first, self.fingerprint())
                p.write_bytes(b"\x00a\xff")
                self.assertEqual(first, self.fingerprint())

    def test_staged_only_change_with_identical_worktree_bytes(self):
        seen = []
        for v in ("one", "two"):
            self.src.write_text(v)
            subprocess.run(["git", "add", str(self.src)], cwd=self.root, check=True)
            self.src.write_text("fixed worktree")
            seen.append(self.fingerprint())
        self.assertNotEqual(*seen)

    def test_runtime_exclusion_and_real_governance_file(self):
        first = self.fingerprint()
        for folder in ("state", "assessments", "evidence"):
            p = self.root / ".aegis" / folder / "r.json"
            p.parent.mkdir(exist_ok=True)
            p.write_text("output")
        self.assertEqual(first, self.fingerprint())
        self.cfg.write_text(self.cfg.read_text() + "\n# local change\n")
        self.assertNotEqual(first, self.fingerprint())

    def test_deleted_renamed_and_mode_changes(self):
        states = [self.fingerprint()]
        renamed = self.root / "new name.java"
        self.src.rename(renamed)
        states.append(self.fingerprint())
        if os.name == "posix":
            renamed.chmod(0o700)
            states.append(self.fingerprint())
        renamed.unlink()
        states.append(self.fingerprint())
        self.assertEqual(len(set(states)), len(states))

    @unittest.skipUnless(os.name == "posix", "POSIX symlink")
    def test_link_target_path_is_bound_without_following_it(self):
        link = self.root / "ref"
        link.symlink_to("absent-A")
        first = self.fingerprint()
        link.unlink()
        link.symlink_to("absent-B")
        self.assertNotEqual(first, self.fingerprint())

    def test_edit_between_checkers_and_collection_blocks_run_and_proposal(self):
        schedule = execution.schedule_checkers
        self.src.write_text(self.src.read_text() + "\n// edit 1")

        def change_after_scan(*args, **kwargs):
            result = schedule(*args, **kwargs)
            self.src.write_text(self.src.read_text() + "\n// another edit")
            return result

        with patch.object(execution, "schedule_checkers", side_effect=change_after_scan):
            proposal, issues = propose_from_real_scan(load_config_or_raise(self.cfg),
                                                      baseline_id="main", scripts_dir=SCRIPTS)
            result = run_governance(self.cfg)
        self.assertIn("BASELINE_SOURCE_CHANGED_DURING_SCAN", issues)
        self.assertIsNone(proposal)
        self.assertIn("BASELINE_SOURCE_CHANGED_DURING_SCAN", result.issues)
        self.assertEqual(result.overall, "BLOCKED")
        self.assertIsNone(result.evidence["baseline"]["manifest_path"])

    def test_failed_source_check_cannot_spend_governance_approval(self):
        from core.engine.approval_trust import ApprovalLedger
        from core.engine.risk import change_evidence_digest, resolve_change_evidence
        from tests import trust_fixtures as tf

        original = self.src.read_text()
        edited = original + "\n// new version\n"
        self.src.write_text(edited)
        approval = tf.signed_valid(project_id="javaproj",
                                   change_digest=change_evidence_digest(resolve_change_evidence(self.root)))
        self.src.write_text(original)
        schedule = execution.schedule_checkers

        def change_after_scan(*args, **kwargs):
            result = schedule(*args, **kwargs)
            self.src.write_text(edited)
            return result

        with tempfile.TemporaryDirectory() as ext:
            db = Path(ext) / "trust.db"
            with patch.dict(os.environ, tf.trust_env(ledger_path=db)), \
                    patch.object(execution, "schedule_checkers", side_effect=change_after_scan):
                failed = run_governance(self.cfg, proposed_tier="HIGH", task_id="T1",
                                        scope="module:x", approval=approval)
            self.assertIn("BASELINE_SOURCE_CHANGED_DURING_SCAN", failed.issues)
            ledger = ApprovalLedger(db, self.root)
            self.assertFalse(ledger.is_consumed(approval.approval_id, approval.nonce))
            with patch.dict(os.environ, tf.trust_env(ledger_path=db)):
                stable = run_governance(self.cfg, proposed_tier="HIGH", task_id="T1",
                                        scope="module:x", approval=approval)
            self.assertTrue(stable.approval_satisfied, stable.issues)
            self.assertTrue(ledger.is_consumed(approval.approval_id, approval.nonce))
            ledger._close()
