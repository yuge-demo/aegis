"""WP-11 — FINAL GATE INTEGRITY CLOSURE: integration attack tests.

Every scenario verifies the FINAL gate, not a bare function return:

  * Identity attacks (F1) run the REAL CLI ``aegis.py run --mode full --json``
    over a real dual-root git fixture (trusted core clone + untrusted PR source)
    with one trusted identity field removed, and assert the overall gate flips to
    BLOCKED with the matching PR_IDENTITY issue.
  * Structural attacks (F2/F3) build REAL source manifests and REAL artifacts via
    the production scan_integrity_block / stamp_artifact / write_artifact_atomic
    pipeline, then assert the real final aggregation ``aggregate_gate`` (the same
    function run_governance uses) is BLOCKED once the source-gate outcome is
    injected. Outcome / artifact deletion cannot be injected through the CLI
    without modifying trusted code, so these use the production artifact pipeline
    + the real final gate function.

Scenarios (card §集成攻击测试 1-10):
  1 delete trusted_core_sha   2 delete repository_id   3 delete head_sha
  4 delete Source Checker Outcome   5 delete Source Checker Artifact
  6 scanned_paths missing   7 scanned_paths out-of-scope   8 count != paths
  9 empty applicable scope -> legitimate SKIPPED   10 normal PR unaffected
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
for _p in (str(_AEGIS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from java_fixture import build_java_project, _write  # noqa: E402
from core.engine import source_pipeline as sp  # noqa: E402
from core.engine.artifact import stamp_artifact, runtime_base, run_artifact_relpath  # noqa: E402
from core.engine.registry import full_registry  # noqa: E402
from core.engine.result import GateState, aggregate_gate  # noqa: E402
from test_wp02_source_integration import (  # noqa: E402
    _cfg, _valid_artifact, _outcomes, _full_trusted_pr)

_REG = full_registry()
_GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
_BENIGN_JAVA = {
    "common/src/main/java/com/example/common/CommonHelper.java":
        "package com.example.common;\n\n// benign documentation change\n"
        "public class CommonHelper {\n"
        "    public String help() { return \"ok\"; }\n}\n",
}


def _revparse(root):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                          capture_output=True, text=True).stdout.strip()


def _commit(root, msg):
    subprocess.run(["git", "add", "."], cwd=root, env=_GIT_ENV, capture_output=True)
    subprocess.run(["git", "commit", "-qm", msg], cwd=root, env=_GIT_ENV,
                   capture_output=True)


class _DualRootHarness(unittest.TestCase):
    """Real dual-root git fixture + real CLI runner (mirrors WP-08)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base_dir = Path(self._tmp.name)
        self.src = self.base_dir / "src"
        self.core = self.base_dir / "core"
        self.runtime = self.base_dir / "runtime"

    def tearDown(self):
        self._tmp.cleanup()

    def _build(self):
        build_java_project(self.src, project_id="wp11", debt=False, git=True)
        base = _revparse(self.src)
        for rel, content in _BENIGN_JAVA.items():
            _write(self.src, rel, content)
        _commit(self.src, "head")
        head = _revparse(self.src)
        subprocess.run(["git", "clone", "-q", str(self.src), str(self.core)],
                       capture_output=True)
        return self.core / ".aegis" / "aegis-project.yaml", base, head

    def _run(self, cfg, base, head, drop_env=()):
        env = dict(os.environ)
        env.update({
            "AEGIS_REPOSITORY_ID": "123", "AEGIS_REPOSITORY": "yuge-demo/aegis",
            "AEGIS_WORKFLOW_RUN_ID": "999", "AEGIS_RUN_ATTEMPT": "1",
            "AEGIS_PR_NUMBER": "42", "AEGIS_PR_BASE_SHA": base,
            "AEGIS_PR_HEAD_SHA": head, "AEGIS_TRUSTED_CORE_SHA": head,
            "AEGIS_SOURCE_ROOT": str(self.src),
            "AEGIS_RUNTIME_ROOT": str(self.runtime),
        })
        for k in drop_env:
            env.pop(k, None)
        args = [sys.executable, str(_AEGIS_DIR / "scripts" / "aegis.py"),
                "run", "--config", str(cfg), "--mode", "full", "--json"]
        p = subprocess.run(args, cwd=str(_AEGIS_DIR), env=env,
                           capture_output=True, text=True, timeout=240)
        return p, json.loads(p.stdout)


class TestWP11IdentityRealCLI(_DualRootHarness):
    """F1 — full PR identity mandatory; real CLI final gate must BLOCK."""

    def _assert_blocked_identity(self, drop_key, field):
        cfg, base, head = self._build()
        p, d = self._run(cfg, base, head, drop_env=(drop_key,))
        sg = d["evidence"]["source_gate"]
        self.assertTrue(sg["active"])
        self.assertEqual(sg["state"], "BLOCKED", sg["issues"])
        self.assertEqual(d["overall"], "BLOCKED", d["issues"])
        self.assertTrue(any(f"PR_IDENTITY_FIELD_MISSING:{field}" in i
                            for i in sg["issues"]), sg["issues"])

    def test_01_delete_trusted_core_sha_blocks(self):
        self._assert_blocked_identity("AEGIS_TRUSTED_CORE_SHA", "trusted_core_sha")

    def test_02_delete_repository_id_blocks(self):
        self._assert_blocked_identity("AEGIS_REPOSITORY_ID", "repository_id")

    def test_03_delete_head_sha_blocks(self):
        self._assert_blocked_identity("AEGIS_PR_HEAD_SHA", "head_sha")

    def test_10_normal_pr_source_gate_pass(self):
        cfg, base, head = self._build()
        p, d = self._run(cfg, base, head)
        sg = d["evidence"]["source_gate"]
        self.assertTrue(sg["active"])
        self.assertEqual(sg["state"], "PASS", sg["issues"])
        self.assertTrue(sg["pre_post_consistent"])
        self.assertNotEqual(d["overall"], "BLOCKED", d["issues"])


class TestWP11StructuralFinalGate(unittest.TestCase):
    """F2/F3 — real manifests + real artifacts; assert the real final aggregate."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.src = base / "pr-source"
        self.core = base / "trusted-core"
        self.src.mkdir()
        self.core.mkdir()
        (self.src / "A.java").write_text("class A {}\n", encoding="utf-8")
        (self.src / "B.java").write_text("class B {}\n", encoding="utf-8")
        # a manifest file outside the arch scope, for the out-of-scope attack
        (self.src / "notes.txt").write_text("notes\n", encoding="utf-8")
        self.run_id = "run-wp11"
        self.cfg = _cfg(self.src, self.core)
        self.tpr = _full_trusted_pr(self.src)
        self.pre = sp.begin_source_scan(self.cfg)
        assert self.pre is not None
        for cid in sp.SOURCE_CHECKER_IDS:
            _valid_artifact(cid, self.pre, self.src, self.core, self.run_id,
                            "proj-x", "a" * 40, "42", scan_count=2)

    def tearDown(self):
        self._tmp.cleanup()

    def _final(self, outcomes):
        sg = sp.finalize_source_scan(self.cfg, self.run_id, outcomes, self.pre,
                                     trusted_pr=self.tpr)
        final = list(outcomes)
        if sg.active:
            final.append(sg.to_outcome(self.run_id, "proj-x"))
        return sg, aggregate_gate(final)

    def _tamper_arch(self, mutate):
        spec = _REG.get("arch")
        assert spec is not None and spec.artifact_relpath
        p = runtime_base(self.core) / run_artifact_relpath(self.run_id, spec.artifact_relpath)
        data = json.loads(p.read_text(encoding="utf-8"))
        mutate(data)
        data = stamp_artifact(data, run_id=self.run_id, project_id="proj-x",
                              checker_id="arch", execution_status="COMPLETED")
        p.write_text(json.dumps(data), encoding="utf-8")

    def test_04_delete_outcome_blocks_final_gate(self):
        outcomes = [o for o in _outcomes() if o.checker_id != "arch"]
        sg, gate = self._final(outcomes)
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertEqual(gate, GateState.BLOCKED)
        self.assertTrue(any("REQUIRED_OUTCOME_MISSING:arch" in i for i in sg.issues))

    def test_05_delete_artifact_blocks_final_gate(self):
        spec = _REG.get("arch")
        assert spec is not None and spec.artifact_relpath
        p = runtime_base(self.core) / run_artifact_relpath(self.run_id, spec.artifact_relpath)
        p.unlink()
        sg, gate = self._final(_outcomes())
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertEqual(gate, GateState.BLOCKED)
        self.assertTrue(any("REQUIRED_ARTIFACT_MISSING:arch" in i for i in sg.issues))

    def test_06_scanned_paths_missing_blocks_final_gate(self):
        self._tamper_arch(lambda d: d.pop("scanned_paths", None))
        sg, gate = self._final(_outcomes())
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertEqual(gate, GateState.BLOCKED)
        self.assertTrue(any("COV_SCAN_PATHS" in i for i in sg.issues), sg.issues)

    def test_07_scanned_paths_out_of_scope_blocks_final_gate(self):
        def mut(d):
            d["scanned_paths"] = ["notes.txt"]   # in manifest, outside arch scope
            d["scanned_count"] = 1
        self._tamper_arch(mut)
        sg, gate = self._final(_outcomes())
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertEqual(gate, GateState.BLOCKED)
        self.assertTrue(any("COV_SCAN_PATH_OUT_OF_SCOPE" in i for i in sg.issues),
                        sg.issues)

    def test_08_count_mismatch_blocks_final_gate(self):
        def mut(d):
            d["scanned_paths"] = ["A.java", "B.java"]
            d["scanned_count"] = 5
        self._tamper_arch(mut)
        sg, gate = self._final(_outcomes())
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertEqual(gate, GateState.BLOCKED)
        self.assertTrue(any("COV_SCAN_COUNT_MISMATCH" in i for i in sg.issues),
                        sg.issues)

    def test_09_empty_scope_legitimate_skipped(self):
        # a source with NO arch-scope files: arch applicable scope is empty ->
        # explicit SKIPPED, not a zero-scan failure; final gate not BLOCKED.
        src2 = Path(self._tmp.name) / "empty-scope"
        core2 = Path(self._tmp.name) / "empty-core"
        src2.mkdir()
        core2.mkdir()
        (src2 / "data.bin").write_bytes(b"\x00\x01binary\x02")
        cfg2 = _cfg(src2, core2)
        tpr2 = _full_trusted_pr(src2)
        pre2 = sp.begin_source_scan(cfg2)
        assert pre2 is not None
        for cid in sp.SOURCE_CHECKER_IDS:
            _valid_artifact(cid, pre2, src2, core2, self.run_id, "proj-x",
                            "a" * 40, "42", scan_count=0)
        sg = sp.finalize_source_scan(cfg2, self.run_id, _outcomes(), pre2,
                                     trusted_pr=tpr2)
        self.assertEqual(sg.state, GateState.PASS, sg.issues)
        self.assertEqual(sg.coverage["arch"]["coverage_status"], "SKIPPED")
        self.assertEqual(sg.coverage["arch"]["applicable_count"], 0)
        final = _outcomes() + [sg.to_outcome(self.run_id, "proj-x")]
        self.assertNotEqual(aggregate_gate(final), GateState.BLOCKED)


if __name__ == "__main__":
    unittest.main()
