"""P2-E.1 Finding Normalizer test suite (task card §13, 22 required checks +
§9 collision cases A–G).

All tests run against REAL checker artifact fixtures captured empirically from a
temporary multi-module project (tests/fixtures/finding/{arch,mapper,health,asset}.json)
plus deterministic mutations of them. No zichan database, no fixed business module,
no dependency on the live working directory. Run from ``.aegis``:

    python3 -m unittest tests.test_finding_normalizer -v
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import random
import tempfile
import unicodedata
import unittest
from pathlib import Path
from types import MappingProxyType

from core import finding as cf
from core.finding import compat
from core.models import thaw

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "finding"
SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
PROJECT = "fixture-alpha"


def load(name: str) -> dict:
    with open(FIXTURES / f"{name}.json", encoding="utf-8") as f:
        return json.load(f)


def norm(checker: str, artifact: dict = None, project_id: str = PROJECT, **kw):
    if artifact is None:
        artifact = load(checker)
    return cf.normalize_artifact(checker, artifact, project_id=project_id, **kw)


def ids(result) -> set:
    return {f.finding_id for f in result.findings if f.finding_id}


def by_kind(result, kind):
    return [f for f in result.findings if f.finding_kind == kind]


def raws(result) -> list:
    return [thaw(f.raw) for f in result.findings]


def cj(v) -> str:
    return cf.canonical_json(v)


# ---------------------------------------------------------------------------
# §13.1 / §13.22 — real structure consumption + lossless preservation
# ---------------------------------------------------------------------------
class RealArtifactTests(unittest.TestCase):
    def test_01_four_adapters_consume_real_structure(self):
        for checker in cf.CHECKER_IDS:
            res = norm(checker)
            self.assertEqual(res.errors, (), f"{checker} produced errors")
            self.assertGreater(len(res.findings), 0, f"{checker} produced no findings")
            self.assertEqual(res.normalization_status, cf.NORM_OK)
            self.assertEqual(res.checker_id, checker)
            self.assertEqual(res.project_id, PROJECT)

    def test_22_output_fields_lossless(self):
        # Every original finding payload is preserved verbatim in ``raw``; the
        # multiset of raws equals the multiset of original findings.
        arch = load("arch")
        originals = list(arch["findings"]) + list(arch["structure_findings"])
        res = norm("arch", arch)
        self.assertEqual(sorted(cj(r) for r in raws(res)),
                         sorted(cj(o) for o in originals))
        # extensions hold exactly the unmapped original keys (nothing lost)
        for f in res.findings:
            raw = thaw(f.raw)
            ext = thaw(f.extensions)
            for k in ext:
                self.assertIn(k, raw)
                self.assertEqual(cj(ext[k]), cj(raw[k]))
        for checker in ("mapper", "health", "asset"):
            art = load(checker)
            res = norm(checker, art)
            for f in res.findings:
                self.assertIsInstance(thaw(f.raw), dict)
                self.assertTrue(thaw(f.raw))  # non-empty original preserved

    def test_health_and_asset_non_rule_no_invented_rule_id(self):
        for checker in ("health", "asset"):
            for f in norm(checker).findings:
                self.assertIsNone(f.classification.rule_id,
                                  f"{checker} must not invent an EQ/UER rule_id")
                self.assertTrue(f.finding_kind)  # distinguished by kind instead


# ---------------------------------------------------------------------------
# Identity stability (§13.2,3,4,7,8,9,10,11,12,13)
# ---------------------------------------------------------------------------
class IdentityStabilityTests(unittest.TestCase):
    def test_02_id_stable_across_repeated_scans(self):
        a = norm("arch")
        b = norm("arch")
        self.assertEqual(ids(a), ids(b))
        # a fresh scan with a different artifact timestamp / order is still stable
        art = load("arch")
        art["timestamp"] = "2099-01-01T00:00:00Z"
        self.assertEqual(ids(norm("arch", art)), ids(a))

    def test_03_line_change_does_not_change_id(self):
        base = norm("arch")
        art = load("arch")
        for f in art["findings"]:
            f["line"] = (f.get("line") or 0) + 1000
        self.assertEqual(ids(norm("arch", art)), ids(base))
        # mapper too
        mb = norm("mapper")
        ma = load("mapper")
        for f in ma["findings"]:
            f["line"] = (f.get("line") or 0) + 7
        self.assertEqual(ids(norm("mapper", ma)), ids(mb))

    def test_04_unrelated_evidence_change_does_not_change_id(self):
        base = norm("arch")
        art = load("arch")
        for f in art["findings"]:
            f["reason"] = "totally unrelated prose " + str(f.get("reason"))
            f["detail"] = "edited detail that is not identity"
        self.assertEqual(ids(norm("arch", art)), ids(base))
        # health signal volume (loc) is evidence, not identity
        hb = norm("health")
        ha = load("health")
        ha["findings"][0]["signals"]["loc"] += 50
        ha["findings"][0]["loc"] += 50
        self.assertEqual(ids(norm("health", ha)), ids(hb))

    def test_07_project_id_isolation(self):
        a = norm("arch", project_id="alpha")
        b = norm("arch", project_id="beta")
        self.assertEqual(len(ids(a)), len(ids(b)))
        self.assertTrue(ids(a).isdisjoint(ids(b)))

    def test_08_file_path_change_changes_id(self):
        art = load("arch")
        target = art["findings"][0]
        before = norm("arch", art)
        orig_file = target["file"]
        target["file"] = orig_file.replace("CoreOther", "RenamedOther")
        after = norm("arch", art)
        self.assertNotEqual(ids(before), ids(after))

    def test_09_same_file_different_symbol_different_id(self):
        res = norm("arch")
        god = [f for f in by_kind(res, "ARCH_DEPENDENCY")
               if f.location.file and f.location.file.endswith("GodClass.java")]
        self.assertGreater(len(god), 1)
        self.assertEqual(len({f.finding_id for f in god}), len(god))

    def test_10_same_mapper_different_sql_id_different_id(self):
        res = norm("mapper")
        refs = [f for f in by_kind(res, "MAPPER_TABLE_REF")
                if f.location.file and f.location.file.endswith("CoreMapper.xml")]
        self.assertGreater(len(refs), 1)
        self.assertEqual(len({f.finding_id for f in refs}), len(refs))
        self.assertEqual(len({f.location.sql_id for f in refs}), len(refs))

    def test_11_same_rule_different_target_different_id(self):
        res = norm("arch")
        a2 = [f for f in by_kind(res, "ARCH_DEPENDENCY")
              if f.classification.rule_id == "ARCH-002"]
        self.assertGreater(len(a2), 1)
        self.assertEqual(len({f.finding_id for f in a2}), len(a2))

    def test_12_input_order_independence(self):
        base = norm("arch")
        art = load("arch")
        random.Random(42).shuffle(art["findings"])
        shuffled = norm("arch", art)
        self.assertEqual(ids(base), ids(shuffled))
        # canonical ordering of the resolved findings is identical regardless of input
        self.assertEqual([f.finding_id for f in base.findings],
                         [f.finding_id for f in shuffled.findings])

    def test_13_cwd_independence(self):
        base = norm("arch")
        old = os.getcwd()
        try:
            os.chdir(tempfile.gettempdir())
            elsewhere = norm("arch")
        finally:
            os.chdir(old)
        self.assertEqual(ids(base), ids(elsewhere))
        # supplying an absolute project_root does not leak into identity either
        rooted = norm("arch", project_root="/some/other/machine/path")
        self.assertEqual(ids(base), ids(rooted))


# ---------------------------------------------------------------------------
# Evidence digest separation (§13.5,6)
# ---------------------------------------------------------------------------
class EvidenceTests(unittest.TestCase):
    def test_05_digest_separate_from_finding_id(self):
        art = load("mapper")
        base = norm("mapper", art)
        f0 = next(f for f in by_kind(base, "MAPPER_TABLE_REF") if f.finding_id)
        # change semantic evidence text only
        for f in art["findings"]:
            if f.get("sql_id") == f0.location.sql_id:
                f["evidence"] = "a different semantic explanation"
        changed = norm("mapper", art)
        f1 = next(f for f in by_kind(changed, "MAPPER_TABLE_REF")
                  if f.location.sql_id == f0.location.sql_id)
        self.assertEqual(f0.finding_id, f1.finding_id)          # identity unchanged
        self.assertNotEqual(f0.evidence.evidence_digest, f1.evidence.evidence_digest)
        self.assertTrue(f0.finding_id.startswith("afid1:"))
        self.assertTrue(f0.evidence.evidence_digest.startswith("aev1:"))

    def test_06_semantic_violation_change_updates_digest(self):
        art = load("arch")
        base = norm("arch", art)
        d0 = {f.finding_id: f.evidence.evidence_digest for f in base.findings if f.finding_id}
        # change the actual dependency target symbol (semantic violation content)
        art["findings"][0]["target_class_fqn"] = "com.example.core.BrandNewSymbol"
        changed = norm("arch", art)
        d1 = {f.finding_id: f.evidence.evidence_digest for f in changed.findings if f.finding_id}
        self.assertNotEqual(d0, d1)  # at least one digest changed with the semantics

    def test_no_evidence_is_unknown_not_file_hash(self):
        art = load("mapper")
        art["findings"][0]["evidence"] = ""
        res = norm("mapper", art)
        f = next(f for f in res.findings if f.location.sql_id == art["findings"][0].get("sql_id"))
        # other semantic fields (table/operation) still present -> KNOWN; force all empty
        art2 = load("mapper")
        art2["findings"] = [{"rule_id": "ARCH-003", "classification": "UNKNOWN",
                             "file": "m.xml", "sql_id": "s1", "table": None,
                             "operation": None, "evidence": ""}]
        art2["structure_findings"] = []
        res2 = norm("mapper", art2)
        f2 = res2.findings[0]
        self.assertEqual(f2.evidence.evidence_status, cf.EVIDENCE_UNKNOWN)
        self.assertIsNone(f2.evidence.evidence_digest)  # NO whole-file-hash fallback


# ---------------------------------------------------------------------------
# Identity quality (§13.15,16,18)
# ---------------------------------------------------------------------------
class QualityTests(unittest.TestCase):
    def test_15_missing_semantic_anchor_unknown(self):
        art = load("mapper")
        del art["findings"][0]["sql_id"]          # remove statement anchor
        res = norm("mapper", art)
        f = next(f for f in res.findings if f.location.file == art["findings"][0]["file"]
                 and f.finding_kind == "MAPPER_TABLE_REF" and f.location.sql_id is None)
        self.assertEqual(f.identity_quality, cf.QUALITY_UNKNOWN)
        self.assertIsNone(f.finding_id)           # no auto-matchable ID forced

    def test_16_multiple_candidates_ambiguous(self):
        art = load("asset")
        art["ambiguous_references"] = [{
            "reference": "sql/ambiguous.sql", "ref_type": "LITERAL",
            "test": "platform/core/src/test/java/com/example/core/CoreTest.java",
            "module_id": "core", "status": "AMBIGUOUS",
            "candidates": ["sql/a.sql", "sql/b.sql"],
        }]
        res = norm("asset", art)
        f = next(f for f in by_kind(res, "ASSET_AMBIGUOUS_REFERENCE"))
        self.assertEqual(f.identity_quality, cf.QUALITY_AMBIGUOUS)
        self.assertIsNone(f.finding_id)
        # seed issue without a statement is also ambiguous
        art2 = load("asset")
        del art2["seed_uniqueness_issues"][0]["statement"]
        res2 = norm("asset", art2)
        seed = next(f for f in by_kind(res2, "ASSET_SEED_UNIQUENESS"))
        self.assertEqual(seed.identity_quality, cf.QUALITY_AMBIGUOUS)

    def test_18_unknown_and_ambiguous_not_dropped(self):
        art = load("mapper")
        n_before = len(art["findings"])
        del art["findings"][0]["sql_id"]
        res = norm("mapper", art)
        n_refs = len(by_kind(res, "MAPPER_TABLE_REF"))
        self.assertEqual(n_refs, n_before)        # UNKNOWN finding still present
        self.assertTrue(any(f.identity_quality == cf.QUALITY_UNKNOWN for f in res.findings))


# ---------------------------------------------------------------------------
# Collision detection (§9 A–G, §13.17)
# ---------------------------------------------------------------------------
class CollisionTests(unittest.TestCase):
    def _dup_arch(self, mutate=None):
        art = load("arch")
        f0 = copy.deepcopy(art["findings"][0])
        if mutate:
            mutate(f0)
        art["findings"] = [art["findings"][0], f0]
        art["structure_findings"] = []
        return art

    def test_A_duplicate_identical_input_collapses(self):
        art = self._dup_arch()                    # exact duplicate
        res = norm("arch", art)
        self.assertEqual(len(res.findings), 1)    # same finding, deduped
        self.assertEqual(res.collisions, ())

    def test_B_same_file_same_rule_different_method_distinct(self):
        art = load("arch")
        god = [f for f in art["findings"] if f.get("file", "").endswith("GodClass.java")]
        self.assertGreater(len(god), 1)
        res = norm("arch", {"findings": god, "structure_findings": []})
        self.assertEqual(len({f.finding_id for f in res.findings}), len(god))
        self.assertEqual(res.collisions, ())

    def test_C_same_mapper_different_sql_id_distinct(self):
        res = norm("mapper")
        refs = by_kind(res, "MAPPER_TABLE_REF")
        self.assertEqual(len({f.finding_id for f in refs}), len(refs))
        self.assertEqual(res.collisions, ())

    def test_D_same_module_different_target_table_distinct(self):
        res = norm("mapper")
        core = [f for f in by_kind(res, "MAPPER_TABLE_REF")
                if f.classification.module_id == "core"]
        tables = {f.classification.target_module for f in core}
        self.assertEqual(len({f.finding_id for f in core}), len(core))

    def test_E_two_projects_same_finding_isolated(self):
        a = norm("arch", project_id="proj-one")
        b = norm("arch", project_id="proj-two")
        self.assertTrue(ids(a).isdisjoint(ids(b)))

    def test_F_similar_content_different_semantics_distinct(self):
        art = load("arch")
        base = copy.deepcopy(art["findings"][0])
        twin = copy.deepcopy(base)
        twin["target_class_fqn"] = "com.example.core.SimilarButDifferent"
        twin["reason"] = base.get("reason")       # similar prose, different symbol
        res = norm("arch", {"findings": [base, twin], "structure_findings": []})
        self.assertEqual(len(res.findings), 2)
        self.assertEqual(len({f.finding_id for f in res.findings}), 2)
        self.assertEqual(res.collisions, ())

    def test_G_same_key_different_evidence_collision(self):
        def mut(f):
            f["detail"] = "a genuinely different evidence body"
            f["reason"] = "different reason text"
        art = self._dup_arch(mutate=mut)          # same identity, different raw
        res = norm("arch", art)
        self.assertEqual(len(res.collisions), 1)
        self.assertEqual(res.collisions[0].collision_type, "SEMANTIC_ANCHOR_COLLISION")
        self.assertEqual(res.normalization_status, cf.NORM_COLLISION)
        self.assertEqual(len(res.findings), 2)    # both retained, never merged
        for f in res.findings:
            self.assertEqual(f.identity_quality, cf.QUALITY_AMBIGUOUS)
            self.assertIsNone(f.finding_id)
        self.assertEqual(len(res.collisions[0].members), 2)

    def test_17_collision_type_labeling_and_injectivity(self):
        # semantic collisions are labelled distinctly from SHA-256 collisions
        art = self._dup_arch(mutate=lambda f: f.update(detail="x"))
        res = norm("arch", art)
        self.assertEqual(res.collisions[0].collision_type, "SEMANTIC_ANCHOR_COLLISION")
        # different logical keys never share a finding_id (no accidental SHA collision)
        k1 = cf.build_logical_key(project_id="p", checker_id="arch", rule_id="ARCH-002",
                                  finding_kind="ARCH_DEPENDENCY", module_id="a",
                                  resource_path="a.java", semantic_anchor={"s": "X"},
                                  target_entity="X", operation="READ")
        k2 = dict(k1, semantic_anchor={"s": "Y"}, target_entity="Y")
        self.assertNotEqual(cf.finding_id_from_logical_key(k1),
                            cf.finding_id_from_logical_key(k2))


# ---------------------------------------------------------------------------
# MOVED candidate (§13.14, §7)
# ---------------------------------------------------------------------------
class RelocationTests(unittest.TestCase):
    def test_14_file_move_candidate_no_auto_merge(self):
        art = load("arch")
        before = norm("arch", art)
        moved = copy.deepcopy(art)
        f = moved["findings"][0]
        old_path = f["file"]
        f["file"] = old_path.replace("CoreOther", "MovedCoreOther")
        after = norm("arch", moved)
        cands = cf.relocation_candidates(before.findings, after.findings)
        hit = [c for c in cands if c["before_path"] == old_path]
        self.assertTrue(hit)
        self.assertEqual(hit[0]["status"], "CANDIDATE_UNCONFIRMED")
        self.assertNotEqual(hit[0]["before_finding_id"], hit[0]["after_finding_id"])
        # the moved finding keeps a NEW independent id; nothing was merged/rewritten
        self.assertIn(hit[0]["after_finding_id"], ids(after))
        self.assertIn(hit[0]["before_finding_id"], ids(before))
        # relocation fingerprint is NOT a finding_id
        self.assertTrue(hit[0]["relocation_fingerprint"].startswith("areloc1:"))


# ---------------------------------------------------------------------------
# Provenance honesty (§13.20, §11)
# ---------------------------------------------------------------------------
class ProvenanceTests(unittest.TestCase):
    def test_20_incomplete_provenance_not_fabricated(self):
        for checker in cf.CHECKER_IDS:
            res = norm(checker)
            self.assertIsNone(res.provenance.scan_id)
            self.assertIsNone(res.provenance.source_commit)
            self.assertEqual(res.provenance.provenance_status, cf.PROVENANCE_INCOMPLETE)
            self.assertIsNotNone(res.provenance.checker_version)
            self.assertIsNotNone(res.provenance.artifact_digest)

    def test_supplied_scan_id_and_commit_make_complete(self):
        res = norm("arch", scan_id="scan-123", source_commit="abc123")
        self.assertEqual(res.provenance.scan_id, "scan-123")
        self.assertEqual(res.provenance.source_commit, "abc123")
        self.assertEqual(res.provenance.provenance_status, cf.PROVENANCE_COMPLETE)

    def test_artifact_native_scan_id_is_used(self):
        art = load("health")
        art["scan_id"] = "native-scan"
        art["source_commit"] = "native-commit"
        res = norm("health", art)
        self.assertEqual(res.provenance.scan_id, "native-scan")
        self.assertEqual(res.provenance.provenance_status, cf.PROVENANCE_COMPLETE)
        self.assertTrue(res.provenance.coverage_complete)  # from coverage dict


# ---------------------------------------------------------------------------
# Malformed input (§13.19)
# ---------------------------------------------------------------------------
class MalformedTests(unittest.TestCase):
    def test_19_malformed_artifact_structured_error(self):
        for bad in ([], "not a dict", 42, None):
            res = cf.normalize_artifact("arch", bad, project_id=PROJECT)
            self.assertFalse(res.ok)
            self.assertEqual(res.normalization_status, cf.NORM_ERROR)
            self.assertEqual(res.errors[0].code, "MALFORMED_ARTIFACT")
            self.assertEqual(res.findings, ())

    def test_unknown_checker_structured_error(self):
        res = cf.normalize_artifact("bogus", {}, project_id=PROJECT)
        self.assertFalse(res.ok)
        self.assertEqual(res.errors[0].code, "UNKNOWN_CHECKER")

    def test_non_dict_finding_is_unknown_not_crash(self):
        art = load("arch")
        art["findings"] = ["i am not a dict"] + art["findings"]
        res = norm("arch", art)
        self.assertEqual(len(res.unknowns), 1)
        self.assertEqual(res.normalization_status, cf.NORM_UNKNOWN)
        self.assertTrue(res.unknowns[0].raw)      # preserved, not dropped


# ---------------------------------------------------------------------------
# Legacy compatibility (§13.21, §10)
# ---------------------------------------------------------------------------
class CompatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("baseline_check_mod", SCRIPTS / "baseline-check.py")
        cls.bc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.bc)

    def test_21_legacy_normalize_arch_findings_compat(self):
        arch = load("arch")
        findings = arch["findings"]
        with tempfile.TemporaryDirectory() as tmp:
            # materialize the referenced files so whole-file hashes are real
            for f in findings:
                fp = f.get("file")
                if fp:
                    p = Path(tmp) / fp
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b"fixture content for legacy hash\n")
            old_root = self.bc.ROOT
            try:
                self.bc.ROOT = tmp
                legacy = self.bc.normalize_arch_findings(findings)
            finally:
                self.bc.ROOT = old_root
            replica = compat.normalize_arch_findings(findings, root=tmp)
            self.assertEqual(legacy, replica)     # byte-for-byte old-caller behavior

    def test_arch_edge_id_compat(self):
        for f in load("arch")["findings"]:
            self.assertEqual(compat.arch_edge_id(f), self.bc.arch_edge_id(f))
        # missing-field defaults match the legacy formula
        self.assertEqual(compat.arch_edge_id({}), self.bc.arch_edge_id({}))

    def test_legacy_hash_file_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.java").write_bytes(b"hello")
            old_root = self.bc.ROOT
            try:
                self.bc.ROOT = tmp
                self.assertEqual(compat.hash_file("a.java", tmp), self.bc.hash_file("a.java"))
                self.assertEqual(compat.hash_file("missing.java", tmp), self.bc.hash_file("missing.java"))
            finally:
                self.bc.ROOT = old_root


# ---------------------------------------------------------------------------
# P2-E.1.1 F-52 — Finding Identity separated from runtime state
# ---------------------------------------------------------------------------
class IdentityStateSeparationTests(unittest.TestCase):
    def _mf(self, **over):
        base = {"reference": "data/x.csv", "test": "m/src/test/java/T.java",
                "module_id": "m", "status": "MISSING", "ref_type": "LITERAL",
                "reference_line": 3}
        base.update(over)
        return base

    def _di(self, **over):
        base = {"deleted_path": "m/src/main/resources/data/x.csv", "source": "staged",
                "consumers": ["m/src/test/java/T.java"], "consumer_count": 1,
                "tables": ["t_x"], "tables_status": "KNOWN", "is_asset": True}
        base.update(over)
        return base

    def test_f52_missing_to_deleted_id_stable(self):
        ra = norm("asset", {"missing_fixtures": [self._mf(status="MISSING")]}, project_root="/proj")
        rb = norm("asset", {"missing_fixtures": [self._mf(status="DELETED")]}, project_root="/proj")
        self.assertEqual(ra.findings[0].finding_id, rb.findings[0].finding_id)
        # status lives in Classification, never in the semantic anchor
        self.assertEqual(ra.findings[0].classification.classification, "MISSING")
        self.assertEqual(rb.findings[0].classification.classification, "DELETED")
        anchor = thaw(ra.findings[0].identity.logical_key)["semantic_anchor"]
        self.assertNotIn("status", anchor)
        self.assertNotIn("ref_type", anchor)

    def test_f52_staged_to_committed_id_stable(self):
        ra = norm("asset", {"deletion_impacts": [self._di(source="staged")]}, project_root="/proj")
        rb = norm("asset", {"deletion_impacts": [self._di(source="committed")]}, project_root="/proj")
        self.assertEqual(ra.findings[0].finding_id, rb.findings[0].finding_id)
        anchor = thaw(ra.findings[0].identity.logical_key)["semantic_anchor"]
        self.assertNotIn("source", anchor)
        # deletion source is retained as Evidence, not identity
        self.assertEqual(thaw(ra.findings[0].evidence.evidence).get("source"), "staged")
        self.assertEqual(thaw(rb.findings[0].evidence.evidence).get("source"), "committed")

    def test_f52_different_consumers_distinct(self):
        ra = norm("asset", {"missing_fixtures": [self._mf(test="m/src/test/java/A.java")]}, project_root="/proj")
        rb = norm("asset", {"missing_fixtures": [self._mf(test="m/src/test/java/B.java")]}, project_root="/proj")
        self.assertNotEqual(ra.findings[0].finding_id, rb.findings[0].finding_id)

    def test_f52_different_target_assets_distinct(self):
        ra = norm("asset", {"missing_fixtures": [self._mf(reference="data/x.csv")]}, project_root="/proj")
        rb = norm("asset", {"missing_fixtures": [self._mf(reference="data/y.csv")]}, project_root="/proj")
        self.assertNotEqual(ra.findings[0].finding_id, rb.findings[0].finding_id)
        da = norm("asset", {"deletion_impacts": [self._di(tables=["t_x"])]}, project_root="/proj")
        db = norm("asset", {"deletion_impacts": [self._di(tables=["t_y"])]}, project_root="/proj")
        self.assertNotEqual(da.findings[0].finding_id, db.findings[0].finding_id)

    def test_f52_same_reference_different_writing_same_id(self):
        ra = norm("asset", {"missing_fixtures": [self._mf(reference="./data/x.csv")]}, project_root="/proj")
        rb = norm("asset", {"missing_fixtures": [self._mf(reference="data/x.csv")]}, project_root="/proj")
        self.assertEqual(ra.findings[0].finding_id, rb.findings[0].finding_id)

    def test_f52_different_business_semantics_not_merged(self):
        art = {"missing_fixtures": [self._mf()], "deletion_impacts": [self._di()]}
        r = norm("asset", art, project_root="/proj")
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len({f.finding_id for f in r.findings}), 2)
        self.assertEqual(r.collisions, ())


# ---------------------------------------------------------------------------
# P2-E.1.1 F-53 — strict path normalization / containment
# ---------------------------------------------------------------------------
class PathNormalizationTests(unittest.TestCase):
    def test_f53_project_internal_absolute(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "m" / "a.java"
            p.parent.mkdir(parents=True)
            p.write_text("x")
            self.assertEqual(cf.normalize_rel_path(str(p), root), "m/a.java")

    def test_f53_external_absolute_unknown(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ext:
            p = Path(ext) / "e.java"
            p.write_text("x")
            self.assertIsNone(cf.normalize_rel_path(str(p), root))

    def test_f53_parent_escape_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(cf.normalize_rel_path("../outside.java", root))
            self.assertIsNone(cf.normalize_rel_path("m/../../outside.java", root))

    def test_f53_legal_nested_relative(self):
        self.assertEqual(cf.normalize_rel_path("m/src/main/java/A.java", "/proj"),
                         "m/src/main/java/A.java")

    def test_f53_internal_symlink_containment_confirmed(self):
        with tempfile.TemporaryDirectory() as root:
            real = Path(root) / "real"
            real.mkdir()
            (real / "a.java").write_text("x")
            os.symlink(str(real), str(Path(root) / "link"))
            # real path stays inside the root -> containment CONFIRMED; the
            # project-relative reference is accepted (never rejected as external).
            out = cf.normalize_rel_path("link/a.java", root)
            self.assertIsNotNone(out)
            self.assertEqual(out, "link/a.java")

    def test_f53_external_symlink_unknown(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ext:
            (Path(ext) / "a.java").write_text("x")
            os.symlink(ext, str(Path(root) / "link"))
            self.assertIsNone(cf.normalize_rel_path("link/a.java", root))

    def test_f53_windows_drive_handled(self):
        # A Windows drive path is never a member of a POSIX project root.
        self.assertIsNone(cf.normalize_rel_path("C:\\proj\\a.java", "/proj"))

    def test_f53_unc_handled(self):
        self.assertIsNone(cf.normalize_rel_path("\\\\server\\share\\a.java", "/proj"))

    def test_f53_nfc_unicode(self):
        decomposed = "cafe\u0301.java"          # NFD form
        out = cf.normalize_rel_path(decomposed, "/proj")
        self.assertEqual(out, cf.nfc(decomposed))
        self.assertNotEqual(out, decomposed)

    def test_f53_case_preserved(self):
        self.assertEqual(cf.normalize_rel_path("M/A.java", "/proj"), "M/A.java")

    def test_f53_adapter_external_path_unknown_no_machine_key(self):
        art = {"missing_fixtures": [{"reference": "/external/x.csv", "test": "m/T.java",
                                     "module_id": "m", "status": "MISSING"}]}
        r = norm("asset", art, project_root="/proj")
        f = r.findings[0]
        self.assertEqual(f.identity_quality, cf.QUALITY_UNKNOWN)
        self.assertNotIn("/external", cj(f.identity.logical_key))
        # raw evidence still carries the original reference (lossless)
        self.assertEqual(thaw(f.raw)["reference"], "/external/x.csv")


# ---------------------------------------------------------------------------
# P2-E.1.1 F-54 — complete consumption of every Asset collection
# ---------------------------------------------------------------------------
class AssetCompletenessTests(unittest.TestCase):
    def _full(self):
        return norm("asset", load("asset_full"), project_id="asset-full-fixture",
                    project_root="/proj", source_artifact="asset_full.json")

    def test_f54_real_nonempty_fixture_all_collections(self):
        r = self._full()
        self.assertEqual(r.errors, ())
        self.assertGreater(len(r.findings), 0)
        kinds = {f.finding_kind for f in r.findings}
        for k in ("ASSET_MISSING_FIXTURE", "ASSET_DELETION_IMPACT", "ASSET_SEED_UNIQUENESS",
                  "ASSET_DDL_IDEMPOTENCY", "ASSET_WILDCARD_CONSUMER", "ASSET_OUT_OF_BOUNDS",
                  "ASSET_OUT_OF_SCOPE", "ASSET_MISSING_TEST_ROOT", "ASSET_UNSUPPORTED_LANGUAGE"):
            self.assertIn(k, kinds, f"collection kind {k} missing from real fixture")

    def test_f54_out_of_bounds_consumed(self):
        self.assertGreaterEqual(len(by_kind(self._full(), "ASSET_OUT_OF_BOUNDS")), 1)

    def test_f54_out_of_scope_no_machine_path_in_identity(self):
        fs = by_kind(self._full(), "ASSET_OUT_OF_SCOPE")
        self.assertGreaterEqual(len(fs), 1)
        for f in fs:
            key = cj(f.identity.logical_key)
            # the machine-specific external TARGET must never enter identity;
            # the symlink's own project-relative path legitimately may.
            self.assertNotIn("/external/outside.csv", key)
            self.assertNotIn("/private/var", key)

    def test_f54_missing_test_roots_consumed(self):
        self.assertGreaterEqual(len(by_kind(self._full(), "ASSET_MISSING_TEST_ROOT")), 1)

    def test_f54_unsupported_details_consumed(self):
        self.assertGreaterEqual(len(by_kind(self._full(), "ASSET_UNSUPPORTED_LANGUAGE")), 1)

    def test_f54_deletion_disambiguation_ambiguous(self):
        art = {"deletion_disambiguation": {"ambiguous": [
            {"reference": "data/x.csv", "test": "m/T.java", "module_id": "m",
             "reference_line": 2, "status": "AMBIGUOUS",
             "candidates": ["m/a/x.csv", "m/b/x.csv"],
             "historical_evidence": {}, "consumer_evidence": {}}], "unknown": []}}
        r = norm("asset", art, project_root="/proj")
        fs = by_kind(r, "ASSET_DELETION_AMBIGUOUS")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].identity_quality, cf.QUALITY_AMBIGUOUS)

    def test_f54_deletion_disambiguation_unknown_not_dropped(self):
        art = {"deletion_disambiguation": {"ambiguous": [], "unknown": [
            {"reference": "data/y.csv", "test": "m/T.java", "status": "UNKNOWN"}]}}
        r = norm("asset", art, project_root="/proj")
        self.assertEqual(len(r.unknowns), 1)
        self.assertEqual(r.unknowns[0].source_code, "DELETION_HISTORY_UNKNOWN")
        self.assertEqual(r.normalization_status, cf.NORM_UNKNOWN)
        self.assertFalse(r.is_successful)

    def test_f54_ambiguous_references_consumed(self):
        art = {"ambiguous_references": [
            {"reference": "data/x.csv", "test": "m/T.java", "module_id": "m",
             "ref_type": "LITERAL", "candidates": ["m/a/x.csv", "m/b/x.csv"]}]}
        r = norm("asset", art, project_root="/proj")
        fs = by_kind(r, "ASSET_AMBIGUOUS_REFERENCE")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].identity_quality, cf.QUALITY_AMBIGUOUS)

    def test_f54_raw_lossless_and_source_artifact(self):
        r = self._full()
        for f in r.findings:
            self.assertEqual(f.evidence.source_artifact, "asset_full.json")
            self.assertIsInstance(thaw(f.raw), dict)
            # Asset collection entries are id-less by design: source_finding_id
            # is honestly None (nothing fabricated); the raw payload is verbatim.
            self.assertEqual(f.identity.logical_key["checker_id"], "asset")
        # rule-bearing findings DO preserve their source id (no loss)
        arch = norm("arch", source_artifact="arch.json")
        for f in arch.findings:
            self.assertEqual(f.evidence.source_artifact, "arch.json")

    def test_f54_non_dict_entry_unknown_not_crash(self):
        art = {"missing_fixtures": ["not-a-dict",
                                    {"reference": "data/x.csv", "test": "m/T.java", "status": "MISSING"}]}
        r = norm("asset", art, project_root="/proj")
        self.assertEqual(len(r.unknowns), 1)
        self.assertEqual(len(r.findings), 1)


# ---------------------------------------------------------------------------
# P2-E.1.1 F-55 — recursive deep immutability + independent to_dict copy
# ---------------------------------------------------------------------------
class DeepImmutabilityTests(unittest.TestCase):
    def test_f55_logical_key_and_anchor_deep_frozen(self):
        f = norm("arch").findings[0]
        lk = f.identity.logical_key
        self.assertIsInstance(lk, MappingProxyType)
        self.assertIsInstance(lk["semantic_anchor"], MappingProxyType)
        with self.assertRaises(TypeError):
            lk["project_id"] = "hack"
        with self.assertRaises(TypeError):
            lk["semantic_anchor"]["x"] = "hack"

    def test_f55_evidence_list_frozen(self):
        r = norm("asset", load("asset_full"), project_root="/proj")
        f = by_kind(r, "ASSET_OUT_OF_BOUNDS")[0]      # evidence.targets is a list
        ev = f.evidence.evidence
        self.assertIsInstance(ev, MappingProxyType)
        self.assertIsInstance(ev["targets"], tuple)   # list deep-frozen to tuple
        with self.assertRaises(TypeError):
            ev["reference"] = "hack"

    def test_f55_raw_and_extensions_frozen(self):
        f = norm("arch").findings[0]
        self.assertIsInstance(f.raw, MappingProxyType)
        self.assertIsInstance(f.extensions, MappingProxyType)
        with self.assertRaises(TypeError):
            f.raw["injected"] = True

    def test_f55_provenance_frozen_model(self):
        f = norm("arch").findings[0]
        with self.assertRaises(Exception):
            f.provenance.project_id = "hack"

    def test_f55_collision_record_frozen(self):
        art = load("arch")
        f0 = copy.deepcopy(art["findings"][0])
        f0["detail"] = "different evidence body"
        art["findings"] = [art["findings"][0], f0]
        art["structure_findings"] = []
        c = norm("arch", art).collisions[0]
        self.assertIsInstance(c.members, tuple)
        self.assertIsInstance(c.logical_key, MappingProxyType)
        with self.assertRaises(TypeError):
            c.logical_key["x"] = 1

    def test_f55_to_dict_independent_copy(self):
        f = norm("arch").findings[0]
        d = f.to_dict()
        d["identity"]["logical_key"]["project_id"] = "HACK"
        d["raw"]["injected"] = True
        self.assertNotEqual(f.identity.logical_key["project_id"], "HACK")
        self.assertNotIn("injected", thaw(f.raw))

    def test_f55_to_dict_json_serializable(self):
        r = norm("asset", load("asset_full"), project_root="/proj")
        self.assertIsInstance(json.dumps(r.to_dict()), str)
        for f in r.findings:
            self.assertIsInstance(json.dumps(f.to_dict()), str)


# ---------------------------------------------------------------------------
# P2-E.1.1 F-56 — collision handling (injectable digest, two-phase, all members)
# ---------------------------------------------------------------------------
class CollisionHardeningTests(unittest.TestCase):
    def _two_distinct(self):
        art = load("arch")
        f0 = copy.deepcopy(art["findings"][0])
        f1 = copy.deepcopy(art["findings"][0])
        f1["target_class_fqn"] = "com.example.biz.IDifferentService"
        return {"findings": [f0, f1], "structure_findings": []}

    def test_f56_injected_digest_collision_all_members_downgraded(self):
        art = self._two_distinct()
        prod = norm("arch", art)
        self.assertEqual(len(ids(prod)), 2)            # distinct under production SHA-256
        res = norm("arch", art, digest=lambda s: "CONSTDIGEST")
        self.assertEqual(res.normalization_status, cf.NORM_COLLISION)
        self.assertEqual(len(res.collisions), 1)
        self.assertEqual(res.collisions[0].collision_type, "SHA256_COLLISION")
        self.assertEqual(len(res.findings), 2)         # all original findings retained
        for f in res.findings:
            self.assertEqual(f.identity_quality, cf.QUALITY_AMBIGUOUS)
            self.assertIsNone(f.finding_id)
        self.assertEqual(len(res.collisions[0].members), 2)

    def test_f56_semantic_collision_all_members_downgraded(self):
        art = load("arch")
        f0 = copy.deepcopy(art["findings"][0])
        f0["detail"] = "a genuinely different evidence body"
        art["findings"] = [art["findings"][0], f0]
        art["structure_findings"] = []
        res = norm("arch", art)
        self.assertEqual(res.collisions[0].collision_type, "SEMANTIC_ANCHOR_COLLISION")
        self.assertEqual(len(res.findings), 2)
        for f in res.findings:                          # NOT only the later arrival
            self.assertEqual(f.identity_quality, cf.QUALITY_AMBIGUOUS)
            self.assertIsNone(f.finding_id)

    def test_f56_collision_order_independent(self):
        art = load("arch")
        f0 = copy.deepcopy(art["findings"][0])
        f0["detail"] = "different body"
        a = {"findings": [art["findings"][0], f0], "structure_findings": []}
        b = {"findings": [f0, art["findings"][0]], "structure_findings": []}
        ra, rb = norm("arch", a), norm("arch", b)
        self.assertEqual(ra.normalization_status, rb.normalization_status)
        self.assertEqual(len(ra.collisions), len(rb.collisions))
        self.assertEqual({f.identity_quality for f in ra.findings},
                         {f.identity_quality for f in rb.findings})

    def test_f56_production_sha256_unchanged(self):
        f = norm("arch").findings[0]
        self.assertTrue(f.finding_id.startswith("afid1:"))
        self.assertEqual(len(f.finding_id), len("afid1:") + 64)


# ---------------------------------------------------------------------------
# P2-E.1.1 F-57 — NormalizationResult status semantics
# ---------------------------------------------------------------------------
class ResultStatusSemanticsTests(unittest.TestCase):
    def test_f57_ok_is_successful_but_incomplete_provenance(self):
        r = norm("arch")
        self.assertEqual(r.normalization_status, cf.NORM_OK)
        self.assertTrue(r.is_successful)
        self.assertTrue(r.ok)
        self.assertFalse(r.has_errors)
        self.assertFalse(r.has_unknowns)
        self.assertFalse(r.has_collisions)
        self.assertFalse(r.is_complete)               # INCOMPLETE provenance, honest

    def test_f57_complete_provenance_is_complete(self):
        r = norm("arch", scan_id="s1", source_commit="c1")
        self.assertTrue(r.is_successful)
        self.assertTrue(r.is_complete)

    def test_f57_unknown_not_success(self):
        art = {"deletion_disambiguation": {"ambiguous": [], "unknown": [{"reference": "x"}]}}
        r = norm("asset", art, project_root="/proj")
        self.assertTrue(r.has_unknowns)
        self.assertFalse(r.is_successful)
        self.assertFalse(r.ok)
        self.assertEqual(r.normalization_status, cf.NORM_UNKNOWN)

    def test_f57_collision_not_success(self):
        art = load("arch")
        f0 = copy.deepcopy(art["findings"][0])
        f0["detail"] = "different body"
        art["findings"] = [art["findings"][0], f0]
        art["structure_findings"] = []
        r = norm("arch", art)
        self.assertTrue(r.has_collisions)
        self.assertFalse(r.is_successful)
        self.assertFalse(r.ok)

    def test_f57_error_not_success(self):
        r = cf.normalize_artifact("arch", "not-a-dict", project_id="p")
        self.assertTrue(r.has_errors)
        self.assertFalse(r.is_successful)
        self.assertFalse(r.ok)
        self.assertEqual(r.normalization_status, cf.NORM_ERROR)

    def test_f57_relationship_chain(self):
        r = norm("arch", scan_id="s", source_commit="c")
        # is_complete => is_successful => status == OK
        self.assertTrue(r.is_complete)
        self.assertTrue(r.is_successful)
        self.assertEqual(r.normalization_status, cf.NORM_OK)

    def test_f57_legacy_ok_false_on_malformed_compat(self):
        r = cf.normalize_artifact("arch", "bad", project_id="p")
        self.assertFalse(r.ok)                        # original compat assertion holds


# ═══════════════════════════════════════════════════════════════════════
# P2-E.1.2 — F-58 cross-platform path boundary integrity
# ═══════════════════════════════════════════════════════════════════════
class CrossPlatformPathBoundaryTests(unittest.TestCase):
    """F-58: trusted root anchoring (no cwd), loop-safe symlink resolution,
    component-aware containment, Windows native semantics + NOT_VERIFIED marks.
    Legal internal paths keep their 94f840a baseline finding_id (§6)."""

    N = staticmethod(cf.normalize_rel_path)

    def _tree(self, td):
        base = Path(td)
        proj = base / "project"; proj.mkdir()
        (proj / "real").mkdir(); (proj / "real" / "f.txt").write_text("x")
        (proj / "realfile.txt").write_text("x")
        ext = base / "external"; ext.mkdir(); (ext / "f.txt").write_text("x")
        po = base / "project-other"; po.mkdir(); (po / "f.txt").write_text("x")
        return base, proj, ext, po

    # ---- POSIX 1-11 ----
    def test_f58_posix_absolute_root_normal(self):           # 1
        self.assertEqual(self.N("/proj/src/A.java", "/proj"), "src/A.java")

    def test_f58_internal_file_symlink(self):                # 2
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(proj / "realfile.txt"), str(proj / "link.txt"))
            self.assertEqual(self.N("link.txt", str(proj)), "link.txt")  # lexical preserved

    def test_f58_internal_dir_symlink(self):                 # 3
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(proj / "real"), str(proj / "dirlink"))
            self.assertEqual(self.N("dirlink/f.txt", str(proj)), "dirlink/f.txt")

    def test_f58_external_file_symlink(self):                # 4
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext / "f.txt"), str(proj / "extfile.txt"))
            self.assertIsNone(self.N("extfile.txt", str(proj)))

    def test_f58_external_dir_symlink(self):                 # 5
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext), str(proj / "extdir"))
            self.assertIsNone(self.N("extdir/f.txt", str(proj)))

    def test_f58_nested_symlink_escape(self):                # 6
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext), str(proj / "extlink"))
            os.symlink(str(proj / "extlink"), str(proj / "nested"))
            self.assertIsNone(self.N("nested/f.txt", str(proj)))

    def test_f58_symlink_loop(self):                         # 7
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(proj / "loopb"), str(proj / "loopa"))
            os.symlink(str(proj / "loopa"), str(proj / "loopb"))
            self.assertIsNone(self.N("loopa/f.txt", str(proj)))

    def test_f58_parent_escape(self):                        # 8
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            self.assertIsNone(self.N("../external/f.txt", str(proj)))

    def test_f58_prefix_confusion(self):                     # 9
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            self.assertIsNone(self.N(str(po / "f.txt"), str(proj)))      # absolute
            self.assertIsNone(self.N("../project-other/f.txt", str(proj)))

    def test_f58_relative_root_unanchorable(self):           # 10
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext), str(proj / "extlink"))
            old = os.getcwd(); os.chdir(base)
            try:
                self.assertIsNone(self.N("extlink/f.txt", "project"))    # no anchor -> UNKNOWN
                self.assertIsNone(self.N("real/f.txt", "project"))       # cannot verify -> UNKNOWN
                # with a verified anchor, containment IS enforced
                self.assertIsNone(self.N("extlink/f.txt", "project", root_anchor=str(base)))
                self.assertEqual(self.N("real/f.txt", "project", root_anchor=str(base)), "real/f.txt")
            finally:
                os.chdir(old)

    def test_f58_cwd_change_id_stable(self):                 # 11
        a = norm("arch").findings[0].finding_id
        old = os.getcwd()
        try:
            os.chdir(tempfile.gettempdir())
            b = norm("arch").findings[0].finding_id
        finally:
            os.chdir(old)
        self.assertEqual(a, b)

    # ---- Windows 12-18 ----
    def test_f58_win_same_drive_internal(self):              # 12
        self.assertEqual(self.N("C:/proj/src/A.java", "C:/proj"), "src/A.java")

    def test_f58_win_different_drive(self):                  # 13
        self.assertIsNone(self.N("D:/proj/A.java", "C:/proj"))

    def test_f58_win_drive_root(self):                       # 14
        self.assertIsNone(self.N("C:/", "C:/proj"))
        self.assertIsNone(self.N("C:/proj", "C:/proj"))

    def test_f58_win_unc(self):                              # 15
        self.assertIsNone(self.N("\\\\srv\\share\\a.java", "C:/proj"))

    def test_f58_win_file_symlink_native(self):              # 16
        if os.name != "nt":
            self.skipTest("NOT_VERIFIED: Windows native file-symlink target check unavailable on POSIX")
        with tempfile.TemporaryDirectory() as td:             # native Windows only
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext / "f.txt"), str(proj / "extfile.txt"))
            self.assertIsNone(self.N(str(proj / "extfile.txt"), str(proj)))

    def test_f58_win_dir_junction_native(self):              # 17
        if os.name != "nt":
            self.skipTest("NOT_VERIFIED: Windows native Junction target check unavailable on POSIX")
        with tempfile.TemporaryDirectory() as td:             # native Windows only
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext), str(proj / "extdir"), target_is_directory=True)
            self.assertIsNone(self.N(str(proj / "extdir" / "f.txt"), str(proj)))

    def test_f58_win_case_semantics(self):                   # 18
        # drive letter case-insensitive; path components keep their case
        self.assertEqual(self.N("C:/PROJ/src/A.java", "c:/proj"), "src/A.java")
        self.assertEqual(self.N("C:/proj/SRC/A.java", "C:/proj"), "SRC/A.java")

    def test_f58_win_pure_lexical_not_native_claim(self):    # 16/17 POSIX evidence
        # On POSIX only PURE drive semantics are exercised; real symlink/Junction
        # targets are NOT_VERIFIED (see native tests above). Lexical same-drive
        # containment is a pure-path result, never a native-verification claim.
        self.assertEqual(self.N("C:/proj/link/f.txt", "C:/proj"), "link/f.txt")
        self.assertIsNone(self.N("C:/project-other/f.txt", "C:/project"))

    # ---- cross-platform 19-21 ----
    def test_f58_unicode_nfc(self):                          # 19
        nfd = unicodedata.normalize("NFD", "café/文件.java")
        f0 = dict(load("arch")["findings"][0], file=nfd)
        r = norm("arch", {"findings": [f0], "structure_findings": []})
        self.assertEqual(r.findings[0].identity.logical_key["resource_path"],
                         unicodedata.normalize("NFC", "café/文件.java"))

    def test_f58_id_matches_94f840a_baseline(self):          # 20
        arch = norm("arch", project_id="fixture-project", source_artifact="arch.json")
        self.assertEqual(arch.findings[0].finding_id,
                         "afid1:5c469bfb04b32af23602118b432db571d4cfe122182bd5fbf730113b8207e5bf")
        mf = {"reference": "data/x.csv", "test": "m/src/test/java/T.java",
              "module_id": "m", "ref_type": "LITERAL", "status": "MISSING"}
        a = norm("asset", {"missing_fixtures": [mf]}, project_id="p", project_root="/proj")
        self.assertEqual(a.findings[0].finding_id,
                         "afid1:21d56b594519375a0a699da2ed475c58687c23efb71f296440a34e3bcd72baaf")
        f0 = dict(load("arch")["findings"][0], file="/proj/m/src/main/java/com/example/biz/A.java")
        b = norm("arch", {"findings": [f0], "structure_findings": []},
                 project_id="fixture-project", project_root="/proj")
        self.assertEqual(b.findings[0].finding_id,
                         "afid1:3d6da32aa445bdff6d5aa169d46f1597ae841fac18840bb57d2942856472a9fd")

    def test_f58_external_no_exact_derived_id(self):         # 21
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext, po = self._tree(td)
            os.symlink(str(ext), str(proj / "extdir"))
            f0 = dict(load("arch")["findings"][0], file="extdir/f.txt")
            r = norm("arch", {"findings": [f0], "structure_findings": []},
                     project_root=str(proj))
            f = r.findings[0]
            self.assertIsNone(f.finding_id)
            self.assertEqual(f.identity_quality, cf.QUALITY_UNKNOWN)
            self.assertNotIn(f.identity_quality, (cf.QUALITY_EXACT, cf.QUALITY_DERIVED))


class WindowsRelativePathIdentityTests(unittest.TestCase):
    """F-59: a RELATIVE artifact path under a Windows-drive project_root must be
    contained (not unconditionally rejected). Lexical containment uses
    PureWindowsPath and runs on POSIX as a PURE-LEXICAL test; real symlink /
    Junction target verification runs ONLY on a native Windows runner and is
    NOT_VERIFIED on POSIX. The four checkers' real relative fixture paths must
    yield EXACT / DERIVED identities, and afid1 stays identical to the POSIX root
    (the machine drive never enters logical_key). F-58 scenarios are preserved.
    """

    N = staticmethod(cf.normalize_rel_path)

    def _win_tree(self, td):
        base = Path(td)
        proj = base / "project"; proj.mkdir()
        (proj / "real").mkdir(); (proj / "real" / "f.txt").write_text("x")
        (proj / "realfile.txt").write_text("x")
        ext = base / "external"; ext.mkdir(); (ext / "f.txt").write_text("x")
        return base, proj, ext

    # 1 — Windows relative file path (lexical on POSIX; native real-check gated)
    def test_f59_win_relative_file(self):
        self.assertEqual(self.N("src/A.java", "C:/proj"), "src/A.java")
        self.assertEqual(self.N("src\\A.java", "C:\\proj"), "src/A.java")
        # lexical-only on POSIX: a link name is NOT resolved to a real target here
        self.assertEqual(self.N("link/f.txt", "C:/proj"), "link/f.txt")

    # 2 — Windows nested relative path
    def test_f59_win_nested_relative(self):
        self.assertEqual(self.N("a/b/c/D.java", "C:/work/project"), "a/b/c/D.java")
        self.assertEqual(self.N("platform/core/src/main/resources/mapper/M.xml",
                                "C:/work/project"),
                         "platform/core/src/main/resources/mapper/M.xml")

    # 3 — Windows relative parent-dir escape above the root
    def test_f59_win_relative_parent_escape(self):
        self.assertIsNone(self.N("../escape.txt", "C:/proj"))
        self.assertIsNone(self.N("../../x.txt", "C:/proj"))
        self.assertIsNone(self.N("a/../../x.txt", "C:/proj"))
        self.assertIsNone(self.N("..", "C:/proj"))

    # 4 — Windows internal file symlink (native only; lexical preserved)
    def test_f59_win_internal_file_symlink_native(self):
        if os.name != "nt":
            self.skipTest("NOT_VERIFIED: Windows native file-symlink target check unavailable on POSIX")
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext = self._win_tree(td)
            os.symlink(str(proj / "realfile.txt"), str(proj / "link.txt"))
            self.assertEqual(self.N("link.txt", str(proj)), "link.txt")

    # 5 — Windows external file symlink (native only; must be rejected)
    def test_f59_win_external_file_symlink_native(self):
        if os.name != "nt":
            self.skipTest("NOT_VERIFIED: Windows native file-symlink target check unavailable on POSIX")
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext = self._win_tree(td)
            os.symlink(str(ext / "f.txt"), str(proj / "extfile.txt"))
            self.assertIsNone(self.N("extfile.txt", str(proj)))

    # 6 — Windows internal directory link (native only; lexical preserved)
    def test_f59_win_internal_dir_link_native(self):
        if os.name != "nt":
            self.skipTest("NOT_VERIFIED: Windows native directory-link target check unavailable on POSIX")
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext = self._win_tree(td)
            os.symlink(str(proj / "real"), str(proj / "dirlink"), target_is_directory=True)
            self.assertEqual(self.N("dirlink/f.txt", str(proj)), "dirlink/f.txt")

    # 7 — Windows external Junction (native only; must be rejected)
    def test_f59_win_external_junction_native(self):
        if os.name != "nt":
            self.skipTest("NOT_VERIFIED: Windows native Junction target check unavailable on POSIX")
        with tempfile.TemporaryDirectory() as td:
            base, proj, ext = self._win_tree(td)
            os.symlink(str(ext), str(proj / "extdir"), target_is_directory=True)
            self.assertIsNone(self.N("extdir/f.txt", str(proj)))

    # 8 — Windows different drive (drive-absolute path rejected; relative joins root)
    def test_f59_win_different_drive(self):
        self.assertIsNone(self.N("D:/proj/A.java", "C:/proj"))
        self.assertIsNone(self.N("D:/else/A.java", "C:/proj"))
        # a drive-less relative path legitimately joins whatever drive root is given
        self.assertEqual(self.N("src/A.java", "D:/proj"), "src/A.java")

    # 9 — Windows UNC (external namespace, never contained)
    def test_f59_win_unc(self):
        self.assertIsNone(self.N("\\\\srv\\share\\a.java", "C:/proj"))
        self.assertIsNone(self.N("//srv/share/a.java", "C:/proj"))

    # 10 — four checkers' REAL relative fixture paths under a drive root
    def test_f59_four_checker_real_relative_fixtures(self):
        drive_root = "C:/work/project"
        for checker in cf.CHECKER_IDS:
            art = load(checker)
            res = norm(checker, art, project_root=drive_root)
            self.assertEqual(res.errors, (), f"{checker} produced errors under drive root")
            scored = [f for f in res.findings
                      if f.identity.identity_quality in (cf.QUALITY_EXACT, cf.QUALITY_DERIVED)
                      and f.finding_id]
            self.assertTrue(scored, f"{checker}: no EXACT/DERIVED under Windows drive root")
            for f in scored:
                rp = f.identity.logical_key.get("resource_path")
                if rp is None:
                    continue                     # module-level anchor, no file path
                self.assertFalse(rp.startswith("/"), rp)
                self.assertFalse(rp.startswith(".."), rp)
                self.assertNotIn("C:", rp)
                self.assertNotIn("\\", rp)
            # identity is root-drive-independent: drive root == POSIX root == no root
            d_ids = sorted(f.finding_id for f in res.findings if f.finding_id)
            p_ids = sorted(f.finding_id for f in norm(checker, art, project_root="/work/project").findings if f.finding_id)
            n_ids = sorted(f.finding_id for f in norm(checker, art).findings if f.finding_id)
            self.assertEqual(d_ids, p_ids, f"{checker}: drive vs POSIX root identity drift")
            self.assertEqual(d_ids, n_ids, f"{checker}: drive vs no-root identity drift")
        # a real arch fixture file path appears verbatim as a project-relative POSIX path
        arch = norm("arch", project_root=drive_root)
        rps = {f.identity.logical_key.get("resource_path") for f in arch.findings}
        self.assertIn("platform/core/src/main/java/com/example/core/CoreOther.java", rps)

    # 11 — Windows path stability across cwd changes (no cwd inference)
    def test_f59_win_cwd_stability(self):
        a = self.N("src/A.java", "C:/work/project")
        fa = norm("arch", project_root="C:/work/project").findings[0].finding_id
        old = os.getcwd()
        try:
            os.chdir(tempfile.gettempdir())
            self.assertEqual(self.N("src/A.java", "C:/work/project"), a)
            self.assertEqual(norm("arch", project_root="C:/work/project").findings[0].finding_id, fa)
        finally:
            os.chdir(old)

    # F-60 — Drive-relative paths depend on the process per-drive cwd and
    # must never be treated as project-relative identity paths.
    def test_f60_drive_relative_paths_rejected(self):
        for path in ("C:foo", "C:foo/bar", "C:", "C:../x", "c:Foo\\bar"):
            with self.subTest(path=path):
                self.assertIsNone(self.N(path, "C:/proj"))
        # The syntax is cwd-dependent even without a supplied root; do not
        # let host OS or caller context turn it into a lexical project path.
        self.assertIsNone(self.N("C:foo"))
        self.assertIsNone(self.N("C:foo", "/project"))
        # Drive-absolute and ordinary project-relative paths remain valid.
        self.assertEqual(self.N("C:/proj/src/A.java", "C:/proj"), "src/A.java")
        self.assertEqual(self.N("src/A.java", "C:/proj"), "src/A.java")

    # 12 — historical afid1 baseline unchanged; drive root yields the same ID
    def test_f59_afid1_baseline_consistency(self):
        # F-58 §6 historical baseline (POSIX) must remain byte-identical
        arch = norm("arch", project_id="fixture-project", source_artifact="arch.json")
        self.assertEqual(arch.findings[0].finding_id,
                         "afid1:5c469bfb04b32af23602118b432db571d4cfe122182bd5fbf730113b8207e5bf")
        # the SAME relative artifact under a drive root == under a POSIX root == historical ID
        f0 = dict(load("arch")["findings"][0], file="m/src/main/java/com/example/biz/A.java")
        art = {"findings": [f0], "structure_findings": []}
        drive = norm("arch", art, project_id="fixture-project", project_root="C:/proj")
        posix = norm("arch", art, project_id="fixture-project", project_root="/proj")
        self.assertEqual(drive.findings[0].finding_id, posix.findings[0].finding_id)
        self.assertEqual(drive.findings[0].finding_id,
                         "afid1:3d6da32aa445bdff6d5aa169d46f1597ae841fac18840bb57d2942856472a9fd")
        self.assertEqual(drive.findings[0].identity.logical_key["resource_path"],
                         "m/src/main/java/com/example/biz/A.java")


if __name__ == "__main__":
    unittest.main()
