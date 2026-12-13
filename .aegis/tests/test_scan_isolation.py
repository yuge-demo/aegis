"""Concurrency regressions using real projects, checker processes and disk evidence."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from core.baseline import load_proposal, load_scan_bundle, validate_scan_bundle
from core.engine import default_registry, schedule_checkers
from core.engine.artifact_paths import ARTIFACT_RELPATHS
from core.engine.baseline_stage import run_baseline_compare
from core.engine.runtime_paths import RUNS_ROOT
from core.loader import load_config_or_raise
from tests.java_fixture import build_java_project
from tests.test_wp12_scheduler_skipped import _WP12Harness

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
LEGACY_ASSET = ".aegis/assessments/architecture/p3a-scan.json"


def _parallel(*jobs):
    """Start callers together. Never depend on a sleep to order filesystem writes."""
    barrier = Barrier(len(jobs), timeout=30)

    def start(job):
        barrier.wait()
        return job()

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(start, job) for job in jobs]
        return [f.result(timeout=120) for f in futures]


def _cli(config, *args, env=None):
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "aegis.py"), *args, "--config", str(config)],
        cwd=config.parent.parent, env=env, capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise AssertionError((result.returncode, result.stderr, result.stdout[:800]))
    return json.loads(result.stdout)


class ScanIsolation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.cfg = build_java_project(self.root)
        self.config = load_config_or_raise(self.cfg)

    def schedule(self, run_id, only=None):
        return schedule_checkers(default_registry(), SCRIPTS, self.root,
                                 self.config.technology, run_id=run_id, only=only,
                                 project_id=self.config.project_id)

    def compare(self, outcomes):
        return run_baseline_compare(self.config, self.root, outcomes, outcomes[0].run_id)

    def test_interleaved_scans_can_both_compare_and_replay(self):
        # Deterministic reproduction: B completes before A even starts comparing.
        first = self.schedule("round-A")
        second = self.schedule("round-B")
        stages = [self.compare(o) for o in (first, second)]
        for outcomes, stage in zip((first, second), stages):
            with self.subTest(run_id=outcomes[0].run_id):
                self.assertFalse(stage.block, stage.issues)
                self.assertEqual(stage.freshness_status, "COMPLETE")
                bundle, issues = load_scan_bundle(stage.manifest_path)
                self.assertFalse(issues)
                self.assertEqual(bundle.scan_id, outcomes[0].run_id)
                self.assertEqual(set(bundle.artifacts), {"arch", "mapper", "asset", "health"})
                self.assertTrue(validate_scan_bundle(bundle, expected_project_id="javaproj",
                                                     config=self.config).ok)
                for outcome in outcomes:
                    report = bundle.artifacts[outcome.checker_id]
                    self.assertEqual(report["run_id"], outcome.run_id)
                    self.assertEqual(report["artifact_digest"], outcome.artifact_digest)
        # A caller accidentally pairing A's results with B's ID must not replace B's manifest.
        target = Path(stages[1].manifest_path)
        original = target.read_bytes()
        mixed = run_baseline_compare(self.config, self.root, first, "round-B")
        self.assertTrue(mixed.block)
        self.assertEqual(target.read_bytes(), original)

    def test_parallel_cli_leaves_standalone_files_and_other_runs_untouched(self):
        old = self.root / ARTIFACT_RELPATHS["arch"]
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"standalone")
        results = _parallel(lambda: _cli(self.cfg, "run", "--json"),
                            lambda: _cli(self.cfg, "gate", "--json"))
        self.assertEqual(old.read_bytes(), b"standalone")
        self.assertEqual(len({r["run_id"] for r in results}), 2)
        self.assertFalse((self.root / LEGACY_ASSET).exists())
        for result in results:
            self.assertEqual(result["overall"], "PASS", result["issues"])
            base = self.root / RUNS_ROOT / result["run_id"]
            self.assertTrue((base / LEGACY_ASSET).is_file())
            self.assertEqual(Path(result["evidence"]["baseline"]["manifest_path"]).resolve(),
                             (base / "scan-manifest.yaml").resolve())
            artifacts = result["evidence"]["artifacts"]
            self.assertEqual(set(artifacts), {"arch", "mapper", "asset", "health"})
            for cid, rel in artifacts.items():
                self.assertEqual(self.root / rel, base / ARTIFACT_RELPATHS[cid])
                self.assertEqual(json.loads((self.root / rel).read_bytes())["run_id"], result["run_id"])

    def test_same_id_reserved_once_and_loser_cannot_publish(self):
        def scan():
            return self.schedule("same-id")

        attempts = _parallel(scan, scan)
        winners = [o for o in attempts if all(item.state == "PASS" for item in o)]
        self.assertEqual(len(winners), 1)
        loser = next(o for o in attempts if o is not winners[0])
        self.assertTrue(all(not o.command and not o.artifact for o in loser))
        self.assertTrue(all("RUN_DIRECTORY" in o.reason for o in loser))
        stage = self.compare(winners[0])
        self.assertFalse(stage.block, stage.issues)
        manifest = Path(stage.manifest_path)
        before = manifest.read_bytes()
        self.assertTrue(self.compare(loser).block)
        self.assertEqual(manifest.read_bytes(), before)

    def test_concurrent_checker_processes_use_distinct_child_environments(self):
        before = os.environ.get("AEGIS_RUNTIME_ROOT")

        def scan():
            return self.schedule(None, only=["arch"])[0]

        results = _parallel(scan, scan, scan, scan)
        self.assertEqual(os.environ.get("AEGIS_RUNTIME_ROOT"), before)
        self.assertEqual(len({o.artifact for o in results}), 4)
        for outcome in results:
            self.assertEqual(outcome.state, "PASS", outcome.reason)
            report = json.loads((self.root / outcome.artifact).read_bytes())
            self.assertEqual(report["run_id"], outcome.run_id)

    def test_unsafe_ids_are_rejected_before_launch(self):
        absolute = str(self.root.parent / "other")
        for bad in ("../escape", ".", "..", absolute, "a/b", "a\\b", "C:other", "NUL"):
            with self.subTest(run_id=bad):
                outcome, = self.schedule(bad, only=["arch"])
                self.assertEqual(outcome.state, "BLOCKED")
                self.assertIsNone(outcome.command)

    def test_linked_run_parent_cannot_redirect_writes(self):
        external = self.root.parent / "elsewhere"
        external.mkdir()
        runs = self.root / RUNS_ROOT
        runs.parent.mkdir(parents=True, exist_ok=True)
        try:
            runs.symlink_to(external, target_is_directory=True)
        except OSError as exc:
            if os.name != "nt":
                raise
            self.skipTest(f"Windows directory symlinks unavailable: {exc}")
        outcome, = self.schedule("safe", only=["arch"])
        self.assertEqual(outcome.state, "BLOCKED")
        self.assertFalse(list(external.iterdir()))

    def test_missing_report_never_reads_a_shared_copy(self):
        outcomes = self.schedule("missing")
        shared = self.root / ARTIFACT_RELPATHS["arch"]
        shared.parent.mkdir(parents=True, exist_ok=True)
        private = self.root / outcomes[0].artifact
        private.replace(shared)
        stage = self.compare(outcomes)
        self.assertTrue(stage.block)
        self.assertIn("BASELINE_ARTIFACT_MISSING:arch", stage.issues)

    def test_parallel_default_proposals_preserve_both_records(self):
        def propose():
            return _cli(self.cfg, "baseline", "propose")

        results = _parallel(propose, propose)
        paths = {r["proposal_path"] for r in results}
        self.assertEqual(len(paths), 2)
        ids = set()
        for result in results:
            loaded = load_proposal(result["proposal_path"], expected_project_id="javaproj",
                                   project_root=str(self.root))
            self.assertTrue(loaded.ok, loaded.issues)
            self.assertEqual(loaded.proposal.proposal_digest, result["proposal_digest"])
            ids.add(loaded.proposal.source_run_id)
            self.assertTrue(loaded.proposal.findings)
            for finding in loaded.proposal.findings:
                report = json.loads((self.root / finding.source_artifact).read_bytes())
                self.assertEqual(report["run_id"], loaded.proposal.source_run_id)
        self.assertEqual(len(ids), 2)

    def test_external_runtime_review_is_bound_to_the_original_run(self):
        runtime = self.root.parent / "external runtime"
        env = dict(os.environ, AEGIS_RUNTIME_ROOT=str(runtime))
        record = _cli(self.cfg, "baseline", "propose", env=env)
        path = Path(record["proposal_path"])
        self.assertTrue(path.is_relative_to(runtime / RUNS_ROOT))
        before = path.read_bytes()
        # Neither a copied, validly sealed proposal nor an arbitrary external path
        # can authorize writing another run's review.
        for copied in (runtime / RUNS_ROOT / "other" / path.name, runtime / path.name):
            copied.parent.mkdir(parents=True, exist_ok=True)
            copied.write_bytes(before)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "aegis.py"), "baseline", "review",
                 "--config", str(self.cfg), "--proposal", str(copied)], cwd=self.root,
                env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertFalse(json.loads(proc.stdout)["ok"])
            self.assertEqual(copied.read_bytes(), before)
        result = _cli(self.cfg, "baseline", "review", "--proposal", str(path), env=env)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "REVIEWED")
        self.assertFalse((self.root / RUNS_ROOT).exists())


class ParallelSourceVerification(_WP12Harness):
    def test_two_pr_processes_share_one_isolated_runtime(self):
        cfg, base, head = self._build_java()
        env = self._env(base, head)

        def scan():
            return _cli(cfg, "run", "--json", env=env)

        results = _parallel(scan, scan)
        self.assertNotEqual(results[0]["run_id"], results[1]["run_id"])
        for result in results:
            evidence = result["evidence"]
            self.assertEqual(evidence["source_gate"]["state"], "PASS", result["issues"])
            self.assertEqual(evidence["baseline"]["freshness_status"], "COMPLETE")
            bundle, issues = load_scan_bundle(evidence["baseline"]["manifest_path"])
            self.assertFalse(issues)
            self.assertEqual(bundle.source_commit, head)
            self.assertEqual(bundle.working_tree_fingerprint, evidence["source_gate"]["manifest_digest"])
            for cid, rel in evidence["artifacts"].items():
                report = json.loads((self.runtime / rel).read_bytes())
                self.assertEqual(report["run_id"], result["run_id"])
                self.assertEqual(report["source_integrity"]["source_commit_sha"], head)
                self.assertFalse((self.runtime / ARTIFACT_RELPATHS[cid]).exists())
        for root in (self.src, self.core):
            self.assertFalse((root / RUNS_ROOT).exists())
            self.assertFalse((root / LEGACY_ASSET).exists())
