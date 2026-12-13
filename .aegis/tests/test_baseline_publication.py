"""Signed, independent CLI writers and interrupted publications on real local files."""
from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from core import baseline as B
from core.engine.approval_trust import ApprovalLedger
from core.engine.baseline_stage import propose_from_real_scan
from tests.test_scan_isolation import _parallel, SCRIPTS
from tests.test_wp02_baseline_lifecycle import PID, appr, real_scan_proposal, tf


class Publication(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.bp = self.root / ".aegis/assessments/architecture/baseline.yaml"
        self.db = self.root.parent / "ledger.sqlite"
        self.cfg, self.initial, issues = real_scan_proposal(self.root, debt=False)
        self.assertFalse(issues)
        self.ledger = ApprovalLedger(self.db, self.root)
        self.addCleanup(self.ledger._close)
        self.params = dict(project_root=self.root, baseline_path=self.bp, acting_principal="human-lead",
                           trust_root=tf.trust_root(), ledger=self.ledger)

    def propose(self):
        p, issues = propose_from_real_scan(self.cfg, baseline_id=self.initial.baseline_id,
                                           scripts_dir=SCRIPTS)
        self.assertFalse(issues)
        return p

    def approve(self, proposal):
        approved, issues = B.approve_proposal(proposal, approval=appr(proposal),
                                               acting_principal="human-lead",
                                               trust_root=tf.trust_root(), ledger=self.ledger)
        self.assertFalse(issues)
        return approved

    def save(self, approved):
        path = self.root / ".aegis/state" / (approved.source_run_id + ".yaml")
        B.save_proposal(approved, path)
        return path

    def current(self):
        result = B.load_baseline(self.bp, expected_project_id=PID, project_root=str(self.root))
        self.assertTrue(result.ok, result.issues)
        return result.snapshot

    def cli(self, path, action="apply"):
        env = {**os.environ, **tf.trust_env(ledger_path=self.db)}
        proc = subprocess.run([sys.executable, str(SCRIPTS / "aegis.py"), "baseline", action,
                               "--config", str(self.cfg.config_file), "--proposal", str(path),
                               "--actor", "human-lead"], env=env, cwd=self.root,
                              capture_output=True, text=True, timeout=60)
        self.assertTrue(proc.stdout, proc.stderr)
        return proc.returncode, json.loads(proc.stdout)

    def consumed(self):
        with sqlite3.connect(self.db) as db:
            return db.execute("SELECT approval_id, change_digest FROM consumed ORDER BY rowid").fetchall()

    def test_distinct_signed_writers_compete_for_creation_and_update(self):
        first = self.initial
        receipts = []
        for rev in (1, 2):
            prior = self.current() if rev == 2 else None
            choices = [self.approve(first), self.approve(self.propose())]
            paths = [self.save(p) for p in choices]
            results = _parallel(*(lambda path=path: self.cli(path) for path in paths))
            self.assertEqual(sorted(code for code, _ in results), [0, 2], results)
            winner = next(i for i, (rc, _) in enumerate(results) if rc == 0)
            self.assertIn("BASELINE_PARENT_CONFLICT", results[1-winner][1]["issues"])
            record = choices[winner].approval
            receipts.append((record["approval_id"], choices[winner].proposal_digest))
            self.assertEqual(self.consumed(), receipts)
            current = self.current()
            self.assertEqual(current.metadata.baseline_revision, rev)
            self.assertEqual(current.history.parent_digest, prior.content_digest if prior else None)
            out = results[winner][1]
            if prior:
                self.assertEqual(B.load_baseline(out["backup_path"]).snapshot, prior)
            evidence = yaml.safe_load(Path(out["evidence_path"]).read_text())
            self.assertEqual(evidence["baseline_digest"], current.content_digest)
            self.assertEqual(evidence["approval"]["approval_id"], record["approval_id"])
            self.assertEqual(B.load_proposal(paths[winner]).proposal.state, B.STATE_APPLIED)
            self.assertEqual(B.load_proposal(paths[1-winner]).proposal.state, B.STATE_APPROVED)
            if rev == 1:
                first = self.propose()

    def test_same_revision_with_different_digest_cannot_be_overwritten(self):
        self.assertTrue(B.apply_proposal(self.approve(self.initial), **self.params).ok)
        update = self.approve(self.propose())
        old = self.current()
        replacement = dataclasses.replace(old, metadata=dataclasses.replace(old.metadata, project_name="other"))
        self.bp.write_text(B.snapshot_to_yaml(B.finalize_snapshot(replacement)))
        before = self.bp.read_bytes()
        result = B.apply_proposal(update, **self.params)
        self.assertIn("BASELINE_PARENT_CONFLICT", result.issues)
        self.assertEqual(len(self.consumed()), 1)
        self.assertEqual(self.bp.read_bytes(), before)

    def test_in_memory_mutation_after_approval_rejected(self):
        approved = self.approve(self.initial)
        changed = dataclasses.replace(approved, source_run_id="from-another-scan")
        result = B.apply_proposal(changed, **self.params)
        self.assertIn("PROPOSAL_DIGEST_MISMATCH", result.issues)
        self.assertFalse(self.bp.exists())
        self.assertEqual(self.consumed(), [])

    def test_proposal_parent_is_sealed_and_old_format_cannot_be_used(self):
        path = self.save(self.approve(self.initial))
        raw = yaml.safe_load(path.read_text())
        self.assertEqual(raw["schema_version"], 2)
        self.assertEqual(raw["parent_revision"], 0)
        self.assertIsNone(raw["parent_digest"])
        raw.update(parent_revision=1, parent_digest="a" * 64)
        path.write_text(yaml.safe_dump(raw))
        self.assertEqual(B.load_proposal(path).status, B.PROPOSAL_LOAD_DIGEST_MISMATCH)
        raw["schema_version"] = 1
        path.write_text(yaml.safe_dump(raw))
        self.assertEqual(B.load_proposal(path).issues[0].code, "PROPOSAL_REGENERATION_REQUIRED")

    def test_receipt_failure_stops_before_replace_and_can_resume(self):
        approved = self.approve(self.initial)
        path = self.save(approved)
        replace = os.replace

        def deny_receipt(src, dest):
            if "baseline-apply" in Path(dest).parts:
                raise OSError("receipt volume full")
            return replace(src, dest)

        with patch("core.storage.os.replace", side_effect=deny_receipt):
            result = B.apply_proposal(approved, **self.params)
        self.assertFalse(result.ok)
        self.assertIn("BASELINE_RECOVERY_REQUIRED", result.issues)
        self.assertFalse(self.bp.exists())
        self.assertFalse(B.apply_proposal(approved, **self.params).ok)
        self.assertEqual(self.cli(path, "recover")[0], 0)
        self.assertEqual(self.current().metadata.baseline_revision, 1)
        self.assertEqual(len(self.consumed()), 1)

    def test_process_death_before_and_after_formal_replace(self):
        # A child actually exits without unwinding the lock or cleaning its temp file.
        for i, point in enumerate(("before", "after"), 1):
            proposal = self.initial if i == 1 else self.propose()
            path = self.save(self.approve(proposal))
            child = """
import os, sys
from pathlib import Path
from core import baseline as B
from core.engine.approval_trust import ApprovalLedger
from tests.trust_fixtures import trust_root
root, bp, db, prop = map(Path, sys.argv[1:5])
replace = os.replace
def crash(src, dst):
    if Path(dst) == bp:
        if sys.argv[5] == 'after':
            replace(src, dst)
        os._exit(79)
    return replace(src, dst)
os.replace = crash
B.apply_proposal(B.load_proposal(prop).proposal, baseline_path=bp, project_root=root,
                 ledger=ApprovalLedger(db, root), trust_root=trust_root(), acting_principal='human-lead')
"""
            proc = subprocess.run([sys.executable, "-c", child, str(self.root), str(self.bp),
                                   str(self.db), str(path), point], cwd=SCRIPTS.parent, timeout=60)
            self.assertEqual(proc.returncode, 79)
            self.assertEqual(len(self.consumed()), i)
            before = self.bp.read_bytes() if self.bp.exists() else None
            self.assertEqual(before is None, point == "before")
            self.assertNotEqual(self.cli(path)[0], 0)
            code, report = self.cli(path, "recover")
            self.assertEqual(code, 0, report)
            self.assertEqual(report["baseline_revision"], i)
            self.assertEqual(self.current().metadata.baseline_revision, i)
            self.assertEqual(len(self.consumed()), i)
            self.assertEqual(B.load_proposal(path).proposal.state, B.STATE_APPLIED)
            if before:
                self.assertEqual(self.bp.read_bytes(), before)
            self.assertNotEqual(self.cli(path, "recover")[0], 0)

    def test_cannot_recover_fresh_or_revoked_approval(self):
        approved = self.approve(self.initial)
        path = self.save(approved)
        self.assertEqual(self.cli(path, "recover")[0], 2)
        self.assertEqual(self.consumed(), [])
        with patch("core.storage.os.replace", side_effect=OSError("write failed")):
            result = B.apply_proposal(approved, **self.params)
        self.assertIn("BASELINE_RECOVERY_REQUIRED", result.issues)
        self.ledger.revoke(approved.approval["approval_id"])
        code, report = self.cli(path, "recover")
        self.assertEqual(code, 2)
        self.assertIn("APPROVAL_REVOKED", report["issues"])
        self.assertFalse(self.bp.exists())

    def test_corrupt_backup_blocks_before_approval_consumption(self):
        self.assertTrue(B.apply_proposal(self.approve(self.initial), **self.params).ok)
        before = self.bp.read_bytes()
        backup = self.root / f".aegis/state/backups/baseline/{PID}/bl-1/rev-1.yaml"
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"not the original")
        result = B.apply_proposal(self.approve(self.propose()), **self.params)
        self.assertIn("BASELINE_BACKUP_CONFLICT", result.issues)
        self.assertEqual(backup.read_bytes(), b"not the original")
        self.assertEqual(self.bp.read_bytes(), before)
        self.assertEqual(len(self.consumed()), 1)

    def test_output_paths_cannot_redirect_writes(self):
        outside = self.root.parent / "outside.yaml"
        result = B.apply_proposal(self.approve(self.initial), **{**self.params, "baseline_path": outside})
        self.assertFalse(result.ok)
        self.assertFalse(outside.exists())
        if os.name == "posix":
            self.bp.parent.mkdir(parents=True, exist_ok=True)
            self.bp.symlink_to(outside)
            result = B.apply_proposal(self.approve(self.initial), **self.params)
            self.assertFalse(result.ok)
            self.assertTrue(self.bp.is_symlink())
        self.assertEqual(self.consumed(), [])

    def test_unsafe_baseline_id_rejected_before_scan(self):
        proposal, issues = propose_from_real_scan(self.cfg, baseline_id="../../outside", scripts_dir=SCRIPTS)
        self.assertIn("BASELINE_ID_INVALID", issues)
        self.assertIsNone(proposal)

    def test_no_recovery_with_foreign_expired_or_completed_authorization(self):
        approved = self.approve(self.initial)
        other = self.approve(self.initial)
        with patch("core.storage.os.replace", side_effect=OSError("full")):
            self.assertFalse(B.apply_proposal(approved, **self.params).ok)
        self.assertFalse(B.apply_proposal(other, recover=True, **self.params).ok)
        alternate = {**self.params, "baseline_path": self.root / "other.yaml"}
        self.assertFalse(B.apply_proposal(approved, recover=True, **alternate).ok)
        expired = B.apply_proposal(approved, recover=True, now=time.time()+7200, **self.params)
        self.assertIn("APPROVAL_EXPIRED", expired.issues)
        self.assertFalse(self.bp.exists())
        self.assertTrue(B.apply_proposal(approved, recover=True, **self.params).ok)
        self.bp.unlink()
        self.assertFalse(B.apply_proposal(approved, recover=True, **self.params).ok)
        self.assertFalse(self.bp.exists())
        self.assertEqual(len(self.consumed()), 1)

    def test_explicit_proposal_export_cannot_replace_the_formal_baseline(self):
        self.assertTrue(B.apply_proposal(self.approve(self.initial), **self.params).ok)
        before = self.bp.read_bytes()
        proc = subprocess.run([sys.executable, str(SCRIPTS / "aegis.py"), "baseline", "propose",
                               "--config", str(self.cfg.config_file), "--baseline-id", "bl-1",
                               "--out", str(self.bp)], cwd=self.root, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(self.bp.read_bytes(), before)

    def test_cli_marker_failure_reconciles_without_replacing_formal_file(self):
        from scripts.aegis import _baseline_module
        from contextlib import redirect_stdout
        from io import StringIO

        path = self.save(self.approve(self.initial))
        cli = _baseline_module()
        output = StringIO()
        with patch.dict(os.environ, tf.trust_env(ledger_path=self.db)), redirect_stdout(output):
            with patch.object(B, "save_proposal", side_effect=OSError("proposal volume read-only")):
                rc = cli.apply_proposal_cli(self.cfg.config_file, path, "human-lead")
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "RECOVERY_REQUIRED")
        self.assertEqual(B.load_proposal(path).proposal.state, B.STATE_APPROVED)
        before = self.bp.stat()
        code, report = self.cli(path, "recover")
        self.assertEqual(code, 0, report)
        self.assertEqual(self.bp.stat().st_ino, before.st_ino)
        self.assertEqual(self.bp.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(B.load_proposal(path).proposal.state, B.STATE_APPLIED)
        self.assertEqual(len(self.consumed()), 1)

    def test_gate_evidence_export_cannot_replace_the_formal_baseline(self):
        self.assertTrue(B.apply_proposal(self.approve(self.initial), **self.params).ok)
        before = self.bp.read_bytes()
        proc = subprocess.run([sys.executable, str(SCRIPTS / "aegis.py"), "gate",
                               "--config", str(self.cfg.config_file), "--evidence", str(self.bp)],
                              cwd=self.root, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(self.bp.read_bytes(), before)

    def test_backup_preserves_original_yaml_bytes(self):
        self.assertTrue(B.apply_proposal(self.approve(self.initial), **self.params).ok)
        original = b"\xef\xbb\xbf# approved copy\r\n" + self.bp.read_bytes()
        self.bp.write_bytes(original)
        updated = B.apply_proposal(self.approve(self.propose()), **self.params)
        self.assertTrue(updated.ok, updated.issues)
        self.assertEqual(Path(updated.backup_path).read_bytes(), original)

    def test_ledger_rejecting_intent_rolls_back_approval_nonce_and_audit(self):
        approved = self.approve(self.initial)
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER refuse_publication BEFORE INSERT ON baseline_publications "
                       "BEGIN SELECT RAISE(ABORT, 'cannot save intent'); END")
        result = B.apply_proposal(approved, **self.params)
        self.assertFalse(result.ok)
        self.assertFalse(self.bp.exists())
        self.assertEqual(self.consumed(), [])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM nonces").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM audit").fetchone()[0], 0)
        self.assertIn("APPROVAL_LEDGER_WRITE_FAILED:WRITE_FAILED", result.issues)

    def test_legacy_ledger_keeps_nonce_and_audit_when_publication_table_added(self):
        db_path = self.root.parent / "legacy.sqlite"
        with sqlite3.connect(db_path) as db:
            db.executescript("""
                CREATE TABLE consumed(approval_id TEXT PRIMARY KEY, nonce TEXT, action TEXT,
                                      change_digest TEXT, approver TEXT, consumed_at REAL);
                CREATE TABLE nonces(nonce TEXT PRIMARY KEY);
                CREATE TABLE revoked(approval_id TEXT PRIMARY KEY);
                CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, approval_id TEXT,
                                   nonce TEXT, action TEXT, change_digest TEXT, approver TEXT,
                                   consumed_at REAL, event TEXT);
                INSERT INTO consumed VALUES('old', 'used', 'governance:full', 'prior', 'lead', 1.0);
                INSERT INTO nonces VALUES('used');
                INSERT INTO revoked VALUES('revoked');
                INSERT INTO audit(approval_id, event) VALUES('old', 'consume');
            """)
        for _ in range(2):
            ledger = ApprovalLedger(db_path, self.root)
            self.addCleanup(ledger._close)
            self.assertTrue(ledger.is_consumed("old", ""))
            self.assertTrue(ledger.is_consumed("", "used"))
            self.assertTrue(ledger.is_revoked("revoked"))
        r = B.apply_proposal(self.approve(self.initial), **{**self.params, "ledger": ledger})
        self.assertTrue(r.ok, r.issues)
        with sqlite3.connect(db_path) as db:
            self.assertEqual(db.execute("SELECT approval_id FROM audit ORDER BY id").fetchall()[0], ("old",))
            self.assertEqual(db.execute("SELECT completed FROM baseline_publications").fetchall(), [(1,)])

    def test_receipt_corruption_cannot_be_hidden_by_recovery(self):
        approved = self.approve(self.initial)
        replace = os.replace

        def deny_baseline(src, dest):
            if Path(dest) == self.bp:
                raise OSError("baseline write refused")
            return replace(src, dest)

        with patch("core.storage.os.replace", side_effect=deny_baseline):
            self.assertFalse(B.apply_proposal(approved, **self.params).ok)
        receipt, = (self.root / ".aegis/state/runs/baseline-apply").glob("*.yaml")
        receipt.write_bytes(b"changed")
        res = B.apply_proposal(approved, recover=True, **self.params)
        self.assertIn("BASELINE_EVIDENCE_CONFLICT", res.issues)
        self.assertEqual(receipt.read_bytes(), b"changed")
        self.assertFalse(self.bp.exists())

    def test_same_pending_approval_on_another_ledger_is_not_recovery(self):
        approved = self.approve(self.initial)
        with patch("core.storage.os.replace", side_effect=OSError("full")):
            self.assertFalse(B.apply_proposal(approved, **self.params).ok)
        foreign = ApprovalLedger(self.root.parent / "unrelated.sqlite", self.root)
        self.addCleanup(foreign._close)
        rec = approved.approval
        foreign.consume(rec["approval_id"], rec["nonce"], B.BASELINE_APPROVAL_ACTION,
                        approved.proposal_digest, "human-lead", time.time())
        res = B.apply_proposal(approved, recover=True, **{**self.params, "ledger": foreign})
        self.assertIn("BASELINE_RECOVERY_UNAVAILABLE", res.issues)
        self.assertFalse(self.bp.exists())
