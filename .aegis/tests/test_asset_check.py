#!/usr/bin/env python3
"""AEGIS v1.1 P2-D — project-aware Asset Checker tests (EQ-09).

All fixtures are temporary projects under tempfile; NOTHING depends on a real
business database (zichan) or project tree. Four project shapes (task §9):
  A. Java + MyBatis
  B. JavaScript / TypeScript
  C. Python
  D. multi-module mixed

Behavioural tests run the REAL checker as a subprocess and read back the artifacts
it writes (phase3-asset-gate.json + legacy p3a-scan.json), then feed the real
stdout/exit-code to the FROZEN gate.classify_gate("asset", ...) — the frozen
consumer contract is what is asserted, not an in-process shortcut.

Covers task §9 items 1-20, task §10 gate linkage, baseline compatibility and the
production-purity guarantee (no self-fabricated MISSING).
"""
import importlib.util
import json
import os
import atexit
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "asset-check.py"

# §6 unified cleanup: every Project fixture registers its own temp dir here;
# all are removed at interpreter exit. Only dirs THIS suite creates are tracked
# (never another session's hermes-verify residue). New tests may also bind a
# Project to a TestCase via addCleanup(p.cleanup) for per-test determinism.
_PROJECT_TMP_DIRS = []


def _cleanup_project_tmp_dirs():
    for d in _PROJECT_TMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup_project_tmp_dirs)

_spec = importlib.util.spec_from_file_location("asset_check_under_test", SCRIPT)
ac = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ac)

# Frozen consumer (read-only): verify the real gate contract is honoured.
_gate_spec = importlib.util.spec_from_file_location(
    "gate_check_frozen_asset", HERE.parent / "scripts" / "gate-check.py")
gate = importlib.util.module_from_spec(_gate_spec)
_gate_spec.loader.exec_module(gate)

ART_REL = ".aegis/assessments/architecture/phase3-asset-gate.json"
LEG_REL = ".aegis/assessments/architecture/p3a-scan.json"


def module_yaml(mid, path, kind="java", test_roots=("src/test/java",),
                source_roots=("src/main/java",), owned_tables=(), mapper_roots=()):
    lines = [f"  - module_id: {mid}", f'    module_path: "{path}"', f"    kind: {kind}"]
    if source_roots:
        lines.append("    source_roots: [" + ", ".join(f'"{s}"' for s in source_roots) + "]")
    if test_roots:
        lines.append("    test_roots: [" + ", ".join(f'"{s}"' for s in test_roots) + "]")
    if mapper_roots:
        lines.append("    mapper_roots: [" + ", ".join(f'"{s}"' for s in mapper_roots) + "]")
    if owned_tables:
        lines.append("    owned_tables: [" + ", ".join(f'"{t}"' for t in owned_tables) + "]")
    return "\n".join(lines) + "\n"


class Project:
    """Temporary fixture project builder (no real project tree)."""

    def __init__(self, pid="fixture"):
        # Boundary tests create files beside the project. Each fixture owns its
        # parent too, even when multiple interpreters use the same system temp.
        self._sandbox = Path(tempfile.mkdtemp(prefix="p2d_" + pid + "_"))
        self.tmp = self._sandbox / "project"
        self.tmp.mkdir()
        self.pid = pid
        self.modules = []
        _PROJECT_TMP_DIRS.append(str(self._sandbox))

    def cleanup(self):
        """Remove this fixture's own temp dir (for unittest addCleanup)."""
        shutil.rmtree(self._sandbox, ignore_errors=True)

    def put(self, rel, content):
        f = self.tmp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
        return f

    def add_module(self, mid, path, **kw):
        self.modules.append(module_yaml(mid, path, **kw))
        return self

    def write_config(self):
        cfg = (f"schema_version: 1\nproject:\n  project_id: \"{self.pid}\"\n"
               f"  project_name: \"{self.pid}\"\n  root: \"..\"\n"
               "technology:\n  java: {enabled: true, build_tool: maven}\nmodules:\n")
        cfg += "".join(self.modules)
        return self.put(".aegis/aegis-project.yaml", cfg)

    def scan(self, cwd=None, json_out=False, config=None):
        cfg = config or self.write_config()
        cmd = [sys.executable, str(SCRIPT), "scan", "--config", str(cfg)]
        if json_out:
            cmd.append("--json")
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
        return self._collect(r)

    def scan_default(self, cwd=None):
        """Mirror gate.run_asset_check(): NO args, NO --config, cwd = project root."""
        self.write_config()
        r = subprocess.run([sys.executable, str(SCRIPT)],
                           capture_output=True, text=True, cwd=cwd or str(self.tmp))
        return self._collect(r)

    def _collect(self, r):
        art = self.tmp / ART_REL
        leg = self.tmp / LEG_REL
        return {
            "rc": r.returncode, "stdout": r.stdout, "stderr": r.stderr,
            "art": json.loads(art.read_text()) if art.is_file() else None,
            "legacy": json.loads(leg.read_text()) if leg.is_file() else None,
        }

    def classify(self, res):
        cr = {"status": "PASS" if res["rc"] == 0 else "FAIL",
              "output": res["stdout"][:5000], "exit_code": res["rc"]}
        return gate.classify_gate("asset", cr, "ci")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.tmp), *args],
                              capture_output=True, text=True)


def java_test(body, name="DemoTest"):
    return f"class {name} {{\n{body}\n}}\n"


# ---- Fixture A: Java + MyBatis ---------------------------------------------

class TestJavaMyBatis(unittest.TestCase):
    def make(self, pid="java"):
        p = Project(pid)
        p.add_module("system", "ruoyi-system", kind="java",
                     test_roots=("src/test/java",), mapper_roots=("src/main/resources/mapper",),
                     owned_tables=("t_demo",))
        return p

    def test_01_reference_existing_sql_pass(self):
        p = self.make()
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n"
                              "INSERT IGNORE INTO t_demo VALUES (1);\n")
        p.put("ruoyi-system/src/test/java/DemoTest.java",
              java_test('  String f = "sql/seed.sql";'))
        res = p.scan()
        self.assertEqual(res["art"]["execution_status"], "PASS")
        self.assertEqual(res["art"]["references_found"], 1)
        self.assertEqual(res["art"]["missing_fixtures"], [])
        self.assertIn("sql/seed.sql", res["art"]["reverse_index"])
        self.assertEqual(p.classify(res), "PASS")

    def test_02_reference_missing_sql_review(self):
        p = self.make()
        p.put("ruoyi-system/src/test/java/DemoTest.java",
              java_test('  String f = "sql/absent.sql";'))
        res = p.scan()
        self.assertEqual(res["art"]["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertTrue(res["art"]["missing_fixtures"])
        self.assertIn("NEW missing", res["stdout"][:5000])
        self.assertEqual(p.classify(res), "REVIEW")

    def test_03_multiple_tests_same_resource(self):
        p = self.make()
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("ruoyi-system/src/test/java/ATest.java", java_test('  String f="sql/seed.sql";', "ATest"))
        p.put("ruoyi-system/src/test/java/BTest.java", java_test('  String f="sql/seed.sql";', "BTest"))
        res = p.scan()
        consumers = res["art"]["reverse_index"]["sql/seed.sql"]
        self.assertEqual(len(consumers), 2)

    def test_04_same_name_different_dirs(self):
        p = self.make()
        p.put("sql/a/seed.sql", "CREATE TABLE IF NOT EXISTS t_a (id INT);\n")
        p.put("sql/b/seed.sql", "CREATE TABLE IF NOT EXISTS t_b (id INT);\n")
        p.put("ruoyi-system/src/test/java/FullTest.java",
              java_test('  String x="sql/a/seed.sql"; String y="sql/b/seed.sql";', "FullTest"))
        p.put("ruoyi-system/src/test/java/BareTest.java",
              java_test('  String z="seed.sql";', "BareTest"))
        res = p.scan()
        ri = res["art"]["reverse_index"]
        self.assertIn("sql/a/seed.sql", ri)
        self.assertIn("sql/b/seed.sql", ri)
        # F-45: bare basename must NOT resolve (suffix/basename guessing removed);
        # it is flagged MISSING rather than silently picked or suffix-ambiguous.
        self.assertNotIn("seed.sql", ri)
        bare_missing = [m for m in res["art"]["missing_fixtures"]
                        if m["reference"] == "seed.sql"]
        self.assertTrue(bare_missing)

    def test_05_wildcard_reference(self):
        p = self.make()
        p.put("sql/one.sql", "CREATE TABLE IF NOT EXISTS t_one (id INT);\n")
        p.put("sql/two.sql", "CREATE TABLE IF NOT EXISTS t_two (id INT);\n")
        p.put("ruoyi-system/src/test/java/WTest.java",
              java_test('  void m() throws Exception { Files.newDirectoryStream(sqlDir(), "*.sql"); }', "WTest"))
        res = p.scan()
        self.assertTrue(res["art"]["wildcard_consumers"])
        matches = res["art"]["wildcard_consumers"][0]["matches"]
        self.assertIn("sql/one.sql", matches)
        self.assertIn("sql/two.sql", matches)

    def test_06_ddl_table_identification(self):
        p = self.make()
        p.put("sql/schema.sql", "CREATE TABLE t_demo (id INT);\nALTER TABLE t_demo ADD c INT;\n"
                                "CREATE VIEW v_demo AS SELECT 1;\n")
        p.put("ruoyi-system/src/test/java/T.java", java_test('  String f="sql/schema.sql";', "T"))
        res = p.scan()
        own = res["art"]["ddl_ownership"]
        self.assertIn("t_demo", own)
        self.assertIn("v_demo", own)

    def test_07_owned_tables_correspondence(self):
        p = self.make()
        p.put("sql/schema.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("ruoyi-system/src/test/java/T.java", java_test('  String f="sql/schema.sql";', "T"))
        res = p.scan()
        entry = res["art"]["ddl_ownership"]["t_demo"]
        self.assertEqual(entry["owners"], ["system"])
        self.assertFalse(entry["unknown_owner"])

    def test_08_unknown_table_owner(self):
        p = self.make()
        p.put("sql/schema.sql", "CREATE TABLE IF NOT EXISTS t_orphan (id INT);\n")
        p.put("ruoyi-system/src/test/java/T.java", java_test('  String f="sql/schema.sql";', "T"))
        res = p.scan()
        self.assertTrue(res["art"]["ddl_ownership"]["t_orphan"]["unknown_owner"])
        self.assertEqual(res["art"]["summary"]["unknown_owner_tables"], 1)

    def test_09_seed_idempotency(self):
        p = self.make()
        p.put("sql/bad.sql", "INSERT INTO t_demo VALUES (1);\n")
        p.put("sql/good.sql", "INSERT IGNORE INTO t_demo VALUES (1);\n")
        p.put("ruoyi-system/src/test/java/T.java",
              java_test('  String a="sql/bad.sql"; String b="sql/good.sql";', "T"))
        res = p.scan()
        files = {i["file"] for i in res["art"]["seed_issues"]}
        self.assertIn("sql/bad.sql", files)
        self.assertNotIn("sql/good.sql", files)

    def test_10_ddl_idempotency(self):
        p = self.make()
        p.put("sql/bad.sql", "CREATE TABLE t_demo (id INT);\n")
        p.put("sql/good.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("ruoyi-system/src/test/java/T.java",
              java_test('  String a="sql/bad.sql"; String b="sql/good.sql";', "T"))
        res = p.scan()
        files = {i["file"] for i in res["art"]["ddl_issues"] if i["issue"] == "NO_IF_NOT_EXISTS_GENERIC"}
        self.assertIn("sql/bad.sql", files)
        self.assertNotIn("sql/good.sql", files)

    def test_14_resource_dir_missing_no_crash(self):
        p = self.make()  # no sql/ dir at all
        p.put("ruoyi-system/src/test/java/T.java", java_test('  String f="sql/seed.sql";', "T"))
        res = p.scan()
        self.assertEqual(res["rc"], 0)  # no FileNotFoundError crash
        self.assertTrue(res["art"]["missing_fixtures"])
        self.assertEqual(p.classify(res), "REVIEW")

    def test_18_production_no_self_fabricated_missing(self):
        p = self.make()
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n"
                              "INSERT IGNORE INTO t_demo VALUES (1);\n")
        p.put("ruoyi-system/src/test/java/T.java", java_test('  String f="sql/seed.sql";', "T"))
        res = p.scan()
        self.assertNotIn("nonexistent_new_feature", res["stdout"])
        self.assertEqual(res["art"]["missing_fixtures"], [])
        # second run identical (no index mutation / injection)
        res2 = p.scan()
        self.assertEqual(res["art"]["reverse_index"], res2["art"]["reverse_index"])
        self.assertEqual(res2["art"]["missing_fixtures"], [])


# ---- Fixture B: JavaScript / TypeScript ------------------------------------

class TestJsTs(unittest.TestCase):
    def make(self, pid="js"):
        p = Project(pid)
        p.add_module("web", "web", kind="frontend", test_roots=("test",),
                     source_roots=("src",), owned_tables=())
        return p

    def test_js_reference_existing_json(self):
        p = self.make()
        p.put("web/test/fixtures/data.json", '{"a":1}')
        p.put("web/test/data.test.js", "const d = require('./fixtures/data.json');\n")
        res = p.scan()
        self.assertEqual(res["art"]["execution_status"], "PASS")
        self.assertIn("web/test/fixtures/data.json", res["art"]["reverse_index"])

    def test_ts_readfile_sql_missing(self):
        p = self.make()
        p.put("web/test/db.test.ts", "import fs from 'fs';\nfs.readFileSync('sql/missing.sql');\n")
        res = p.scan()
        self.assertTrue(res["art"]["missing_fixtures"])
        self.assertEqual(p.classify(res), "REVIEW")

    def test_tsx_wildcard_csv(self):
        p = self.make()
        p.put("web/test/fixtures/a.csv", "x,y\n1,2\n")
        p.put("web/test/fixtures/b.csv", "x,y\n3,4\n")
        p.put("web/test/glob.test.tsx", "const g = glob('web/test/fixtures/*.csv');\n")
        res = p.scan()
        self.assertTrue(res["art"]["wildcard_consumers"])
        self.assertEqual(len(res["art"]["wildcard_consumers"][0]["matches"]), 2)


# ---- Fixture C: Python ------------------------------------------------------

class TestPython(unittest.TestCase):
    def make(self, pid="py"):
        p = Project(pid)
        p.add_module("svc", "svc", kind="python", test_roots=("tests",),
                     source_roots=("svc",), owned_tables=("t_py",))
        return p

    def test_py_open_existing_sql(self):
        p = self.make()
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_py (id INT);\n"
                              "INSERT INTO t_py VALUES (1) ON CONFLICT DO NOTHING;\n")
        p.put("svc/tests/test_seed.py", "open('sql/seed.sql').read()\n")
        res = p.scan()
        self.assertEqual(res["art"]["execution_status"], "PASS")
        self.assertIn("sql/seed.sql", res["art"]["reverse_index"])

    def test_py_path_missing_fixture(self):
        p = self.make()
        p.put("svc/tests/test_x.py", "from pathlib import Path\nPath('fixtures/absent.json').read_text()\n")
        res = p.scan()
        self.assertTrue(res["art"]["missing_fixtures"])
        self.assertEqual(p.classify(res), "REVIEW")

    def test_py_read_csv_guard_sqlite(self):
        p = self.make()
        p.put("sql/sqlite.sql", "INSERT OR IGNORE INTO t_py VALUES (1);\n")
        p.put("svc/tests/test_s.py", "import pandas as pd\npd.read_sql('sql/sqlite.sql', con)\n")
        res = p.scan()
        # SQLite INSERT OR IGNORE recognised by generic guard -> no seed issue
        self.assertEqual(res["art"]["seed_issues"], [])
        self.assertEqual(res["art"]["dialect_check_status"], "SKIPPED")


# ---- Fixture D: multi-module mixed + dedup ---------------------------------

class TestMultiModule(unittest.TestCase):
    def test_19_multi_module_path_dedup(self):
        p = Project("multi")
        p.add_module("m1", "m1", kind="java", test_roots=("src/test", "src/test/java"))
        p.put("m1/src/test/java/OnlyTest.java", java_test('  String f="sql/seed.sql";', "OnlyTest"))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_x (id INT);\n")
        res = p.scan()
        self.assertEqual(res["art"]["test_files_scanned"], 1)  # nested roots deduped

    def test_mixed_java_js_python(self):
        p = Project("mixed")
        p.add_module("backend", "backend", kind="java", test_roots=("src/test/java",),
                     owned_tables=("t_b",))
        p.add_module("web", "web", kind="frontend", test_roots=("test",), source_roots=("src",))
        p.add_module("svc", "svc", kind="python", test_roots=("tests",), source_roots=("svc",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_b (id INT);\nINSERT IGNORE INTO t_b VALUES(1);\n")
        p.put("backend/src/test/java/BTest.java", java_test('  String f="sql/seed.sql";', "BTest"))
        p.put("web/test/fixtures/data.json", "{}")
        p.put("web/test/w.test.js", "require('./fixtures/data.json');\n")
        p.put("svc/tests/test_s.py", "open('sql/seed.sql')\n")
        res = p.scan()
        self.assertEqual(res["art"]["test_files_scanned"], 3)
        self.assertEqual(sorted(res["art"]["scanned_modules"]), ["backend", "svc", "web"])
        self.assertEqual(res["art"]["execution_status"], "PASS")
        self.assertEqual(len(res["art"]["reverse_index"]["sql/seed.sql"]), 2)


# ---- dialects, coverage gaps, zero scan, cwd, deletion ---------------------

class TestDialectAndCoverage(unittest.TestCase):
    def test_11_dialect_specific_skipped_generic_runs(self):
        p = Project("dialect")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))
        # MySQL SP guard present -> dialect-specific verdict SKIPPED, not PASS
        p.put("sql/mysql_sp.sql", "DELIMITER //\nCREATE PROCEDURE p() BEGIN SIGNAL SQLSTATE '45000'; END//\n")
        p.put("sql/pg.sql", "INSERT INTO t VALUES (1) ON CONFLICT DO NOTHING;\n")
        p.put("m/src/test/java/T.java",
              java_test('  String a="sql/mysql_sp.sql"; String b="sql/pg.sql";', "T"))
        res = p.scan()
        self.assertEqual(res["art"]["dialect_check_status"], "SKIPPED")
        sp = [i for i in res["art"]["ddl_issues"] if i["issue"] == "MYSQL_SP_GUARD_PRESENT"]
        self.assertTrue(sp)
        self.assertEqual(sp[0]["dialect_check"], "SKIPPED")
        # PostgreSQL ON CONFLICT recognised generically -> no seed issue for pg.sql
        self.assertNotIn("sql/pg.sql", {i["file"] for i in res["art"]["seed_issues"]})

    def test_12_missing_test_root_non_pass(self):
        p = Project("notroot")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))  # dir not created
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        res = p.scan()
        self.assertTrue(res["art"]["missing_test_roots"])
        self.assertFalse(res["art"]["summary"]["coverage_complete"])
        self.assertIn("MISSING test_root", res["stdout"][:5000])
        self.assertNotEqual(p.classify(res), "PASS")

    def test_13_zero_scan_blocked(self):
        p = Project("zero")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))
        (p.tmp / "m/src/test/java").mkdir(parents=True)  # empty test root, no tests
        res = p.scan()
        self.assertEqual(res["art"]["execution_status"], "BLOCKED")
        self.assertNotEqual(res["rc"], 0)
        self.assertNotEqual(p.classify(res), "PASS")

    def test_16_unsupported_test_language_gap(self):
        p = Project("ruby")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))
        p.put("m/src/test/java/legacy_spec.rb", "puts 'hi'\n")
        p.put("m/src/test/java/OkTest.java", java_test('  int x=1;', "OkTest"))
        res = p.scan()
        self.assertTrue(res["art"]["unsupported_details"])
        self.assertEqual(res["art"]["unsupported_details"][0]["extension"], ".rb")
        self.assertIn("MISSING test-language coverage", res["stdout"][:5000])
        self.assertNotEqual(p.classify(res), "PASS")

    def test_17_different_cwd_execution(self):
        p = Project("cwd")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\nINSERT IGNORE INTO t VALUES(1);\n")
        p.put("m/src/test/java/T.java", java_test('  String f="sql/seed.sql";', "T"))
        cfg = p.write_config()
        other = tempfile.mkdtemp(prefix="p2d_elsewhere_")
        res_here = p.scan(cwd=str(p.tmp))
        res_else = p.scan(cwd=other, config=cfg)
        self.assertEqual(res_here["art"]["execution_status"], res_else["art"]["execution_status"])
        self.assertEqual(res_here["art"]["reverse_index"], res_else["art"]["reverse_index"])
        self.assertEqual(res_else["art"]["project_root"], str(p.tmp.resolve()))

    def test_15_deletion_impact_real_git(self):
        p = Project("del")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",), owned_tables=("t_demo",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("m/src/test/java/T.java", java_test('  String f="sql/seed.sql";', "T"))
        p.git("init", "-q")
        p.git("config", "user.email", "t@t")
        p.git("config", "user.name", "t")
        p.git("add", "-A")
        p.git("commit", "-qm", "init")
        # stage a real deletion of the referenced asset
        os.remove(p.tmp / "sql/seed.sql")
        p.git("add", "-A")
        res = p.scan()
        impacts = res["art"]["deletion_impacts"]
        self.assertTrue(any(i["deleted_path"] == "sql/seed.sql" for i in impacts))
        # the broken reference is surfaced (gate safety holds) ...
        self.assertTrue(any(m.get("resolved_path") == "sql/seed.sql"
                            or m.get("reference") == "sql/seed.sql"
                            for m in res["art"]["missing_fixtures"]))
        self.assertIn("NEW missing", res["stdout"][:5000])
        self.assertEqual(p.classify(res), "REVIEW")
        # NOTE: deletion_impacts[].consumers link is a known gap in the concurrent
        # implementation (build_deletion_impacts only reads reverse_index, so a ref
        # that broke because its asset was deleted loses its consumer list). Tracked
        # as an unresolved issue in docs/aegis-v1.1-p2d-asset-checker-report.md; the
        # implementation file is owned by another session and is NOT modified here.


# ---- gate linkage (§10) + output protocol (§8) + baseline ------------------

class TestGateAndProtocol(unittest.TestCase):
    def test_20_artifact_completeness_and_baseline_keys(self):
        p = Project("proto")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",), owned_tables=("t_demo",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\nINSERT IGNORE INTO t_demo VALUES(1);\n")
        p.put("m/src/test/java/T.java", java_test('  String f="sql/seed.sql";', "T"))
        res = p.scan()
        art = res["art"]
        required = ["checker", "version", "execution_status", "summary", "scanned_modules",
                    "test_files_scanned", "assets_scanned", "references_found", "missing_fixtures",
                    "deletion_impacts", "ddl_ownership", "seed_issues", "ddl_issues",
                    "unsupported_details", "reasons"]
        for k in required:
            self.assertIn(k, art)
        self.assertEqual(art["checker"], "asset")
        # legacy artifact independently readable + the five baseline keys present
        leg = res["legacy"]
        for k in ["reverse_index", "wildcard_consumers", "missing_fixtures",
                  "seed_uniqueness_issues", "ddl_idempotency_issues"]:
            self.assertIn(k, leg)
        self.assertIsInstance(leg["reverse_index"], dict)

    def test_gate_default_no_arg_invocation(self):
        p = Project("dflt")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",), owned_tables=("t",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\nINSERT IGNORE INTO t VALUES(1);\n")
        p.put("m/src/test/java/T.java", java_test('  String f="sql/seed.sql";', "T"))
        res = p.scan_default()  # exactly how gate calls it
        self.assertIsNotNone(res["art"])
        self.assertEqual(res["art"]["execution_status"], "PASS")
        self.assertEqual(p.classify(res), "PASS")

    def test_gate_config_missing_non_pass(self):
        p = Project("nocfg")
        r = subprocess.run([sys.executable, str(SCRIPT), "scan", "--config",
                            str(p.tmp / "nope.yaml")], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        cr = {"status": "FAIL", "output": r.stdout[:5000], "exit_code": r.returncode}
        self.assertNotEqual(gate.classify_gate("asset", cr, "ci"), "PASS")

    def test_gate_stdout_truncation_keeps_markers(self):
        p = Project("many")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))
        body = "\n".join(f'  String f{i}="sql/absent_{i}.sql";' for i in range(60))
        p.put("m/src/test/java/ManyTest.java", java_test(body, "ManyTest"))
        res = p.scan()
        self.assertIn("NEW missing", res["stdout"][:5000])
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertEqual(len(res["art"]["missing_fixtures"]), 60)  # full list in artifact

    def test_self_test_mode_no_real_asset_mutation(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "test"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("self_test (temp project): PASS", r.stdout)
        self.assertNotIn("nonexistent_new_feature", r.stdout)

    def test_disabled_checker_skipped(self):
        p = Project("off")
        p.add_module("m", "m", kind="java", test_roots=("src/test/java",))
        cfg = p.write_config()
        cfg.write_text(cfg.read_text() + "governance:\n  checker_settings:\n    asset: {enabled: false}\n")
        res = p.scan(config=cfg)
        self.assertEqual(res["art"]["execution_status"], "SKIPPED")


# ---- P2-D.1: asset integrity & deletion impact (F-40/41/42/43) -------------
import shutil


class TestP2D1Integrity(unittest.TestCase):
    """Hardening tests: path boundary, per-statement SQL idempotency, deletion
    consumer recovery. All fixtures temporary; no real business database."""

    def make(self, pid="p2d1", owned=("t",)):
        p = Project(pid)
        p.add_module("system", "ruoyi-system", kind="java",
                     test_roots=("src/test/java",), owned_tables=owned)
        return p

    def test_parallel_projects_do_not_share_external_candidates(self):
        first, second = self.make("dotdot"), self.make("dotdot")
        self.assertNotEqual(first.tmp.parent, second.tmp.parent)

    def _java(self, p, ref, name="DemoTest"):
        p.put("ruoyi-system/src/test/java/%s.java" % name,
              java_test('  String f = "%s";' % ref, name))

    def _git_init(self, p):
        p.git("init", "-q")
        p.git("config", "user.email", "t@t.local")
        p.git("config", "user.name", "tester")
        p.git("add", "-A")
        p.git("commit", "-q", "-m", "init")

    # -- F-40: path boundary -------------------------------------------------
    def test_f40_external_absolute_path_non_pass(self):
        ext = Path(tempfile.mkdtemp(prefix="p2d1_ext_"))
        try:
            (ext / "x.sql").write_text("CREATE TABLE IF NOT EXISTS t (id INT);\n")
            p = self.make("abs")
            self._java(p, str(ext / "x.sql"))
            res = p.scan()
            self.assertNotEqual(res["art"]["execution_status"], "PASS")
            self.assertTrue(res["art"]["out_of_bounds"])
            self.assertNotIn(str(ext / "x.sql"), res["art"]["reverse_index"])
            self.assertIn("out-of-bounds", res["stdout"][:5000])
            self.assertNotEqual(p.classify(res), "PASS")
        finally:
            shutil.rmtree(ext, ignore_errors=True)

    def test_f40_dotdot_escape_non_pass(self):
        p = self.make("dotdot")
        ext = p.tmp.parent / (p.pid + "_sibling")
        ext.mkdir(exist_ok=True)
        try:
            (ext / "x.sql").write_text("CREATE TABLE IF NOT EXISTS t (id INT);\n")
            self._java(p, "../%s/x.sql" % ext.name)
            res = p.scan()
            self.assertTrue(res["art"]["out_of_bounds"])
            self.assertNotEqual(res["art"]["execution_status"], "PASS")
            self.assertNotEqual(p.classify(res), "PASS")
        finally:
            shutil.rmtree(ext, ignore_errors=True)

    def test_f40_external_symlink_non_pass(self):
        ext = Path(tempfile.mkdtemp(prefix="p2d1_ext_"))
        try:
            target = ext / "real.sql"
            target.write_text("CREATE TABLE IF NOT EXISTS t (id INT);\n")
            p = self.make("extlink")
            link = p.put("sql/link.sql", "")
            link.unlink()
            os.symlink(str(target), str(link))
            self._java(p, "sql/link.sql")
            res = p.scan()
            self.assertTrue(res["art"]["out_of_bounds"])
            self.assertNotEqual(res["art"]["execution_status"], "PASS")
            self.assertNotEqual(p.classify(res), "PASS")
        finally:
            shutil.rmtree(ext, ignore_errors=True)

    def test_f40_internal_symlink_resolved_pass(self):
        p = self.make("intlink")
        p.put("sql/real.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n"
                              "INSERT IGNORE INTO t VALUES (1);\n")
        link = p.put("sql/link.sql", "")
        link.unlink()
        os.symlink(str(p.tmp / "sql" / "real.sql"), str(link))
        self._java(p, "sql/link.sql")
        res = p.scan()
        self.assertEqual(res["art"]["execution_status"], "PASS")
        self.assertTrue(res["art"]["reverse_index"])    # resolved to internal target
        self.assertEqual(res["art"]["out_of_bounds"], [])
        self.assertEqual(p.classify(res), "PASS")

    def test_f40_nested_symlinks(self):
        ext = Path(tempfile.mkdtemp(prefix="p2d1_ext_"))
        try:
            (ext / "real.sql").write_text("CREATE TABLE IF NOT EXISTS t (id INT);\n")
            p = self.make("nest")
            p.put("sql/a.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n"
                               "INSERT IGNORE INTO t VALUES (1);\n")
            l1 = p.put("sql/l1.sql", ""); l1.unlink()
            os.symlink(str(p.tmp / "sql" / "a.sql"), str(l1))
            l2 = p.put("sql/l2.sql", ""); l2.unlink()
            os.symlink(str(l1), str(l2))                 # nested internal
            le = p.put("sql/le.sql", ""); le.unlink()
            os.symlink(str(ext / "real.sql"), str(le))   # external
            ln = p.put("sql/ln.sql", ""); ln.unlink()
            os.symlink(str(le), str(ln))                 # nested external
            self._java(p, "sql/l2.sql", "Inner")
            self._java(p, "sql/ln.sql", "Outer")
            res = p.scan()
            self.assertTrue(res["art"]["reverse_index"])  # nested internal resolved
            ob_refs = {o["reference"] for o in res["art"]["out_of_bounds"]}
            self.assertIn("sql/ln.sql", ob_refs)
            self.assertNotEqual(p.classify(res), "PASS")
        finally:
            shutil.rmtree(ext, ignore_errors=True)

    def test_f40_nonexistent_lexical_path_missing_not_resolved(self):
        p = self.make("ghost")
        self._java(p, "sql/does_not_exist.sql", "G1")
        self._java(p, "../ghost_dir/none.sql", "G2")
        res = p.scan()
        refs = {m["reference"] for m in res["art"]["missing_fixtures"]}
        self.assertIn("sql/does_not_exist.sql", refs)
        self.assertEqual(res["art"]["out_of_bounds"], [])  # absent != out-of-bounds
        self.assertNotEqual(res["art"]["execution_status"], "PASS")
        self.assertEqual(p.classify(res), "REVIEW")

    # -- F-41: per-statement INSERT idempotency ------------------------------
    def test_f41_mixed_insert_flags_only_unsafe_with_line(self):
        p = self.make("ins", owned=("t_a", "t_b"))
        p.put("sql/seed.sql", "INSERT IGNORE INTO t_a VALUES (1);\n"
                              "INSERT INTO t_b VALUES (2);\n")
        self._java(p, "sql/seed.sql")
        res = p.scan()
        issues = res["art"]["seed_uniqueness_issues"]
        generic = [i for i in issues if i["issue"] == "NO_IDEMPOTENCY_GENERIC"]
        self.assertEqual(len(generic), 1)               # safe stmt not flagged
        self.assertEqual(generic[0]["line"], 2)         # line preserved
        self.assertEqual(generic[0]["file"], "sql/seed.sql")
        self.assertNotEqual(res["art"]["execution_status"], "PASS")
        self.assertNotEqual(p.classify(res), "PASS")

    def test_f41_all_guarded_insert_no_issue(self):
        p = self.make("insok", owned=("t_a", "t_b"))
        p.put("sql/seed.sql", "INSERT IGNORE INTO t_a VALUES (1);\n"
                              "INSERT INTO t_b VALUES (2) ON CONFLICT DO NOTHING;\n")
        self._java(p, "sql/seed.sql")
        res = p.scan()
        self.assertEqual(res["art"]["seed_uniqueness_issues"], [])
        self.assertEqual(res["art"]["execution_status"], "PASS")

    # -- F-42: per-statement CREATE TABLE idempotency ------------------------
    def test_f42_mixed_create_flags_only_plain_with_line(self):
        p = self.make("ddl", owned=("t_a", "t_b"))
        p.put("sql/schema.sql", "CREATE TABLE IF NOT EXISTS t_a (id INT);\n"
                                "CREATE TABLE t_b (id INT);\n")
        self._java(p, "sql/schema.sql")
        res = p.scan()
        issues = [i for i in res["art"]["ddl_idempotency_issues"]
                  if i["issue"] == "NO_IF_NOT_EXISTS_GENERIC"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["table"], "t_b")
        self.assertEqual(issues[0]["line"], 2)
        self.assertNotEqual(p.classify(res), "PASS")

    def test_f42_comment_and_string_if_not_exists_no_mask(self):
        p = self.make("ddlmask", owned=("t_b", "t_c"))
        p.put("sql/schema.sql",
              "-- IF NOT EXISTS\n"
              "CREATE TABLE t_b (id INT);\n"
              "INSERT IGNORE INTO t_c VALUES ('IF NOT EXISTS');\n")
        self._java(p, "sql/schema.sql")
        res = p.scan()
        tables = {i["table"] for i in res["art"]["ddl_idempotency_issues"]
                  if i["issue"] == "NO_IF_NOT_EXISTS_GENERIC"}
        self.assertIn("t_b", tables)                    # comment did not mask
        self.assertNotEqual(p.classify(res), "PASS")

    def test_f42_later_safe_create_does_not_mask_earlier(self):
        p = self.make("ddlorder", owned=("t_a", "t_b"))
        p.put("sql/schema.sql", "CREATE TABLE t_a (id INT);\n"
                                "CREATE TABLE IF NOT EXISTS t_b (id INT);\n")
        self._java(p, "sql/schema.sql")
        res = p.scan()
        tables = {i["table"] for i in res["art"]["ddl_idempotency_issues"]
                  if i["issue"] == "NO_IF_NOT_EXISTS_GENERIC"}
        self.assertEqual(tables, {"t_a"})

    def test_f42_multiline_create_detected(self):
        p = self.make("ddlml", owned=("t_b",))
        p.put("sql/schema.sql", "CREATE TABLE\n  t_b\n  (id INT);\n")
        self._java(p, "sql/schema.sql")
        res = p.scan()
        tables = {i["table"] for i in res["art"]["ddl_idempotency_issues"]
                  if i["issue"] == "NO_IF_NOT_EXISTS_GENERIC"}
        self.assertIn("t_b", tables)

    # -- F-41/F-42: UNKNOWN complex SQL must not fake PASS -------------------
    def test_unknown_complex_sql_non_pass(self):
        p = self.make("unk", owned=("t",))
        p.put("sql/proc.sql", "DELIMITER //\nCREATE PROCEDURE p() BEGIN\n"
                              "INSERT INTO t VALUES (1); END//\n")
        self._java(p, "sql/proc.sql")
        res = p.scan()
        self.assertNotEqual(res["art"]["execution_status"], "PASS")
        seed_unknown = [i for i in res["art"]["seed_uniqueness_issues"]
                        if i.get("dialect_check") == "UNKNOWN"]
        self.assertTrue(seed_unknown)
        self.assertIn("UNKNOWN", res["stdout"][:5000])
        self.assertNotEqual(p.classify(res), "PASS")

    # -- F-43: deletion consumer recovery ------------------------------------
    def test_f43_deleted_consumer_recovery(self):
        p = self.make("del")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n"
                              "INSERT IGNORE INTO t VALUES (1);\n")
        self._java(p, "sql/seed.sql")
        self._git_init(p)
        p.git("rm", "-q", "sql/seed.sql")               # staged deletion
        res = p.scan()
        impacts = res["art"]["deletion_impacts"]
        hit = [i for i in impacts if i["deleted_path"] == "sql/seed.sql"]
        self.assertTrue(hit)
        self.assertTrue(hit[0]["consumers"])            # gap fixed: non-empty
        self.assertEqual(hit[0]["consumer_count"], len(hit[0]["consumers"]))
        self.assertEqual(hit[0]["source"], "staged")
        self.assertIn("NEW missing (deleted)", res["stdout"][:5000])
        self.assertEqual(p.classify(res), "REVIEW")

    def test_f43_deleted_asset_type_and_historical_tables(self):
        p = self.make("deltype", owned=("t_hist",))
        p.put("sql/schema.sql", "CREATE TABLE t_hist (id INT);\n")
        self._java(p, "sql/schema.sql")
        self._git_init(p)
        p.git("rm", "-q", "sql/schema.sql")
        res = p.scan()
        hit = [i for i in res["art"]["deletion_impacts"]
               if i["deleted_path"] == "sql/schema.sql"][0]
        self.assertTrue(hit["is_asset"])                # .sql => asset
        self.assertIn("t_hist", hit["tables"])          # recovered from git HEAD
        self.assertTrue(hit["consumers"])

    def test_f43_same_name_different_dirs_no_basename_guess(self):
        p = self.make("delname")
        p.put("sql/a/data.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("sql/b/data.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self._java(p, "sql/a/data.sql")
        self._git_init(p)
        p.git("rm", "-q", "sql/a/data.sql")
        res = p.scan()
        paths = {i["deleted_path"] for i in res["art"]["deletion_impacts"]}
        self.assertIn("sql/a/data.sql", paths)
        self.assertNotIn("sql/b/data.sql", paths)       # sibling not deleted
        hit = [i for i in res["art"]["deletion_impacts"]
               if i["deleted_path"] == "sql/a/data.sql"][0]
        self.assertIn("ruoyi-system/src/test/java/DemoTest.java", hit["consumers"])
        self.assertTrue((p.tmp / "sql" / "b" / "data.sql").is_file())  # sibling intact

    def test_f43_staged_vs_unstaged_distinction(self):
        p = self.make("delstate")
        p.put("sql/staged.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("sql/unstaged.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self._java(p, "sql/staged.sql", "S")
        self._java(p, "sql/unstaged.sql", "U")
        self._git_init(p)
        p.git("rm", "-q", "sql/staged.sql")             # staged
        (p.tmp / "sql" / "unstaged.sql").unlink()       # unstaged (worktree only)
        res = p.scan()
        src = {i["deleted_path"]: i["source"] for i in res["art"]["deletion_impacts"]}
        self.assertEqual(src.get("sql/staged.sql"), "staged")
        self.assertEqual(src.get("sql/unstaged.sql"), "unstaged")

    def test_f43_committed_deletion_distinct(self):
        p = self.make("delcommit")
        p.put("sql/gone.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self._java(p, "sql/gone.sql")
        self._git_init(p)
        p.git("rm", "-q", "sql/gone.sql")
        p.git("commit", "-q", "-m", "delete gone")      # committed deletion
        res = p.scan()
        hit = [i for i in res["art"]["deletion_impacts"]
               if i["deleted_path"] == "sql/gone.sql"]
        self.assertTrue(hit)
        self.assertEqual(hit[0]["source"], "committed")
        self.assertTrue(hit[0]["consumers"])

    # -- §7 Gate: JSON artifact statistical consistency ----------------------
    def test_gate_json_artifact_consistency(self):
        p = self.make("cons", owned=("t_a", "t_b"))
        p.put("sql/seed.sql", "INSERT IGNORE INTO t_a VALUES (1);\n"
                              "INSERT INTO t_b VALUES (2);\n")
        self._java(p, "sql/seed.sql")
        res = p.scan()
        art, leg = res["art"], res["legacy"]
        self.assertEqual(art["summary"]["seed_issues"],
                         len(art["seed_uniqueness_issues"]))
        self.assertEqual(art["summary"]["missing_fixtures"],
                         len(art["missing_fixtures"]))
        for k in ("version", "checker", "execution_status", "reverse_index",
                  "wildcard_consumers", "missing_fixtures",
                  "seed_uniqueness_issues", "ddl_idempotency_issues", "ddl_ownership"):
            self.assertIn(k, leg)
        self.assertEqual(leg["execution_status"], art["execution_status"])
        self.assertEqual(leg["seed_uniqueness_issues"], art["seed_uniqueness_issues"])
        self.assertEqual(leg["missing_fixtures"], art["missing_fixtures"])


class TestP2D2Discovery(unittest.TestCase):
    """P2-D.2: F-44 discovery boundary, F-45 exact consumer match, F-46 deletion provenance.

    Every fixture is bound to addCleanup; Git scenarios use independent temp repos;
    no test touches a real business database.
    """

    def mk(self, pid, owned=("t",)):
        p = Project(pid)
        self.addCleanup(p.cleanup)
        p.add_module("system", "ruoyi-system", kind="java",
                     test_roots=("src/test/java",), owned_tables=owned)
        return p

    def jv(self, p, ref, n="DemoTest"):
        p.put(f"ruoyi-system/src/test/java/{n}.java", java_test(f'  String f = "{ref}";', n))

    def extdir(self):
        d = Path(tempfile.mkdtemp(prefix="p2d2_ext_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def git_init(self, p):
        p.git("init", "-q"); p.git("config", "user.email", "t@t.local")
        p.git("config", "user.name", "tester"); p.git("add", "-A")
        p.git("commit", "-q", "-m", "init")

    def symlink(self, target, link):
        link = Path(link)
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.exists() or link.is_symlink():
            link.unlink()
        os.symlink(str(target), str(link))

    # ---------------- F-44: asset discovery boundary ----------------
    def test_f44_external_file_symlink(self):
        ext = self.extdir()
        (ext / "evil.sql").write_text("CREATE TABLE t_ext (id INT);\n")
        p = self.mk("f44ef", owned=("t_ext",))
        self.symlink(ext / "evil.sql", p.tmp / "sql" / "ext.sql")
        self.jv(p, "sql/ext.sql")
        a = p.scan()["art"]
        self.assertTrue(any(o["reason"] == "external_symlink" and o["kind"] == "file"
                            for o in a["out_of_scope"]))
        self.assertNotIn("t_ext", a["ddl_ownership"])
        self.assertNotEqual(a["execution_status"], "PASS")

    def test_f44_external_dir_symlink(self):
        ext = self.extdir()
        (ext / "sub.sql").write_text("CREATE TABLE t_dir_ext (id INT);\n")
        p = self.mk("f44ed", owned=("t_dir_ext",))
        p.put("sql/ok.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.symlink(ext, p.tmp / "sql" / "extdir")
        self.jv(p, "sql/ok.sql")
        a = p.scan()["art"]
        self.assertTrue(any(o["reason"] == "external_symlink" and o["kind"] == "directory"
                            for o in a["out_of_scope"]))
        self.assertNotIn("t_dir_ext", a["ddl_ownership"])
        self.assertNotEqual(a["execution_status"], "PASS")

    def test_f44_internal_file_symlink(self):
        p = self.mk("f44if")
        p.put("sql/real.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\nINSERT IGNORE INTO t VALUES (1);\n")
        self.symlink(p.tmp / "sql" / "real.sql", p.tmp / "sql" / "link.sql")
        self.jv(p, "sql/link.sql")
        a = p.scan()["art"]
        self.assertEqual(a["out_of_scope"], [])
        self.assertEqual(a["execution_status"], "PASS")
        self.assertTrue(a["reverse_index"])

    def test_f44_internal_dir_symlink(self):
        p = self.mk("f44id")
        p.put("realdir/real.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\nINSERT IGNORE INTO t VALUES (1);\n")
        self.symlink(p.tmp / "realdir", p.tmp / "sql" / "linkdir")
        self.jv(p, "realdir/real.sql")
        a = p.scan()["art"]
        self.assertEqual(a["out_of_scope"], [])
        self.assertGreaterEqual(a["assets_scanned"], 1)
        self.assertEqual(a["execution_status"], "PASS")

    def test_f44_symlink_loop(self):
        p = self.mk("f44loop")
        p.put("sql/ok.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        (p.tmp / "sql").mkdir(parents=True, exist_ok=True)
        self.symlink(p.tmp / "sql", p.tmp / "sql" / "loop")
        self.jv(p, "sql/ok.sql")
        a = p.scan()["art"]
        self.assertTrue(any(o["reason"] == "symlink_loop" for o in a["out_of_scope"]))
        self.assertNotEqual(a["execution_status"], "PASS")

    def test_f44_dangling_symlink(self):
        p = self.mk("f44dang")
        p.put("sql/ok.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.symlink(p.tmp / "sql" / "nope.sql", p.tmp / "sql" / "dangling.sql")
        self.jv(p, "sql/ok.sql")
        a = p.scan()["art"]
        self.assertTrue(any(o["reason"] == "dangling_symlink" for o in a["out_of_scope"]))
        self.assertNotEqual(a["execution_status"], "PASS")

    def test_f44_external_ddl_not_owned(self):
        ext = self.extdir()
        (ext / "evil.sql").write_text("CREATE TABLE t_ext_owned (id INT);\n")
        p = self.mk("f44own", owned=("t",))
        p.put("sql/ok.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.symlink(ext / "evil.sql", p.tmp / "sql" / "ext.sql")
        self.jv(p, "sql/ok.sql")
        a = p.scan()["art"]
        self.assertNotIn("t_ext_owned", a["ddl_ownership"])
        self.assertEqual(a["summary"]["unknown_owner_tables"], 0)

    # ---------------- F-45: exact consumer path matching ----------------
    def test_f45_nested_same_suffix_distinct(self):
        p = self.mk("f45nest")
        p.put("sql/a/data.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("other/sql/a/data.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/a/data.sql")
        a = p.scan()["art"]
        self.assertIn("sql/a/data.sql", a["reverse_index"])
        self.assertNotIn("other/sql/a/data.sql", a["reverse_index"])
        self.assertEqual(a["ambiguous_references"], [])

    def test_f45_same_name_different_dirs(self):
        p = self.mk("f45same")
        p.put("sql/a/seed.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("sql/b/seed.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/a/seed.sql", "A")
        self.jv(p, "sql/b/seed.sql", "B")
        a = p.scan()["art"]
        self.assertEqual(a["reverse_index"]["sql/a/seed.sql"], ["ruoyi-system/src/test/java/A.java"])
        self.assertEqual(a["reverse_index"]["sql/b/seed.sql"], ["ruoyi-system/src/test/java/B.java"])

    def test_f45_legal_internal_dotdot(self):
        p = self.mk("f45dd")
        p.put("ruoyi-system/src/test/resources/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("ruoyi-system/src/test/java/DdTest.java",
              java_test('  String f = "../resources/sql/x.sql";', "DdTest"))
        a = p.scan()["art"]
        self.assertIn("ruoyi-system/src/test/resources/sql/x.sql", a["reverse_index"])
        self.assertEqual(a["execution_status"], "PASS")

    def test_f45_test_dir_relative(self):
        p = self.mk("f45td")
        p.put("ruoyi-system/src/test/java/data/local.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("ruoyi-system/src/test/java/TdTest.java",
              java_test('  String f = "data/local.sql";', "TdTest"))
        a = p.scan()["art"]
        self.assertIn("ruoyi-system/src/test/java/data/local.sql", a["reverse_index"])

    def test_f45_project_root_relative(self):
        p = self.mk("f45root")
        p.put("sql/root.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/root.sql")
        a = p.scan()["art"]
        self.assertIn("sql/root.sql", a["reverse_index"])
        self.assertEqual(a["execution_status"], "PASS")

    def test_f45_internal_symlink_reference(self):
        p = self.mk("f45sym")
        p.put("sql/real.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\nINSERT IGNORE INTO t VALUES (1);\n")
        self.symlink(p.tmp / "sql" / "real.sql", p.tmp / "sql" / "link.sql")
        self.jv(p, "sql/link.sql")
        a = p.scan()["art"]
        self.assertIn("sql/real.sql", a["reverse_index"])
        self.assertEqual(a["execution_status"], "PASS")

    def test_f45_ambiguous_path(self):
        p = self.mk("f45amb")
        p.put("ruoyi-system/src/test/java/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("ruoyi-system/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/x.sql")
        r = p.scan(); a = r["art"]
        self.assertTrue(a["ambiguous_references"])
        self.assertNotEqual(p.classify(r), "PASS")

    def test_f45_nonexistent_missing(self):
        p = self.mk("f45miss")
        self.jv(p, "sql/absent.sql")
        a = p.scan()["art"]
        self.assertTrue(any(m["reference"] == "sql/absent.sql" for m in a["missing_fixtures"]))
        self.assertEqual(a["reverse_index"], {})

    def test_f45_dot_normalization(self):
        p = self.mk("f45dot")
        p.put("sql/n.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "./sql/n.sql")
        a = p.scan()["art"]
        self.assertIn("sql/n.sql", a["reverse_index"])

    # ---------------- F-46: Git deletion provenance ----------------
    def test_f46_staged_deletion(self):
        p = self.mk("f46st", owned=("t_s",))
        p.put("sql/schema.sql", "CREATE TABLE t_s (id INT);\n")
        self.jv(p, "sql/schema.sql")
        self.git_init(p)
        p.git("rm", "-q", "sql/schema.sql")
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/schema.sql"][0]
        self.assertEqual(hit["source"], "staged")
        self.assertEqual(hit["tables_status"], "RECOVERED")
        self.assertIn("t_s", hit["tables"])
        self.assertEqual(hit["provenance"]["recovered_from"], "HEAD")
        self.assertTrue(hit["consumers"])

    def test_f46_unstaged_deletion(self):
        p = self.mk("f46un", owned=("t_u",))
        p.put("sql/schema.sql", "CREATE TABLE t_u (id INT);\n")
        self.jv(p, "sql/schema.sql")
        self.git_init(p)
        (p.tmp / "sql" / "schema.sql").unlink()
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/schema.sql"][0]
        self.assertEqual(hit["source"], "unstaged")
        self.assertEqual(hit["tables_status"], "RECOVERED")
        self.assertIn("t_u", hit["tables"])
        self.assertEqual(hit["provenance"]["recovered_from"], "index")

    def test_f46_committed_deletion(self):
        p = self.mk("f46co", owned=("t_hist",))
        p.put("sql/schema.sql", "CREATE TABLE t_hist (id INT);\n")
        self.jv(p, "sql/schema.sql")
        self.git_init(p)
        p.git("rm", "-q", "sql/schema.sql"); p.git("commit", "-q", "-m", "delete")
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/schema.sql"][0]
        self.assertEqual(hit["source"], "committed")
        self.assertEqual(hit["tables_status"], "RECOVERED")
        self.assertIn("t_hist", hit["tables"])
        self.assertTrue(hit["provenance"]["delete_commit"])

    def test_f46_history_table_name_recovery(self):
        p = self.mk("f46name", owned=("t_named",))
        p.put("sql/ddl.sql", "CREATE TABLE t_named (id INT);\n")
        self.jv(p, "sql/ddl.sql")
        self.git_init(p)
        p.git("rm", "-q", "sql/ddl.sql"); p.git("commit", "-q", "-m", "del")
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/ddl.sql"][0]
        self.assertEqual(hit["tables"], ["t_named"])
        self.assertEqual(hit["tables_status"], "RECOVERED")

    def test_f46_multi_table_recovery(self):
        p = self.mk("f46multi", owned=("t1", "t2"))
        p.put("sql/multi.sql", "CREATE TABLE t1 (id INT);\nCREATE TABLE t2 (id INT);\n")
        self.jv(p, "sql/multi.sql")
        self.git_init(p)
        p.git("rm", "-q", "sql/multi.sql"); p.git("commit", "-q", "-m", "del")
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/multi.sql"][0]
        self.assertEqual(hit["tables"], ["t1", "t2"])
        self.assertEqual(hit["tables_status"], "RECOVERED")

    def test_f46_history_not_exist_unknown(self):
        p = self.mk("f46unk")
        p.put("sql/ok.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/ok.sql")
        self.git_init(p)
        content, prov = ac._git_show_file(str(p.tmp), "sql/never.sql", "committed")
        self.assertIsNone(content)
        self.assertIn("reason", prov)
        impacts, _ = ac.build_deletion_impacts(
            [("sql/never.sql", "committed")], {}, [], {}, {}, str(p.tmp))
        hit = impacts[0]
        self.assertEqual(hit["tables_status"], "UNKNOWN")
        self.assertTrue(hit.get("recovery_reason"))

    def test_f46_delete_commit_parent_identified(self):
        p = self.mk("f46parent", owned=("t_p",))
        p.put("sql/p.sql", "CREATE TABLE t_p (id INT);\n")
        self.jv(p, "sql/p.sql")
        self.git_init(p)
        p.git("rm", "-q", "sql/p.sql"); p.git("commit", "-q", "-m", "del")
        del_commit = p.git("rev-parse", "HEAD").stdout.strip()
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/p.sql"][0]
        self.assertEqual(hit["provenance"]["delete_commit"], del_commit)
        self.assertEqual(hit["provenance"]["recovered_from"], f"{del_commit}^")
        self.assertIn("t_p", hit["tables"])

    def test_f46_unrecoverable_history_unknown_subprocess(self):
        # Real subprocess: committed deletion detected via tree diff, but the
        # parent's blob object is lost -> content unrecoverable -> UNKNOWN (not []).
        p = self.mk("f46lost", owned=("t_g",))
        p.put("sql/ghost.sql", "CREATE TABLE t_g (id INT);\n")
        self.jv(p, "sql/ghost.sql")
        p.write_config()
        self.git_init(p)
        p.git("rm", "-q", "sql/ghost.sql"); p.git("commit", "-q", "-m", "del")
        blob = p.git("rev-parse", "HEAD^:sql/ghost.sql").stdout.strip()
        obj = p.tmp / ".git" / "objects" / blob[:2] / blob[2:]
        if obj.is_file():
            obj.unlink()
        a = p.scan()["art"]
        hit = [i for i in a["deletion_impacts"] if i["deleted_path"] == "sql/ghost.sql"][0]
        self.assertEqual(hit["tables_status"], "UNKNOWN")
        self.assertTrue(hit.get("recovery_reason"))
        self.assertEqual(a["summary"]["deletion_history_unknown"], 1)


class TestP2D3Accuracy(unittest.TestCase):
    """P2-D.3: F-47 deletion relative-reference consumer recovery, F-48 precise
    historical DDL parsing, F-49 path-candidate priority.

    Git scenarios use independent temp repos; behavioural tests run the REAL
    checker subprocess and assert the frozen gate contract; DDL-precision unit
    tests call ac._tables_from_content directly. No real business database.
    """

    def mk(self, pid, owned=("t",)):
        p = Project(pid)
        self.addCleanup(p.cleanup)
        p.add_module("system", "ruoyi-system", kind="java",
                     test_roots=("src/test/java",), owned_tables=owned)
        return p

    def jv(self, p, ref, n="DemoTest"):
        p.put(f"ruoyi-system/src/test/java/{n}.java", java_test(f'  String f = "{ref}";', n))

    def git_init(self, p):
        p.git("init", "-q"); p.git("config", "user.email", "t@t.local")
        p.git("config", "user.name", "tester"); p.git("add", "-A")
        p.git("commit", "-q", "-m", "init")

    def ext_sibling(self, p, name, content="CREATE TABLE t_ext (id INT);\n"):
        fp = p.tmp.parent / name
        fp.write_text(content)
        self.addCleanup(fp.unlink, missing_ok=True)
        return fp

    def _impact(self, a, dpath):
        hits = [i for i in a["deletion_impacts"] if i["deleted_path"] == dpath]
        self.assertEqual(len(hits), 1, f"expected one impact for {dpath}")
        return hits[0]

    # ---------------- F-47: deletion relative-reference consumer recovery ----------------
    def test_f47_staged_delete_test_root_relative(self):
        p = self.mk("f47st", owned=("t_seed",))
        p.put("ruoyi-system/src/test/resources/sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "../resources/sql/seed.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "ruoyi-system/src/test/resources/sql/seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "ruoyi-system/src/test/resources/sql/seed.sql")
        self.assertEqual(hit["source"], "staged")
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])
        self.assertEqual(hit["consumer_count"], 1)
        self.assertEqual(hit["tables"], ["t_seed"])
        self.assertEqual(a["execution_status"], "COMPLETED_WITH_FINDINGS")

    def test_f47_unstaged_delete_test_root_relative(self):
        p = self.mk("f47un", owned=("t_seed",))
        p.put("ruoyi-system/src/test/resources/sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "../resources/sql/seed.sql")
        p.write_config(); self.git_init(p)
        (p.tmp / "ruoyi-system/src/test/resources/sql/seed.sql").unlink()
        a = p.scan()["art"]
        hit = self._impact(a, "ruoyi-system/src/test/resources/sql/seed.sql")
        self.assertEqual(hit["source"], "unstaged")
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])

    def test_f47_committed_delete_test_root_relative(self):
        p = self.mk("f47co", owned=("t_seed",))
        p.put("ruoyi-system/src/test/resources/sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "../resources/sql/seed.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "ruoyi-system/src/test/resources/sql/seed.sql")
        p.git("commit", "-q", "-m", "drop seed")
        a = p.scan()["art"]
        hit = self._impact(a, "ruoyi-system/src/test/resources/sql/seed.sql")
        self.assertEqual(hit["source"], "committed")
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])
        self.assertEqual(hit["tables"], ["t_seed"])
        self.assertEqual(hit["tables_status"], "RECOVERED")
        self.assertEqual(hit["table_owners"], {"t_seed": ["system"]})

    def test_f47_module_root_relative_delete(self):
        p = self.mk("f47mr", owned=("t_seed",))
        p.put("ruoyi-system/resources/sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "resources/sql/seed.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "ruoyi-system/resources/sql/seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "ruoyi-system/resources/sql/seed.sql")
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])

    def test_f47_project_root_relative_delete(self):
        p = self.mk("f47pr", owned=("t_seed",))
        p.put("sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "sql/seed.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "sql/seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "sql/seed.sql")
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])

    def test_f47_missing_entry_keeps_raw_test_module_candidates(self):
        p = self.mk("f47ms")
        self.jv(p, "sql/absent.sql")
        a = p.scan()["art"]
        m = [x for x in a["missing_fixtures"] if x["reference"] == "sql/absent.sql"][0]
        self.assertEqual(m["test"], "ruoyi-system/src/test/java/DemoTest.java")
        self.assertEqual(m["module_id"], "system")
        self.assertEqual(m["status"], "MISSING")
        self.assertIn("sql/absent.sql", m["candidates"])  # normalized project-relative key

    def test_f47_same_name_different_dirs_not_confused(self):
        p = self.mk("f47sn", owned=("t_a", "t_b"))
        p.put("sql/a/data.sql", "CREATE TABLE t_a (id INT);\n")
        p.put("sql/b/data.sql", "CREATE TABLE t_b (id INT);\n")
        self.jv(p, "sql/a/data.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "sql/a/data.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "sql/a/data.sql")
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])
        self.assertEqual(hit["tables"], ["t_a"])
        # the same-named file in another dir is untouched and owns its own table
        self.assertIn("t_b", a["ddl_ownership"])
        self.assertFalse(any(i["deleted_path"] == "sql/b/data.sql" for i in a["deletion_impacts"]))

    def test_f47_multi_candidate_is_ambiguous_not_resolved(self):
        p = self.mk("f47am")
        p.put("ruoyi-system/src/test/java/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("ruoyi-system/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/x.sql")
        a = p.scan()["art"]
        amb = [r for r in a["ambiguous_references"] if r["reference"] == "sql/x.sql"]
        self.assertEqual(len(amb), 1)
        self.assertEqual(len(amb[0]["candidates"]), 2)

    # ---------------- F-48: precise historical DDL parsing ----------------
    def test_f48_single_line_comment_ignored(self):
        tables, status = ac._tables_from_content("-- CREATE TABLE fake (id INT);\nCREATE TABLE real_t (id INT);\n")
        self.assertEqual(tables, ["real_t"]); self.assertEqual(status, "OK")

    def test_f48_block_comment_ignored(self):
        tables, status = ac._tables_from_content("/* CREATE TABLE fake (id INT); */\nCREATE TABLE real_t (id INT);\n")
        self.assertEqual(tables, ["real_t"]); self.assertEqual(status, "OK")

    def test_f48_string_literal_ignored(self):
        tables, status = ac._tables_from_content("INSERT INTO real_t VALUES ('CREATE TABLE fake (id INT)');\n")
        self.assertEqual(tables, []); self.assertEqual(status, "OK")  # empty set, NOT a failure

    def test_f48_multiple_real_tables(self):
        sql = ("CREATE TABLE a (id INT);\nCREATE TABLE b (id INT);\n"
               "CREATE VIEW v AS SELECT 1;\nALTER TABLE a ADD c INT;\n")
        tables, status = ac._tables_from_content(sql)
        self.assertEqual(tables, ["a", "b", "v"]); self.assertEqual(status, "OK")

    def test_f48_multiline_ddl(self):
        sql = "CREATE TABLE\n  multi_line_t\n  (id INT,\n   name VARCHAR(20));\n"
        tables, status = ac._tables_from_content(sql)
        self.assertEqual(tables, ["multi_line_t"]); self.assertEqual(status, "OK")

    def test_f48_quoted_identifier_supported(self):
        tables, status = ac._tables_from_content('CREATE TABLE "quoted_t" (id INT);\nCREATE TABLE `back_t` (id INT);\n')
        self.assertEqual(tables, ["back_t", "quoted_t"]); self.assertEqual(status, "OK")

    def test_f48_unrecognizable_name_is_unknown(self):
        tables, status = ac._tables_from_content("CREATE TABLE ${dyn} (id INT);\n")
        self.assertEqual(tables, []); self.assertEqual(status, "UNKNOWN")

    def test_f48_empty_set_vs_parse_failure(self):
        # comment-only / no DDL -> reliable empty set (OK), distinct from failure
        self.assertEqual(ac._tables_from_content("-- nothing here\n"), ([], "OK"))
        self.assertEqual(ac._tables_from_content("SELECT 1;\n"), ([], "OK"))
        # stored-procedure body / DELIMITER -> unreliable -> UNKNOWN
        self.assertEqual(ac._tables_from_content("DELIMITER //\nCREATE PROCEDURE p() BEGIN END//\n")[1], "UNKNOWN")
        self.assertEqual(ac._tables_from_content("CREATE TABLE ${x} (id INT);")[1], "UNKNOWN")

    def test_f48_historical_recovery_links_ownership(self):
        p = self.mk("f48ow", owned=("t_real",))
        p.put("sql/h.sql",
              "-- CREATE TABLE fake_comment (id INT);\n"
              "/* CREATE TABLE fake_block (id INT); */\n"
              "CREATE TABLE t_real (id INT);\n"
              "INSERT INTO t_real VALUES ('CREATE TABLE fake_str');\n")
        self.jv(p, "sql/h.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "sql/h.sql"); p.git("commit", "-q", "-m", "drop")
        a = p.scan()["art"]
        hit = self._impact(a, "sql/h.sql")
        self.assertEqual(hit["tables"], ["t_real"])
        self.assertEqual(hit["tables_status"], "RECOVERED")
        self.assertEqual(hit["table_owners"], {"t_real": ["system"]})
        self.assertEqual(hit["consumers"], ["ruoyi-system/src/test/java/DemoTest.java"])

    def test_f48_historical_unparseable_is_unknown(self):
        p = self.mk("f48uk", owned=("t_dyn",))
        p.put("sql/d.sql", "CREATE TABLE ${dyn} (id INT);\n")
        self.jv(p, "sql/d.sql")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "sql/d.sql"); p.git("commit", "-q", "-m", "drop")
        a = p.scan()["art"]
        hit = self._impact(a, "sql/d.sql")
        self.assertEqual(hit["tables_status"], "UNKNOWN")
        self.assertIn("recovery_reason", hit)
        self.assertEqual(a["summary"]["deletion_history_unknown"], 1)
        self.assertEqual(a["execution_status"], "COMPLETED_WITH_FINDINGS")

    # ---------------- F-49: path-candidate priority ----------------
    def test_f49_unique_internal_resolved(self):
        p = self.mk("f49ui")
        p.put("sql/only.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/only.sql")
        a = p.scan()["art"]
        r = [x for x in a["references"] if x["reference"] == "sql/only.sql"][0]
        self.assertEqual(r["status"], "RESOLVED")
        self.assertEqual(r["resolved"], "sql/only.sql")
        self.assertEqual(a["out_of_bounds"], [])

    def test_f49_multiple_internal_ambiguous(self):
        p = self.mk("f49mi")
        p.put("ruoyi-system/src/test/java/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        p.put("ruoyi-system/sql/x.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.jv(p, "sql/x.sql")
        a = p.scan()["art"]
        r = [x for x in a["references"] if x["reference"] == "sql/x.sql"][0]
        self.assertEqual(r["status"], "AMBIGUOUS")
        self.assertEqual(len(r["candidates"]), 2)

    def test_f49_only_external_out_of_bounds(self):
        p = self.mk("f49oe")
        self.ext_sibling(p, "x49only.sql")          # root/../x49only.sql exists outside
        self.jv(p, "../x49only.sql")                # no internal candidate exists
        a = p.scan()["art"]
        r = [x for x in a["references"] if x["reference"] == "../x49only.sql"][0]
        self.assertEqual(r["status"], "OUT_OF_BOUNDS")
        self.assertEqual(len(a["out_of_bounds"]), 1)

    def test_f49_internal_and_external_internal_wins(self):
        p = self.mk("f49ie")
        p.put("ruoyi-system/src/test/x49both.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        self.ext_sibling(p, "x49both.sql")          # external candidate also exists
        self.jv(p, "../x49both.sql")                # test_dir base -> internal candidate
        a = p.scan()["art"]
        r = [x for x in a["references"] if x["reference"] == "../x49both.sql"][0]
        self.assertEqual(r["status"], "RESOLVED")
        self.assertEqual(r["resolved"], "ruoyi-system/src/test/x49both.sql")
        self.assertEqual(a["out_of_bounds"], [])    # legal internal NOT judged out-of-bounds


class TestP2D4Disambiguation(unittest.TestCase):
    """P2-D.4 / F-50: deleted-reference disambiguation.

    A single consumer must NEVER be attributed to multiple deleted assets. Each
    MISSING reference is resolved against the pre-deletion historical snapshot of
    its own deletion event (HEAD / index / deleting-commit parent); >=2 historically
    present candidates -> AMBIGUOUS, unreadable snapshot -> UNKNOWN (never silently
    treated as 'no consumer'). All Git scenarios use independent temp repos cleaned
    via addCleanup. Behavioural tests run the REAL checker subprocess and assert the
    FROZEN gate contract; the merge-guard / query-failure branches are unit-tested
    in-process against a real temp repo.
    """

    def mk(self, pid, owned=("t_seed",)):
        p = Project(pid)
        self.addCleanup(p.cleanup)
        p.add_module("module", "module", kind="java",
                     test_roots=("src/test",), owned_tables=owned)
        return p

    def jv(self, p, ref, n="DemoTest"):
        p.put(f"module/src/test/{n}.java", java_test(f'  String path = "{ref}";', n))

    def git_init(self, p):
        p.git("init", "-q"); p.git("config", "user.email", "t@t.local")
        p.git("config", "user.name", "tester"); p.git("add", "-A")
        p.git("commit", "-q", "-m", "init")

    def _impact(self, a, dpath):
        hits = [i for i in a["deletion_impacts"] if i["deleted_path"] == dpath]
        self.assertEqual(len(hits), 1, f"expected one impact for {dpath}")
        return hits[0]

    def _evidence(self, a, path):
        for rr in a["deletion_disambiguation"]["ref_results"]:
            if path in rr["evidence"]:
                return rr["evidence"][path]
        return None

    def _mult(self, a):
        m = {}
        for i in a["deletion_impacts"]:
            for c in i["consumers"]:
                m[c] = m.get(c, 0) + 1
        return m

    def _evil_merge(self, p):
        """Build a 2-parent merge whose resolution deletes seed.sql relative to
        BOTH parents (an 'evil merge'): the deletion is detectable via git show
        HEAD, but no non-merge delete commit exists -> UNKNOWN, parent never guessed.
        The initial branch is captured BEFORE branching (capturing it on feat would
        merge feat into itself and fast-forward)."""
        main_branch = p.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        p.git("branch", "feat")
        p.put("main.txt", "main\n"); p.git("add", "-A"); p.git("commit", "-qm", "c1")
        p.git("checkout", "-q", "feat")
        p.put("feat.txt", "feat\n"); p.git("add", "-A"); p.git("commit", "-qm", "f1")
        p.git("checkout", "-q", main_branch)
        p.git("merge", "--no-ff", "-q", "feat", "-m", "merge")
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "--amend", "--no-edit")

    # 1. exactly one historical candidate exists -> unique consumer
    def test_01_unique_historical_candidate(self):
        p = self.mk("d4u"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "seed.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])
        self.assertEqual(hit["consumer_count"], 1)
        self.assertEqual(a["summary"]["deletion_ambiguous"], 0)

    # 2. two candidates both historically present -> AMBIGUOUS
    def test_02_two_candidates_both_exist_ambiguous(self):
        p = self.mk("d4a"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        a = p.scan()["art"]
        amb = a["deletion_disambiguation"]["ambiguous"]
        self.assertEqual(len(amb), 1)
        self.assertEqual(set(amb[0]["candidates"]), {"seed.sql", "module/seed.sql"})
        self.assertEqual(a["summary"]["deletion_ambiguous"], 1)

    # 3. two candidates both deleted -> no double attribution
    def test_03_two_candidates_both_deleted_no_double(self):
        p = self.mk("d4d"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        p.git("commit", "-q", "-m", "drop both")
        a = p.scan()["art"]
        self.assertTrue(all(v <= 1 for v in self._mult(a).values()), self._mult(a))
        self.assertEqual(self._impact(a, "seed.sql")["consumers"], [])
        self.assertEqual(self._impact(a, "module/seed.sql")["consumers"], [])
        self.assertEqual(a["summary"]["deletion_ambiguous"], 1)

    # 4. staged deletion uses HEAD tree
    def test_04_staged_uses_head(self):
        p = self.mk("d4st"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        a = p.scan()["art"]
        ev = self._evidence(a, "seed.sql")
        self.assertEqual(ev["basis"], "HEAD")
        self.assertIs(ev["exists"], True)
        self.assertEqual(self._impact(a, "seed.sql")["source"], "staged")

    # 5. unstaged deletion uses Git index
    def test_05_unstaged_uses_index(self):
        p = self.mk("d4un"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        (p.tmp / "seed.sql").unlink()
        a = p.scan()["art"]
        ev = self._evidence(a, "seed.sql")
        self.assertEqual(ev["basis"], "index")
        self.assertIs(ev["exists"], True)
        self.assertEqual(self._impact(a, "seed.sql")["source"], "unstaged")

    # 6. committed deletion uses the deleting commit's parent
    def test_06_committed_uses_delete_parent(self):
        p = self.mk("d4co"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        del_commit = p.git("rev-parse", "HEAD").stdout.strip()
        a = p.scan()["art"]
        ev = self._evidence(a, "seed.sql")
        self.assertEqual(ev["basis"], f"{del_commit}^")
        self.assertEqual(ev["delete_commit"], del_commit)
        self.assertIs(ev["exists"], True)

    # 7. historical snapshot unreadable -> UNKNOWN (never 'no consumer')
    def test_07_history_unreadable_unknown(self):
        p = self.mk("d4ur"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        mf = [{"reference": "seed.sql", "test": "module/src/test/DemoTest.java",
               "module_id": "module", "candidates": ["seed.sql", "module/seed.sql"],
               "reference_line": 2}]
        deleted = [("seed.sql", "staged")]
        orig = ac.subprocess.run

        def fail_run(argv, **kw):
            if argv[:2] == ["git", "ls-tree"]:
                raise OSError("simulated git failure")
            return orig(argv, **kw)

        ac.subprocess.run = fail_run
        try:
            d = ac.disambiguate_deletion_refs(mf, deleted, str(p.tmp))
        finally:
            ac.subprocess.run = orig
        self.assertEqual(d["ref_results"][0]["status"], "UNKNOWN")
        self.assertEqual(len(d["unknown"]), 1)
        # UNKNOWN retains the consumer/location — it is NOT treated as 'no consumer'
        self.assertEqual(d["unknown"][0]["test"], "module/src/test/DemoTest.java")
        self.assertEqual(d["unknown"][0]["reference_line"], 2)
        self.assertEqual(dict(d["attributed"]), {})

    # 8. deleted asset is NOT the reference's target -> no consumer attributed
    def test_08_deleted_asset_not_ref_target(self):
        p = self.mk("d4nt"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "module/seed.sql")     # root seed.sql still exists
        a = p.scan()["art"]
        # ref resolves to the surviving root seed.sql; the deleted module copy is
        # not the reference target and gets no consumer.
        self.assertIn("seed.sql", a["reverse_index"])
        self.assertEqual(self._impact(a, "module/seed.sql")["consumers"], [])
        self.assertEqual(a["summary"]["deletion_ambiguous"], 0)

    # 9. same name, different directories — no basename confusion
    def test_09_same_name_different_dirs(self):
        p = self.mk("d4sn", owned=("t_a", "t_b"))
        p.put("sql/a/data.sql", "CREATE TABLE t_a (id INT);\n")
        p.put("sql/b/data.sql", "CREATE TABLE t_b (id INT);\n")
        self.jv(p, "sql/a/data.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "sql/a/data.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "sql/a/data.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])
        self.assertEqual(hit["tables"], ["t_a"])
        self.assertTrue((p.tmp / "sql/b/data.sql").is_file())
        self.assertFalse(any(i["deleted_path"] == "sql/b/data.sql"
                             for i in a["deletion_impacts"]))

    # 10. nested-directory relative reference
    def test_10_nested_dir_relative_ref(self):
        p = self.mk("d4ne")
        p.put("module/src/resources/sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "../resources/sql/seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "module/src/resources/sql/seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "module/src/resources/sql/seed.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])

    # 11. test-directory relative reference
    def test_11_test_dir_relative_ref(self):
        p = self.mk("d4td")
        p.put("module/src/test/resources/sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "resources/sql/seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "module/src/test/resources/sql/seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "module/src/test/resources/sql/seed.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])

    # 12. project-root relative reference
    def test_12_project_root_relative_ref(self):
        p = self.mk("d4pr"); p.put("sql/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "sql/seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "sql/seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "sql/seed.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])

    # 13. one consumer references multiple DISTINCT assets (allowed, not F-50)
    def test_13_one_consumer_multiple_assets(self):
        p = self.mk("d4mc", owned=("t_a", "t_b"))
        p.put("a.sql", "CREATE TABLE t_a (id INT);\n")
        p.put("b.sql", "CREATE TABLE t_b (id INT);\n")
        p.put("module/src/test/DemoTest.java",
              java_test('  String x = "a.sql";\n  String y = "b.sql";'))
        p.write_config(); self.git_init(p); p.git("rm", "-q", "a.sql", "b.sql")
        a = p.scan()["art"]
        self.assertEqual(self._impact(a, "a.sql")["consumers"],
                         ["module/src/test/DemoTest.java"])
        self.assertEqual(self._impact(a, "b.sql")["consumers"],
                         ["module/src/test/DemoTest.java"])
        self.assertEqual(a["summary"]["deletion_ambiguous"], 0)

    # 14. multiple consumers reference the same asset
    def test_14_multiple_consumers_same_asset(self):
        p = self.mk("d4ms"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql", "A"); self.jv(p, "seed.sql", "B")
        p.write_config(); self.git_init(p); p.git("rm", "-q", "seed.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "seed.sql")
        self.assertEqual(sorted(hit["consumers"]),
                         ["module/src/test/A.java", "module/src/test/B.java"])
        self.assertEqual(hit["consumer_count"], 2)

    # 15. paths with spaces and Chinese characters
    def test_15_spaces_and_chinese_path(self):
        p = self.mk("d4cn"); p.put("数据 目录/种子.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "数据 目录/种子.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "数据 目录/种子.sql")
        a = p.scan()["art"]
        hit = self._impact(a, "数据 目录/种子.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])
        self.assertIs(self._evidence(a, "数据 目录/种子.sql")["exists"], True)

    # 16. deleting commit is a merge -> UNKNOWN, parent never guessed (real subprocess)
    def test_16_merge_delete_commit_unknown(self):
        p = self.mk("d4mg"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        # evil merge: both parents hold seed.sql; the merge resolution deletes it,
        # so the deletion is detectable but no non-merge delete commit exists.
        self._evil_merge(p)
        self.assertEqual(len(p.git("rev-list", "--parents", "-n1", "HEAD").stdout.split()), 3)
        res = p.scan(); a = res["art"]
        self.assertGreaterEqual(a["summary"]["deletion_unknown"], 1)
        unk = a["deletion_disambiguation"]["unknown"]
        self.assertTrue(any(e["reference"] == "seed.sql" and e["status"] == "UNKNOWN"
                            for e in unk), unk)
        self.assertEqual(p.classify(res), "REVIEW")     # not a silent PASS

    # 17. multiple historical candidates deleted in DIFFERENT events
    def test_17_multiple_candidates_different_events(self):
        p = self.mk("d4de"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del root")  # committed
        p.git("rm", "-q", "module/seed.sql")                                    # staged
        a = p.scan()["art"]
        src = {i["deleted_path"]: i["source"] for i in a["deletion_impacts"]}
        self.assertEqual(src.get("seed.sql"), "committed")
        self.assertEqual(src.get("module/seed.sql"), "staged")
        ev_root = self._evidence(a, "seed.sql")
        ev_mod = self._evidence(a, "module/seed.sql")
        self.assertTrue(ev_root["basis"].endswith("^"))   # parent tree
        self.assertEqual(ev_mod["basis"], "HEAD")         # HEAD tree
        self.assertEqual(a["summary"]["deletion_ambiguous"], 1)
        self.assertTrue(all(v <= 1 for v in self._mult(a).values()))

    # 18. merge-guard unit: a identified merge delete commit -> UNKNOWN (no parent guess)
    def test_18_merge_guard_unit(self):
        p = self.mk("d4mu"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        self._evil_merge(p)
        merge = p.git("rev-parse", "HEAD").stdout.strip()
        orig = ac._find_delete_commit
        ac._find_delete_commit = lambda root, rel: merge
        try:
            ev = ac._historical_exists(str(p.tmp), "seed.sql", "committed")
        finally:
            ac._find_delete_commit = orig
        self.assertIsNone(ev["exists"])
        self.assertIn("merge", ev["reason"])
        self.assertEqual(ev["delete_commit"], merge)

    # ---- §8 Gate linkage (real subprocess + frozen gate) ---------------------
    def test_g1_gate_unique_review(self):
        p = self.mk("d4g1"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        res = p.scan()
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertIn("NEW missing (deleted)", res["stdout"][:5000])

    def test_g2_gate_ambiguous_not_pass(self):
        p = self.mk("d4g2"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        res = p.scan()
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertIn("AMBIGUOUS", res["stdout"][:5000])
        self.assertIn("MISSING", res["stdout"][:5000])

    def test_g3_gate_unknown_not_pass(self):
        p = self.mk("d4g3"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        self._evil_merge(p)
        res = p.scan()
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertIn("UNKNOWN", res["stdout"][:5000])

    def test_g4_summary_finding_consistency(self):
        p = self.mk("d4g4"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        a = p.scan()["art"]
        s = a["summary"]
        self.assertEqual(s["missing_fixtures"], len(a["missing_fixtures"]))
        self.assertEqual(s["deletion_impacts"], len(a["deletion_impacts"]))
        self.assertEqual(s["deletion_ambiguous"], len(a["deletion_disambiguation"]["ambiguous"]))
        self.assertEqual(s["deletion_unknown"], len(a["deletion_disambiguation"]["unknown"]))

    def test_g5_stdout_markers_within_5000(self):
        p = self.mk("d4g5"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql")
        for i in range(40):
            p.put(f"sql/absent_{i}.sql", "CREATE TABLE IF NOT EXISTS t (id INT);\n")
        # reference 40 absent assets to push findings, plus the ambiguous deletion
        body = '  String path = "seed.sql";\n' + "".join(
            f'  String a{i} = "sql/absent_{i}.sql";\n' for i in range(40))
        p.put("module/src/test/DemoTest.java", java_test(body))
        p.write_config(); self.git_init(p); p.git("rm", "-q", "seed.sql", "module/seed.sql")
        res = p.scan()
        self.assertIn("AMBIGUOUS", res["stdout"][:5000])
        self.assertEqual(p.classify(res), "REVIEW")

    def test_g6_artifact_full_candidates_and_evidence(self):
        p = self.mk("d4g6"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        a = p.scan()["art"]
        amb = a["deletion_disambiguation"]["ambiguous"][0]
        self.assertEqual(set(amb["candidates"]), {"seed.sql", "module/seed.sql"})
        self.assertEqual(set(amb["historical_evidence"]), {"seed.sql", "module/seed.sql"})
        for ev in amb["historical_evidence"].values():
            self.assertIs(ev["exists"], True)
            self.assertEqual(ev["basis"], "HEAD")
        self.assertEqual(amb["reference"], "seed.sql")
        self.assertEqual(amb["test"], "module/src/test/DemoTest.java")
        self.assertTrue(amb["reference_line"])

    def test_g7_reference_provenance_fields(self):
        p = self.mk("d4g7"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql")
        a = p.scan()["art"]
        r = [x for x in a["references"] if x["reference"] == "seed.sql"][0]
        for k in ("original_reference", "test_file", "module_id", "source_language",
                  "reference_line", "candidate_paths", "candidate_resolution_basis",
                  "resolution_status"):
            self.assertIn(k, r, f"missing provenance field {k}")
        self.assertEqual(r["original_reference"], "seed.sql")
        self.assertEqual(r["test_file"], "module/src/test/DemoTest.java")
        self.assertEqual(r["source_language"], "java")
        self.assertEqual(r["module_id"], "module")
        self.assertTrue(r["reference_line"])
        self.assertIn("seed.sql", r["candidate_paths"])
        self.assertEqual(r["resolution_status"], "RESOLVED")


class TestP2D5ConsumerProvenance(unittest.TestCase):
    """P2-D.5 / F-51: historical consumer provenance.

    A test may be attributed as a DELETED consumer only if, in the deletion
    event's pre-deletion snapshot (HEAD / index / deleting-commit parent), the
    test file existed AND already contained the same resource reference. A test
    created after the deletion (B) or a reference added after the deletion (C) is
    NO_RELATION — never a historical consumer. Unreadable historical test (D) or
    unreliable extraction (E) -> UNKNOWN, never silently 'no consumer'. Multiple
    qualifying candidates keep the F-50 AMBIGUOUS logic (F). All Git scenarios use
    independent temp repos cleaned via addCleanup; behavioural tests run the REAL
    checker subprocess and assert the FROZEN gate contract.
    """

    def mk(self, pid, owned=("t_seed",)):
        p = Project(pid)
        self.addCleanup(p.cleanup)
        p.add_module("module", "module", kind="java",
                     test_roots=("src/test",), owned_tables=owned)
        return p

    def jv(self, p, ref, n="DemoTest"):
        p.put(f"module/src/test/{n}.java", java_test(f'  String path = "{ref}";', n))

    def git_init(self, p):
        p.git("init", "-q"); p.git("config", "user.email", "t@t.local")
        p.git("config", "user.name", "tester"); p.git("add", "-A")
        p.git("commit", "-q", "-m", "init")

    def _impact(self, a, dpath):
        hits = [i for i in a["deletion_impacts"] if i["deleted_path"] == dpath]
        self.assertEqual(len(hits), 1, f"expected one impact for {dpath}")
        return hits[0]

    def _rr_for(self, a, path):
        for rr in a["deletion_disambiguation"]["ref_results"]:
            if path in rr.get("evidence", {}):
                return rr
        return None

    def _ce(self, a, path):
        for rr in a["deletion_disambiguation"]["ref_results"]:
            if path in rr.get("consumer_evidence", {}):
                return rr["consumer_evidence"][path]
        return None

    # 1. test file CREATED AFTER the deletion -> NO_RELATION, not a consumer (B)
    def test_01_post_deletion_test_not_attributed(self):
        p = self.mk("d5b"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.write_config(); self.git_init(p)                 # commit seed, NO test yet
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        self.jv(p, "seed.sql")                             # test created AFTER deletion
        a = p.scan()["art"]
        hit = self._impact(a, "seed.sql")
        self.assertEqual(hit["consumers"], [])
        self.assertEqual(hit["consumer_count"], 0)
        rr = self._rr_for(a, "seed.sql")
        self.assertEqual(rr["status"], "NO_RELATION")
        ce = self._ce(a, "seed.sql")
        self.assertIs(ce["test_existed"], False)
        self.assertEqual(ce["status"], "NO_RELATION")
        # the asset is still genuinely missing -> plain missing finding retained
        self.assertGreaterEqual(a["summary"]["missing_fixtures"], 1)

    # 2. test existed before, but reference ADDED AFTER deletion -> NO_RELATION (C)
    def test_02_post_deletion_reference_not_attributed(self):
        p = self.mk("d5c")
        p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("keep.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "keep.sql")                             # before: references keep.sql
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        self.jv(p, "seed.sql")                             # after: reference added
        a = p.scan()["art"]
        self.assertEqual(self._impact(a, "seed.sql")["consumers"], [])
        rr = self._rr_for(a, "seed.sql")
        self.assertEqual(rr["status"], "NO_RELATION")
        ce = self._ce(a, "seed.sql")
        self.assertIs(ce["test_existed"], True)
        self.assertIs(ce["ref_present"], False)

    # 3. test AND reference present before deletion -> valid unique consumer (A)
    def test_03_pre_existing_test_and_ref_valid(self):
        p = self.mk("d5a"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        a = p.scan()["art"]
        hit = self._impact(a, "seed.sql")
        self.assertEqual(hit["consumers"], ["module/src/test/DemoTest.java"])
        self.assertEqual(hit["consumer_count"], 1)
        ce = self._ce(a, "seed.sql")
        self.assertEqual(ce["status"], "VALID")
        self.assertIs(ce["ref_present"], True)

    # 4. staged deletion uses HEAD test content (valid + ref-added-after variants)
    def test_04_staged_historical_test_content(self):
        p = self.mk("d5st"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")                      # staged; HEAD test has ref
        a = p.scan()["art"]
        self.assertEqual(self._impact(a, "seed.sql")["consumers"],
                         ["module/src/test/DemoTest.java"])
        self.assertEqual(self._ce(a, "seed.sql")["status"], "VALID")
        # variant: HEAD test lacks the ref (added in worktree after staging) -> NO_RELATION
        q = self.mk("d5st2"); q.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        q.put("keep.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(q, "keep.sql"); q.write_config(); self.git_init(q)
        q.git("rm", "-q", "seed.sql")                      # staged
        self.jv(q, "seed.sql")                             # worktree ref added after
        b = q.scan()["art"]
        self.assertEqual(self._impact(b, "seed.sql")["consumers"], [])
        self.assertEqual(self._rr_for(b, "seed.sql")["status"], "NO_RELATION")

    # 5. unstaged deletion uses Git Index test content
    def test_05_unstaged_index_test_content(self):
        p = self.mk("d5un"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        (p.tmp / "seed.sql").unlink()                      # unstaged; index test has ref
        a = p.scan()["art"]
        self.assertEqual(self._impact(a, "seed.sql")["consumers"],
                         ["module/src/test/DemoTest.java"])
        ce = self._ce(a, "seed.sql")
        self.assertEqual(ce["status"], "VALID")
        self.assertEqual(self._rr_for(a, "seed.sql")["evidence"]["seed.sql"]["basis"], "index")
        # variant: index test lacks the ref (worktree-only addition) -> NO_RELATION
        q = self.mk("d5un2"); q.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        q.put("keep.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(q, "keep.sql"); q.write_config(); self.git_init(q)
        (q.tmp / "seed.sql").unlink()                      # unstaged
        self.jv(q, "seed.sql")                             # worktree ref added after
        b = q.scan()["art"]
        self.assertEqual(self._impact(b, "seed.sql")["consumers"], [])
        self.assertEqual(self._rr_for(b, "seed.sql")["status"], "NO_RELATION")

    # 6. committed deletion uses the deleting commit's PARENT test content
    def test_06_committed_parent_test_content(self):
        p = self.mk("d5co"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        del_commit = p.git("rev-parse", "HEAD").stdout.strip()
        a = p.scan()["art"]
        self.assertEqual(self._impact(a, "seed.sql")["consumers"],
                         ["module/src/test/DemoTest.java"])
        ev = self._rr_for(a, "seed.sql")["evidence"]["seed.sql"]
        self.assertEqual(ev["basis"], f"{del_commit}^")
        self.assertEqual(self._ce(a, "seed.sql")["status"], "VALID")

    # 7. historical test file unreadable -> UNKNOWN (D), never 'no consumer'
    def test_07_historical_test_unreadable_unknown(self):
        p = self.mk("d5ur"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        mf = [{"reference": "seed.sql", "test": "module/src/test/DemoTest.java",
               "module_id": "module", "candidates": ["seed.sql"], "reference_line": 2}]
        deleted = [("seed.sql", "staged")]
        orig = ac.subprocess.run

        def fail_show(argv, **kw):
            # asset ls-tree succeeds; reading the historical TEST blob fails
            if argv[:2] == ["git", "show"] and "DemoTest.java" in argv[-1]:
                return subprocess.CompletedProcess(argv, 128, "", "fatal: unreadable")
            return orig(argv, **kw)

        ac.subprocess.run = fail_show
        try:
            d = ac.disambiguate_deletion_refs(mf, deleted, str(p.tmp))
        finally:
            ac.subprocess.run = orig
        self.assertEqual(d["ref_results"][0]["status"], "UNKNOWN")
        self.assertEqual(len(d["unknown"]), 1)
        self.assertEqual(d["unknown"][0]["test"], "module/src/test/DemoTest.java")
        self.assertEqual(dict(d["attributed"]), {})
        ce = d["ref_results"][0]["consumer_evidence"]["seed.sql"]
        self.assertEqual(ce["status"], "UNKNOWN")

    # 8. multiple candidates both match the historical test reference -> AMBIGUOUS (F)
    def test_08_multi_candidate_historical_ref_ambiguous(self):
        p = self.mk("d5f"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        a = p.scan()["art"]
        amb = a["deletion_disambiguation"]["ambiguous"]
        self.assertEqual(len(amb), 1)
        self.assertEqual(set(amb[0]["candidates"]), {"seed.sql", "module/seed.sql"})
        for ce in amb[0]["consumer_evidence"].values():
            self.assertEqual(ce["status"], "VALID")
        self.assertEqual(a["summary"]["deletion_ambiguous"], 1)
        self.assertEqual(self._impact(a, "seed.sql")["consumers"], [])
        self.assertEqual(self._impact(a, "module/seed.sql")["consumers"], [])

    # 9. test modification AND asset deletion in the SAME commit -> parent content used
    def test_09_test_modified_and_deleted_same_commit(self):
        p = self.mk("d5sm")
        p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("keep.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "keep.sql"); p.write_config(); self.git_init(p)
        # one commit deletes seed.sql AND changes the test reference to seed.sql
        self.jv(p, "seed.sql")
        p.git("rm", "-q", "seed.sql"); p.git("add", "-A")
        p.git("commit", "-q", "-m", "del seed + edit test")
        a = p.scan()["art"]
        # parent (pre-commit) test referenced keep.sql, NOT seed.sql -> NO_RELATION
        self.assertEqual(self._impact(a, "seed.sql")["consumers"], [])
        rr = self._rr_for(a, "seed.sql")
        self.assertEqual(rr["status"], "NO_RELATION")
        self.assertIs(rr["consumer_evidence"]["seed.sql"]["ref_present"], False)
        self.assertTrue(rr["evidence"]["seed.sql"]["basis"].endswith("^"))

    # 10. historical reference extraction unreliable -> UNKNOWN (E)
    def test_10_extraction_unreliable_unknown(self):
        p = self.mk("d5eu"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        mf = [{"reference": "seed.sql", "test": "module/src/test/DemoTest.java",
               "module_id": "module", "candidates": ["seed.sql"], "reference_line": 2}]
        deleted = [("seed.sql", "staged")]
        orig = ac.extract_references

        def boom(text):
            raise ValueError("simulated unreliable extraction")

        ac.extract_references = boom
        try:
            d = ac.disambiguate_deletion_refs(mf, deleted, str(p.tmp))
        finally:
            ac.extract_references = orig
        self.assertEqual(d["ref_results"][0]["status"], "UNKNOWN")
        self.assertEqual(len(d["unknown"]), 1)
        self.assertEqual(dict(d["attributed"]), {})
        self.assertEqual(d["ref_results"][0]["consumer_evidence"]["seed.sql"]["status"],
                         "UNKNOWN")

    # ---- §6 Gate linkage (real subprocess + frozen gate) ---------------------
    def test_g1_historical_consumer_recovered_review(self):
        p = self.mk("d5g1"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        res = p.scan()
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertIn("NEW missing (deleted)", res["stdout"][:5000])

    def test_g2_post_deletion_test_not_attributed(self):
        p = self.mk("d5g2"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        self.jv(p, "seed.sql")
        res = p.scan(); a = res["art"]
        self.assertEqual(self._impact(a, "seed.sql")["consumers"], [])
        self.assertEqual(p.classify(res), "REVIEW")        # asset still missing
        self.assertNotIn("NEW missing (deleted)", res["stdout"][:5000])
        self.assertIn("NEW missing", res["stdout"][:5000])

    def test_g3_post_deletion_reference_not_attributed(self):
        p = self.mk("d5g3")
        p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("keep.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "keep.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        self.jv(p, "seed.sql")
        res = p.scan()
        self.assertEqual(self._impact(res["art"], "seed.sql")["consumers"], [])
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertNotIn("NEW missing (deleted)", res["stdout"][:5000])

    def test_g4_unknown_not_pass(self):
        p = self.mk("d5g4"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql")
        # force the historical TEST blob read to fail via a real subprocess scan:
        # corrupt the test blob object in HEAD so `git show HEAD:<test>` fails.
        blob = p.git("rev-parse", "HEAD:module/src/test/DemoTest.java").stdout.strip()
        obj = p.tmp / ".git" / "objects" / blob[:2] / blob[2:]
        if obj.is_file():
            obj.unlink()
        res = p.scan()
        self.assertEqual(p.classify(res), "REVIEW")        # not a silent PASS
        self.assertIn("UNKNOWN", res["stdout"][:5000])

    def test_g5_ambiguous_not_pass(self):
        p = self.mk("d5g5"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.put("module/seed.sql", "CREATE TABLE t_seed (id INT);\n")
        self.jv(p, "seed.sql"); p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql", "module/seed.sql")
        res = p.scan()
        self.assertEqual(p.classify(res), "REVIEW")
        self.assertIn("AMBIGUOUS", res["stdout"][:5000])
        self.assertIn("MISSING", res["stdout"][:5000])

    def test_g6_summary_finding_consistency_and_evidence(self):
        p = self.mk("d5g6"); p.put("seed.sql", "CREATE TABLE t_seed (id INT);\n")
        p.write_config(); self.git_init(p)
        p.git("rm", "-q", "seed.sql"); p.git("commit", "-q", "-m", "del")
        self.jv(p, "seed.sql")
        a = p.scan()["art"]; s = a["summary"]
        self.assertEqual(s["missing_fixtures"], len(a["missing_fixtures"]))
        self.assertEqual(s["deletion_impacts"], len(a["deletion_impacts"]))
        self.assertEqual(s["deletion_ambiguous"], len(a["deletion_disambiguation"]["ambiguous"]))
        self.assertEqual(s["deletion_unknown"], len(a["deletion_disambiguation"]["unknown"]))
        rr = self._rr_for(a, "seed.sql")
        self.assertIn("consumer_evidence", rr)
        self.assertIs(rr["consumer_evidence"]["seed.sql"]["test_existed"], False)


# ---- B3: Asset scope, reference resolution & coverage integrity (ADR-0002) --
# Fixtures A-N from the B3 card. Every behavioural test runs the REAL checker as a
# subprocess and reads back the artifact it writes; the frozen gate consumer is
# asserted where relevant. No real business tree is touched.

class TestB3AssetIntegrity(unittest.TestCase):
    def mk(self, pid="b3"):
        p = Project(pid)
        p.add_module("svc", "svc", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",), owned_tables=("t_demo",))
        return p

    def jtest(self, p, body, name="B3Test"):
        p.put("svc/src/test/java/%s.java" % name, java_test(body, name))

    def cfg(self, p, **settings):
        """Append governance.checker_settings.asset with the given B3 settings."""
        cfg = p.write_config()
        parts = []
        for k, v in settings.items():
            if isinstance(v, list):
                parts.append(k + ": [" + ", ".join('"%s"' % x for x in v) + "]")
            elif isinstance(v, bool):
                parts.append(k + ": " + ("true" if v else "false"))
            else:
                parts.append(k + ": " + str(v))
        cfg.write_text(cfg.read_text()
                       + "governance:\n  checker_settings:\n    asset: {"
                       + ", ".join(parts) + "}\n")
        return cfg

    def _refs(self, art, key):
        return [e["reference"] for e in art.get(key, [])]

    # A: normal business SQL is NOT excluded.
    def test_A_business_sql_not_excluded(self):
        p = self.mk("b3a")
        p.put("sql/business.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/business.sql";')
        art = p.scan()["art"]
        self.assertIn("sql/business.sql", art["reverse_index"])
        self.assertEqual(art["scan_stats"]["excluded_files"], 0)
        self.assertEqual(art["execution_status"], "PASS")

    # B: output backup SQL is default-excluded (and explainable).
    def test_B_output_backup_default_excluded(self):
        p = self.mk("b3b")
        p.put("sql/business.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("output/backup-140-001.sql", "CREATE TABLE t_backup (id INT);\n")
        self.jtest(p, '  String f = "sql/business.sql";')
        art = p.scan()["art"]
        self.assertNotIn("output/backup-140-001.sql", art["reverse_index"])
        self.assertEqual(art["assets_scanned"], 1)
        self.assertGreaterEqual(art["scan_stats"]["excluded_files"], 1)
        rules = {e["path"]: e["rule"] for e in art["exclusions"]}
        self.assertEqual(rules.get("output"), "default_generated_backup")

    # C: explicit asset_roots limit the walk.
    def test_C_explicit_asset_roots(self):
        p = self.mk("b3c")
        p.put("sql/a.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("data/b.sql", "CREATE TABLE t_other (id INT);\n")
        self.jtest(p, '  String f = "sql/a.sql";')
        art = p.scan(config=self.cfg(p, asset_roots=["sql"]))["art"]
        self.assertIn("sql/a.sql", art["reverse_index"])
        self.assertNotIn("data/b.sql", art["reverse_index"])
        self.assertEqual(art["assets_scanned"], 1)

    # D1: an explicitly declared asset_root overrides the default exclusion.
    def test_D1_asset_root_overrides_default_exclude(self):
        p = self.mk("b3d1")
        p.put("backup/migration.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "backup/migration.sql";')
        art = p.scan(config=self.cfg(p, asset_roots=["backup"]))["art"]
        self.assertIn("backup/migration.sql", art["reverse_index"])
        self.assertFalse(any(e["rule"] == "default_generated_backup"
                             and e["path"] == "backup" for e in art["exclusions"]))

    # D2: a formal Migration under a backup-named dir declared as a module root is
    # protected (ancestor chain) — never unconditionally excluded by name.
    def test_D2_module_root_protects_backup_migration(self):
        p = Project("b3d2")
        p.add_module("svc", "svc", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",), mapper_roots=("backup/migration",),
                     owned_tables=("t_demo",))
        p.put("svc/backup/migration/V1__init.sql",
              "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "svc/backup/migration/V1__init.sql";')
        art = p.scan()["art"]
        self.assertIn("svc/backup/migration/V1__init.sql", art["reverse_index"])

    # E: a bare extension constant ".sql" is never a resource path.
    def test_E_extension_constant_not_resource(self):
        p = self.mk("b3e")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String ext = ".sql";\n  String f = "sql/seed.sql";')
        art = p.scan()["art"]
        self.assertNotIn(".sql", self._refs(art, "missing_fixtures"))
        self.assertNotIn(".sql", self._refs(art, "unknown_references"))
        self.assertEqual(art["missing_fixtures"], [])

    # F: a Java FQCN ending in .JSON is never a JSON file path.
    def test_F_fqcn_json_not_resource(self):
        p = self.mk("b3f")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String c = "com.alibaba.fastjson2.JSON";\n'
                      '  String f = "sql/seed.sql";')
        art = p.scan()["art"]
        self.assertNotIn("com.alibaba.fastjson2.JSON", self._refs(art, "missing_fixtures"))
        self.assertNotIn("com.alibaba.fastjson2.JSON", self._refs(art, "unknown_references"))
        self.assertEqual(art["missing_fixtures"], [])

    # G: a normal relative resource path still resolves.
    def test_G_relative_resource_resolves(self):
        p = self.mk("b3g")
        p.put("data/fixtures/seed.json", '{"id": 1}\n')
        self.jtest(p, '  String f = "data/fixtures/seed.json";')
        res = p.scan()
        art = res["art"]
        self.assertIn("data/fixtures/seed.json", art["reverse_index"])
        self.assertEqual(art["missing_fixtures"], [])
        self.assertEqual(art["execution_status"], "PASS")

    # H: a genuinely missing resource still produces a Finding.
    def test_H_real_missing_still_finding(self):
        p = self.mk("b3h")
        self.jtest(p, '  String f = "sql/gone.sql";')
        res = p.scan()
        self.assertTrue(res["art"]["missing_fixtures"])
        self.assertIn("NEW missing", res["stdout"][:5000])
        self.assertEqual(p.classify(res), "REVIEW")

    # I: a library module without test_roots is NOT_APPLICABLE (does not block).
    def test_I_library_no_test_roots_not_applicable(self):
        p = Project("b3i")
        p.add_module("svc", "svc", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",), owned_tables=("t_demo",))
        p.add_module("lib", "lib", kind="library", test_roots=(),
                     source_roots=("src/main/java",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/seed.sql";')
        art = p.scan()["art"]
        cov = {c["module_id"]: c["status"] for c in art["module_coverage"]}
        self.assertEqual(cov["lib"], "NOT_APPLICABLE")
        self.assertEqual(cov["svc"], "COMPLETE")
        self.assertTrue(art["coverage_complete"])
        self.assertFalse(any(m["module_id"] == "lib" for m in art["missing_test_roots"]))
        self.assertEqual(art["execution_status"], "PASS")

    # J: a module with test_roots is counted COMPLETE.
    def test_J_module_with_test_roots_complete(self):
        p = self.mk("b3j")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/seed.sql";')
        art = p.scan()["art"]
        cov = {c["module_id"]: c for c in art["module_coverage"]}
        self.assertEqual(cov["svc"]["status"], "COMPLETE")
        self.assertGreaterEqual(cov["svc"]["test_files"], 1)
        self.assertTrue(art["coverage_complete"])

    # K: a partially INCOMPLETE module is not masked by a COMPLETE sibling.
    def test_K_partial_incomplete_not_masked(self):
        p = Project("b3k")
        p.add_module("good", "good", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",))
        p.add_module("bad", "bad", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",))
        p.put("good/src/test/java/GTest.java", java_test('  String f="x";', "GTest"))
        # bad/src/test/java is declared but never created -> INCOMPLETE
        art = p.scan()["art"]
        cov = {c["module_id"]: c["status"] for c in art["module_coverage"]}
        self.assertEqual(cov["good"], "COMPLETE")
        self.assertEqual(cov["bad"], "INCOMPLETE")
        self.assertFalse(art["coverage_complete"])
        self.assertTrue(any(m["module_id"] == "bad" for m in art["missing_test_roots"]))

    # L: a REAL large backup SQL file is not read (performance evidence, not mock).
    def test_L_large_backup_not_scanned(self):
        p = self.mk("b3l")
        huge = "-- backup dump\n" + "INSERT INTO t_backup VALUES (1);\n" * 60000
        p.put("output/backup-huge.sql", huge)            # ~1.9 MB real file
        p.put("sql/small.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/small.sql";')
        art = p.scan()["art"]
        self.assertEqual(art["assets_scanned"], 1)
        self.assertNotIn("output/backup-huge.sql", art["reverse_index"])
        self.assertGreaterEqual(art["scan_stats"]["excluded_files"], 1)
        # the huge file contributes NO bytes — it was never read/parsed
        self.assertLess(art["scan_stats"]["bytes_scanned"], 200000)
        self.assertGreater(len(huge), 1000000)

    # M: case-sensitive extension + exact path-boundary (no fuzzy basename exclude).
    def test_M_case_and_path_boundary(self):
        p = self.mk("b3m")
        p.put("data/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("backups_extra/keep.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String a = "data/seed.sql";\n'
                      '  String b = "data/SEED.SQL";\n'
                      '  String c = "backups_extra/keep.sql";')
        art = p.scan()["art"]
        self.assertIn("data/seed.sql", art["reverse_index"])
        # uppercase extension is case-uncertain -> UNKNOWN, never a fake MISSING
        self.assertIn("data/SEED.SQL", self._refs(art, "unknown_references"))
        self.assertNotIn("data/SEED.SQL", self._refs(art, "missing_fixtures"))
        # "backups_extra" is NOT the exact dir "backups"/"backup" -> not excluded
        self.assertIn("backups_extra/keep.sql", art["reverse_index"])

    # N: an ambiguous FQCN-like resource reference stays UNKNOWN (retained).
    def test_N_unknown_reference_retained(self):
        p = self.mk("b3n")
        self.jtest(p, '  String f = "com.example.dao.UserMapper.sql";')
        art = p.scan()["art"]
        self.assertIn("com.example.dao.UserMapper.sql", self._refs(art, "unknown_references"))
        self.assertNotIn("com.example.dao.UserMapper.sql", self._refs(art, "missing_fixtures"))
        self.assertGreaterEqual(art["scan_stats"]["unknown_references"], 1)

    # B3-D: scan_stats exposes all eight required fields.
    def test_scan_stats_eight_fields(self):
        p = self.mk("b3stats")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/seed.sql";')
        st = p.scan()["art"]["scan_stats"]
        for k in ("discovered_files", "scanned_files", "excluded_files", "skipped_files",
                  "bytes_scanned", "elapsed_ms", "unknown_references", "resolved_references"):
            self.assertIn(k, st)
        self.assertGreaterEqual(st["resolved_references"], 1)

    # B3-C: the top-level coverage_complete mirror is consistent with summary and
    # the per-module states (the evidence Lifecycle Core consumes).
    def test_coverage_mirror_consistent_complete(self):
        p = Project("b3mir1")
        p.add_module("svc", "svc", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",), owned_tables=("t_demo",))
        p.add_module("lib", "lib", kind="library", test_roots=(),
                     source_roots=("src/main/java",))
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/seed.sql";')
        art = p.scan()["art"]
        self.assertIs(art["coverage_complete"], True)
        self.assertIs(art["summary"]["coverage_complete"], True)
        self.assertTrue(all(c["status"] in ("COMPLETE", "NOT_APPLICABLE")
                            for c in art["module_coverage"]))

    def test_coverage_mirror_consistent_incomplete(self):
        p = Project("b3mir2")
        p.add_module("bad", "bad", kind="java", test_roots=("src/test/java",),
                     source_roots=("src/main/java",))
        art = p.scan()["art"]
        self.assertIs(art["coverage_complete"], False)
        self.assertIs(art["summary"]["coverage_complete"], False)

    # Schema wiring: exclude_paths/asset_roots materialize through the generic
    # loader/validator/model and are applied (additive extension, ADR-0002).
    def test_schema_b3_settings_load_and_apply(self):
        p = self.mk("b3sch")
        p.put("sql/a.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        p.put("output/b.sql", "CREATE TABLE t_backup (id INT);\n")
        self.jtest(p, '  String f = "sql/a.sql";')
        res = p.scan(config=self.cfg(p, exclude_paths=["output"], asset_roots=["sql"]))
        self.assertNotEqual(res["art"]["execution_status"], "BLOCKED")
        self.assertEqual(res["art"]["assets_scanned"], 1)
        self.assertIn("sql/a.sql", res["art"]["reverse_index"])

    def test_schema_b3_empty_lists_accepted(self):
        p = self.mk("b3sch0")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/seed.sql";')
        res = p.scan(config=self.cfg(p, exclude_paths=[], asset_roots=[]))
        self.assertEqual(res["art"]["execution_status"], "PASS")

    def test_schema_b3_unknown_field_rejected(self):
        p = self.mk("b3schx")
        p.put("sql/seed.sql", "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n")
        self.jtest(p, '  String f = "sql/seed.sql";')
        cfg = p.write_config()
        cfg.write_text(cfg.read_text()
                       + "governance:\n  checker_settings:\n    asset: {bogus_field: 1}\n")
        res = p.scan(config=cfg)
        self.assertNotEqual(res["rc"], 0)
        self.assertEqual(res["art"]["execution_status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
