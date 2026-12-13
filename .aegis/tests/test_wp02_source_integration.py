"""WP-02 — Source Manifest / Source Gate integration into run_governance.

Proves the Source Gate is not decorative: with real source manifests and real
artifacts (built via the production scan_integrity_block / stamp_artifact /
verify_source_artifact), an untrusted source snapshot actually flips the final
Gate to BLOCKED, while a clean trusted snapshot PASSes. Local single-root mode
stays inactive (historical behavior preserved).
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from core.engine import source_pipeline as sp
from core.engine.artifact import stamp_artifact, write_artifact_atomic, runtime_base, run_artifact_relpath
from core.engine.registry import full_registry
from core.engine.result import CheckerOutcome, GateState, aggregate_gate
from core.engine.source_adapter import build_source_manifest, scan_integrity_block

_REG = full_registry()


def _cfg(src: Path, core: Path, project_id: str = "proj-x") -> SimpleNamespace:
    return SimpleNamespace(source_root=str(src), project_root=str(core),
                           project_id=project_id,
                           technology={"java": {"enabled": True},
                                       "mybatis": {"enabled": True}},
                           governance=SimpleNamespace(
                               adopted_domains=["quality", "security"]))


# WP-11 F1: a COMPLETE trusted PR identity (all fields mandatory in PR mode).
HEAD_SHA = "a" * 40
BASE_SHA = "b" * 40
CORE_SHA = "c" * 40


def _full_trusted_pr(src: Path) -> Dict[str, Any]:
    return {"present": True, "ok": True, "head_sha": HEAD_SHA,
            "base_sha": BASE_SHA, "trusted_core_sha": CORE_SHA,
            "repository_id": "123", "pr_number": "42",
            "workflow_run_id": "999", "run_attempt": "1",
            "source_root": str(src), "changed_files": ["A.java"],
            "evidence_level": "trusted"}


def _valid_artifact(cid: str, manifest: Dict[str, Any], src: Path, core: Path,
                    run_id: str, project_id: str, head: str, pr: str,
                    scan_count: int) -> Dict[str, Any]:
    """A genuine artifact carrying a trusted source_integrity block, written to
    the runtime root exactly where the registry expects it."""
    spec = _REG.get(cid)
    assert spec is not None and spec.artifact_relpath
    integrity = scan_integrity_block(
        trusted_core_sha=CORE_SHA, source_commit_sha=head, source_root=str(src),
        project_id=project_id, manifest=manifest, scan_count=scan_count,
        scan_status="COMPLETED", repository_id="123", base_sha=BASE_SHA,
        pr_number=pr)
    integrity["pr_number"] = pr
    integrity["trusted_core_sha"] = CORE_SHA
    # WP-11 F3: mandatory scan-coverage evidence (paths within scope, count match).
    scanned_paths = ["A.java", "B.java"][:max(scan_count, 0)]
    report: Dict[str, Any] = {
        "checker_id": cid, "findings": [], "scanned_files": scan_count,
        "scan_count": scan_count, "execution_status": "COMPLETED",
        "scanned_paths": scanned_paths, "scanned_count": scan_count,
        "source_integrity": integrity,
    }
    report = stamp_artifact(report, run_id=run_id, project_id=project_id,
                            checker_id=cid, execution_status="COMPLETED",
                            exit_code=0, scanned_files=scan_count)
    write_artifact_atomic(core, run_artifact_relpath(run_id, spec.artifact_relpath), report)
    return report


def _outcomes(states: Optional[Dict[str, str]] = None) -> List[CheckerOutcome]:
    states = states or {}
    out = []
    for cid in sp.SOURCE_CHECKER_IDS:
        st = states.get(cid, GateState.PASS)
        out.append(CheckerOutcome(
            checker_id=cid, state=st, required=True,
            applicable=(st != GateState.SKIPPED),
            execution_status="COMPLETED" if st == GateState.PASS else "BLOCKED"))
    return out


class TestSourcePipelineIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.src = base / "pr-source"
        self.core = base / "trusted-core"
        self.src.mkdir()
        self.core.mkdir()
        (self.src / "A.java").write_text("class A {}\n", encoding="utf-8")
        (self.src / "B.java").write_text("class B {}\n", encoding="utf-8")
        self.run_id = "run-wp02"
        self.head = "a" * 40
        self.pr = "42"
        self.cfg = _cfg(self.src, self.core)
        self.tpr = _full_trusted_pr(self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_mode_inactive(self):
        local = _cfg(self.core, self.core)
        self.assertFalse(sp.is_pr_mode(local))
        self.assertIsNone(sp.begin_source_scan(local))
        sg = sp.finalize_source_scan(local, self.run_id, [], None)
        self.assertFalse(sg.active)
        self.assertEqual(sg.state, GateState.PASS)

    def test_none_source_root_is_local(self):
        cfg = SimpleNamespace(source_root=None, project_root=str(self.core),
                              project_id="p")
        self.assertFalse(sp.is_pr_mode(cfg))
        self.assertIsNone(sp.begin_source_scan(cfg))

    def test_pr_mode_builds_manifest(self):
        self.assertTrue(sp.is_pr_mode(self.cfg))
        m = sp.begin_source_scan(self.cfg)
        self.assertIsNotNone(m)
        self.assertEqual(m["file_count"], 2)
        self.assertTrue(m["manifest_digest"])

    def test_clean_snapshot_passes(self):
        pre = sp.begin_source_scan(self.cfg)
        assert pre is not None
        for cid in sp.SOURCE_CHECKER_IDS:
            _valid_artifact(cid, pre, self.src, self.core, self.run_id,
                            "proj-x", self.head, self.pr, scan_count=2)
        sg = sp.finalize_source_scan(self.cfg, self.run_id, _outcomes(), pre,
                                     trusted_pr=self.tpr)
        self.assertTrue(sg.active)
        self.assertTrue(sg.pre_post_consistent)
        self.assertEqual(sg.state, GateState.PASS, sg.issues)

    def test_toctou_mutation_blocks(self):
        pre = sp.begin_source_scan(self.cfg)
        assert pre is not None
        for cid in sp.SOURCE_CHECKER_IDS:
            _valid_artifact(cid, pre, self.src, self.core, self.run_id,
                            "proj-x", self.head, self.pr, scan_count=2)
        # mutate the source during the scan window
        (self.src / "A.java").write_text("class A { /* changed */ }\n", encoding="utf-8")
        sg = sp.finalize_source_scan(self.cfg, self.run_id, _outcomes(), pre,
                                     trusted_pr=self.tpr)
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertFalse(sg.pre_post_consistent)
        self.assertIn("SOURCE_TOCTOU_MUTATION", sg.issues)

    def test_wrong_manifest_digest_blocks(self):
        pre = sp.begin_source_scan(self.cfg)
        assert pre is not None
        for cid in sp.SOURCE_CHECKER_IDS:
            art = _valid_artifact(cid, pre, self.src, self.core, self.run_id,
                                  "proj-x", self.head, self.pr, scan_count=2)
        # tamper one artifact's manifest digest (replay/foreign manifest)
        spec = _REG.get("arch")
        assert spec is not None and spec.artifact_relpath
        p = runtime_base(self.core) / run_artifact_relpath(self.run_id, spec.artifact_relpath)
        import json
        data = json.loads(p.read_text(encoding="utf-8"))
        data["source_integrity"]["source_manifest_digest"] = "sm:sha256:" + "0" * 64
        data = stamp_artifact(data, run_id=self.run_id, project_id="proj-x",
                              checker_id="arch", execution_status="COMPLETED")
        p.write_text(json.dumps(data), encoding="utf-8")
        sg = sp.finalize_source_scan(self.cfg, self.run_id, _outcomes(), pre,
                                     trusted_pr=self.tpr)
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertTrue(any("MANIFEST_DIGEST_MISMATCH" in i for i in sg.issues))

    def test_missing_artifact_blocks(self):
        pre = sp.begin_source_scan(self.cfg)
        assert pre is not None
        # only write 5 of 6 artifacts; 'security' missing
        for cid in sp.SOURCE_CHECKER_IDS:
            if cid == "security":
                continue
            _valid_artifact(cid, pre, self.src, self.core, self.run_id,
                            "proj-x", self.head, self.pr, scan_count=2)
        sg = sp.finalize_source_scan(self.cfg, self.run_id, _outcomes(), pre,
                                     trusted_pr=self.tpr)
        self.assertEqual(sg.state, GateState.BLOCKED)
        # a missing artifact fails closed on its missing source identity/manifest
        self.assertFalse(sg.coverage["security"]["artifact_present"])
        self.assertTrue(any("MANIFEST_DIGEST_MISSING" in i or "ARTIFACT_MISSING" in i
                            for i in sg.issues))

    def test_zero_scan_blocks(self):
        pre = sp.begin_source_scan(self.cfg)
        assert pre is not None
        for cid in sp.SOURCE_CHECKER_IDS:
            _valid_artifact(cid, pre, self.src, self.core, self.run_id,
                            "proj-x", self.head, self.pr, scan_count=0)
        sg = sp.finalize_source_scan(self.cfg, self.run_id, _outcomes(), pre,
                                     trusted_pr=self.tpr)
        self.assertEqual(sg.state, GateState.BLOCKED)
        self.assertTrue(any("ZERO_SCAN" in i for i in sg.issues))

    def test_source_gate_flips_final_aggregate(self):
        """The crux of WP-02: a BLOCKED source-gate outcome injected into an
        otherwise-all-PASS run makes the FINAL aggregate BLOCKED."""
        pre = sp.begin_source_scan(self.cfg)
        assert pre is not None
        (self.src / "A.java").write_text("mutated\n", encoding="utf-8")
        sg = sp.finalize_source_scan(self.cfg, self.run_id, _outcomes(), pre,
                                     trusted_pr=self.tpr)
        outcomes = _outcomes()  # all PASS
        self.assertEqual(aggregate_gate(outcomes), GateState.PASS)
        outcomes.append(sg.to_outcome(self.run_id, "proj-x"))
        self.assertEqual(aggregate_gate(outcomes), GateState.BLOCKED)


if __name__ == "__main__":
    unittest.main()