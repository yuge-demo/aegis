"""Parallel checker ordering, limits and content-keyed local health reuse."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from core.engine import scheduler
from core.engine.registry import CheckerRegistry, CheckerSpec, default_registry
from core.engine.run import run_governance
from tests.java_fixture import build_java_project, JAVA

ROOT = Path(__file__).resolve().parents[1]


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        self.cache = self.root.parent / "private"
        self.cfg = build_java_project(self.root)

    def scan(self):
        return run_governance(self.cfg, mode="incremental", cache_dir=self.cache, jobs=3)

    def test_incremental_cannot_hide_a_checker_reporting_incomplete_coverage(self):
        self.cfg.write_text(self.cfg.read_text().replace(
            'test_roots: ["src/test/resources"]', 'test_roots: []', 1))
        full, cold, warm = run_governance(self.cfg), self.scan(), self.scan()
        self.assertEqual(warm.evidence["cache"]["hits"], 7)
        self.assertEqual([r.overall for r in (full, cold, warm)], ["BLOCKED"] * 3)
        for result in (full, cold, warm):
            self.assertIn("BASELINE_SCAN:CHECKER_COVERAGE_INCOMPLETE", result.issues)
            asset = result.evidence["coverage"]["asset"]
            self.assertTrue(asset["complete"])  # All declared paths were examined.
            self.assertEqual(asset["test_scope_gaps"], {"common": "UNKNOWN"})

    def test_cache_edit_add_delete_and_full_scan_equivalence(self):
        cold, warm = self.scan(), self.scan()
        self.assertEqual(cold.evidence["cache"]["misses"], 7)
        self.assertEqual(warm.evidence["cache"]["hits"], 7)
        path = self.root / next(iter(JAVA))
        path.write_text(path.read_text().replace("ok", "no"))
        edit = self.scan()
        self.assertEqual(edit.evidence["cache"]["hits"], 6)
        self.assertEqual(edit.evidence["cache"]["misses"], 1)
        path.rename(path.with_name("Renamed.java"))
        renamed = self.scan()
        self.assertEqual(renamed.evidence["cache"]["removed"], 1)
        self.assertEqual(renamed.evidence["cache"]["misses"], 1)
        full = run_governance(self.cfg)
        self.assertEqual(renamed.overall, full.overall)
        self.assertEqual(renamed.findings, full.findings)
        self.assertEqual(renamed.evidence["coverage"], full.evidence["coverage"])
        self.assertNotIn("cache", full.evidence)
        self.assertNotEqual(cold.run_id, warm.run_id)

    def test_config_and_corrupt_cache_require_reanalysis(self):
        self.scan()
        self.cfg.write_text(self.cfg.read_text() + "\n# context changed\n")
        self.assertEqual(self.scan().evidence["cache"]["misses"], 7)
        cache_file, = self.cache.glob("*.json")
        data = json.loads(cache_file.read_text())
        data["entries"] = {"fake": {}}
        cache_file.write_text(json.dumps(data))
        result = self.scan()
        self.assertEqual(result.evidence["cache"]["hits"], 0)
        self.assertTrue(result.evidence["cache"]["invalid"])
        self.assertEqual(result.overall, "PASS")
        self.assertEqual(self.scan().evidence["cache"]["hits"], 7)

    def test_private_cache_rejects_link_or_shared_permissions(self):
        real = self.root.parent / "real"
        real.mkdir(mode=0o700)
        self.cache.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.scan()
        if os.name == "posix":
            real.chmod(0o755)
            with self.assertRaises(ValueError):
                run_governance(self.cfg, mode="incremental", cache_dir=real)
        self.assertFalse(list(real.iterdir()))

    def test_shared_cold_cache_never_mixes_runs(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            batch = list(pool.map(lambda _: self.scan(), range(3)))
        self.assertEqual({r.overall for r in batch}, {"PASS"})
        self.assertEqual(len({r.run_id for r in batch}), 3)
        self.assertEqual(self.scan().evidence["cache"]["hits"], 7)

    def test_cannot_enable_cache_with_project_path_full_mode_or_pr(self):
        with self.assertRaises(ValueError):
            run_governance(self.cfg, mode="incremental", cache_dir=self.root / ".cache")
        with self.assertRaises(ValueError):
            run_governance(self.cfg, cache_dir=self.cache)
        with patch.dict(os.environ, AEGIS_SOURCE_ROOT=str(self.root.parent)):
            with self.assertRaises(ValueError):
                self.scan()
        self.assertFalse(self.cache.exists())

    def test_parallel_overlap_bounded_and_stably_ordered(self):
        lock, barrier = threading.Lock(), threading.Barrier(2, timeout=15)
        active = high = 0
        real = scheduler._execute_checker
        def tracked(plan, run, directory):
            nonlocal active, high
            with lock:
                active += 1
                high = max(high, active)
            barrier.wait()
            try:
                return real(plan, run, directory)
            finally:
                with lock:
                    active -= 1
        with patch.object(scheduler, "_execute_checker", side_effect=tracked):
            result = run_governance(self.cfg, registry=default_registry(), jobs=2)
        self.assertEqual(high, 2)
        self.assertEqual(result.overall, "PASS")
        self.assertEqual([o.checker_id for o in result.outcomes], ["arch", "mapper", "asset", "health"])

    def test_parallel_artifact_collision_rejected_before_launch(self):
        shared = ".aegis/assessments/shared.json"
        reg = CheckerRegistry([CheckerSpec(k, "health-check.py", artifact_relpath=p)
                               for k, p in (("x", shared), ("y", shared.upper().replace(".AEGIS/ASSESSMENTS", ".aegis/assessments")))])
        with patch.object(scheduler, "_execute_checker") as checker:
            with self.assertRaises(ValueError):
                run_governance(self.cfg, registry=reg, jobs=2)
            checker.assert_not_called()

    def test_cli_invalid_limits_return_usage_without_execution(self):
        for jobs in ("0", "17"):
            p = subprocess.run([sys.executable, str(ROOT / "scripts/aegis.py"), "run",
                                "--config", str(self.cfg), "--jobs", jobs], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertNotIn("Traceback", p.stderr)
            self.assertFalse((self.root / ".aegis/state/runs").exists())
