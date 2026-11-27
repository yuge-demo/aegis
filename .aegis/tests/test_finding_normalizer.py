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
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
