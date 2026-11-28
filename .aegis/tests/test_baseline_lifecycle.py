"""P2-E.2 — Project-aware Baseline Snapshot & Lifecycle tests (task §11 matrix).

Covers: Snapshot model + YAML safety/integrity, Project Isolation, Scan Freshness,
Finding Lifecycle (NEW/EXISTING/MODIFIED/RESOLVED/REOPENED + identity edge cases),
the itemized eight RESOLVED guards, and CLI / legacy-interface compatibility.

All fixtures live in tempfile.TemporaryDirectory with YAML/JSON fixtures only — no
real business repository or database is touched (task §11). The afid1 identity
algorithm, the four checkers, the project schema and gate-check.py are NOT modified.

Run:
    python3 -m unittest discover -s .aegis/tests -t .aegis -v
    python3 .aegis/tests/test_baseline_lifecycle.py -v
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

# Bootstrap import path from THIS FILE's location (never cwd).
_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))

import yaml  # noqa: E402

from core import load_config  # noqa: E402
from core import baseline as B  # noqa: E402
from core.finding.normalizer import normalize_artifact, _artifact_digest  # noqa: E402
from core.finding.model import IDENTITY_VERSION  # noqa: E402

SCRIPT = _AEGIS_DIR / "scripts" / "baseline-check.py"
PID = "proj-1"
ROOT = "/tmp/proj"          # lexical project root; arch normalization needs no real files
ALL_CHECKERS = ("arch", "mapper", "health", "asset")


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------
def arch_raw(file: Optional[str] = "mod-a/src/A.java", line=10, rule="ARCH-001", source="mod-a",
             target: Optional[str] = "mod-b", target_class: Optional[str] = "com.x.B",
             dep="JAVA_IMPORT", op="IMPORT",
             classification="VIOLATION", reason="cross-module import",
             detail="A imports B", **extra):
    d = {"rule": rule, "source_module": source, "target_module": target, "file": file,
         "line": line, "target_type": "CLASS", "target_class_fqn": target_class,
         "dependency_type": dep, "operation": op, "classification": classification,
         "reason": reason, "detail": detail}
    d.update(extra)
    return d


def norm_arch(findings, project_id=PID, scan_id="scan-1", commit="c1", project_root=ROOT):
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
                  profiles=("java-spring",), history_entries=(), revision=1,
                  set_profile=True):
    prof = profiles[0] if (profiles and set_profile) else None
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


def history_entry(cf, resolved_at="t9", resolved_revision=1):
    sf = B.snapshot_finding_from_canonical(cf, first_seen="t0", last_seen="t8")
    return B.FindingHistoryEntry(
        finding_id=sf.finding_id, identity_version=sf.identity_version,
        identity_quality=sf.identity_quality, checker_id=sf.checker_id,
        rule_id=sf.rule_id, finding_kind=sf.finding_kind, module_id=sf.module_id,
        file=sf.file, semantic_anchor=sf.semantic_anchor, severity=sf.severity,
        classification=sf.classification, evidence_digest=sf.evidence_digest,
        evidence_status=sf.evidence_status, first_seen=sf.first_seen, last_seen=sf.last_seen,
        resolved_at=resolved_at, resolved_revision=resolved_revision, profile=sf.profile,
        relocation_fingerprint=sf.relocation_fingerprint)


def complete_freshness(modules=("mod-a",), profiles=("java-spring",),
                       checkers=ALL_CHECKERS, exec_status="COMPLETED_WITH_FINDINGS"):
    comp = {c: {"complete": True, "reasons": (), "execution_status": exec_status,
                "checker_version": "1.0"} for c in checkers}
    return B.FreshnessResult(status=B.SCAN_COMPLETE, issues=(), checker_completeness=comp,
                             modules_covered=frozenset(modules),
                             profiles_covered=frozenset(profiles), provenance_complete=True)


def with_checker(fr, checker, **over):
    """Return a copy of a FreshnessResult with one checker's completeness entry
    overridden (the model is deep-frozen, so mutate via replace, not assignment)."""
    comp = {c: dict(v) for c, v in fr.checker_completeness.items()}
    comp[checker].update(over)
    return dataclasses.replace(fr, checker_completeness=comp)


def cli_json(stdout):
    """Extract the JSON object from CLI stdout (a legacy REVIEW token line may
    precede the JSON payload)."""
    return json.loads(stdout[stdout.index("{"):])


def empty_artifact():
    return {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
            "coverage_complete": True, "findings": []}


def make_bundle(artifacts, project_id=PID, scan_id="scan-1", commit="c1", wt="wt1",
                modules=("mod-a",), profiles=("java-spring",), coverage=True,
                exec_status=None, versions=None, digests=None, required=ALL_CHECKERS):
    exec_status = exec_status if exec_status is not None else {c: "COMPLETED_WITH_FINDINGS" for c in required}
    versions = versions if versions is not None else {c: "1.0" for c in required}
    digests = digests if digests is not None else {c: _artifact_digest(a) for c, a in artifacts.items()}
    return B.ScanBundle(
        project_id=project_id, scan_id=scan_id, source_commit=commit,
        working_tree_fingerprint=wt, scan_timestamp="t1", coverage_complete=coverage,
        profiles=tuple(profiles), module_coverage=tuple(modules),
        required_checkers=tuple(required), checker_versions=versions,
        checker_execution_status=exec_status, artifact_digests=digests, artifacts=artifacts)


def full_artifacts(arch_findings=()):
    arts = {c: empty_artifact() for c in ALL_CHECKERS}
    arts["arch"] = {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
                    "coverage_complete": True, "findings": list(arch_findings)}
    return arts


CONFIG_TMPL = """\
schema_version: 1
project:
  project_id: {pid}
  project_name: {name}
  root: ".."
technology:
  java: {{enabled: true, version: "17", build_tool: maven}}
modules:
{modules}
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
governance:
  mode: observe
  applicable_profiles: [{profiles}]
  baseline_path: "{baseline}"
"""


def module_yaml(mid, path="."):
    return (f"  - module_id: {mid}\n    module_path: \"{path}\"\n    kind: java\n"
            f"    source_roots: [\"src/main/java\"]\n    package_prefix: com.example.{mid}\n")


def write_config(tmp, pid=PID, name="Demo", modules=("mod-a",), profiles=("java-spring",),
                 baseline="baseline.yaml"):
    mods = "".join(module_yaml(m, "." if i == 0 else f"modules/{m}")
                   for i, m in enumerate(modules))
    text = CONFIG_TMPL.format(pid=pid, name=name, modules=mods,
                              profiles=", ".join(profiles), baseline=baseline)
    p = Path(tmp) / ".aegis" / "aegis-project.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def write_baseline(tmp, snap, rel="baseline.yaml"):
    p = Path(tmp) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(B.snapshot_to_yaml(snap), encoding="utf-8")
    return p


def write_manifest(tmp, artifacts, pid=PID, scan_id="scan-1", commit="c1", wt="wt1",
                   modules=("mod-a",), profiles=("java-spring",), required=ALL_CHECKERS):
    adir = Path(tmp) / "artifacts"
    adir.mkdir(parents=True, exist_ok=True)
    rels, digests = {}, {}
    for c, a in artifacts.items():
        fp = adir / f"{c}.json"
        fp.write_text(json.dumps(a), encoding="utf-8")
        rels[c] = f"artifacts/{c}.json"
        digests[c] = _artifact_digest(a)
    manifest = {
        "format": "aegis-scan-manifest", "schema_version": 1, "project_id": pid,
        "scan_id": scan_id, "source_commit": commit, "working_tree_fingerprint": wt,
        "scan_timestamp": "t1", "coverage_complete": True, "profiles": list(profiles),
        "module_coverage": list(modules), "required_checkers": list(required),
        "checker_versions": {c: "1.0" for c in required},
        "checker_execution_status": {c: "COMPLETED_WITH_FINDINGS" for c in required},
        "artifact_digests": digests, "artifacts": rels,
    }
    mp = Path(tmp) / "manifest.yaml"
    mp.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return mp


def run_cli(*args, cwd):
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, cwd=str(cwd))


def transitions_by_id(result):
    return {t.finding_id: t for t in result.finding_transition if t.finding_id}


# ---------------------------------------------------------------------------
# 1. Snapshot model
# ---------------------------------------------------------------------------
class SnapshotModelTests(unittest.TestCase):
    def test_roundtrip_yaml_preserves_digest_and_findings(self):
        f = one_finding()
        snap = make_snapshot([f])
        with tempfile.TemporaryDirectory() as tmp:
            p = write_baseline(tmp, snap)
            res = B.load_baseline(p, expected_project_id=PID, project_root=tmp)
        self.assertTrue(res.ok, res.issues)
        self.assertEqual(res.snapshot.content_digest, snap.content_digest)
        self.assertEqual(res.snapshot.finding_by_id(f.finding_id).finding_id, f.finding_id)

    def test_to_dict_is_independent_copy(self):
        snap = make_snapshot([one_finding()])
        d = snap.to_dict()
        d["metadata"]["project_id"] = "tampered"
        d["findings"][0]["finding_id"] = "tampered"
        self.assertEqual(snap.project_id, PID)
        self.assertNotEqual(snap.findings[0].finding_id, "tampered")

    def test_finding_history_retained_for_reopened(self):
        f = one_finding()
        he = history_entry(f)
        snap = make_snapshot([], history_entries=[he])
        self.assertIsNotNone(snap.history_by_id(f.finding_id))
        self.assertEqual(snap.history_by_id(f.finding_id).resolved_at, "t9")
        self.assertIsNone(snap.finding_by_id(f.finding_id))

    def test_frozen_model_rejects_mutation(self):
        snap = make_snapshot([one_finding()])
        with self.assertRaises(dataclasses.FrozenInstanceError):
            snap.content_digest = "x"


# ---------------------------------------------------------------------------
# 2. YAML safety & integrity (task §5)
# ---------------------------------------------------------------------------
class YamlSafetyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-p2e2-yaml-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.snap = make_snapshot([one_finding()])
        self.valid_yaml = B.snapshot_to_yaml(self.snap)

    def _load_text(self, text, **kw):
        p = Path(self.tmp) / "b.yaml"
        p.write_text(text, encoding="utf-8")
        return B.load_baseline(p, **kw)

    def _mutated(self, fn):
        raw = yaml.safe_load(self.valid_yaml)
        fn(raw)
        return yaml.safe_dump(raw, sort_keys=False)

    def test_normal_yaml_ok(self):
        res = self._load_text(self.valid_yaml, expected_project_id=PID, project_root=self.tmp)
        self.assertEqual(res.status, B.LOAD_OK)
        self.assertTrue(res.ok)

    def test_project_id_mismatch(self):
        res = self._load_text(self.valid_yaml, expected_project_id="other", project_root=self.tmp)
        self.assertEqual(res.status, B.LOAD_PROJECT_MISMATCH)
        self.assertFalse(res.ok)

    def test_missing_baseline(self):
        res = B.load_baseline(Path(self.tmp) / "nope.yaml", project_root=self.tmp)
        self.assertEqual(res.status, B.LOAD_MISSING)

    def test_empty_baseline(self):
        self.assertEqual(self._load_text("").status, B.LOAD_EMPTY)
        self.assertEqual(self._load_text("   \n").status, B.LOAD_EMPTY)

    def test_corrupt_yaml(self):
        res = self._load_text("metadata: [unbalanced\n  : :")
        self.assertEqual(res.status, B.LOAD_CORRUPT)

    def test_duplicate_key(self):
        res = self._load_text(self.valid_yaml + "\nformat: aegis-baseline\n")
        self.assertEqual(res.status, B.LOAD_DUPLICATE_KEY)

    def test_python_tag_rejected(self):
        res = self._load_text("!!python/object/apply:os.system ['echo x']")
        self.assertEqual(res.status, B.LOAD_PYTHON_TAG)

    def test_recursive_alias_rejected(self):
        res = self._load_text("a: &a\n  b: *a\n")
        self.assertEqual(res.status, B.LOAD_RECURSIVE_ALIAS)

    def test_incompatible_version(self):
        text = self._mutated(lambda r: r.update(schema_version=99))
        self.assertEqual(self._load_text(text).status, B.LOAD_INCOMPATIBLE_VERSION)

    def test_legacy_0_3_0_draft_flagged_not_migrated(self):
        legacy = {"version": "0.3.0-draft", "git_head": "abc", "sections": {}}
        res = self._load_text(yaml.safe_dump(legacy))
        self.assertEqual(res.status, B.LOAD_LEGACY)
        self.assertTrue(res.legacy)
        self.assertIsNone(res.snapshot)

    def test_json_disguised_legacy_not_accepted_as_v1(self):
        legacy = {"version": "0.3.0-draft", "git_head": "abc", "data": {}}
        res = self._load_text(json.dumps(legacy))   # JSON is legal YAML, but legacy shape
        self.assertEqual(res.status, B.LOAD_LEGACY)
        self.assertFalse(res.ok)

    def test_path_escape(self):
        p = Path(self.tmp) / "b.yaml"
        p.write_text(self.valid_yaml, encoding="utf-8")
        # baseline lives in self.tmp but the declared project root is elsewhere => escape
        res = B.load_baseline(p, project_root=str(Path(self.tmp) / "elsewhere"))
        self.assertEqual(res.status, B.LOAD_PATH_ESCAPE)

    def test_digest_mismatch(self):
        text = self._mutated(lambda r: r.update(content_digest="0" * 64))
        self.assertEqual(self._load_text(text).status, B.LOAD_DIGEST_MISMATCH)

    def test_unknown_structural_field_rejected(self):
        text = self._mutated(lambda r: r.update(bogus_section={"x": 1}))
        self.assertEqual(self._load_text(text).status, B.LOAD_INVALID_STRUCTURE)

    def test_missing_required_field_rejected(self):
        text = self._mutated(lambda r: r["metadata"].pop("baseline_id"))
        self.assertEqual(self._load_text(text).status, B.LOAD_INVALID_STRUCTURE)

    def test_bad_finding_id_format_rejected(self):
        text = self._mutated(lambda r: r["findings"][0].update(finding_id="not-an-afid"))
        self.assertEqual(self._load_text(text).status, B.LOAD_INVALID_STRUCTURE)

    def test_bad_identity_version_rejected(self):
        text = self._mutated(lambda r: r["findings"][0].update(identity_version="wrong/9"))
        self.assertEqual(self._load_text(text).status, B.LOAD_INVALID_STRUCTURE)

    def test_bad_parent_digest_rejected(self):
        text = self._mutated(lambda r: r["history"].update(parent_digest="xyz"))
        self.assertEqual(self._load_text(text).status, B.LOAD_INVALID_STRUCTURE)

    def test_load_is_read_only_never_overwrites_corrupt(self):
        p = Path(self.tmp) / "b.yaml"
        p.write_text("metadata: [broken", encoding="utf-8")
        B.load_baseline(p)
        self.assertEqual(p.read_text(), "metadata: [broken")   # untouched


# ---------------------------------------------------------------------------
# 3. Project isolation (task §4)
# ---------------------------------------------------------------------------
class ProjectIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-p2e2-iso-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_two_project_ids_isolated(self):
        snap_a = make_snapshot([one_finding()], project_id="proj-a")
        p = write_baseline(self.tmp, snap_a, "a.yaml")
        self.assertTrue(B.load_baseline(p, expected_project_id="proj-a", project_root=self.tmp).ok)
        res = B.load_baseline(p, expected_project_id="proj-b", project_root=self.tmp)
        self.assertEqual(res.status, B.LOAD_PROJECT_MISMATCH)

    def test_same_name_different_project_id_isolated(self):
        snap_a = make_snapshot([one_finding()], project_id="proj-a")
        snap_b = make_snapshot([one_finding()], project_id="proj-b")
        pa = write_baseline(self.tmp, snap_a, "a.yaml")
        pb = write_baseline(self.tmp, snap_b, "b.yaml")
        self.assertEqual(snap_a.metadata.project_name, snap_b.metadata.project_name)
        self.assertTrue(B.load_baseline(pa, expected_project_id="proj-a", project_root=self.tmp).ok)
        self.assertEqual(B.load_baseline(pb, expected_project_id="proj-a", project_root=self.tmp).status,
                         B.LOAD_PROJECT_MISMATCH)

    def test_different_baseline_path_per_config(self):
        pa = Path(self.tmp) / "pa"
        pb = Path(self.tmp) / "pb"
        cfg_a = write_config(str(pa), pid="proj-a", baseline="baselines/a.yaml")
        cfg_b = write_config(str(pb), pid="proj-b", baseline="baselines/b.yaml")
        ca = load_config(cfg_a).config
        cb = load_config(cfg_b).config
        assert ca is not None and cb is not None
        self.assertNotEqual(str(ca.governance.baseline_path), str(cb.governance.baseline_path))
        write_baseline(str(pa), make_snapshot([one_finding()], project_id="proj-a"), "baselines/a.yaml")
        write_baseline(str(pb), make_snapshot([one_finding()], project_id="proj-b"), "baselines/b.yaml")
        self.assertTrue(B.load_baseline(ca.governance.baseline_path, expected_project_id="proj-a",
                                        project_root=str(ca.project_root)).ok)
        self.assertTrue(B.load_baseline(cb.governance.baseline_path, expected_project_id="proj-b",
                                        project_root=str(cb.project_root)).ok)

    def test_repeated_load_deterministic(self):
        p = write_baseline(self.tmp, make_snapshot([one_finding()]))
        r1 = B.load_baseline(p, expected_project_id=PID, project_root=self.tmp)
        r2 = B.load_baseline(p, expected_project_id=PID, project_root=self.tmp)
        self.assertTrue(r1.ok and r2.ok)
        self.assertEqual(r1.snapshot.content_digest, r2.snapshot.content_digest)

    def test_wrong_baseline_rejected_via_config(self):
        cfg = write_config(self.tmp, pid="proj-a")
        c = load_config(cfg).config
        assert c is not None
        write_baseline(self.tmp, make_snapshot([one_finding()], project_id="proj-b"))
        res = B.load_baseline(c.governance.baseline_path, expected_project_id=c.project_id,
                              project_root=str(c.project_root))
        self.assertEqual(res.status, B.LOAD_PROJECT_MISMATCH)


# ---------------------------------------------------------------------------
# 4. Scan freshness (task §6)
# ---------------------------------------------------------------------------
class FreshnessTests(unittest.TestCase):
    def test_same_scan_id_complete(self):
        bundle = make_bundle(full_artifacts([arch_raw()]))
        fr = B.validate_scan_bundle(bundle, expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_COMPLETE)
        self.assertTrue(fr.ok)

    def test_different_scan_id_not_comparable(self):
        arts = full_artifacts([arch_raw()])
        arts["arch"]["scan_id"] = "scan-OTHER"
        fr = B.validate_scan_bundle(make_bundle(arts), expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_NOT_COMPARABLE)
        self.assertIn("MIXED_SCAN_ROUND", {i.code for i in fr.issues})

    def test_different_source_commit_not_comparable(self):
        arts = full_artifacts([arch_raw()])
        arts["arch"]["source_commit"] = "c-OTHER"
        fr = B.validate_scan_bundle(make_bundle(arts), expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_NOT_COMPARABLE)

    def test_working_tree_fingerprint_change_not_comparable(self):
        arts = full_artifacts([arch_raw()])
        arts["arch"]["working_tree_fingerprint"] = "wt-OTHER"
        fr = B.validate_scan_bundle(make_bundle(arts), expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_NOT_COMPARABLE)

    def test_artifact_digest_mismatch_not_comparable(self):
        arts = full_artifacts([arch_raw()])
        digests = {c: _artifact_digest(a) for c, a in arts.items()}
        digests["arch"] = "aart1:" + "0" * 64
        fr = B.validate_scan_bundle(make_bundle(arts, digests=digests), expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_NOT_COMPARABLE)
        self.assertIn("ARTIFACT_DIGEST_MISMATCH", {i.code for i in fr.issues})

    def test_checker_missing_incomplete(self):
        arts = full_artifacts([arch_raw()])
        del arts["mapper"]
        fr = B.validate_scan_bundle(make_bundle(arts), expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)
        self.assertFalse(fr.checker_complete("mapper"))

    def test_checker_blocked_incomplete(self):
        es = {c: "COMPLETED_WITH_FINDINGS" for c in ALL_CHECKERS}
        es["arch"] = "BLOCKED"
        fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), exec_status=es),
                                    expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)
        self.assertFalse(fr.checker_complete("arch"))

    def test_checker_skipped_incomplete(self):
        es = {c: "COMPLETED_WITH_FINDINGS" for c in ALL_CHECKERS}
        es["arch"] = "SKIPPED"
        fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), exec_status=es),
                                    expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)

    def test_module_coverage_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(write_config(tmp, modules=("mod-a", "mod-b"))).config
            fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), modules=("mod-a",)),
                                        expected_project_id=PID, config=cfg)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)
        self.assertIn("MODULE_COVERAGE_INCOMPLETE", {i.code for i in fr.issues})

    def test_profile_not_covered(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(write_config(tmp, profiles=("java-spring", "extra-profile"))).config
            fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), profiles=("java-spring",)),
                                        expected_project_id=PID, config=cfg)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)
        self.assertIn("PROFILE_COVERAGE_INCOMPLETE", {i.code for i in fr.issues})

    def test_no_scan_id_incomplete_provenance(self):
        fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), scan_id=None),
                                    expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)
        self.assertFalse(fr.provenance_complete)

    def test_project_mismatch_not_comparable(self):
        fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), project_id="other"),
                                    expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_NOT_COMPARABLE)

    def test_coverage_complete_false_incomplete(self):
        fr = B.validate_scan_bundle(make_bundle(full_artifacts([arch_raw()]), coverage=False),
                                    expected_project_id=PID)
        self.assertEqual(fr.status, B.SCAN_INCOMPLETE)

    def test_load_scan_bundle_missing_manifest(self):
        bundle, issues = B.load_scan_bundle("/nonexistent/manifest.yaml")
        self.assertIsNone(bundle)
        self.assertIn("MANIFEST_NOT_FOUND", {i.code for i in issues})


# ---------------------------------------------------------------------------
# 5. Finding lifecycle (task §7)
# ---------------------------------------------------------------------------
class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fr = complete_freshness()

    def test_new(self):
        f = one_finding()
        snap = make_snapshot([])
        res = B.compare(snap, (f,), freshness=self.fr)
        self.assertEqual(transitions_by_id(res)[f.finding_id].transition, B.TRANSITION_NEW)

    def test_existing(self):
        f = one_finding()
        snap = make_snapshot([f])
        res = B.compare(snap, (f,), freshness=self.fr)
        self.assertEqual(transitions_by_id(res)[f.finding_id].transition, B.TRANSITION_EXISTING)

    def test_modified_evidence_digest(self):
        f = one_finding(reason="cross-module import")
        f2 = one_finding(reason="cross-module import CHANGED")
        self.assertEqual(f.finding_id, f2.finding_id)
        self.assertNotEqual(f.evidence.evidence_digest, f2.evidence.evidence_digest)
        res = B.compare(make_snapshot([f]), (f2,), freshness=self.fr)
        t = transitions_by_id(res)[f.finding_id]
        self.assertEqual(t.transition, B.TRANSITION_MODIFIED)
        self.assertIn("evidence_digest", t.changed_fields)

    def test_modified_classification(self):
        f = one_finding(classification="VIOLATION")
        f2 = one_finding(classification="WARNING")
        self.assertEqual(f.finding_id, f2.finding_id)
        res = B.compare(make_snapshot([f]), (f2,), freshness=self.fr)
        t = transitions_by_id(res)[f.finding_id]
        self.assertEqual(t.transition, B.TRANSITION_MODIFIED)
        self.assertIn("classification", t.changed_fields)

    def test_modified_severity(self):
        f = one_finding()
        f2 = dataclasses.replace(f, classification=dataclasses.replace(f.classification, severity="HIGH"))
        snap = make_snapshot([f])
        res = B.compare(snap, (f2,), freshness=self.fr)
        t = transitions_by_id(res)[f.finding_id]
        self.assertEqual(t.transition, B.TRANSITION_MODIFIED)
        self.assertIn("severity", t.changed_fields)

    def test_resolved_pending_approval(self):
        f = one_finding()
        snap = make_snapshot([f])
        res = B.compare(snap, (), freshness=self.fr)
        t = transitions_by_id(res)[f.finding_id]
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertEqual(t.baseline_acceptance_state, B.ACCEPTANCE_PENDING_APPROVAL)
        self.assertEqual(res.baseline_acceptance_state, B.ACCEPTANCE_READ_ONLY)
        # formal baseline is NOT mutated by compare
        self.assertIsNotNone(snap.finding_by_id(f.finding_id))

    def test_reopened(self):
        f = one_finding()
        snap = make_snapshot([], history_entries=[history_entry(f)])
        res = B.compare(snap, (f,), freshness=self.fr)
        self.assertEqual(transitions_by_id(res)[f.finding_id].transition, B.TRANSITION_REOPENED)

    def test_line_number_change_not_modified(self):
        f = one_finding(line=10)
        f2 = one_finding(line=99)
        self.assertEqual(f.finding_id, f2.finding_id)
        self.assertEqual(f.evidence.evidence_digest, f2.evidence.evidence_digest)
        res = B.compare(make_snapshot([f]), (f2,), freshness=self.fr)
        self.assertEqual(transitions_by_id(res)[f.finding_id].transition, B.TRANSITION_EXISTING)

    def test_unrelated_code_change_not_modified(self):
        f = one_finding(line=10, reason="cross-module import")
        # volatile line prefix + extra whitespace normalize away => same semantic digest
        f2 = one_finding(line=42, reason="  line 42: cross-module   import  ")
        self.assertEqual(f.evidence.evidence_digest, f2.evidence.evidence_digest)
        res = B.compare(make_snapshot([f]), (f2,), freshness=self.fr)
        self.assertEqual(transitions_by_id(res)[f.finding_id].transition, B.TRANSITION_EXISTING)

    def test_unknown_identity_not_auto_matched(self):
        # no file + no target symbol => UNKNOWN quality, finding_id None
        findings, _ = norm_arch([arch_raw(file=None, target_class=None, target=None)])
        f = findings[0]
        self.assertIsNone(f.finding_id)
        res = B.compare(make_snapshot([]), (f,), freshness=self.fr)
        self.assertEqual(res.finding_transition[0].transition, B.TRANSITION_UNKNOWN)
        self.assertEqual(res.counts.get(B.TRANSITION_NEW, 0), 0)

    def test_ambiguous_identity_not_merged(self):
        # An asset ambiguous reference yields QUALITY_AMBIGUOUS + finding_id None
        # (the normalizer never auto-merges competing identity candidates, AD-7).
        asset_art = {"ambiguous_references": [{
            "reference": "sql/ambiguous.sql", "ref_type": "LITERAL",
            "test": "mod-a/src/test/java/com/x/T.java", "module_id": "mod-a",
            "status": "AMBIGUOUS", "candidates": ["sql/a.sql", "sql/b.sql"]}]}
        ares = normalize_artifact("asset", asset_art, project_id=PID, project_root=ROOT,
                                  scan_id="scan-1", source_commit="c1")
        amb = [cf for cf in ares.findings if cf.finding_kind == "ASSET_AMBIGUOUS_REFERENCE"]
        self.assertTrue(amb)
        self.assertIsNone(amb[0].finding_id)
        self.assertEqual(amb[0].identity_quality, "AMBIGUOUS")
        res = B.compare(make_snapshot([]), tuple(amb), freshness=self.fr)
        self.assertTrue(all(t.transition == B.TRANSITION_UNKNOWN for t in res.finding_transition))
        self.assertEqual(res.counts.get(B.TRANSITION_NEW, 0), 0)

    def test_moved_candidate_only(self):
        f_before = one_finding(file="mod-a/src/A.java")
        f_after = one_finding(file="mod-a/src/Renamed.java")
        self.assertNotEqual(f_before.finding_id, f_after.finding_id)
        self.assertEqual(f_before.relocation_fingerprint, f_after.relocation_fingerprint)
        snap = make_snapshot([f_before])
        res = B.compare(snap, (f_after,), freshness=self.fr)
        self.assertTrue(len(res.moved_candidates) >= 1)
        cand = res.moved_candidates[0]
        self.assertEqual(cand.get("status"), "CANDIDATE_UNCONFIRMED")
        # the new id is NEW (never auto-merged into the old id)
        self.assertEqual(transitions_by_id(res)[f_after.finding_id].transition, B.TRANSITION_NEW)

    def test_new_checker_first_onboarding_no_false_resolved(self):
        # baseline only knows arch; current adds a mapper finding (new checker scope)
        f_arch = one_finding()
        snap = make_snapshot([f_arch], checkers=("arch",))
        mapper_art = {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
                      "coverage_complete": True,
                      "findings": [{"rule_id": "MAP-001", "sql_id": "com.x.M.sel", "table": "t_user",
                                    "operation": "READ", "file": "mod-a/src/M.xml", "line": 3,
                                    "classification": "VIOLATION", "evidence": "select * from t_user"}]}
        mres = normalize_artifact("mapper", mapper_art, project_id=PID, project_root=ROOT,
                                  scan_id="scan-1", source_commit="c1")
        current = (f_arch,) + mres.findings
        res = B.compare(snap, current, freshness=self.fr)
        # arch finding still EXISTING; mapper findings NEW; nothing falsely RESOLVED
        self.assertEqual(res.counts.get(B.TRANSITION_RESOLVED, 0), 0)
        self.assertEqual(transitions_by_id(res)[f_arch.finding_id].transition, B.TRANSITION_EXISTING)


# ---------------------------------------------------------------------------
# 6. Itemized RESOLVED guards (task §8 — highest-priority invariant)
# ---------------------------------------------------------------------------
class ResolvedGuardTests(unittest.TestCase):
    """Each test violates exactly one guard and proves RESOLVED is withheld."""
    def setUp(self):
        self.f = one_finding()
        self.snap = make_snapshot([self.f])

    def _baseline_only_transition(self, freshness, config=None, snap=None):
        res = B.compare(snap or self.snap, (), freshness=freshness, config=config)
        return transitions_by_id(res)[self.f.finding_id], res

    def test_happy_path_all_guards_hold_resolved(self):
        t, _ = self._baseline_only_transition(complete_freshness())
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_guard1_2_execution_not_complete_success(self):
        fr = with_checker(complete_freshness(), "arch", execution_status="FAILED",
                          reasons=("EXECUTION_NOT_COMPLETE:FAILED",), complete=False)
        t, res = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("EXECUTION_NOT_COMPLETE:FAILED", t.reason)

    def test_guard3_coverage_incomplete(self):
        fr = with_checker(complete_freshness(), "arch",
                          reasons=("COVERAGE_INCOMPLETE",), complete=False)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("COVERAGE_INCOMPLETE", t.reason)

    def test_guard4_module_not_scanned(self):
        fr = complete_freshness(modules=())   # mod-a not covered
        t, res = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("MODULE_NOT_SCANNED", t.reason)
        self.assertTrue(res.unresolved_scope)

    def test_guard5_profile_not_covered(self):
        fr = complete_freshness(profiles=())   # java-spring not covered
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("PROFILE_NOT_COVERED", t.reason)

    def test_guard6_manifest_inconsistent(self):
        fr = complete_freshness()
        fr = dataclasses.replace(fr, provenance_complete=False)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("SCAN_MANIFEST_INCONSISTENT", t.reason)

    def test_guard7_artifact_digest_unverified(self):
        fr = with_checker(complete_freshness(), "arch",
                          reasons=("ARTIFACT_DIGEST_UNVERIFIED",), complete=False)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("ARTIFACT_DIGEST_UNVERIFIED", t.reason)

    def test_guard8_identity_not_reliable_unknown(self):
        # baseline finding with UNKNOWN quality / no stable id => UNKNOWN, never RESOLVED
        findings, _ = norm_arch([arch_raw(file=None, target_class=None, target=None)])
        snap = make_snapshot([findings[0]])
        res = B.compare(snap, (), freshness=complete_freshness())
        t = res.finding_transition[0]
        self.assertEqual(t.transition, B.TRANSITION_UNKNOWN)
        self.assertIn("IDENTITY_NOT_RELIABLE", t.reason)

    def test_negative_blocked_status(self):
        fr = with_checker(complete_freshness(exec_status="BLOCKED"), "arch",
                          reasons=("EXECUTION_NOT_COMPLETE:BLOCKED",), complete=False)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_negative_skipped_status(self):
        fr = with_checker(complete_freshness(exec_status="SKIPPED"), "arch",
                          reasons=("EXECUTION_NOT_COMPLETE:SKIPPED",), complete=False)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_negative_checker_missing(self):
        fr = with_checker(complete_freshness(), "arch",
                          reasons=("CHECKER_MISSING",), complete=False)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("CHECKER_MISSING", t.reason)

    def test_negative_new_checker_first_onboarding(self):
        # baseline scan_provenance has no record of the arch checker => guard fails
        snap = make_snapshot([self.f], checkers=())
        t, _ = self._baseline_only_transition(complete_freshness(), snap=snap)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("NEW_CHECKER_FIRST_ONBOARDING", t.reason)

    def test_negative_baseline_coverage_unknown(self):
        snap = make_snapshot([self.f], modules=())   # baseline module_coverage empty
        t, _ = self._baseline_only_transition(complete_freshness(), snap=snap)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("BASELINE_COVERAGE_UNKNOWN", t.reason)

    def test_negative_config_scope_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(write_config(tmp, modules=("mod-a", "mod-b"))).config
            t, _ = self._baseline_only_transition(complete_freshness(modules=("mod-a", "mod-b")), config=cfg)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)
        self.assertIn("SCAN_SCOPE_CHANGED", t.reason)

    def test_negative_stale_scan_not_comparable(self):
        fr = dataclasses.replace(complete_freshness(), status=B.SCAN_NOT_COMPARABLE)
        t, _ = self._baseline_only_transition(fr)
        self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)


# ---------------------------------------------------------------------------
# 7. CLI & legacy-interface compatibility (task §10)
# ---------------------------------------------------------------------------
class CliCompatTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-p2e2-cli-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_init_approval_required_no_write(self):
        proc = run_cli("init", cwd=self.tmp)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("APPROVAL_REQUIRED", proc.stdout)
        self.assertIn("NOT_IMPLEMENTED", proc.stdout)
        self.assertFalse((Path(self.tmp) / ".aegis" / "assessments" / "architecture" / "baseline.yaml").exists())

    def test_compare_no_config_not_comparable(self):
        proc = run_cli("compare", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(cli_json(proc.stdout)["reason"], "NO_PROJECT_CONFIG")

    def test_compare_missing_baseline_not_pass(self):
        write_config(self.tmp)   # default baseline.yaml absent
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(cli_json(proc.stdout)["status"], B.LOAD_MISSING)

    def test_compare_legacy_baseline_not_pass(self):
        write_config(self.tmp)
        (Path(self.tmp) / "baseline.yaml").write_text(
            yaml.safe_dump({"version": "0.3.0-draft", "git_head": "abc"}), encoding="utf-8")
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        out = cli_json(proc.stdout)
        self.assertEqual(out["status"], B.LOAD_LEGACY)
        self.assertTrue(out["legacy"])

    def test_compare_no_manifest_incomplete_provenance(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([one_finding()]))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(cli_json(proc.stdout)["reason"], "NO_SCAN_MANIFEST")

    def test_compare_complete_existing_exit_zero(self):
        f = one_finding()
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([f]))
        write_manifest(self.tmp, full_artifacts([arch_raw()]))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = cli_json(proc.stdout)
        self.assertEqual(out["status"], "OK")
        self.assertEqual(out["comparison"]["counts"].get("EXISTING"), 1)
        self.assertNotIn("NEW_BROKEN_REFERENCE", proc.stdout)

    def test_compare_new_emits_legacy_review_token(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([]))   # empty baseline
        write_manifest(self.tmp, full_artifacts([arch_raw()]))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("NEW_BROKEN_REFERENCE", proc.stdout)   # gate-check REVIEW compat
        self.assertEqual(cli_json(proc.stdout)["comparison"]["counts"].get("NEW"), 1)

    def test_compare_untrusted_scan_not_pass(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([one_finding()]))
        arts = full_artifacts([arch_raw()])
        mp = write_manifest(self.tmp, arts)
        # tamper a digest in the manifest => stale artifact => NOT_COMPARABLE
        raw = yaml.safe_load(mp.read_text())
        raw["artifact_digests"]["arch"] = "aart1:" + "0" * 64
        mp.write_text(yaml.safe_dump(raw, sort_keys=False))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(cli_json(proc.stdout)["status"], B.SCAN_NOT_COMPARABLE)

    def test_legacy_eight_scenario_test_still_passes(self):
        proc = run_cli("test", cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("8/8 PASS", proc.stdout)

    def test_legacy_anchors_importable(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("baseline_check_legacy", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for name in ("ROOT", "BASELINE_DIR", "BASELINE_FILE", "normalize_arch_findings",
                     "arch_edge_id", "hash_file", "diff_references", "build_baseline_snapshot"):
            self.assertTrue(hasattr(mod, name), name)


# ---------------------------------------------------------------------------
# 8. Batch A / BL-01 — Normalizer completeness (non-stable findings not dropped)
# ---------------------------------------------------------------------------
from core.finding.model import (  # noqa: E402
    NormalizationResult, UnknownRecord, CollisionRecord, NormalizationError,
    FindingProvenance, PROVENANCE_COMPLETE, PROVENANCE_INCOMPLETE,
    NORM_OK, NORM_UNKNOWN, NORM_COLLISION, NORM_ERROR,
)


def make_nr(checker="arch", status=NORM_OK, unknowns=(), collisions=(), errors=(),
            prov_status=PROVENANCE_COMPLETE):
    """Build a NormalizationResult with a controlled completeness outcome (BL-01)."""
    prov = FindingProvenance(
        project_id=PID, scan_id="scan-1", source_commit="c1", checker_version="1.0",
        artifact_digest="aart1:" + "0" * 64, artifact_timestamp=None,
        execution_status="COMPLETED_WITH_FINDINGS", coverage_complete=True,
        provenance_status=prov_status, normalization_status=status)
    return NormalizationResult(
        checker_id=checker, project_id=PID, findings=(), collisions=tuple(collisions),
        unknowns=tuple(unknowns), errors=tuple(errors), provenance=prov,
        normalization_status=status)


def _unknown_rec(checker="arch"):
    return UnknownRecord(checker_id=checker, project_id=PID, reason="unrecognized",
                         source_code=None, raw={"x": 1})


def _collision_rec(checker="arch"):
    return CollisionRecord(logical_key={"k": 1}, finding_id_attempted=None,
                           collision_type="SEMANTIC_ANCHOR_COLLISION", members=(),
                           checker_id=checker, project_id=PID)


def _error_rec(checker="arch"):
    return NormalizationError(checker_id=checker, code="MALFORMED_ARTIFACT", detail="bad")


class NormalizerCompletenessTests(unittest.TestCase):
    """BL-01: UNKNOWN/ERROR/COLLISION/INCOMPLETE-provenance current findings are
    never silently dropped, and an incomplete checker cannot drive RESOLVED."""

    def setUp(self):
        self.f = one_finding()
        self.snap = make_snapshot([self.f])

    def _baseline_only(self, current_normalization, current=()):
        res = B.compare(self.snap, current, freshness=complete_freshness(),
                        current_normalization=current_normalization)
        return transitions_by_id(res)[self.f.finding_id], res

    def test_incomplete_provenance_blocks_resolved(self):
        art = {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
               "coverage_complete": True, "findings": [arch_raw(file="mod-a/src/Other.java")]}
        nr = normalize_artifact("arch", art, project_id=PID, project_root=ROOT)  # no scan_id/commit
        self.assertFalse(nr.is_complete)            # provenance INCOMPLETE
        t, _ = self._baseline_only({"arch": nr})
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_NORMALIZATION_INCOMPLETE", t.reason)

    def test_unknown_normalization_blocks_resolved(self):
        nr = make_nr("arch", NORM_UNKNOWN, unknowns=[_unknown_rec()])
        self.assertFalse(nr.is_complete)
        t, _ = self._baseline_only({"arch": nr})
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_NORMALIZATION_INCOMPLETE", t.reason)

    def test_collision_normalization_blocks_resolved(self):
        nr = make_nr("arch", NORM_COLLISION, collisions=[_collision_rec()])
        t, _ = self._baseline_only({"arch": nr})
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_NORMALIZATION_INCOMPLETE", t.reason)

    def test_error_normalization_blocks_resolved(self):
        nr = make_nr("arch", NORM_ERROR, errors=[_error_rec()])
        t, _ = self._baseline_only({"arch": nr})
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_NORMALIZATION_INCOMPLETE", t.reason)

    def test_nonstable_findings_surfaced_not_dropped(self):
        nr = make_nr("arch", NORM_UNKNOWN, unknowns=[_unknown_rec()],
                     collisions=[_collision_rec()], errors=[_error_rec()])
        _, res = self._baseline_only({"arch": nr})
        # the three non-stable records appear as explicit UNKNOWN transitions
        nonstable = [t for t in res.finding_transition
                     if t.finding_id is None and "not silently dropped" in t.reason]
        self.assertEqual(len(nonstable), 3)
        self.assertGreaterEqual(res.counts.get(B.TRANSITION_UNKNOWN, 0), 3)
        self.assertTrue(any("non-stable" in w for w in res.comparison_warnings))

    def test_complete_normalization_still_resolved(self):
        art = {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
               "coverage_complete": True, "scan_id": "scan-1", "source_commit": "c1",
               "findings": [arch_raw(file="mod-a/src/Other.java")]}
        nr = normalize_artifact("arch", art, project_id=PID, project_root=ROOT,
                                scan_id="scan-1", source_commit="c1")
        self.assertTrue(nr.is_complete)
        t, _ = self._baseline_only({"arch": nr})
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)   # complete => not over-blocked

    def test_per_checker_isolation_incomplete_mapper_not_block_arch(self):
        fa = one_finding()
        mapper_art = {"version": "1.0", "execution_status": "COMPLETED_WITH_FINDINGS",
                      "coverage_complete": True,
                      "findings": [{"rule_id": "MAP-001", "sql_id": "com.x.M.sel", "table": "t_user",
                                    "operation": "READ", "file": "mod-a/src/M.xml", "line": 3,
                                    "classification": "VIOLATION", "evidence": "select * from t_user"}]}
        fm = normalize_artifact("mapper", mapper_art, project_id=PID, project_root=ROOT,
                                scan_id="scan-1", source_commit="c1").findings[0]
        snap = make_snapshot([fa, fm], checkers=("arch", "mapper"))
        cn = {"arch": make_nr("arch", NORM_OK),
              "mapper": make_nr("mapper", NORM_UNKNOWN, unknowns=[_unknown_rec("mapper")])}
        res = B.compare(snap, (), freshness=complete_freshness(), current_normalization=cn)
        by_id = transitions_by_id(res)
        self.assertEqual(by_id[fa.finding_id].transition, B.TRANSITION_RESOLVED)
        self.assertEqual(by_id[fm.finding_id].transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_NORMALIZATION_INCOMPLETE", by_id[fm.finding_id].reason)


# ---------------------------------------------------------------------------
# 9. Batch A / BL-02 — RESOLVED guards verify historical AND current side
# ---------------------------------------------------------------------------
class ResolvedGuardHistoryTests(unittest.TestCase):
    """BL-02: the Core (not just the CLI) verifies both the historical baseline and
    the current scan for execution status / version / module / profile coverage /
    config_digest / ruleset_digest / artifact_digest / identity quality. Any
    mismatch or unverifiable continuity => NOT_COMPARABLE, never RESOLVED."""

    def setUp(self):
        self.f = one_finding()

    def _snap(self, *, config_digest=None, ruleset_digest=None, artifact_digests=None,
              checker_versions=None, checker_execution_status=None, modules=("mod-a",),
              profiles=("java-spring",), hist_profiles=None):
        snap = make_snapshot([self.f], modules=modules, profiles=profiles)
        md = snap.metadata
        prov = snap.scan_provenance
        md = dataclasses.replace(md, config_digest=config_digest, ruleset_digest=ruleset_digest)
        over = {}
        if artifact_digests is not None:
            over["artifact_digests"] = artifact_digests
        if checker_versions is not None:
            over["checker_versions"] = checker_versions
        if checker_execution_status is not None:
            over["checker_execution_status"] = checker_execution_status
        if hist_profiles is not None:
            over["profiles"] = tuple(hist_profiles)
        if over:
            prov = dataclasses.replace(prov, **over)
        return B.finalize_snapshot(dataclasses.replace(snap, metadata=md, scan_provenance=prov))

    def _t(self, snap, fr=None, **kw):
        fr = fr if fr is not None else complete_freshness()
        res = B.compare(snap, (), freshness=fr, **kw)
        return transitions_by_id(res)[self.f.finding_id]

    def test_historical_execution_not_complete_blocks(self):
        t = self._t(self._snap(checker_execution_status={"arch": "FAILED"}))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_EXECUTION_NOT_COMPLETE:FAILED", t.reason)

    def test_historical_version_unknown_blocks(self):
        t = self._t(self._snap(checker_versions={}))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_CHECKER_VERSION_UNKNOWN", t.reason)

    def test_checker_version_changed_blocks(self):
        fr = with_checker(complete_freshness(), "arch", checker_version="2.0")
        t = self._t(self._snap(checker_versions={"arch": "1.0"}), fr)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CHECKER_VERSION_CHANGED", t.reason)

    def test_historical_module_not_covered_blocks(self):
        t = self._t(self._snap(modules=("mod-b",)))   # finding module is mod-a
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_MODULE_NOT_COVERED", t.reason)

    def test_historical_profile_not_covered_blocks(self):
        t = self._t(self._snap(hist_profiles=("other-profile",)))  # finding profile java-spring
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_PROFILE_NOT_COVERED", t.reason)

    def test_config_digest_changed_blocks(self):
        t = self._t(self._snap(config_digest="cfg-A"), current_config_digest="cfg-B")
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CONFIG_DIGEST_CHANGED", t.reason)

    def test_config_digest_unverified_blocks(self):
        t = self._t(self._snap(config_digest="cfg-A"), current_config_digest=None)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CONFIG_DIGEST_UNVERIFIED", t.reason)

    def test_config_digest_match_resolved(self):
        t = self._t(self._snap(config_digest="cfg-A"), current_config_digest="cfg-A")
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_ruleset_digest_changed_blocks(self):
        t = self._t(self._snap(ruleset_digest="rs-A"), current_ruleset_digest="rs-B")
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("RULESET_DIGEST_CHANGED", t.reason)

    def test_artifact_digest_changed_blocks(self):
        t = self._t(self._snap(artifact_digests={"arch": "aart1:" + "a" * 64}),
                    current_artifact_digests={"arch": "aart1:" + "b" * 64})
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("ARTIFACT_DIGEST_CHANGED", t.reason)

    def test_artifact_digest_unverified_blocks(self):
        t = self._t(self._snap(artifact_digests={"arch": "aart1:" + "a" * 64}),
                    current_artifact_digests=None)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_ARTIFACT_DIGEST_UNVERIFIED", t.reason)

    def test_artifact_digest_match_resolved(self):
        d = {"arch": "aart1:" + "a" * 64}
        t = self._t(self._snap(artifact_digests=d), current_artifact_digests=d)
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_no_digests_recorded_still_resolved_backward_compat(self):
        # make_snapshot records config/ruleset=None, artifact_digests={} => nothing to
        # verify => RESOLVED preserved (the 80 prior tests rely on this).
        t = self._t(make_snapshot([self.f]))
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)


# ---------------------------------------------------------------------------
# 10. Batch A / BL-03 — content_digest must exist, be well-formed, and match
# ---------------------------------------------------------------------------
class BaselineDigestIntegrityTests(unittest.TestCase):
    """BL-03: missing / malformed / mismatched content_digest each return a DISTINCT
    structured error; a corrupt baseline is never auto-repaired or overwritten."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-bl03-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.snap = make_snapshot([one_finding()])
        self.valid_yaml = B.snapshot_to_yaml(self.snap)

    def _load(self, text):
        p = Path(self.tmp) / "b.yaml"
        p.write_text(text, encoding="utf-8")
        return B.load_baseline(p, expected_project_id=PID, project_root=self.tmp), p

    def _mutated(self, fn):
        raw = yaml.safe_load(self.valid_yaml)
        fn(raw)
        return yaml.safe_dump(raw, sort_keys=False)

    def test_missing_digest_rejected(self):
        res, _ = self._load(self._mutated(lambda r: r.pop("content_digest")))
        self.assertEqual(res.status, B.LOAD_DIGEST_MISSING)
        self.assertFalse(res.ok)
        self.assertIsNone(res.snapshot)
        self.assertIn("DIGEST_MISSING", {i.code for i in res.issues})

    def test_empty_string_digest_rejected_as_missing(self):
        res, _ = self._load(self._mutated(lambda r: r.update(content_digest="")))
        self.assertEqual(res.status, B.LOAD_DIGEST_MISSING)

    def test_malformed_digest_rejected(self):
        res, _ = self._load(self._mutated(lambda r: r.update(content_digest="xyz")))
        self.assertEqual(res.status, B.LOAD_DIGEST_MALFORMED)
        self.assertIn("DIGEST_MALFORMED", {i.code for i in res.issues})

    def test_uppercase_digest_malformed(self):
        res, _ = self._load(self._mutated(lambda r: r.update(content_digest="A" * 64)))
        self.assertEqual(res.status, B.LOAD_DIGEST_MALFORMED)

    def test_short_digest_malformed(self):
        res, _ = self._load(self._mutated(lambda r: r.update(content_digest="a" * 63)))
        self.assertEqual(res.status, B.LOAD_DIGEST_MALFORMED)

    def test_non_string_digest_malformed(self):
        res, _ = self._load(self._mutated(lambda r: r.update(content_digest=12345)))
        self.assertEqual(res.status, B.LOAD_DIGEST_MALFORMED)

    def test_wellformed_but_wrong_digest_is_mismatch_not_malformed(self):
        res, _ = self._load(self._mutated(lambda r: r.update(content_digest="0" * 64)))
        self.assertEqual(res.status, B.LOAD_DIGEST_MISMATCH)
        self.assertIn("DIGEST_MISMATCH", {i.code for i in res.issues})

    def test_valid_digest_ok(self):
        res, _ = self._load(self.valid_yaml)
        self.assertEqual(res.status, B.LOAD_OK)
        self.assertEqual(res.snapshot.content_digest, self.snap.content_digest)

    def test_mismatch_not_auto_repaired_or_overwritten(self):
        text = self._mutated(lambda r: r.update(content_digest="0" * 64))
        res, p = self._load(text)
        self.assertEqual(res.status, B.LOAD_DIGEST_MISMATCH)
        self.assertIsNone(res.snapshot)
        self.assertEqual(p.read_text(encoding="utf-8"), text)   # file untouched

    def test_missing_digest_not_auto_filled(self):
        text = self._mutated(lambda r: r.pop("content_digest"))
        res, p = self._load(text)
        self.assertEqual(res.status, B.LOAD_DIGEST_MISSING)
        self.assertIsNone(res.snapshot)
        self.assertEqual(p.read_text(encoding="utf-8"), text)   # not rewritten with a digest


# ---------------------------------------------------------------------------
# 11. Batch A / BL-04 — ScanManifest security + per-artifact failure isolation
# ---------------------------------------------------------------------------
class ScanManifestSecurityTests(unittest.TestCase):
    """BL-04: safe YAML (recursive alias / duplicate key / python tag), manifest
    structure validation, artifact path containment, external-symlink rejection,
    JSON root mapping, structured exceptions, and single-artifact failure isolation."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-bl04-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.arch_art = norm_arch([arch_raw()])[1]

    def _base(self):
        return {"format": "aegis-scan-manifest", "schema_version": 1, "project_id": PID,
                "scan_id": "scan-1", "source_commit": "c1", "working_tree_fingerprint": "wt1",
                "coverage_complete": True, "profiles": ["java-spring"], "module_coverage": ["mod-a"],
                "required_checkers": list(ALL_CHECKERS),
                "checker_versions": {c: "1.0" for c in ALL_CHECKERS},
                "checker_execution_status": {c: "COMPLETED_WITH_FINDINGS" for c in ALL_CHECKERS},
                "artifact_digests": {}, "artifacts": {}}

    def _write(self, manifest):
        mp = Path(self.tmp) / "manifest.yaml"
        mp.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
        return mp

    def _write_text(self, text):
        mp = Path(self.tmp) / "manifest.yaml"
        mp.write_text(text, encoding="utf-8")
        return mp

    def _artifact(self, name, content):
        adir = Path(self.tmp) / "artifacts"
        adir.mkdir(parents=True, exist_ok=True)
        fp = adir / name
        fp.write_text(content, encoding="utf-8")
        return fp

    def _codes(self, issues):
        return {i.code for i in issues}

    def test_recursive_alias_rejected(self):
        bundle, issues = B.load_scan_bundle(self._write_text("a: &a\n  b: *a\n"))
        self.assertIsNone(bundle)
        self.assertIn("RECURSIVE_YAML_ALIAS", self._codes(issues))

    def test_duplicate_key_rejected(self):
        m = self._base()
        text = yaml.safe_dump(m, sort_keys=False) + "\nproject_id: other\n"
        bundle, issues = B.load_scan_bundle(self._write_text(text))
        self.assertIsNone(bundle)
        self.assertIn("DUPLICATE_YAML_KEY", self._codes(issues))

    def test_python_tag_rejected(self):
        bundle, issues = B.load_scan_bundle(
            self._write_text("!!python/object/apply:os.system ['echo x']"))
        self.assertIsNone(bundle)
        self.assertIn("PYTHON_TAG_REJECTED", self._codes(issues))

    def test_manifest_root_not_mapping(self):
        bundle, issues = B.load_scan_bundle(self._write_text("- a\n- b\n"))
        self.assertIsNone(bundle)
        self.assertIn("NOT_A_MAPPING", self._codes(issues))

    def test_manifest_artifacts_not_mapping(self):
        m = self._base(); m["artifacts"] = [1, 2]
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertIsNone(bundle)
        self.assertIn("TYPE_MISMATCH", self._codes(issues))

    def test_manifest_artifact_path_not_string(self):
        m = self._base(); m["artifacts"] = {"arch": 123}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertIsNone(bundle)
        self.assertIn("TYPE_MISMATCH", self._codes(issues))

    def test_manifest_checker_versions_not_mapping(self):
        m = self._base(); m["checker_versions"] = "1.0"
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertIsNone(bundle)
        self.assertIn("TYPE_MISMATCH", self._codes(issues))

    def test_absolute_artifact_path_rejected(self):
        m = self._base(); m["artifacts"] = {"arch": "/etc/passwd"}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertIsNotNone(bundle)            # global manifest still trusted
        self.assertNotIn("arch", bundle.artifacts)
        self.assertIn("ARTIFACT_PATH_ESCAPE", self._codes(issues))

    def test_parent_escape_artifact_path_rejected(self):
        m = self._base(); m["artifacts"] = {"arch": "../evil.json"}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertNotIn("arch", bundle.artifacts)
        self.assertIn("ARTIFACT_PATH_ESCAPE", self._codes(issues))

    def test_drive_relative_path_rejected(self):
        m = self._base(); m["artifacts"] = {"arch": "C:foo.json"}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertNotIn("arch", bundle.artifacts)
        self.assertIn("ARTIFACT_PATH_ESCAPE", self._codes(issues))

    def test_external_symlink_rejected(self):
        with tempfile.TemporaryDirectory(prefix="aegis-bl04-out-") as outside:
            target = Path(outside) / "secret.json"
            target.write_text(json.dumps(self.arch_art), encoding="utf-8")
            adir = Path(self.tmp) / "artifacts"; adir.mkdir(parents=True, exist_ok=True)
            link = adir / "evil.json"
            link.symlink_to(target)
            m = self._base(); m["artifacts"] = {"arch": "artifacts/evil.json"}
            bundle, issues = B.load_scan_bundle(self._write(m))
            self.assertNotIn("arch", bundle.artifacts)
            self.assertIn("ARTIFACT_EXTERNAL_SYMLINK", self._codes(issues))

    def test_json_root_not_mapping(self):
        self._artifact("arch.json", "[1, 2, 3]")
        m = self._base(); m["artifacts"] = {"arch": "artifacts/arch.json"}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertNotIn("arch", bundle.artifacts)
        self.assertIn("ARTIFACT_ROOT_NOT_MAPPING", self._codes(issues))

    def test_json_parse_error_structured(self):
        self._artifact("arch.json", "{bad json")
        m = self._base(); m["artifacts"] = {"arch": "artifacts/arch.json"}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertNotIn("arch", bundle.artifacts)
        self.assertIn("ARTIFACT_PARSE_ERROR", self._codes(issues))

    def test_single_artifact_failure_isolated(self):
        self._artifact("arch.json", json.dumps(self.arch_art))
        self._artifact("mapper.json", "{bad json")           # only mapper fails
        self._artifact("health.json", json.dumps({"version": "1.0", "findings": []}))
        m = self._base()
        m["artifacts"] = {"arch": "artifacts/arch.json", "mapper": "artifacts/mapper.json",
                          "health": "artifacts/health.json"}
        bundle, issues = B.load_scan_bundle(self._write(m))
        self.assertIsNotNone(bundle)
        self.assertIn("arch", bundle.artifacts)              # valid artifacts kept
        self.assertIn("health", bundle.artifacts)
        self.assertNotIn("mapper", bundle.artifacts)         # failed one excluded
        self.assertEqual(self._codes(issues), {"ARTIFACT_PARSE_ERROR"})
        self.assertTrue(all(i.field == "artifacts.mapper" for i in issues))

    def test_valid_manifest_loads_all_artifacts(self):
        arts = {c: norm_arch([arch_raw()])[1] for c in ALL_CHECKERS}
        mp = write_manifest(self.tmp, arts)
        bundle, issues = B.load_scan_bundle(mp)
        self.assertIsNotNone(bundle)
        self.assertEqual(issues, ())
        self.assertEqual(set(bundle.artifacts), set(ALL_CHECKERS))


# ---------------------------------------------------------------------------
# 12. Batch A / BL-05 — checker-level independent completeness (Core)
# ---------------------------------------------------------------------------
class PartialCheckerComparisonTests(unittest.TestCase):
    """BL-05: complete checkers compare (RESOLVED) while a BLOCKED/missing checker's
    historical findings stay NOT_COMPARABLE; overall INCOMPLETE. A globally untrusted
    manifest (NOT_COMPARABLE / provenance incomplete) withholds ALL RESOLVED."""

    def _mixed_baseline(self):
        base = make_snapshot([one_finding()], checkers=ALL_CHECKERS)
        sf_arch = base.findings[0]
        extra = tuple(dataclasses.replace(sf_arch, checker_id=c, finding_id="afid1:" + h * 64)
                      for c, h in (("mapper", "b"), ("health", "c"), ("asset", "d")))
        return B.finalize_snapshot(dataclasses.replace(base, findings=(sf_arch,) + extra))

    def _blocked_mapper_freshness(self):
        fr = with_checker(complete_freshness(), "mapper", execution_status="BLOCKED",
                          reasons=("EXECUTION_NOT_COMPLETE:BLOCKED",), complete=False)
        return dataclasses.replace(fr, status=B.SCAN_INCOMPLETE)

    def test_complete_checkers_resolved_blocked_mapper_not_comparable(self):
        res = B.compare(self._mixed_baseline(), (), freshness=self._blocked_mapper_freshness())
        by_checker = {t.checker_id: t for t in res.finding_transition if t.finding_id}
        self.assertEqual(res.scan_state, B.SCAN_INCOMPLETE)
        for c in ("arch", "health", "asset"):
            self.assertEqual(by_checker[c].transition, B.TRANSITION_RESOLVED, c)
        self.assertEqual(by_checker["mapper"].transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("EXECUTION_NOT_COMPLETE:BLOCKED", by_checker["mapper"].reason)
        self.assertEqual(res.counts.get(B.TRANSITION_RESOLVED), 3)
        self.assertEqual(res.counts.get(B.TRANSITION_NOT_COMPARABLE), 1)
        self.assertTrue(any(u.checker_id == "mapper" for u in res.unresolved_scope))
        self.assertFalse(any(u.checker_id in ("arch", "health", "asset") for u in res.unresolved_scope))

    def test_missing_checker_not_comparable_others_resolved(self):
        fr = with_checker(complete_freshness(), "mapper", reasons=("CHECKER_MISSING",),
                          complete=False, execution_status=None)
        fr = dataclasses.replace(fr, status=B.SCAN_INCOMPLETE)
        res = B.compare(self._mixed_baseline(), (), freshness=fr)
        by_checker = {t.checker_id: t for t in res.finding_transition if t.finding_id}
        self.assertEqual(by_checker["mapper"].transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CHECKER_MISSING", by_checker["mapper"].reason)
        self.assertEqual(by_checker["arch"].transition, B.TRANSITION_RESOLVED)

    def test_global_not_comparable_withholds_all_resolved(self):
        fr = dataclasses.replace(complete_freshness(), status=B.SCAN_NOT_COMPARABLE)
        res = B.compare(self._mixed_baseline(), (), freshness=fr)
        self.assertEqual(res.scan_state, B.SCAN_NOT_COMPARABLE)
        self.assertEqual(res.counts.get(B.TRANSITION_RESOLVED, 0), 0)
        for t in res.finding_transition:
            if t.finding_id:
                self.assertNotEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_provenance_incomplete_withholds_all_resolved(self):
        fr = dataclasses.replace(complete_freshness(), provenance_complete=False,
                                 status=B.SCAN_INCOMPLETE)
        res = B.compare(self._mixed_baseline(), (), freshness=fr)
        self.assertEqual(res.counts.get(B.TRANSITION_RESOLVED, 0), 0)


# ---------------------------------------------------------------------------
# 13. Batch A / BL-05 — partial checker comparison via the real CLI subprocess
# ---------------------------------------------------------------------------
class PartialCheckerCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-bl05-cli-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def _mixed_baseline(self):
        # AD-10: the CLI now computes current config/ruleset digests locally, so a
        # baseline expected to RESOLVE must carry COMPLETE provenance (AD-09):
        # matching config/ruleset digests + per-checker artifact digests. Only the
        # fixture gains complete provenance; every assertion below is unchanged.
        cfg = load_config(Path(self.tmp) / ".aegis" / "aegis-project.yaml").config
        assert cfg is not None
        arts = full_artifacts([])
        adigests = {c: _artifact_digest(arts[c]) for c in ALL_CHECKERS}
        base = make_snapshot([one_finding()], checkers=ALL_CHECKERS)
        sf_arch = base.findings[0]
        extra = tuple(dataclasses.replace(sf_arch, checker_id=c, finding_id="afid1:" + h * 64)
                      for c, h in (("mapper", "b"), ("health", "c"), ("asset", "d")))
        md = dataclasses.replace(
            base.metadata, config_digest=B.compute_config_digest(cfg),
            ruleset_digest=B.compute_ruleset_digest(
                cfg.governance.applicable_profiles, aegis_dir=_AEGIS_DIR))
        prov = dataclasses.replace(base.scan_provenance, artifact_digests=adigests)
        return B.finalize_snapshot(dataclasses.replace(
            base, findings=(sf_arch,) + extra, metadata=md, scan_provenance=prov))

    def _blocked_mapper_manifest(self):
        mp = write_manifest(self.tmp, full_artifacts([]))
        raw = yaml.safe_load(mp.read_text())
        raw["checker_execution_status"]["mapper"] = "BLOCKED"
        mp.write_text(yaml.safe_dump(raw, sort_keys=False))
        return mp

    def test_partial_comparison_exit2_incomplete_with_per_checker_result(self):
        write_config(self.tmp)
        write_baseline(self.tmp, self._mixed_baseline())
        self._blocked_mapper_manifest()
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        out = cli_json(proc.stdout)
        self.assertEqual(out["status"], B.SCAN_INCOMPLETE)
        self.assertEqual(out["reason"], "CHECKER_INCOMPLETE")
        self.assertIn("comparison", out)
        comp = out["comparison"]
        self.assertEqual(comp["scan_state"], B.SCAN_INCOMPLETE)
        by_checker = {t["checker_id"]: t for t in comp["finding_transition"] if t["finding_id"]}
        for c in ("arch", "health", "asset"):
            self.assertEqual(by_checker[c]["transition"], B.TRANSITION_RESOLVED, c)
        self.assertEqual(by_checker["mapper"]["transition"], B.TRANSITION_NOT_COMPARABLE)
        self.assertFalse(out["freshness"]["checker_completeness"]["mapper"]["complete"])
        self.assertTrue(out["freshness"]["checker_completeness"]["arch"]["complete"])

    def test_global_untrusted_manifest_no_comparison(self):
        write_config(self.tmp)
        write_baseline(self.tmp, self._mixed_baseline())
        mp = write_manifest(self.tmp, full_artifacts([]))
        raw = yaml.safe_load(mp.read_text())
        raw["artifact_digests"]["arch"] = "aart1:" + "0" * 64   # stale => NOT_COMPARABLE
        mp.write_text(yaml.safe_dump(raw, sort_keys=False))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        out = cli_json(proc.stdout)
        self.assertEqual(out["status"], B.SCAN_NOT_COMPARABLE)
        self.assertEqual(out["reason"], "MANIFEST_UNTRUSTED")
        self.assertNotIn("comparison", out)

    def test_untrusted_provenance_no_comparison(self):
        write_config(self.tmp)
        write_baseline(self.tmp, self._mixed_baseline())
        mp = write_manifest(self.tmp, full_artifacts([]))
        raw = yaml.safe_load(mp.read_text())
        raw["scan_id"] = None                       # provenance missing => untrusted
        mp.write_text(yaml.safe_dump(raw, sort_keys=False))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2)
        out = cli_json(proc.stdout)
        self.assertEqual(out["reason"], "PROVENANCE_UNTRUSTED")
        self.assertNotIn("comparison", out)


# ---------------------------------------------------------------------------
# 14. P2-E.2.2 — BL-06 / BL-07 / BL-08 + AD-09 historical provenance strictness
# ---------------------------------------------------------------------------
CFG_A, CFG_B = "a" * 64, "b" * 64
RS_A, RS_B = "c" * 64, "d" * 64
ART_A, ART_B = "aart1:" + "e" * 64, "aart1:" + "f" * 64


def _is_hex64(d):
    return isinstance(d, str) and len(d) == 64 and all(c in "0123456789abcdef" for c in d)


class ProvenanceStrictnessTests(unittest.TestCase):
    """BL-06 (current checker version), BL-07 (provable historical profile
    coverage), BL-08/AD-09 (digest continuity + Legacy Compatibility Path). The
    Lifecycle Core must block independently of the CLI / freshness 'complete' flag."""

    def setUp(self):
        self.f = one_finding()
        self.base = make_snapshot([self.f])

    def _snap(self, config_digest=None, ruleset_digest=None, artifact_digests=None,
              checker_versions=None, hist_profiles=None):
        snap = make_snapshot([self.f])
        md = dataclasses.replace(snap.metadata, config_digest=config_digest,
                                 ruleset_digest=ruleset_digest)
        over = {}
        if artifact_digests is not None:
            over["artifact_digests"] = artifact_digests
        if checker_versions is not None:
            over["checker_versions"] = checker_versions
        if hist_profiles is not None:
            over["profiles"] = hist_profiles
        prov = dataclasses.replace(snap.scan_provenance, **over) if over else snap.scan_provenance
        return B.finalize_snapshot(dataclasses.replace(snap, metadata=md, scan_provenance=prov))

    def _t(self, snap=None, fr=None, **kw):
        res = B.compare(snap if snap is not None else self.base, (),
                        freshness=fr if fr is not None else complete_freshness(), **kw)
        return transitions_by_id(res)[self.f.finding_id]

    # --- BL-06: current checker version must be valid (not only historical) ---
    def test_current_checker_version_missing_blocks(self):           # §7.1
        fr = complete_freshness()
        comp = {c: dict(v) for c, v in fr.checker_completeness.items()}
        del comp["arch"]["checker_version"]
        fr = dataclasses.replace(fr, checker_completeness=comp)
        t = self._t(fr=fr)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_CHECKER_VERSION_UNKNOWN", t.reason)

    def test_current_checker_version_none_blocks(self):              # §7.2
        t = self._t(fr=with_checker(complete_freshness(), "arch", checker_version=None))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_CHECKER_VERSION_UNKNOWN", t.reason)

    def test_current_checker_version_wrong_type_blocks(self):        # §7.3
        t = self._t(fr=with_checker(complete_freshness(), "arch", checker_version=123))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CHECKER_VERSION_INVALID", t.reason)

    def test_current_checker_version_blank_blocks(self):
        t = self._t(fr=with_checker(complete_freshness(), "arch", checker_version="   "))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CHECKER_VERSION_INVALID", t.reason)

    # --- BL-07: historical profile coverage must be provable ---
    def test_historical_profiles_missing_blocks(self):               # §7.4
        snap = make_snapshot([self.f])
        prov = dataclasses.replace(snap.scan_provenance, profiles=None)
        snap = B.finalize_snapshot(dataclasses.replace(snap, scan_provenance=prov))
        t = self._t(snap)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("BASELINE_PROFILE_COVERAGE_UNKNOWN", t.reason)

    def test_historical_profiles_empty_blocks(self):                 # §7.5
        t = self._t(self._snap(hist_profiles=()))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("BASELINE_PROFILE_COVERAGE_UNKNOWN", t.reason)

    def test_historical_profiles_wrong_type_blocks(self):
        t = self._t(self._snap(hist_profiles="java-spring"))         # str, not a list
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("BASELINE_PROFILE_COVERAGE_UNKNOWN", t.reason)

    def test_historical_profile_not_covered_blocks(self):            # §7.6
        t = self._t(self._snap(hist_profiles=("other-profile",)))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_PROFILE_NOT_COVERED", t.reason)

    def test_current_profile_coverage_empty_blocks(self):
        t = self._t(fr=complete_freshness(profiles=()))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("PROFILE_NOT_COVERED", t.reason)

    # --- BL-08 / AD-09: digest continuity per dimension ---
    def test_config_digest_both_absent_legacy_resolved(self):        # §7.7
        snap = self._snap(ruleset_digest=RS_A, artifact_digests={"arch": ART_A})
        t = self._t(snap, current_ruleset_digest=RS_A, current_artifact_digests={"arch": ART_A})
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_ruleset_digest_both_absent_legacy_resolved(self):       # §7.8
        snap = self._snap(config_digest=CFG_A, artifact_digests={"arch": ART_A})
        t = self._t(snap, current_config_digest=CFG_A, current_artifact_digests={"arch": ART_A})
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_artifact_digest_both_absent_legacy_resolved(self):      # §7.9
        snap = self._snap(config_digest=CFG_A, ruleset_digest=RS_A)
        t = self._t(snap, current_config_digest=CFG_A, current_ruleset_digest=RS_A)
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_all_digests_absent_legacy_compat_resolved(self):        # AD-09 test 1
        t = self._t(self._snap())                                    # nothing recorded, none current
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_legacy_compat_does_not_bypass_other_guards(self):       # AD-09: not auto-success
        # both digests absent (legacy) BUT current version invalid => still blocked
        t = self._t(self._snap(), fr=with_checker(complete_freshness(), "arch", checker_version=None))
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_CHECKER_VERSION_UNKNOWN", t.reason)

    def test_historical_digest_missing_current_present_blocks(self):  # §7.10 / AD-09 test 2
        t = self._t(self._snap(config_digest=None), current_config_digest=CFG_A)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_PROVENANCE_INCOMPLETE", t.reason)

    def test_current_digest_missing_historical_present_blocks(self):  # §7.11 / AD-09 test 3
        t = self._t(self._snap(config_digest=CFG_A), current_config_digest=None)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_PROVENANCE_INCOMPLETE", t.reason)

    def test_digest_malformed_blocks(self):                          # §7.12
        t = self._t(self._snap(config_digest=123), current_config_digest=CFG_A)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("PROVENANCE_INVALID", t.reason)

    def test_digest_blank_malformed_blocks(self):
        t = self._t(self._snap(ruleset_digest="  "), current_ruleset_digest=RS_A)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("PROVENANCE_INVALID", t.reason)

    def test_config_digest_mismatch_blocks(self):                    # §7.13 / AD-09 test 5
        t = self._t(self._snap(config_digest=CFG_A), current_config_digest=CFG_B)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CONFIG_DIGEST_CHANGED", t.reason)

    def test_ruleset_digest_mismatch_blocks(self):
        t = self._t(self._snap(ruleset_digest=RS_A), current_ruleset_digest=RS_B)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("RULESET_DIGEST_CHANGED", t.reason)

    def test_artifact_digest_mismatch_blocks(self):
        t = self._t(self._snap(artifact_digests={"arch": ART_A}),
                    current_artifact_digests={"arch": ART_B})
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("ARTIFACT_DIGEST_CHANGED", t.reason)

    def test_all_provenance_complete_resolved(self):                 # §7.14 / AD-09 test 4
        snap = self._snap(config_digest=CFG_A, ruleset_digest=RS_A, artifact_digests={"arch": ART_A})
        t = self._t(snap, current_config_digest=CFG_A, current_ruleset_digest=RS_A,
                    current_artifact_digests={"arch": ART_A})
        self.assertEqual(t.transition, B.TRANSITION_RESOLVED)

    def test_mapper_incomplete_others_resolved_with_digests(self):   # §7.15
        base = make_snapshot([one_finding()], checkers=ALL_CHECKERS)
        sf_arch = base.findings[0]
        extra = tuple(dataclasses.replace(sf_arch, checker_id=c, finding_id="afid1:" + h * 64)
                      for c, h in (("mapper", "b"), ("health", "c"), ("asset", "d")))
        md = dataclasses.replace(base.metadata, config_digest=CFG_A, ruleset_digest=RS_A)
        prov = dataclasses.replace(base.scan_provenance,
                                   artifact_digests={c: ART_A for c in ALL_CHECKERS})
        snap = B.finalize_snapshot(dataclasses.replace(
            base, findings=(sf_arch,) + extra, metadata=md, scan_provenance=prov))
        fr = with_checker(complete_freshness(), "mapper", execution_status="BLOCKED",
                          reasons=("EXECUTION_NOT_COMPLETE:BLOCKED",), complete=False)
        fr = dataclasses.replace(fr, status=B.SCAN_INCOMPLETE)
        res = B.compare(snap, (), freshness=fr, current_config_digest=CFG_A,
                        current_ruleset_digest=RS_A,
                        current_artifact_digests={c: ART_A for c in ALL_CHECKERS})
        by_checker = {t.checker_id: t for t in res.finding_transition if t.finding_id}
        for c in ("arch", "health", "asset"):
            self.assertEqual(by_checker[c].transition, B.TRANSITION_RESOLVED, c)
        self.assertEqual(by_checker["mapper"].transition, B.TRANSITION_NOT_COMPARABLE)

    def test_old_incomplete_baseline_not_auto_backfilled(self):      # §7.16
        snap = self._snap()                                          # legacy: no digests
        res = B.compare(snap, (), freshness=complete_freshness(), current_config_digest=CFG_A,
                        current_ruleset_digest=RS_A, current_artifact_digests={"arch": ART_A})
        t = transitions_by_id(res)[self.f.finding_id]
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("HISTORICAL_PROVENANCE_INCOMPLETE", t.reason)
        # the legacy baseline is NEVER auto-computed / modified
        self.assertIsNone(snap.metadata.config_digest)
        self.assertIsNone(snap.metadata.ruleset_digest)
        self.assertEqual(dict(snap.scan_provenance.artifact_digests), {})

    def test_core_api_direct_call_cannot_bypass_guard(self):         # §7.17
        # freshness claims COMPLETE, but current version is None and historical
        # config digest has no current counterpart => Core blocks on its own.
        fr = with_checker(complete_freshness(), "arch", checker_version=None)
        t = self._t(self._snap(config_digest=CFG_A), fr=fr, current_config_digest=None)
        self.assertEqual(t.transition, B.TRANSITION_NOT_COMPARABLE)
        self.assertIn("CURRENT_CHECKER_VERSION_UNKNOWN", t.reason)
        self.assertIn("CURRENT_PROVENANCE_INCOMPLETE", t.reason)


# ---------------------------------------------------------------------------
# 15. P2-E.2.2 — AD-10 deterministic local digests + AD-09 new-baseline seal
# ---------------------------------------------------------------------------
class LocalDigestTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-ad10-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def _cfg(self, **kw):
        cfg = load_config(write_config(self.tmp, **kw)).config
        assert cfg is not None
        return cfg

    def test_new_baseline_without_digests_rejected(self):            # AD-09 test 6
        snap = make_snapshot([one_finding()])
        sealed, issues = B.seal_new_baseline(snap, config_digest=None, ruleset_digest=None,
                                             artifact_digests={})
        self.assertIsNone(sealed)
        self.assertIn("NEW_BASELINE_CONFIG_DIGEST_REQUIRED", issues)
        self.assertIn("NEW_BASELINE_RULESET_DIGEST_REQUIRED", issues)
        self.assertIn("NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:arch", issues)

    def test_new_baseline_malformed_digest_rejected(self):
        snap = make_snapshot([one_finding()])
        sealed, issues = B.seal_new_baseline(snap, config_digest="cfg-A", ruleset_digest=RS_A,
                                             artifact_digests={"arch": ART_A})
        self.assertIsNone(sealed)
        self.assertIn("NEW_BASELINE_CONFIG_DIGEST_REQUIRED", issues)

    def test_new_baseline_complete_digests_sealed(self):
        snap = make_snapshot([one_finding()])
        sealed, issues = B.seal_new_baseline(snap, config_digest=CFG_A, ruleset_digest=RS_A,
                                             artifact_digests={"arch": ART_A})
        self.assertEqual(issues, ())
        self.assertIsNotNone(sealed)
        self.assertEqual(sealed.metadata.config_digest, CFG_A)
        self.assertEqual(sealed.metadata.ruleset_digest, RS_A)
        self.assertEqual(sealed.scan_provenance.artifact_digests["arch"], ART_A)

    def test_config_digest_deterministic(self):                      # AD-10 test 7
        cfg = self._cfg()
        d1 = B.compute_config_digest(cfg)
        d2 = B.compute_config_digest(self._cfg())                    # fresh load, same config
        self.assertTrue(_is_hex64(d1))
        self.assertEqual(d1, d2)

    def test_ruleset_digest_deterministic(self):                     # AD-10 test 8
        d1 = B.compute_ruleset_digest(["java-spring"], aegis_dir=_AEGIS_DIR)
        d2 = B.compute_ruleset_digest(["java-spring"], aegis_dir=_AEGIS_DIR)
        self.assertTrue(_is_hex64(d1))
        self.assertEqual(d1, d2)

    def test_config_change_changes_digest(self):                     # AD-10 test 9
        d_a = B.compute_config_digest(self._cfg(modules=("mod-a",)))
        d_b = B.compute_config_digest(self._cfg(modules=("mod-a", "mod-b")))
        d_c = B.compute_config_digest(self._cfg(profiles=("java-spring", "vue-typescript")))
        self.assertNotEqual(d_a, d_b)
        self.assertNotEqual(d_a, d_c)

    def test_ruleset_change_changes_digest(self):                    # AD-10 test 10
        with tempfile.TemporaryDirectory(prefix="aegis-ruleset-") as ad:
            ad = Path(ad)
            (ad / "governance" / "profiles" / "java-spring").mkdir(parents=True)
            (ad / "standards").mkdir()
            (ad / "policies").mkdir()
            (ad / "governance" / "registry.yaml").write_text("version: 1\n", encoding="utf-8")
            (ad / "standards" / "testing.md").write_text("# rules v1\n", encoding="utf-8")
            (ad / "policies" / "risk-tiering.yaml").write_text("tiers: []\n", encoding="utf-8")
            (ad / "governance" / "profiles" / "java-spring" / "profile.yaml").write_text(
                "stack: java\n", encoding="utf-8")
            d1 = B.compute_ruleset_digest(["java-spring"], aegis_dir=ad)
            d1_again = B.compute_ruleset_digest(["java-spring"], aegis_dir=ad)
            self.assertEqual(d1, d1_again)                           # deterministic
            (ad / "standards" / "testing.md").write_text("# rules v2 CHANGED\n", encoding="utf-8")
            d2 = B.compute_ruleset_digest(["java-spring"], aegis_dir=ad)
            self.assertNotEqual(d1, d2)                              # substantive rule change
            d3 = B.compute_ruleset_digest([], aegis_dir=ad)
            self.assertNotEqual(d1, d3)                              # profile set change

    def test_config_digest_no_absolute_paths(self):
        # AD-10: payload paths are project-relative, never machine absolute.
        payload = B.config_digest_payload(self._cfg())
        for m in payload["modules"]:
            for key in ("module_path",):
                self.assertFalse(str(m[key]).startswith("/"), m[key])
            for root in m["source_roots"]:
                self.assertFalse(root.startswith("/"), root)


# ---------------------------------------------------------------------------
# 15. P2-E.2.3 — BL-09 artifact completeness + BL-10 CLI outcome integrity
# ---------------------------------------------------------------------------
class ArtifactCompletenessCliIntegrityTests(unittest.TestCase):
    """BL-09: seal requires version + execution_status + artifact_digest for EVERY
    checker in the complete scan provenance (incl. zero-finding checkers). BL-10: a
    complete trusted scan with withheld NOT_COMPARABLE scope must exit 2
    (BASELINE_NOT_COMPARABLE), never silently PASS; complete checkers' results are
    preserved; Legacy Compatibility Path still RESOLVES / PASSes."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-p2e23-cli-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    # ---- BL-09: seal completeness ----
    def test_zero_finding_checker_missing_digest_rejected(self):
        snap = make_snapshot([], checkers=ALL_CHECKERS)   # all ran, zero findings
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A})
        self.assertIsNone(sealed)
        for c in ("mapper", "health", "asset"):
            self.assertIn(f"NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:{c}", issues)

    def test_zero_finding_checker_valid_digest_sealed(self):
        snap = make_snapshot([], checkers=ALL_CHECKERS)
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={c: ART_A for c in ALL_CHECKERS})
        self.assertEqual(issues, ())
        self.assertIsNotNone(sealed)
        self.assertEqual(set(sealed.scan_provenance.artifact_digests), set(ALL_CHECKERS))

    def test_partial_checker_missing_digest_names_it(self):
        snap = make_snapshot([one_finding()], checkers=("arch", "mapper"))
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A})
        self.assertIsNone(sealed)
        self.assertIn("NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:mapper", issues)
        self.assertNotIn("NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:arch", issues)

    def test_non_required_checker_not_demanded(self):
        snap = make_snapshot([one_finding()])             # provenance: arch only
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A, "mapper": ART_B})  # extra, not required
        self.assertEqual(issues, ())
        self.assertIsNotNone(sealed)

    def test_checker_version_missing_rejected(self):
        snap = make_snapshot([one_finding()])
        prov = dataclasses.replace(snap.scan_provenance, checker_versions={})
        snap = B.finalize_snapshot(dataclasses.replace(snap, scan_provenance=prov))
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A})
        self.assertIsNone(sealed)
        self.assertIn("NEW_BASELINE_CHECKER_VERSION_REQUIRED:arch", issues)

    def test_execution_status_missing_rejected(self):
        snap = make_snapshot([one_finding()])
        prov = dataclasses.replace(snap.scan_provenance, checker_execution_status={})
        snap = B.finalize_snapshot(dataclasses.replace(snap, scan_provenance=prov))
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A})
        self.assertIsNone(sealed)
        self.assertIn("NEW_BASELINE_EXECUTION_STATUS_REQUIRED:arch", issues)

    def test_multi_checker_seal_complete(self):
        snap = make_snapshot([one_finding()], checkers=("arch", "mapper"))
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A, "mapper": ART_B})
        self.assertEqual(issues, ())
        self.assertIsNotNone(sealed)
        self.assertEqual(sealed.metadata.config_digest, CFG_A)

    def test_seal_does_not_modify_formal_baseline(self):
        snap = make_snapshot([one_finding()])
        sealed, issues = B.seal_new_baseline(
            snap, config_digest=CFG_A, ruleset_digest=RS_A,
            artifact_digests={"arch": ART_A})
        self.assertEqual(issues, ())
        self.assertIsNone(snap.metadata.config_digest)   # original untouched
        self.assertEqual(sealed.metadata.config_digest, CFG_A)
        self.assertIsNot(sealed, snap)

    # ---- BL-10: CLI outcome integrity ----
    def test_cli_complete_scan_not_comparable_exit2(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([one_finding()]))   # legacy baseline
        write_manifest(self.tmp, full_artifacts([]))               # arch ran, zero findings
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        out = cli_json(proc.stdout)
        self.assertEqual(out["reason"], "BASELINE_NOT_COMPARABLE")
        self.assertEqual(out["status"], B.SCAN_NOT_COMPARABLE)
        self.assertEqual(out["comparison"]["counts"].get("NOT_COMPARABLE"), 1)
        self.assertTrue(out["comparison"]["unresolved_scope"])

    def test_cli_partial_preserves_complete_results_exit2(self):
        base = make_snapshot([one_finding()], checkers=ALL_CHECKERS)
        sf_arch = base.findings[0]
        extra = tuple(dataclasses.replace(sf_arch, checker_id=c, finding_id="afid1:" + h * 64)
                      for c, h in (("mapper", "b"), ("health", "c"), ("asset", "d")))
        base = B.finalize_snapshot(dataclasses.replace(base, findings=(sf_arch,) + extra))
        write_config(self.tmp)
        write_baseline(self.tmp, base)
        write_manifest(self.tmp, full_artifacts([arch_raw()]))     # only arch present
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        out = cli_json(proc.stdout)
        self.assertIn(out["reason"], ("CHECKER_INCOMPLETE", "BASELINE_NOT_COMPARABLE"))
        ids = {t["checker_id"] for t in out["comparison"]["finding_transition"] if t["finding_id"]}
        self.assertEqual(ids, set(ALL_CHECKERS))                   # nothing discarded
        by_checker = {t["checker_id"]: t for t in out["comparison"]["finding_transition"]
                      if t["finding_id"]}
        self.assertEqual(by_checker["mapper"]["transition"], "NOT_COMPARABLE")

    def test_cli_normal_complete_exit0(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([one_finding()]))
        write_manifest(self.tmp, full_artifacts([arch_raw()]))     # EXISTING
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = cli_json(proc.stdout)
        self.assertEqual(out["status"], "OK")
        self.assertEqual(out["comparison"]["counts"].get("EXISTING"), 1)
        self.assertFalse(out["comparison"]["unresolved_scope"])

    def test_cli_json_output_completeness(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([one_finding()]))
        write_manifest(self.tmp, full_artifacts([]))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        out = cli_json(proc.stdout)
        cmp = out["comparison"]
        for key in ("scan_state", "finding_transition", "unresolved_scope",
                    "comparison_warnings", "counts", "baseline_acceptance_state"):
            self.assertIn(key, cmp)
        self.assertIn("freshness", out)

    def test_cli_legacy_existing_not_misjudged_exit0(self):
        write_config(self.tmp)
        write_baseline(self.tmp, make_snapshot([one_finding()]))   # legacy, no digests
        write_manifest(self.tmp, full_artifacts([arch_raw()]))
        proc = run_cli("compare", "--config", ".aegis/aegis-project.yaml",
                       "--manifest", "manifest.yaml", cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = cli_json(proc.stdout)
        self.assertEqual(out["comparison"]["counts"].get("NOT_COMPARABLE", 0), 0)

    def test_core_legacy_both_absent_resolved_not_not_comparable(self):
        base = make_snapshot([one_finding()])                      # legacy, no digests
        res = B.compare(base, (), freshness=complete_freshness(),
                        current_config_digest=None, current_ruleset_digest=None,
                        current_artifact_digests=None)
        self.assertEqual(res.counts.get("RESOLVED"), 1)
        self.assertEqual(res.counts.get("NOT_COMPARABLE", 0), 0)
        self.assertEqual(len(res.unresolved_scope), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
