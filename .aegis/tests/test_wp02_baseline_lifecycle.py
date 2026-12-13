"""WP-02 (P2-E.3) — approval-gated Baseline lifecycle tests.

Covers the full PROPOSE -> REVIEW -> APPROVE -> APPLY -> COMPARE state machine and
the five authoritative acceptance anchors (docs/aegis-v1.1-p2e-gate1-baseline-
assessment.md §P2-E.3 / §13 AD-2 / AD-7):

  A1 无审批不写基线      — no formal baseline write without a valid HUMAN approval.
  A2 history 可回滚      — APPLY preserves prior versions + rollback; an interrupted
                           APPLY never corrupts the existing baseline.
  A3 legacy 迁移         — old-format baseline is never auto-upgraded; unstable
                           identities (arch_edge_id) surface as UNKNOWN for review.
  A4 init = 首次 propose — the new-project init flow is a first-propose special case,
                           still approval-gated for the formal write.
  A5 compare 严格只读    — COMPARE performs ZERO writes to the formal baseline.

Plus card §G: proposal generation / content modification / review reject / review
adjust / AI self-approval rejected / HUMAN approval success / wrong-project approval
rejected / proposal digest mismatch / duplicate apply / apply interrupted / version
preserved / NEW-EXISTING-EXPANDED-RESOLVED / file migration / identity preserved /
untrusted scan cannot PASS / no-baseline => NOT_INITIALIZED / NOT_COMPARABLE.

Real main-chain scans use the four checkers as subprocesses over tests/java_fixture.py
fixtures (no mocked "correct path"). The frozen Finding identity / normalizer, the four
checkers, gate-check.py and the project schema are NOT modified.

Run:
    python3 -m unittest tests.test_wp02_baseline_lifecycle
    python3 -m unittest discover -s tests -t .
"""
from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from typing import Optional

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import yaml  # noqa: E402

from core import baseline as B  # noqa: E402
from core.baseline import proposal as P  # noqa: E402
from core.finding.normalizer import normalize_artifact, _artifact_digest  # noqa: E402
from core.engine import approval_trust as AT  # noqa: E402
from core.engine.approval import AI_PRINCIPAL  # noqa: E402

import trust_fixtures as tf  # noqa: E402
from java_fixture import build_java_project, git_init_commit  # noqa: E402

SCRIPT = _AEGIS_DIR / "scripts" / "baseline-check.py"
AEGIS_CLI = _AEGIS_DIR / "scripts" / "aegis.py"
PID = "wp02proj"
ALL_CHECKERS = ("arch", "mapper", "health", "asset")


# --------------------------------------------------------------------------- #
# Fixture helpers (mirror tests/test_baseline_lifecycle.py patterns).
# --------------------------------------------------------------------------- #
def arch_raw(file="mod-a/src/A.java", line=10, rule="ARCH-001", source="mod-a",
             target="mod-b", target_class="com.x.B", dep="JAVA_IMPORT", op="IMPORT",
             classification="VIOLATION", reason="cross-module import", detail="A imports B",
             **extra):
    d = {"rule": rule, "source_module": source, "target_module": target, "file": file,
         "line": line, "target_type": "CLASS", "target_class_fqn": target_class,
         "dependency_type": dep, "operation": op, "classification": classification,
         "reason": reason, "detail": detail}
    d.update(extra)
    return d


def norm_arch(findings, project_id=PID, scan_id="scan-1", commit="c1", project_root="/tmp/proj"):
    art = {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
           "coverage_complete": True, "scan_id": scan_id, "source_commit": commit,
           "summary": {"total_findings": len(findings)}, "findings": list(findings)}
    nr = normalize_artifact("arch", art, project_id=project_id, project_root=project_root,
                            scan_id=scan_id, source_commit=commit)
    return nr.findings, art


def one_finding(**over):
    f, _ = norm_arch([arch_raw(**over)])
    return f[0]


def make_snapshot(findings=(), project_id=PID, modules=("mod-a",), checkers=("arch",),
                  profiles=("java-spring",), history_entries=(), revision=1):
    prof = profiles[0] if profiles else None
    sfs = tuple(B.snapshot_finding_from_canonical(cf, first_seen="t0", last_seen="t0",
                                                  profile=prof) for cf in findings)
    md = B.BaselineMetadata(
        format=B.BASELINE_FORMAT, schema_version=B.BASELINE_SCHEMA_VERSION,
        project_id=project_id, project_name="Demo", baseline_id="bl-1",
        baseline_revision=revision, created_at="t0", source_commit="c1",
        config_digest=None, ruleset_digest=None, aegis_version=B.AEGIS_VERSION)
    prov = B.ScanProvenance(
        scan_id="scan-0", scan_timestamp="t0", source_commit="c1",
        working_tree_fingerprint="wt0", checker_versions={c: "1.0" for c in checkers},
        checker_execution_status={c: "COMPLETED_WITH_FINDINGS" for c in checkers},
        scan_scope="full", profiles=tuple(profiles), module_coverage=tuple(modules),
        artifact_digests={})
    hist = B.BaselineHistory(baseline_revision=revision, parent_digest=None,
                             approved_at="t0", approved_by="tester",
                             approval_reason="init", change_summary="init")
    snap = B.BaselineSnapshot(metadata=md, scan_provenance=prov, findings=sfs,
                              finding_history=tuple(history_entries), history=hist)
    return B.finalize_snapshot(snap)


def complete_freshness(modules=("mod-a",), profiles=("java-spring",),
                       checkers=ALL_CHECKERS, exec_status="COMPLETED_WITH_FINDINGS"):
    comp = {c: {"complete": True, "reasons": (), "execution_status": exec_status,
                "checker_version": "1.0"} for c in checkers}
    return B.FreshnessResult(status=B.SCAN_COMPLETE, issues=(), checker_completeness=comp,
                             modules_covered=frozenset(modules),
                             profiles_covered=frozenset(profiles), provenance_complete=True)


def synth_proposal(project_id=PID, baseline_id="bl-1", findings=None):
    """A PROPOSED proposal built from a real normalized finding (no seal digests needed
    for review/approve-only tests)."""
    findings = findings if findings is not None else [one_finding()]
    snap = make_snapshot(findings, project_id=project_id)
    return P.proposal_from_snapshot(snap, baseline_id=baseline_id, source_run_id="run-synth")


def appr(prop, **kw):
    base = dict(action=B.BASELINE_APPROVAL_ACTION, project_id=prop.project_id,
                task_id=prop.baseline_id, scope=f"baseline:{prop.baseline_id}",
                change_digest=prop.proposal_digest)
    base.update(kw)
    return tf.signed_valid(**base)


def real_scan_proposal(root, project_id=PID, baseline_id="bl-1", debt=True):
    """Run the REAL core checkers over a java_fixture project and build a proposal."""
    from core.loader import load_config_or_raise
    from core.engine.baseline_stage import propose_from_real_scan
    cfgp = build_java_project(root, project_id=project_id, debt=debt)
    git_init_commit(root)
    cfg = load_config_or_raise(cfgp)
    prop, issues = propose_from_real_scan(cfg, baseline_id=baseline_id,
                                          scripts_dir=(_AEGIS_DIR / "scripts").resolve())
    return cfg, prop, issues


def run_cli(*args, cwd, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=str(cwd),
                          capture_output=True, text=True, env=e, timeout=180)


def cli_json(stdout):
    return json.loads(stdout[stdout.index("{"):])


# --------------------------------------------------------------------------- #
# A. PROPOSE — generation from real scan (card A / G).
# --------------------------------------------------------------------------- #
class ProposalGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.cfg, cls.prop, cls.issues = real_scan_proposal(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_real_scan_no_issues(self):
        self.assertEqual(self.issues, [])
        self.assertGreater(len(self.prop.findings), 0)

    def test_proposal_required_content(self):
        p = self.prop
        self.assertEqual(p.project_id, PID)
        self.assertTrue(p.baseline_id)
        self.assertTrue(p.source_run_id)
        self.assertTrue(p.scan_id)
        self.assertTrue(p.scan_timestamp)
        self.assertTrue(p.scan_scope)
        self.assertTrue(p.proposal_digest)
        self.assertTrue(p.artifact_digests)
        self.assertIn("total", p.statistics)
        self.assertEqual(p.statistics["total"], len(p.findings))

    def test_finding_identity_severity_anchors_preserved(self):
        for f in self.prop.findings:
            self.assertTrue(f.finding_id, "finding identity must be present")
            self.assertTrue(f.finding_id.startswith("afid1:"))
            self.assertIsNotNone(f.semantic_anchor)
        # arch findings carry file+code anchors where the checker provides them (a
        # module-level dependency finding may be file-less); mapper SQL findings too.
        arch = [f for f in self.prop.findings if f.checker_id == "arch"]
        self.assertTrue(arch)
        self.assertTrue(any(f.file and f.line is not None for f in arch),
                        "proposal must carry file+code anchors")
        self.assertTrue(any(f.file for f in self.prop.findings))
        # at least one finding carries a real severity from the checker
        self.assertTrue(any(f.severity for f in self.prop.findings))

    def test_original_evidence_preserved(self):
        # raw + evidence are carried verbatim from the artifact (not stripped).
        self.assertTrue(any(f.raw for f in self.prop.findings))
        self.assertTrue(any(f.evidence for f in self.prop.findings))
        self.assertTrue(any(f.source_artifact for f in self.prop.findings))

    def test_not_auto_classified_historical(self):
        # PROPOSE must NOT mark everything historical/resolved; state is PROPOSED and
        # findings keep their live classification (no blanket RESOLVED/historical).
        self.assertEqual(self.prop.state, P.STATE_PROPOSED)
        self.assertFalse(all((f.classification or "").upper() in ("HISTORICAL", "RESOLVED")
                             for f in self.prop.findings))

    def test_save_load_roundtrip_digest_stable(self):
        out = self.root / "proposal.yaml"
        sealed = B.save_proposal(self.prop, out)
        lr = B.load_proposal(out, expected_project_id=PID, project_root=str(self.root))
        self.assertEqual(lr.status, B.PROPOSAL_LOAD_OK)
        self.assertTrue(lr.ok)
        self.assertEqual(lr.proposal.proposal_digest, sealed.proposal_digest)
        self.assertEqual(len(lr.proposal.findings), len(self.prop.findings))

    def test_digest_deterministic(self):
        again = P.finalize_proposal(dataclasses.replace(self.prop))
        self.assertEqual(again.proposal_digest, self.prop.proposal_digest)


# --------------------------------------------------------------------------- #
# B. REVIEW — reject / adjust / submit (card B / G).
# --------------------------------------------------------------------------- #
class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.prop = synth_proposal()

    def test_submit_review(self):
        upd = B.submit_review(self.prop, actor="reviewer", reason="looked")
        self.assertEqual(upd.state, P.STATE_REVIEWED)
        self.assertTrue(any(a.action == "review" for a in upd.review_adjustments))

    def test_reject_blocks_apply(self):
        rej = B.reject_proposal(self.prop, actor="reviewer", reason="not acceptable")
        self.assertEqual(rej.state, P.STATE_REJECTED)
        self.assertTrue(any(a.action == "reject" for a in rej.review_adjustments))
        # a rejected proposal can never be applied (no approval path).
        with tempfile.TemporaryDirectory() as d:
            res = B.apply_proposal(rej, baseline_path=Path(d) / "baseline.yaml",
                                   project_root=d, acting_principal="human-lead",
                                   trust_root=tf.trust_root(), ledger=tf.fresh_ledger())
            self.assertFalse(res.ok)
            self.assertFalse((Path(d) / "baseline.yaml").exists())

    def test_adjust_leaves_record_and_reseals(self):
        fid = self.prop.findings[0].finding_id
        old_digest = self.prop.proposal_digest
        upd = B.adjust_proposal(self.prop, actor="reviewer", adjustments=[
            {"finding_id": fid, "field": "severity", "value": "HIGH", "reason": "escalate"}])
        # auditable record
        adj = [a for a in upd.review_adjustments if a.action == "adjust"]
        self.assertEqual(len(adj), 1)
        self.assertEqual(adj[0].finding_id, fid)
        self.assertEqual(adj[0].field_name, "severity")
        self.assertEqual(adj[0].new_value, "HIGH")
        # content changed -> digest re-sealed, approval invalidated, back to PROPOSED
        self.assertNotEqual(upd.proposal_digest, old_digest)
        self.assertEqual(upd.state, P.STATE_PROPOSED)
        self.assertIsNone(upd.approval)
        changed = [f for f in upd.findings if f.finding_id == fid][0]
        self.assertEqual(changed.severity, "HIGH")

    def test_adjust_rejects_unknown_field(self):
        fid = self.prop.findings[0].finding_id
        with self.assertRaises(ValueError):
            B.adjust_proposal(self.prop, actor="r", adjustments=[
                {"finding_id": fid, "field": "finding_id", "value": "x"}])

    def test_regenerate_after_adjust(self):
        fid = self.prop.findings[0].finding_id
        upd = B.adjust_proposal(self.prop, actor="r", adjustments=[
            {"finding_id": fid, "field": "classification", "value": "ACCEPTED"}])
        # regenerate = re-submit review on the adjusted proposal
        resub = B.submit_review(upd, actor="r")
        self.assertEqual(resub.state, P.STATE_REVIEWED)


# --------------------------------------------------------------------------- #
# C. APPROVE — trusted human only; AI never (card C / G / anchor A1).
# --------------------------------------------------------------------------- #
class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.prop = synth_proposal()
        self.tr = tf.trust_root()
        self.led = tf.fresh_ledger()

    def test_ai_self_approval_rejected(self):
        upd, issues = B.approve_proposal(self.prop, approval=appr(self.prop),
                                         acting_principal=AI_PRINCIPAL,
                                         trust_root=self.tr, ledger=self.led)
        self.assertIn("BASELINE_AI_APPROVE_FORBIDDEN", issues)
        self.assertEqual(upd.state, P.STATE_PROPOSED)  # unchanged

    def test_ai_approver_principal_rejected(self):
        rec = appr(self.prop, approver_principal=AI_PRINCIPAL, approver=AI_PRINCIPAL)
        upd, issues = B.approve_proposal(self.prop, approval=rec, acting_principal="human-lead",
                                         trust_root=self.tr, ledger=self.led)
        self.assertTrue(any("AI" in i for i in issues))
        self.assertEqual(upd.state, P.STATE_PROPOSED)

    def test_human_approval_success(self):
        upd, issues = B.approve_proposal(self.prop, approval=appr(self.prop),
                                         acting_principal="human-lead",
                                         trust_root=self.tr, ledger=self.led)
        self.assertEqual(issues, ())
        self.assertEqual(upd.state, P.STATE_APPROVED)
        self.assertIsNotNone(upd.approval)
        self.assertTrue(any(a.action == "approve" for a in upd.review_adjustments))

    def test_wrong_project_approval_rejected(self):
        rec = appr(self.prop, project_id="some-other-project")
        upd, issues = B.approve_proposal(self.prop, approval=rec, acting_principal="human-lead",
                                         trust_root=self.tr, ledger=self.led)
        self.assertIn("APPROVAL_PROJECT_MISMATCH", issues)
        self.assertEqual(upd.state, P.STATE_PROPOSED)

    def test_proposal_digest_mismatch_rejected(self):
        rec = appr(self.prop, change_digest="chg1:wrong-digest")
        upd, issues = B.approve_proposal(self.prop, approval=rec, acting_principal="human-lead",
                                         trust_root=self.tr, ledger=self.led)
        self.assertIn("APPROVAL_CHANGE_MISMATCH", issues)
        self.assertEqual(upd.state, P.STATE_PROPOSED)

    def test_missing_approval_rejected(self):
        upd, issues = B.approve_proposal(self.prop, approval=None, acting_principal="human-lead",
                                         trust_root=self.tr, ledger=self.led)
        self.assertIn("APPROVAL_MISSING", issues)

    def test_untrusted_root_fail_closed(self):
        # F1: an unverifiable trust root must not satisfy a required approval.
        bad_tr = AT.TrustRoot({}, "absent", False, ())
        upd, issues = B.approve_proposal(self.prop, approval=appr(self.prop),
                                         acting_principal="human-lead",
                                         trust_root=bad_tr, ledger=self.led)
        self.assertTrue(issues)
        self.assertEqual(upd.state, P.STATE_PROPOSED)


# --------------------------------------------------------------------------- #
# D. APPLY — atomic, versioned, approval-gated, duplicate-proof (card D / G /
#    anchors A1 + A2). Real-scan proposals carry valid seal digests.
# --------------------------------------------------------------------------- #
class ApplyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg, self.prop, _ = real_scan_proposal(self.root)
        self.bp = self.root / ".aegis" / "assessments" / "architecture" / "baseline.yaml"
        self.tr = tf.trust_root()
        self.led = tf.fresh_ledger()

    def tearDown(self):
        self._tmp.cleanup()

    def _approved(self, prop=None, **kw):
        prop = prop or self.prop
        upd, issues = B.approve_proposal(prop, approval=appr(prop, **kw),
                                         acting_principal="human-lead",
                                         trust_root=self.tr, ledger=self.led)
        self.assertEqual(issues, ())
        return upd

    def _new_proposal(self):
        from core.engine.baseline_stage import propose_from_real_scan
        proposal, issues = propose_from_real_scan(
            self.cfg, baseline_id=self.prop.baseline_id, scripts_dir=_AEGIS_DIR / "scripts")
        self.assertFalse(issues)
        self.assertEqual(proposal.parent_digest, B.load_baseline(self.bp).snapshot.content_digest)
        return proposal

    def test_no_approval_no_write(self):
        # anchor A1: an unapproved proposal must NOT write a formal baseline.
        res = B.apply_proposal(self.prop, baseline_path=self.bp, project_root=str(self.root),
                               acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertFalse(res.ok)
        self.assertFalse(self.bp.exists())

    def test_ai_apply_no_write(self):
        res = B.apply_proposal(self.prop, baseline_path=self.bp, project_root=str(self.root),
                               acting_principal=AI_PRINCIPAL, trust_root=self.tr, ledger=self.led)
        self.assertFalse(res.ok)
        self.assertFalse(self.bp.exists())

    def test_apply_success_records_evidence(self):
        approved = self._approved()
        res = B.apply_proposal(approved, baseline_path=self.bp, project_root=str(self.root),
                               acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertTrue(res.ok, res.issues)
        self.assertEqual(res.baseline_revision, 1)
        self.assertTrue(self.bp.is_file())
        loaded = B.load_baseline(self.bp, expected_project_id=PID, project_root=str(self.root))
        self.assertTrue(loaded.ok)
        self.assertEqual(len(loaded.snapshot.findings), len(self.prop.findings))
        # approval + source-artifact evidence recorded
        self.assertTrue(res.evidence_path)
        ev = yaml.safe_load(Path(res.evidence_path).read_text(encoding="utf-8"))
        self.assertEqual(ev["proposal_digest"], self.prop.proposal_digest)
        self.assertIn("approval", ev)
        self.assertTrue(ev["source_artifact_digests"])

    def test_duplicate_apply_prevented(self):
        approved = self._approved()
        res1 = B.apply_proposal(approved, baseline_path=self.bp, project_root=str(self.root),
                                acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertTrue(res1.ok)
        marked = B.mark_applied(approved, res1)
        res2 = B.apply_proposal(marked, baseline_path=self.bp, project_root=str(self.root),
                                acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertFalse(res2.ok)
        self.assertIn("BASELINE_ALREADY_APPLIED", res2.issues)

    def test_version_preserved_and_rollback(self):
        # anchor A2: prior version preserved; rollback restores it as a new revision.
        a1 = self._approved()
        r1 = B.apply_proposal(a1, baseline_path=self.bp, project_root=str(self.root),
                              acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertTrue(r1.ok)
        # second apply (new proposal) -> rev2, rev1 preserved
        prop2 = self._new_proposal()
        a2 = self._approved(prop2)
        r2 = B.apply_proposal(a2, baseline_path=self.bp, project_root=str(self.root),
                              acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertTrue(r2.ok, r2.issues)
        self.assertEqual(r2.baseline_revision, 2)
        self.assertTrue(r2.backup_path)
        versions = B.list_baseline_versions(self.root, project_id=PID, baseline_id=self.prop.baseline_id)
        version_names = [Path(v).name for v in versions]
        self.assertIn("rev-1.yaml", version_names)
        # rollback to rev1 -> new revision 3, content matches rev1. The rollback
        # approval must bind to the digest of the proposal rebuilt from the target
        # snapshot (exactly what rollback_baseline recomputes internally).
        rev1_path = Path(r2.backup_path)
        target_snap = B.load_baseline(rev1_path, expected_project_id=PID,
                                      project_root=str(self.root)).snapshot
        self.assertIsNotNone(target_snap)
        rb_prop = P.proposal_from_snapshot(target_snap, baseline_id=self.prop.baseline_id,
                                           source_run_id="rollback-1",
                                           existing=B.load_baseline(self.bp).snapshot)
        rb = B.rollback_baseline(self.root, self.bp, project_id=PID, baseline_id=self.prop.baseline_id,
                                 target_revision=1, approval=appr(rb_prop),
                                 acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertTrue(rb.ok, rb.issues)
        self.assertEqual(rb.baseline_revision, 3)
        final = B.load_baseline(self.bp, expected_project_id=PID, project_root=str(self.root))
        self.assertTrue(final.ok)
        self.assertIsNotNone(final.snapshot)
        # rollback restores rev1's ACTIVE FINDINGS as a new revision (rev3); the
        # whole-snapshot digest differs (revision/history advance), but the finding
        # identities + evidence must match rev1 exactly.
        final_by_id = {f.finding_id: f.evidence_digest for f in final.snapshot.findings}
        rev1_by_id = {f.finding_id: f.evidence_digest for f in target_snap.findings}
        self.assertEqual(final_by_id, rev1_by_id)
        self.assertEqual(final.snapshot.metadata.baseline_revision, 3)
        # the pre-rollback current version (rev2) is itself preserved — no history deleted
        names_after = [Path(v).name for v in B.list_baseline_versions(
            self.root, project_id=PID, baseline_id=self.prop.baseline_id)]
        self.assertIn("rev-1.yaml", names_after)
        self.assertIn("rev-2.yaml", names_after)

    def test_interrupted_apply_does_not_corrupt(self):
        # anchor A2: a failed/interrupted write leaves the existing baseline intact.
        a1 = self._approved()
        r1 = B.apply_proposal(a1, baseline_path=self.bp, project_root=str(self.root),
                              acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertTrue(r1.ok)
        before_bytes = self.bp.read_bytes()
        before_digest = B.load_baseline(self.bp, expected_project_id=PID,
                                        project_root=str(self.root)).snapshot.content_digest
        # fresh approved proposal for rev2
        a2 = self._approved(self._new_proposal())
        replace = os.replace

        def fault(temp, path):
            if Path(path) == self.bp:
                raise OSError("simulated interrupted write")
            return replace(temp, path)

        with patch("core.storage.os.replace", side_effect=fault):
            r2 = B.apply_proposal(a2, baseline_path=self.bp, project_root=str(self.root),
                                  acting_principal="human-lead", trust_root=self.tr, ledger=self.led)
        self.assertFalse(r2.ok)
        self.assertTrue(any(i.startswith("BASELINE_WRITE_FAILED") for i in r2.issues))
        # existing baseline unchanged + still valid
        self.assertEqual(self.bp.read_bytes(), before_bytes)
        after = B.load_baseline(self.bp, expected_project_id=PID, project_root=str(self.root))
        self.assertTrue(after.ok)
        self.assertEqual(after.snapshot.content_digest, before_digest)


# --------------------------------------------------------------------------- #
# E. COMPARE — transitions + additive view + identity / migration (card E / G).
# --------------------------------------------------------------------------- #
class CompareViewTests(unittest.TestCase):
    def test_new_existing_expanded_resolved_unchanged(self):
        f = one_finding()
        base = make_snapshot([f])
        fr = complete_freshness()
        # EXISTING (same identity, same content) -> view UNCHANGED
        res = B.compare(base, (f,), freshness=fr)
        view = B.comparison_view(res)
        self.assertEqual(view["view_counts"].get(B.VIEW_UNCHANGED), 1)
        # NEW (empty baseline)
        res_new = B.compare(make_snapshot([]), (f,), freshness=fr)
        self.assertEqual(B.comparison_view(res_new)["view_counts"].get(B.TRANSITION_NEW), 1)
        # RESOLVED (baseline has it, current empty) — complete scan, identity EXACT
        res_res = B.compare(base, (), freshness=fr)
        self.assertEqual(B.comparison_view(res_res)["view_counts"].get(B.TRANSITION_RESOLVED), 1)

    def test_modified_maps_to_expanded(self):
        f = one_finding()
        # MODIFIED is driven ONLY by substantive semantic change (evidence_digest /
        # classification / severity) — NOT line/file. Change the evidence detail.
        f2 = one_finding(detail="A imports B via a NEW cross-module call path")
        self.assertEqual(f.finding_id, f2.finding_id)
        self.assertNotEqual(f.evidence.evidence_digest, f2.evidence.evidence_digest)
        base = make_snapshot([f])
        res = B.compare(base, (f2,), freshness=complete_freshness())
        transitions = [t.transition for t in res.finding_transition]
        self.assertIn(B.TRANSITION_MODIFIED, transitions)
        view = B.comparison_view(res)
        self.assertEqual(view["view_counts"].get(B.VIEW_EXPANDED), 1)
        # frozen constants untouched
        self.assertEqual(B.TRANSITION_MODIFIED, "MODIFIED")
        self.assertEqual(B.TRANSITION_EXISTING, "EXISTING")

    def test_transition_view_mapping(self):
        self.assertEqual(B.transition_view(B.TRANSITION_MODIFIED), B.VIEW_EXPANDED)
        self.assertEqual(B.transition_view(B.TRANSITION_EXISTING), B.VIEW_UNCHANGED)
        self.assertEqual(B.transition_view(B.TRANSITION_NEW), B.TRANSITION_NEW)
        self.assertEqual(B.transition_view(B.TRANSITION_RESOLVED), B.TRANSITION_RESOLVED)
        self.assertEqual(B.transition_view(B.TRANSITION_UNKNOWN), B.TRANSITION_UNKNOWN)

    def test_file_migration_identity_preserved(self):
        # A file rename changes the path-bound afid1, but the logical identity
        # (relocation_fingerprint = identity minus resource path) is preserved and the
        # compare engine surfaces a moved candidate — the historical issue is NEVER
        # silently dropped / auto-merged (AD-3 / card E).
        f = one_finding(file="mod-a/src/Old.java")
        moved = one_finding(file="mod-a/src/New.java")
        self.assertNotEqual(f.finding_id, moved.finding_id)
        self.assertEqual(f.relocation_fingerprint, moved.relocation_fingerprint,
                         "logical identity must survive a file rename")
        base = make_snapshot([f])
        res = B.compare(base, (moved,), freshness=complete_freshness())
        self.assertTrue(len(res.moved_candidates) >= 1, "rename must surface a moved candidate")
        cand = res.moved_candidates[0]
        self.assertEqual(cand.get("status"), "CANDIDATE_UNCONFIRMED")
        # the candidate explicitly pairs the historical finding with the relocated one,
        # so the old issue is surfaced for human review — never SILENTLY dropped (AD-3).
        self.assertEqual(cand.get("before_finding_id"), f.finding_id)
        self.assertEqual(cand.get("after_finding_id"), moved.finding_id)
        tmap = {t.finding_id: t.transition for t in res.finding_transition}
        # the moved finding is NEW under its new id (never auto-merged into the old id)
        self.assertEqual(tmap.get(moved.finding_id), B.TRANSITION_NEW)

    def test_compare_is_read_only(self):
        # anchor A5: compare() must not mutate the baseline snapshot.
        f = one_finding()
        base = make_snapshot([f])
        before = base.content_digest
        B.compare(base, (one_finding(line=5),), freshness=complete_freshness())
        B.compare(base, (), freshness=complete_freshness())
        self.assertEqual(base.content_digest, before)


# --------------------------------------------------------------------------- #
# A3. Legacy migration REVIEW (AD-7 / §11).
# --------------------------------------------------------------------------- #
class LegacyMigrationTests(unittest.TestCase):
    def test_legacy_review_marks_unknown_no_upgrade(self):
        legacy = {"version": "0.3.0-draft", "sections": {
            "arch": [{"arch_edge_id": "edge-1", "file": "a/src/A.java"},
                     {"arch_edge_id": "edge-2", "file": "b/src/B.java"}]}}
        review = B.legacy_migration_review(legacy)
        self.assertEqual(review["status"], "LEGACY_REQUIRES_MIGRATION")
        self.assertFalse(review["auto_upgraded"])
        self.assertEqual(review["unknown_count"], 2)
        for item in review["items"]:
            self.assertEqual(item["identity_quality"], "UNKNOWN")
            self.assertEqual(item["transition"], "UNKNOWN")
            self.assertEqual(item["review"], "human-review-required")
            self.assertIn("raw", item)  # original evidence preserved, never dropped

    def test_legacy_baseline_not_auto_upgraded_on_load(self):
        with tempfile.TemporaryDirectory() as d:
            bp = Path(d) / "baseline.yaml"
            bp.write_text(yaml.safe_dump({"version": "0.3.0-draft", "git_head": "abc"}),
                          encoding="utf-8")
            before = bp.read_bytes()
            res = B.load_baseline(bp, expected_project_id=PID, project_root=d)
            self.assertEqual(res.status, B.LOAD_LEGACY)
            self.assertFalse(res.ok)
            self.assertEqual(bp.read_bytes(), before)  # no write / no upgrade


# --------------------------------------------------------------------------- #
# F. Engine wiring — fail-closed, NOT_INITIALIZED, untrusted (card F / G / A4 / A5).
# --------------------------------------------------------------------------- #
class EngineWiringTests(unittest.TestCase):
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

    def test_no_baseline_not_initialized_not_comparable(self):
        from core.engine.baseline_stage import run_baseline_compare
        cfg, outcomes, run_id = self._outcomes()
        st = run_baseline_compare(cfg, self.root, outcomes, run_id)
        self.assertEqual(st.state, B.BASELINE_NOT_INITIALIZED)
        self.assertFalse(st.block)  # trusted scan, just no baseline yet
        self.assertEqual(st.comparison["scan_state"], B.SCAN_NOT_COMPARABLE)
        self.assertIn("BASELINE_NOT_INITIALIZED", st.issues)

    def test_untrusted_scan_blocks(self):
        from core.engine.baseline_stage import run_baseline_compare
        cfg, outcomes, run_id = self._outcomes()
        # corrupt the arch artifact on disk -> untrusted evidence
        arch_path = self.root / next(o.artifact for o in outcomes if o.checker_id == "arch")
        arch_path.write_text("{ this is not valid json", encoding="utf-8")
        st = run_baseline_compare(cfg, self.root, outcomes, run_id)
        self.assertTrue(st.block)
        self.assertEqual(st.comparison["scan_state"], B.SCAN_NOT_COMPARABLE)
        self.assertTrue(any("BASELINE_SCAN_UNTRUSTED" in i or "BASELINE_ARTIFACT_MISSING" in i
                            for i in st.issues))

    def test_run_governance_no_baseline_evidence(self):
        from core.engine.run import run_governance
        result = run_governance(self.cfgp)
        bl = result.evidence["baseline"]
        self.assertEqual(bl["state"], B.BASELINE_NOT_INITIALIZED)
        self.assertEqual(bl["comparison"]["scan_state"], B.SCAN_NOT_COMPARABLE)

    def test_compare_zero_write_to_formal_baseline(self):
        # anchor A5: with a formal baseline present, the compare stage writes ZERO bytes
        # to it (digest + mtime + bytes unchanged).
        from core.engine.baseline_stage import run_baseline_compare
        cfg, outcomes, run_id = self._outcomes()
        bp = self.root / cfg.governance.baseline_path if cfg.governance.baseline_path \
            else self.root / ".aegis/assessments/architecture/baseline.yaml"
        bp.parent.mkdir(parents=True, exist_ok=True)
        snap = make_snapshot([one_finding()], project_id=PID)
        bp.write_text(B.snapshot_to_yaml(snap), encoding="utf-8")
        before_bytes = bp.read_bytes()
        before_mtime = bp.stat().st_mtime_ns
        before_digest = B.load_baseline(bp, expected_project_id=PID,
                                        project_root=str(self.root)).snapshot.content_digest
        st = run_baseline_compare(cfg, self.root, outcomes, run_id)
        self.assertEqual(bp.read_bytes(), before_bytes)
        self.assertEqual(bp.stat().st_mtime_ns, before_mtime)
        after = B.load_baseline(bp, expected_project_id=PID, project_root=str(self.root))
        self.assertEqual(after.snapshot.content_digest, before_digest)
        # the stage compared (FORMAL baseline recognized), did not rewrite it
        self.assertEqual(st.baseline_status, B.LOAD_OK)


# --------------------------------------------------------------------------- #
# CLI — init compat (A4) + propose/review/approve/apply via aegis & baseline-check.
# --------------------------------------------------------------------------- #
class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfgp = build_java_project(self.root, project_id=PID, debt=True)
        git_init_commit(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_init_approval_required_no_write(self):
        # A4 / compat: init never writes a formal baseline; approval required.
        r = run_cli("init", cwd=self.root)
        self.assertEqual(r.returncode, 3)
        self.assertIn("APPROVAL_REQUIRED", r.stdout)
        self.assertIn("NOT_IMPLEMENTED", r.stdout)
        self.assertFalse((self.root / ".aegis/assessments/architecture/baseline.yaml").exists())

    def test_propose_then_review_cli(self):
        r = run_cli("propose", "--config", str(self.cfgp), "--baseline-id", "bl-1", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = cli_json(r.stdout)
        self.assertEqual(data["status"], "PROPOSED")
        self.assertGreater(data["findings"], 0)
        ppath = data["proposal_path"]
        self.assertTrue(Path(ppath).is_file())
        # formal baseline NOT written by propose
        self.assertFalse((self.root / ".aegis/assessments/architecture/baseline.yaml").exists())
        # review submit
        r2 = run_cli("review", "--config", str(self.cfgp), "--proposal", ppath,
                     "--action", "submit", "--actor", "reviewer", cwd=self.root)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(cli_json(r2.stdout)["status"], P.STATE_REVIEWED)

    def test_review_adjust_cli(self):
        r = run_cli("propose", "--config", str(self.cfgp), cwd=self.root)
        data = cli_json(r.stdout)
        ppath = data["proposal_path"]
        prop = B.load_proposal(ppath, expected_project_id=PID, project_root=str(self.root)).proposal
        fid = prop.findings[0].finding_id
        adjust = json.dumps([{"finding_id": fid, "field": "severity", "value": "HIGH"}])
        r2 = run_cli("review", "--config", str(self.cfgp), "--proposal", ppath,
                     "--action", "adjust", "--actor", "reviewer", "--adjust", adjust, cwd=self.root)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        d2 = cli_json(r2.stdout)
        self.assertEqual(d2["status"], P.STATE_PROPOSED)
        self.assertNotEqual(d2["proposal_digest"], data["proposal_digest"])

    def test_approve_apply_cli_with_trust(self):
        # full CLI lifecycle with attested runner trust (F1) injected via env.
        r = run_cli("propose", "--config", str(self.cfgp), "--baseline-id", "bl-1", cwd=self.root)
        data = cli_json(r.stdout)
        ppath = data["proposal_path"]
        prop = B.load_proposal(ppath, expected_project_id=PID, project_root=str(self.root)).proposal
        ledger_path = Path(tempfile.mkdtemp(prefix="wp02-ledger-")) / "ledger.json"
        env = tf.trust_env(ledger_path=ledger_path)
        rec = appr(prop)
        apath = self.root / "approval.json"
        apath.write_text(json.dumps(rec.to_dict()), encoding="utf-8")
        ra = run_cli("approve", "--config", str(self.cfgp), "--proposal", ppath,
                     "--approval", str(apath), "--actor", "human-lead", cwd=self.root, env=env)
        self.assertEqual(ra.returncode, 0, ra.stdout + ra.stderr)
        self.assertEqual(cli_json(ra.stdout)["status"], "APPROVED")
        rp = run_cli("apply", "--config", str(self.cfgp), "--proposal", ppath,
                     "--actor", "human-lead", cwd=self.root, env=env)
        self.assertEqual(rp.returncode, 0, rp.stdout + rp.stderr)
        dp = cli_json(rp.stdout)
        self.assertEqual(dp["status"], "APPLIED")
        self.assertEqual(dp["baseline_revision"], 1)
        self.assertTrue((self.root / ".aegis/assessments/architecture/baseline.yaml").is_file())

    def test_approve_cli_ai_rejected(self):
        r = run_cli("propose", "--config", str(self.cfgp), cwd=self.root)
        ppath = cli_json(r.stdout)["proposal_path"]
        prop = B.load_proposal(ppath, expected_project_id=PID, project_root=str(self.root)).proposal
        ledger_path = Path(tempfile.mkdtemp(prefix="wp02-ledger-")) / "ledger.json"
        env = tf.trust_env(ledger_path=ledger_path)
        apath = self.root / "approval.json"
        apath.write_text(json.dumps(appr(prop).to_dict()), encoding="utf-8")
        ra = run_cli("approve", "--config", str(self.cfgp), "--proposal", ppath,
                     "--approval", str(apath), "--actor", AI_PRINCIPAL, cwd=self.root, env=env)
        self.assertEqual(ra.returncode, 2)
        self.assertIn("BASELINE_AI_APPROVE_FORBIDDEN", cli_json(ra.stdout)["issues"])
        self.assertFalse((self.root / ".aegis/assessments/architecture/baseline.yaml").exists())

    def test_approve_cli_no_trust_blocked(self):
        # F1: without attested runner trust, approve is fail-closed BLOCKED.
        r = run_cli("propose", "--config", str(self.cfgp), cwd=self.root)
        ppath = cli_json(r.stdout)["proposal_path"]
        prop = B.load_proposal(ppath, expected_project_id=PID, project_root=str(self.root)).proposal
        apath = self.root / "approval.json"
        apath.write_text(json.dumps(appr(prop).to_dict()), encoding="utf-8")
        # strip any inherited trust env
        env = {k: "" for k in ("AEGIS_TRUST_PROVIDER", "AEGIS_TRUST_RUNNER_SECRET",
                               "AEGIS_TRUST_PROVIDER_ATTESTATION", "AEGIS_APPROVAL_TRUST_ROOT")}
        ra = run_cli("approve", "--config", str(self.cfgp), "--proposal", ppath,
                     "--approval", str(apath), "--actor", "human-lead", cwd=self.root, env=env)
        self.assertEqual(ra.returncode, 2)
        self.assertEqual(cli_json(ra.stdout)["reason"], "APPROVAL_TRUST_UNAVAILABLE")

    def test_aegis_baseline_propose_dispatch(self):
        # the unified aegis CLI registers the baseline subcommand group.
        r = subprocess.run([sys.executable, str(AEGIS_CLI), "baseline", "propose",
                            "--config", str(self.cfgp), "--baseline-id", "bl-1"],
                           cwd=str(self.root), capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(cli_json(r.stdout)["status"], "PROPOSED")


if __name__ == "__main__":
    unittest.main()