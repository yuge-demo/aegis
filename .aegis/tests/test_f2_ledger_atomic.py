"""F2 — FINAL TRUST BOUNDARY HARDENING: cross-process atomic approval consumption.

The ledger is SQLite (BEGIN IMMEDIATE + UNIQUE approval_id/nonce). Concurrency is
proven with REAL independent processes (subprocess), never two threads. Covers
single-use, nonce uniqueness, revoke priority, crash rollback, corrupt / read-only
/ write-failure fail-closed, and persistence across restarts.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from core.engine.approval_trust import ApprovalLedger, LedgerError

ROOT = str(Path(__file__).resolve().parent.parent)

# Independent worker process: opens the shared SQLite ledger and races consume.
WORKER = r"""
import sys, time, os
root, ledger_path, approval_id, nonce, start_ts, mode = sys.argv[1:7]
sys.path.insert(0, root)
if mode == "crash":
    import sqlite3
    db = sqlite3.connect(ledger_path, timeout=30)
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT INTO consumed VALUES(?,?,?,?,?,?)",
               (approval_id, nonce, "a", "d", "h", 0.0))
    os._exit(1)  # crash BEFORE commit -> the transaction must roll back
from core.engine.approval_trust import ApprovalLedger, LedgerError
led = ApprovalLedger(ledger_path)
if not led.available:
    print("UNAVAILABLE"); sys.exit(0)
while time.time() < float(start_ts):
    time.sleep(0.001)
try:
    led.consume(approval_id, nonce, "governance:full", "chg1:x", "human", time.time())
    print("OK")
except LedgerError:
    print("ERR")
"""


class TestF2LedgerAtomic(unittest.TestCase):
    def setUp(self):
        self.ext = Path(tempfile.mkdtemp(prefix="hermes-f2-ext-"))
        self.path = self.ext / "ledger.db"
        self.worker = self.ext / "worker.py"
        self.worker.write_text(WORKER)
        self._perms = []

    def tearDown(self):
        for p, m in self._perms:
            try:
                os.chmod(p, m)
            except OSError:
                pass

    def _led(self):
        return ApprovalLedger(self.path)

    def _spawn(self, approval_id, nonce, start_ts, mode="consume"):
        return subprocess.Popen(
            [sys.executable, str(self.worker), ROOT, str(self.path),
             approval_id, nonce, str(start_ts), mode],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def _race(self, pairs, mode="consume"):
        start = time.time() + 0.6
        procs = [self._spawn(a, n, start, mode) for a, n in pairs]
        outs = [p.communicate(timeout=60)[0].strip() for p in procs]
        return outs

    # ---- single-process semantics ---------------------------------------- #
    def test_consume_once_then_replay_fails(self):
        led = self._led()
        self.assertTrue(led.available)
        led.consume("ap-1", "nc-1", "a", "d", "h", time.time())
        with self.assertRaises(LedgerError):
            led.consume("ap-1", "nc-1", "a", "d", "h", time.time())

    def test_nonce_reuse_across_approval_ids_fails(self):
        led = self._led()
        led.consume("ap-1", "nc-shared", "a", "d", "h", time.time())
        with self.assertRaises(LedgerError):
            led.consume("ap-2", "nc-shared", "a", "d", "h", time.time())

    def test_revoke_takes_priority_over_consume(self):
        led = self._led()
        led.revoke("ap-r")
        self.assertTrue(led.is_revoked("ap-r"))
        with self.assertRaises(LedgerError):
            led.consume("ap-r", "nc-r", "a", "d", "h", time.time())

    def test_persistence_across_restarts(self):
        self._led().consume("ap-p", "nc-p", "a", "d", "h", time.time())
        again = self._led()  # brand-new connection / process-equivalent
        self.assertTrue(again.is_consumed("ap-p", "nc-p"))
        with self.assertRaises(LedgerError):
            again.consume("ap-p", "nc-p", "a", "d", "h", time.time())

    def test_corrupt_database_fails_closed(self):
        self.path.write_bytes(b"this is not a sqlite database" * 64)
        led = self._led()
        self.assertFalse(led.available)
        self.assertEqual(led.provenance, "corrupt")
        with self.assertRaises(LedgerError):
            led.consume("ap-x", "nc-x", "a", "d", "h", time.time())

    def test_in_project_store_rejected(self):
        proj = Path(tempfile.mkdtemp(prefix="hermes-f2-proj-"))
        led = ApprovalLedger(proj / "ledger.db", proj)
        self.assertFalse(led.available)
        self.assertEqual(led.provenance, "in-project-rejected")

    def test_readonly_database_unavailable(self):
        self._led()  # create schema
        os.chmod(self.path, 0o444)
        os.chmod(self.ext, 0o555)
        self._perms = [(self.ext, 0o755), (self.path, 0o644)]
        led = self._led()
        self.assertFalse(led.available)

    def test_write_failure_raises(self):
        self._led()
        os.chmod(self.path, 0o444)  # file read-only, dir still writable
        self._perms = [(self.path, 0o644)]
        led = self._led()
        with self.assertRaises(LedgerError):
            led.consume("ap-w", "nc-w", "a", "d", "h", time.time())

    def test_audit_trail_preserved(self):
        led = self._led()
        led.consume("ap-a", "nc-a", "governance:full", "chg1:z", "human", 123.0)
        assert led._db is not None
        rows = list(led._db.execute(
            "SELECT approval_id, event FROM audit WHERE approval_id='ap-a'"))
        self.assertIn(("ap-a", "consume"), rows)

    # ---- REAL multi-process concurrency ---------------------------------- #
    def test_two_processes_same_approval_id_one_winner(self):
        self._led()  # pre-create schema
        outs = self._race([("ap-race", "nc-race")] * 2)
        self.assertEqual(outs.count("OK"), 1, outs)
        self.assertEqual(outs.count("ERR"), 1, outs)

    def test_many_processes_same_credential_one_winner(self):
        self._led()
        outs = self._race([("ap-race6", "nc-race6")] * 6)
        self.assertEqual(outs.count("OK"), 1, outs)
        self.assertEqual(outs.count("ERR"), 5, outs)

    def test_processes_same_nonce_different_ids_one_winner(self):
        self._led()
        outs = self._race([(f"ap-n{i}", "nc-same") for i in range(4)])
        self.assertEqual(outs.count("OK"), 1, outs)
        self.assertEqual(outs.count("ERR"), 3, outs)

    def test_crashed_transaction_rolls_back(self):
        self._led()
        # A process inserts then crashes BEFORE commit; the row must not survive.
        p = self._spawn("ap-crash", "nc-crash", time.time(), mode="crash")
        p.communicate(timeout=60)
        self.assertNotEqual(p.returncode, 0)
        led = self._led()
        self.assertFalse(led.is_consumed("ap-crash", "nc-crash"))
        # The credential is still consumable (no partial consumption persisted).
        led.consume("ap-crash", "nc-crash", "a", "d", "h", time.time())
        self.assertTrue(led.is_consumed("ap-crash", "nc-crash"))


if __name__ == "__main__":
    unittest.main()
