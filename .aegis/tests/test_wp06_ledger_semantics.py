"""WP-06 — Ledger concurrency / replay error semantics tests.

Proves LedgerError.code distinguishes UNAVAILABLE / REVOKED / ALREADY_CONSUMED /
NONCE_REUSED / WRITE_FAILED, and that a REAL multi-process race on one credential
has exactly one winner (the rest fail closed with a replay code). Messages stay
backward-compatible. The protected store lives outside the project root.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))

from core.engine import approval_trust as AT  # noqa: E402


def _ledger(td):
    root = Path(td) / "proj"
    root.mkdir()
    store = Path(td) / "protected" / "ledger.sqlite"
    store.parent.mkdir()
    return AT.ApprovalLedger(store, root), root, store


def _consume(led, aid="a1", nonce="n1"):
    led.consume(aid, nonce, "governance:full", "chg1:abc", "human:x", 1.0)


class LedgerSemantics(unittest.TestCase):
    def test_unavailable(self):
        led = AT.ApprovalLedger(None, None)
        with self.assertRaises(AT.LedgerError) as cm:
            _consume(led)
        self.assertEqual(cm.exception.code, AT.LEDGER_UNAVAILABLE)

    def test_in_project_rejected_is_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = root / ".aegis" / "state" / "ledger.sqlite"
            store.parent.mkdir(parents=True)
            led = AT.ApprovalLedger(store, root)
            self.assertFalse(led.available)
            with self.assertRaises(AT.LedgerError) as cm:
                _consume(led)
            self.assertEqual(cm.exception.code, AT.LEDGER_UNAVAILABLE)

    def test_revoked(self):
        with tempfile.TemporaryDirectory() as td:
            led, _, _ = _ledger(td)
            led.revoke("a1")
            with self.assertRaises(AT.LedgerError) as cm:
                _consume(led, "a1", "n1")
            self.assertEqual(cm.exception.code, AT.LEDGER_REVOKED)

    def test_already_consumed(self):
        with tempfile.TemporaryDirectory() as td:
            led, _, _ = _ledger(td)
            _consume(led, "a1", "n1")
            with self.assertRaises(AT.LedgerError) as cm:
                _consume(led, "a1", "n2")     # same approval_id, new nonce
            self.assertEqual(cm.exception.code, AT.LEDGER_ALREADY_CONSUMED)

    def test_nonce_reused(self):
        with tempfile.TemporaryDirectory() as td:
            led, _, _ = _ledger(td)
            _consume(led, "a1", "n1")
            with self.assertRaises(AT.LedgerError) as cm:
                _consume(led, "a2", "n1")     # new approval_id, reused nonce
            self.assertEqual(cm.exception.code, AT.LEDGER_NONCE_REUSED)

    def test_default_code_backward_compatible(self):
        self.assertEqual(AT.LedgerError("legacy message").code, AT.LEDGER_WRITE_FAILED)
        self.assertEqual(str(AT.LedgerError("legacy message")), "legacy message")


_RACE_HELPER = (
    "import sys; sys.path.insert(0, sys.argv[1]);"
    "from core.engine import approval_trust as AT;"
    "led = AT.ApprovalLedger(sys.argv[2], sys.argv[3]);"
    "\ntry:\n"
    "    led.consume('race-aid', 'race-nonce', 'governance:full', 'chg1:x', 'human:r', 1.0);"
    "    print('OK')\n"
    "except AT.LedgerError as e:\n"
    "    print(e.code)\n"
)


class RealProcessRace(unittest.TestCase):
    def test_exactly_one_winner_across_processes(self):
        with tempfile.TemporaryDirectory() as td:
            _, root, store = _ledger(td)
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", _RACE_HELPER,
                     str(_AEGIS_DIR), str(store), str(root)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(6)
            ]
            results = []
            for p in procs:
                out, err = p.communicate(timeout=60)
                results.append(out.strip())
            self.assertEqual(results.count("OK"), 1, results)
            losers = [r for r in results if r != "OK"]
            self.assertEqual(len(losers), 5)
            for code in losers:
                self.assertIn(code, (AT.LEDGER_ALREADY_CONSUMED, AT.LEDGER_NONCE_REUSED))


if __name__ == "__main__":
    unittest.main()
