"""WP-06 — Baseline integration consistency: the baseline is bound to the
Source-Gate-verified trusted scan. A failed Source Gate must block the baseline
and withhold every trusted lifecycle conclusion; the formal baseline is never
written by compare (read-only), regardless of the Source Gate result."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from core import baseline as B  # noqa: E402
from core.engine.baseline_stage import run_baseline_compare  # noqa: E402
from core.engine.result import GateState  # noqa: E402
from java_fixture import build_java_project, git_init_commit  # noqa: E402
from tests.test_wp02_baseline_lifecycle import make_snapshot, one_finding  # noqa: E402

PID = "wp06proj"


def _sg(active, state):
    return SimpleNamespace(active=active, state=state, issues=[])


class TestBaselineSourceGateBinding(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfgp = build_java_project(self.root, project_id=PID, debt=True)
        git_init_commit(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _outcomes(self):
        from core.loader import load_config_or_raise
        from core.engine.scheduler import schedule_checkers
        from core.engine.registry import default_registry
        from core.engine.artifact import new_run_id
        cfg = load_config_or_raise(self.cfgp)
        tech = {k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                                else getattr(v, "enabled", False))}
                for k, v in cfg.technology.items()}
        run_id = new_run_id()
        outcomes = schedule_checkers(default_registry(), (_AEGIS_DIR / "scripts").resolve(),
                                     self.root, tech, mode="ci", run_id=run_id, project_id=PID,
                                     adopted_domains=list(cfg.governance.adopted_domains))
        return cfg, outcomes, run_id

    def _write_formal_baseline(self, cfg):
        bp = self.root / (cfg.governance.baseline_path
                          or ".aegis/assessments/architecture/baseline.yaml")
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(B.snapshot_to_yaml(make_snapshot([one_finding()], project_id=PID)),
                      encoding="utf-8")
        return bp

    def test_failed_source_gate_blocks_baseline(self):
        cfg, outcomes, run_id = self._outcomes()
        self._write_formal_baseline(cfg)
        st = run_baseline_compare(cfg, self.root, outcomes, run_id,
                                  source_gate=_sg(True, GateState.BLOCKED))
        self.assertTrue(st.block)
        self.assertIn("BASELINE_SOURCE_GATE_FAILED", st.issues)
        # no trusted lifecycle conclusion on an unverified source
        self.assertEqual(st.comparison["baseline_acceptance_state"], "READ_ONLY_NO_ACCEPTANCE")

    def test_passing_source_gate_keeps_baseline_trusted(self):
        cfg, outcomes, run_id = self._outcomes()
        self._write_formal_baseline(cfg)
        st = run_baseline_compare(cfg, self.root, outcomes, run_id,
                                  source_gate=_sg(True, GateState.PASS))
        self.assertNotIn("BASELINE_SOURCE_GATE_FAILED", st.issues)
        self.assertEqual(st.baseline_status, B.LOAD_OK)

    def test_inactive_source_gate_local_unchanged(self):
        cfg, outcomes, run_id = self._outcomes()
        self._write_formal_baseline(cfg)
        st = run_baseline_compare(cfg, self.root, outcomes, run_id,
                                  source_gate=_sg(False, GateState.PASS))
        self.assertNotIn("BASELINE_SOURCE_GATE_FAILED", st.issues)
        self.assertEqual(st.baseline_status, B.LOAD_OK)

    def test_compare_zero_write_even_with_failed_source_gate(self):
        cfg, outcomes, run_id = self._outcomes()
        bp = self._write_formal_baseline(cfg)
        before = bp.read_bytes()
        before_mtime = bp.stat().st_mtime_ns
        run_baseline_compare(cfg, self.root, outcomes, run_id,
                             source_gate=_sg(True, GateState.BLOCKED))
        self.assertEqual(bp.read_bytes(), before)
        self.assertEqual(bp.stat().st_mtime_ns, before_mtime)

    def test_no_source_gate_param_historical_path(self):
        # default None -> historical behavior intact (no source-gate binding)
        cfg, outcomes, run_id = self._outcomes()
        self._write_formal_baseline(cfg)
        st = run_baseline_compare(cfg, self.root, outcomes, run_id)
        self.assertNotIn("BASELINE_SOURCE_GATE_FAILED", st.issues)
        self.assertEqual(st.baseline_status, B.LOAD_OK)


if __name__ == "__main__":
    unittest.main()