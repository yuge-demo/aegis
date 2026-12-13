"""Offline presentation, whitelist projection and protected output paths."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core.engine.run import run_governance
from tests.java_fixture import build_java_project
from tests.test_debt_check import registry_text, debt_item, PAST

CLI = Path(__file__).resolve().parents[1] / "scripts/aegis.py"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = build_java_project(self.root)
        self.page = self.root / ".aegis/evidence/report.html"

    def dashboard(self, target=None):
        return subprocess.run([sys.executable, str(CLI), "dashboard", "--config", str(self.cfg),
                               "--out", str(target or self.page)], text=True, capture_output=True)

    def data(self):
        result = self.dashboard()
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.page.read_text()
        self.assertIn("Content-Security-Policy", text)
        self.assertNotIn("https://", text)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("PRIVATE_RAW_TEXT", text)
        self.assertNotIn("</script><img", text)
        return json.loads(text.split('<script type="application/json" id="records">')[1].split("</script>")[0])

    def test_empty_history_is_explicit(self):
        self.assertEqual(self.data()["runs"], [])

    def test_dashboard_distinguishes_test_scope_from_file_counts(self):
        self.cfg.write_text(self.cfg.read_text().replace(
            'test_roots: ["src/test/resources"]', 'test_roots: []', 1))
        result = run_governance(self.cfg)
        self.assertEqual(result.overall, "BLOCKED")
        row, = self.data()["runs"]
        self.assertEqual(row["expected"], row["covered"])
        self.assertEqual(row["test_scope_gaps"], 1)
        self.assertNotIn("common", json.dumps(row))

    def test_real_debt_and_unsafe_strings_cannot_inject_markup(self):
        debt = self.root / ".aegis/governance/registries/debt.yaml"
        debt.parent.mkdir(parents=True, exist_ok=True)
        debt.write_text(registry_text([debt_item(review_date=PAST, title="PRIVATE_RAW_TEXT")]))
        result = run_governance(self.cfg, diff_text="PRIVATE_RAW_TEXT")
        trace = self.root / result.evidence["development_trace"]
        record = json.loads(trace.read_text())
        injection = '</script><img src=x onerror=alert(1)>'
        record["verification_evidence"]["checkers"][0]["checker_id"] = injection
        trace.write_text(json.dumps(record))
        row, = self.data()["runs"]
        self.assertEqual(row["debt"]["debts_total"], 1)
        self.assertEqual(row["debt"]["overdue_review_count"], 1)
        self.assertEqual(row["checkers"][0]["id"], injection)
        self.assertNotIn("changed_files", row)

    def test_dashboard_never_replaces_config_or_links_or_scan_evidence(self):
        self.page.parent.mkdir(parents=True)
        self.page.symlink_to(self.cfg)
        prev = self.cfg.read_bytes()
        for target in (self.cfg, self.page, self.root / ".aegis/state/runs/abc/history.html"):
            p = self.dashboard(target)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("AEGIS_DASHBOARD_ERROR", p.stderr)
        self.assertEqual(self.cfg.read_bytes(), prev)
