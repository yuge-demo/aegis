"""B1 — Real-world Finding Identity Collision regression suite.

Locks the three semantic-anchor repairs (task card Batch B1):
  F1  Asset DDL idempotency anchor gains the stable ``table`` subject.
  F2  Arch XML cross-module SQL dependencies collapse over-emitted observations
      of ONE semantic dependency (approved aggregation), afid1 unchanged.
  F3/F4  Arch Structure anchor gains module_id / detail so different modules
      never collide.
  F5  Cross-checker identity spaces stay isolated (regression guard).

Plus the §4 invariants: identity/evidence separation, no line-number identity,
cross-scan / line-change / unrelated-edit stability, project_id isolation,
AMBIGUOUS downgrade when truly indistinguishable, and historical afid1 compat.

Fixtures use the REAL checker emission shapes (asset-check.check_ddl_idempotency /
check_seed_idempotency, arch-check.scan_mapper_xmls / identify_modules). No live
working directory, no business database. Run from ``.aegis``:

    python3 -m unittest tests.test_finding_collision_b1 -v
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from core import finding as cf
from core.models import thaw

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "finding"
P = "b1-proj"
ROOT = "/proj"


def load(name: str) -> dict:
    with open(FIXTURES / f"{name}.json", encoding="utf-8") as f:
        return json.load(f)


def norm(checker, artifact, project_id=P, project_root=ROOT):
    return cf.normalize_artifact(checker, artifact, project_id=project_id,
                                 project_root=project_root)


def ids(res):
    return {f.finding_id for f in res.findings if f.finding_id}


def lk(f):
    return thaw(f.identity.logical_key)


def ev(f):
    return thaw(f.evidence.evidence)


# --- real-shape builders ----------------------------------------------------
def ddl(file, table, line=1, issue="NO_IF_NOT_EXISTS_GENERIC"):
    # asset-check.py check_ddl_idempotency: {file,line,table,issue,dialect_check,reason}
    return {"file": file, "line": line, "table": table, "issue": issue,
            "dialect_check": "SKIPPED", "reason": "generic"}


def seed(file, statement, line=1, issue="NO_IDEMPOTENCY_GENERIC"):
    # asset-check.py check_seed_idempotency: {file,line,issue,dialect_check,statement,reason}
    return {"file": file, "line": line, "issue": issue, "dialect_check": "SKIPPED",
            "statement": statement, "reason": "generic"}


def xml(file, table, line, operation="WRITE", src="core", tgt="biz", detail=None):
    # arch-check.py scan_mapper_xmls: per-match emission, NO sql_id
    return {"rule": "ARCH-003", "source_module": src, "target_module": tgt,
            "file": file, "line": line, "table": table,
            "namespace": "com.example.core.CoreMapper", "namespace_module": src,
            "target_type": table, "dependency_type": "XML_SQL_DEPENDENCY",
            "operation": operation, "classification": "EXISTING_UNREGISTERED",
            "status": "EXISTING",
            "detail": detail or f"{src} mapper XML references table '{table}' owned by {tgt} at F:{line}"}


def struct(code, detail, severity="WARN"):
    # arch-check.py identify_modules: {code,severity,detail}
    return {"code": code, "severity": severity, "detail": detail}


XMLFILE = "platform/core/src/main/resources/mapper/CoreMapper.xml"


# ---------------------------------------------------------------------------
# F1 — Asset DDL multi-table distinction
# ---------------------------------------------------------------------------
class TestB1AssetDDLMultiTable(unittest.TestCase):
    def _two(self):
        return norm("asset", {"ddl_idempotency_issues": [
            ddl("m/sql/schema.sql", "app_alpha", 1),
            ddl("m/sql/schema.sql", "app_beta", 9)]})

    def test_f1_two_tables_distinct_no_collision(self):
        r = self._two()
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len(r.collisions), 0)
        self.assertEqual(len(ids(r)), 2)
        self.assertTrue(all(f.identity_quality == cf.QUALITY_DERIVED for f in r.findings))

    def test_f1_table_is_semantic_subject(self):
        r = self._two()
        anchors = {lk(f)["semantic_anchor"].get("table") for f in r.findings}
        self.assertEqual(anchors, {"app_alpha", "app_beta"})
        self.assertEqual({lk(f)["target_entity"] for f in r.findings},
                         {"app_alpha", "app_beta"})
        # line number must NOT be an identity component
        for f in r.findings:
            self.assertNotIn("line", lk(f)["semantic_anchor"])

    def test_f1_line_change_id_stable(self):
        a = norm("asset", {"ddl_idempotency_issues": [ddl("m/sql/s.sql", "app_a", 1)]})
        b = norm("asset", {"ddl_idempotency_issues": [ddl("m/sql/s.sql", "app_a", 999)]})
        self.assertEqual(a.findings[0].finding_id, b.findings[0].finding_id)

    def test_f1_unrelated_edit_id_stable(self):
        base = norm("asset", {"ddl_idempotency_issues": [ddl("m/sql/s.sql", "app_a", 1)]})
        # add an unrelated second table; app_a's identity must not move
        more = norm("asset", {"ddl_idempotency_issues": [
            ddl("m/sql/s.sql", "app_a", 1), ddl("m/sql/s.sql", "app_z", 50)]})
        a_id = base.findings[0].finding_id
        kept = [f.finding_id for f in more.findings if lk(f)["target_entity"] == "app_a"]
        self.assertEqual(kept, [a_id])

    def test_f1_cross_scan_id_stable(self):
        self.assertEqual(ids(self._two()), ids(self._two()))

    def test_f1_project_id_isolation(self):
        art = {"ddl_idempotency_issues": [ddl("m/sql/s.sql", "app_a", 1)]}
        a = norm("asset", art, project_id="proj-A")
        b = norm("asset", art, project_id="proj-B")
        self.assertTrue(ids(a).isdisjoint(ids(b)))

    def test_f1_truly_indistinguishable_downgrades_ambiguous(self):
        # file-level issue with neither table nor statement: two observations in one
        # file cannot be told apart -> AMBIGUOUS, no fabricated finding_id (§4.7).
        e = {"file": "m/sql/s.sql", "line": 1, "issue": "UNKNOWN_STATEMENT_SPLIT",
             "dialect_check": "UNKNOWN", "reason": "split"}
        e2 = dict(e, line=40)
        r = norm("asset", {"ddl_idempotency_issues": [e, e2]})
        self.assertGreater(len(r.collisions), 0)
        for f in r.findings:
            self.assertEqual(f.identity_quality, cf.QUALITY_AMBIGUOUS)
            self.assertIsNone(f.finding_id)


# ---------------------------------------------------------------------------
# Seed historical afid1 compatibility (anchor must stay {issue, statement})
# ---------------------------------------------------------------------------
class TestB1SeedHistoricalCompat(unittest.TestCase):
    def test_seed_afid1_matches_historical_formula(self):
        st = "INSERT INTO t_a VALUES (1)"
        r = norm("asset", {"seed_uniqueness_issues": [seed("m/sql/seed.sql", st, 1)]})
        f = r.findings[0]
        historical = cf.build_logical_key(
            project_id=P, checker_id="asset", rule_id=None,
            finding_kind="ASSET_SEED_UNIQUENESS", module_id=None,
            resource_path="m/sql/seed.sql",
            semantic_anchor={"issue": "NO_IDEMPOTENCY_GENERIC", "statement": st},
            target_entity=None, operation=None)
        self.assertEqual(lk(f), historical)
        self.assertEqual(f.finding_id, cf.finding_id_from_logical_key(historical))

    def test_seed_anchor_has_no_table_subject(self):
        r = norm("asset", {"seed_uniqueness_issues": [seed("m/sql/seed.sql", "INSERT INTO t VALUES (1)")]})
        anchor = lk(r.findings[0])["semantic_anchor"]
        self.assertNotIn("table", anchor)
        self.assertIsNone(lk(r.findings[0])["target_entity"])

    def test_seed_two_statements_still_distinct(self):
        r = norm("asset", {"seed_uniqueness_issues": [
            seed("m/sql/seed.sql", "INSERT INTO t_a VALUES (1)", 1),
            seed("m/sql/seed.sql", "INSERT INTO t_b VALUES (2)", 2)]})
        self.assertEqual(len(r.collisions), 0)
        self.assertEqual(len(ids(r)), 2)


# ---------------------------------------------------------------------------
# F2 — Arch XML multi-SQL aggregation
# ---------------------------------------------------------------------------
class TestB1ArchXMLAggregation(unittest.TestCase):
    def test_f2_two_sql_same_table_aggregate_to_one(self):
        r = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4),
                                       xml(XMLFILE, "app_biz", 12)],
                          "structure_findings": []})
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(len(r.collisions), 0)
        f = r.findings[0]
        self.assertEqual(f.identity_quality, cf.QUALITY_EXACT)
        self.assertIsNotNone(f.finding_id)
        occ = ev(f)["sql_occurrences"]
        self.assertEqual(len(occ), 2)
        self.assertEqual({o["line"] for o in occ}, {4, 12})

    def test_f2_aggregation_preserves_every_raw_payload(self):
        r = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4),
                                       xml(XMLFILE, "app_biz", 12)],
                          "structure_findings": []})
        occ = ev(r.findings[0])["sql_occurrences"]
        self.assertEqual({o["raw"]["line"] for o in occ}, {4, 12})

    def test_f2_different_table_distinct(self):
        r = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4),
                                       xml(XMLFILE, "app_other", 8)],
                          "structure_findings": []})
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len(r.collisions), 0)
        self.assertEqual(len(ids(r)), 2)

    def test_f2_different_operation_distinct(self):
        r = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4, "WRITE"),
                                       xml(XMLFILE, "app_biz", 8, "READ")],
                          "structure_findings": []})
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len(ids(r)), 2)

    def test_f2_aggregation_order_independent(self):
        a = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4),
                                       xml(XMLFILE, "app_biz", 12)], "structure_findings": []})
        b = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 12),
                                       xml(XMLFILE, "app_biz", 4)], "structure_findings": []})
        self.assertEqual(a.findings[0].finding_id, b.findings[0].finding_id)
        self.assertEqual(ev(a.findings[0])["sql_occurrences"],
                         ev(b.findings[0])["sql_occurrences"])

    def test_f2_line_change_id_stable(self):
        a = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4)], "structure_findings": []})
        b = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 400)], "structure_findings": []})
        self.assertEqual(a.findings[0].finding_id, b.findings[0].finding_id)

    def test_f2_single_occurrence_passes_through_verbatim(self):
        raw = xml(XMLFILE, "app_biz", 4)
        r = norm("arch", {"findings": [raw], "structure_findings": []})
        self.assertEqual(thaw(r.findings[0].raw), raw)
        self.assertNotIn("sql_occurrences", ev(r.findings[0]))

    def test_f2_java_dependency_duplicates_still_collide(self):
        # Java edges keep per-edge identity; same-key distinct evidence -> collision
        # (preserves §9-G / test_G semantics; aggregation is XML-only).
        j = {"rule": "ARCH-002", "source_module": "core", "target_module": "biz",
             "file": "platform/core/src/main/java/com/example/core/A.java", "line": 1,
             "target_type": "CLASS", "target_class_fqn": "com.example.biz.B",
             "dependency_type": "IMPORT", "operation": None,
             "classification": "EXISTING_UNREGISTERED", "status": "EXISTING", "detail": "d1"}
        r = norm("arch", {"findings": [j, dict(j, line=2, detail="d2")],
                          "structure_findings": []})
        self.assertGreater(len(r.collisions), 0)


# ---------------------------------------------------------------------------
# F3 / F4 — Arch Structure multi-module distinction
# ---------------------------------------------------------------------------
class TestB1StructureMultiModule(unittest.TestCase):
    def test_f3_module_empty_two_modules_distinct(self):
        r = norm("arch", {"findings": [], "structure_findings": [
            struct("MODULE_EMPTY", "java module mod_a has no java files under its source roots"),
            struct("MODULE_EMPTY", "java module mod_b has no java files under its source roots")]})
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len(r.collisions), 0)
        self.assertEqual(len(ids(r)), 2)
        self.assertEqual({lk(f)["module_id"] for f in r.findings}, {"mod_a", "mod_b"})

    def test_f4_undeclared_maven_two_modules_distinct(self):
        r = norm("arch", {"findings": [], "structure_findings": [
            struct("UNDECLARED_MAVEN_MODULE", "Maven leaf mod_x (artifact-x) is not declared in config; not scanned", "INFO"),
            struct("UNDECLARED_MAVEN_MODULE", "Maven leaf mod_y (artifact-y) is not declared in config; not scanned", "INFO")]})
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len(r.collisions), 0)
        self.assertEqual(len(ids(r)), 2)
        self.assertEqual({lk(f)["module_id"] for f in r.findings}, {"mod_x", "mod_y"})

    def test_structure_other_code_detail_discriminates(self):
        # codes without a parseable module subject still distinguish via detail
        r = norm("arch", {"findings": [], "structure_findings": [
            struct("CONFIG_WARNING", "ownership overlap on table app_a"),
            struct("CONFIG_WARNING", "ownership overlap on table app_b")]})
        self.assertEqual(len(r.findings), 2)
        self.assertEqual(len(ids(r)), 2)

    def test_structure_cross_scan_id_stable(self):
        art = {"findings": [], "structure_findings": [
            struct("MODULE_EMPTY", "java module mod_a has no java files under its source roots")]}
        self.assertEqual(ids(norm("arch", art)), ids(norm("arch", art)))

    def test_structure_project_id_isolation(self):
        art = {"findings": [], "structure_findings": [
            struct("MODULE_EMPTY", "java module mod_a has no java files under its source roots")]}
        self.assertTrue(ids(norm("arch", art, project_id="A")).isdisjoint(
            ids(norm("arch", art, project_id="B"))))

    def test_structure_same_module_same_detail_is_duplicate_not_collision(self):
        s = struct("MODULE_EMPTY", "java module mod_a has no java files under its source roots")
        r = norm("arch", {"findings": [], "structure_findings": [s, dict(s)]})
        # identical raw -> §9-A duplicate collapse, single finding, no collision
        self.assertEqual(len(r.collisions), 0)
        self.assertEqual(len(r.findings), 1)


# ---------------------------------------------------------------------------
# F5 — cross-checker isolation + historical baseline lock
# ---------------------------------------------------------------------------
class TestB1CrossCheckerAndBaseline(unittest.TestCase):
    def test_f5_arch_mapper_same_table_isolated(self):
        a = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4)], "structure_findings": []})
        m = norm("mapper", {"findings": [{
            "rule_id": "ARCH-003", "source_module": "core", "target_module": "biz",
            "table": "app_biz", "operation": "WRITE", "classification": "EXISTING_UNREGISTERED",
            "file": XMLFILE, "line": 4, "sql_id": "insertBiz", "evidence": "INSERT INTO app_biz"}],
            "structure_findings": []})
        self.assertTrue(ids(a).isdisjoint(ids(m)))

    def test_dependency_historical_afid1_unchanged(self):
        arch = norm("arch", load("arch"), project_id="fixture-project")
        self.assertEqual(
            arch.findings[0].finding_id,
            "afid1:5c469bfb04b32af23602118b432db571d4cfe122182bd5fbf730113b8207e5bf")

    def test_identity_version_unchanged(self):
        self.assertEqual(cf.IDENTITY_VERSION, "aegis-finding-id/1")

    def test_identity_and_evidence_digest_separated(self):
        # changing only display evidence (line/detail) must not move afid1
        a = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 4, detail="alpha")],
                          "structure_findings": []})
        b = norm("arch", {"findings": [xml(XMLFILE, "app_biz", 77, detail="beta")],
                          "structure_findings": []})
        self.assertEqual(a.findings[0].finding_id, b.findings[0].finding_id)
        self.assertNotEqual(a.findings[0].evidence.evidence_digest,
                            b.findings[0].evidence.evidence_digest)


if __name__ == "__main__":
    unittest.main()