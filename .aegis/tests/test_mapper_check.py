#!/usr/bin/env python3
"""AEGIS v1.1 P2-B — project-aware Mapper Checker (ARCH-003) tests.

All fixtures are temporary projects built under tempfile; NOTHING depends on
the zichan database or any real project tree. Three independent project shapes
are exercised (task §9):
  A. single-module MyBatis
  B. multi-module Maven + MyBatis (incl. multi-level aggregator)
  C. Java + Vue mixed

Every behavioural test runs the REAL checker as a subprocess and reads back the
machine-readable artifact it writes, so the frozen gate/baseline consumption
contract (stdout markers, exit codes, p3c-scan.json schema) is what is asserted
— not an in-process shortcut. Pure SQL-extraction edge cases call extract_tables
directly (still the production function, no reimplementation).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "mapper-check.py"

_spec = importlib.util.spec_from_file_location("mapper_check_under_test", SCRIPT)
mc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mc)

# Frozen consumers (read-only): verify the real gate/baseline contract is honoured.
_gate_spec = importlib.util.spec_from_file_location("gate_check_frozen", HERE.parent / "scripts" / "gate-check.py")
gate = importlib.util.module_from_spec(_gate_spec)
_gate_spec.loader.exec_module(gate)
_base_spec = importlib.util.spec_from_file_location("baseline_check_frozen", HERE.parent / "scripts" / "baseline-check.py")
base = importlib.util.module_from_spec(_base_spec)
_base_spec.loader.exec_module(base)

POM_NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def pom(artifact, packaging="jar", modules=()):
    mods = ""
    if modules:
        mods = "<modules>" + "".join(f"<module>{m}</module>" for m in modules) + "</modules>"
    return (f'<project {POM_NS}><modelVersion>4.0.0</modelVersion>'
            f'<artifactId>{artifact}</artifactId><packaging>{packaging}</packaging>{mods}</project>')


def mapper_xml(namespace, statements):
    """statements: list of (tag, id, sql)."""
    body = "\n".join(f'  <{tag} id="{sid}">{sql}</{tag}>' for tag, sid, sql in statements)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<mapper namespace="{namespace}">\n{body}\n</mapper>\n')


CONFIG_HEAD = """schema_version: 1
project:
  project_id: {pid}
  project_name: {pid}
  root: ".."
technology:
  java: {{enabled: true, build_tool: maven}}
  mybatis: {{enabled: {mybatis}}}
modules:
"""


def module_yaml(mid, path, tables, prefixes, mapper_roots=(), deps=(), kind="java",
                source_roots=("src/main/java",)):
    lines = [f"  - module_id: {mid}", f'    module_path: "{path}"', f"    kind: {kind}"]
    if kind == "java":
        lines.append("    source_roots: [" + ", ".join(f'"{s}"' for s in source_roots) + "]")
    if mapper_roots:
        lines.append("    mapper_roots: [" + ", ".join(f'"{s}"' for s in mapper_roots) + "]")
    if prefixes:
        lines.append("    package_prefix: " + prefixes[0])
    lines.append("    owned_tables: [" + ", ".join(tables) + "]")
    lines.append("    allowed_dependencies: [" + ", ".join(deps) + "]")
    return "\n".join(lines) + "\n"


CONFIG_TAIL = """build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  exceptions_path: .aegis/assessments/architecture/exceptions.yaml
  applicable_profiles: [java-spring]
"""


class Project:
    """Temporary fixture project builder."""

    def __init__(self, pid="fixture"):
        self.tmp = Path(tempfile.mkdtemp(prefix="p2b_" + pid + "_",
                                        dir=os.environ.get("P2B_TMPDIR") or None))
        self.pid = pid
        self.modules = []          # yaml chunks
        self.mybatis = True

    def put(self, rel, content):
        f = self.tmp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
        return f

    def add_module(self, mid, path, tables, prefixes, mapper_roots=(), deps=(),
                   kind="java", source_roots=("src/main/java",)):
        self.modules.append(module_yaml(mid, path, tables, prefixes, mapper_roots,
                                        deps, kind, source_roots))
        return self

    def java_iface(self, path, package, name):
        rel = f"{path}/src/main/java/" + package.replace(".", "/") + f"/{name}.java"
        self.put(rel, f"package {package};\npublic interface {name} {{ }}\n")

    def exceptions(self, entries):
        # Real frozen schema (arch-check.load_exceptions): required
        # source_module/target_module/target_class; optional rule/file/operation/expires.
        # For ARCH-003 target_class is the NORMALIZED (lower-case) table name,
        # matching arch-check.build_table_owner / _norm_table (frozen convention).
        body = "exceptions:\n"
        for e in entries:
            body += (f'  - exception_id: {e["id"]}\n'
                     f'    rule: {e.get("rule_id","ARCH-003")}\n'
                     f'    source_module: {e["source_module"]}\n'
                     f'    target_module: {e["target_module"]}\n'
                     f'    target_class: {e["target_table"].lower()}\n'
                     f'    operation: {e.get("operation","READ")}\n'
                     f'    expires: "{e["expires_at"]}"\n')
        self.put(".aegis/assessments/architecture/exceptions.yaml", body)

    def write_config(self):
        cfg = CONFIG_HEAD.format(pid=self.pid, mybatis=str(self.mybatis).lower())
        cfg += "".join(self.modules) + CONFIG_TAIL
        return self.put(".aegis/aegis-project.yaml", cfg)

    def run(self):
        cfg = self.write_config()
        r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg)],
                           capture_output=True, text=True)
        art_path = self.tmp / ".aegis/assessments/architecture/p3c-scan.json"
        art = json.loads(art_path.read_text()) if art_path.is_file() else None
        return r.returncode, r.stdout, r.stderr, art


def findings_by_sql(art, sql_id):
    return [f for f in art["findings"] if f.get("sql_id") == sql_id]


def struct_rules(art):
    """All structure-finding identifiers (rule + code) for membership asserts."""
    out = set()
    for s in art.get("structure_findings", []):
        for k in ("rule", "code"):
            if s.get(k):
                out.add(str(s[k]))
    return out


def classifications(art):
    return {f["classification"] for f in art["findings"]}


# ---------------------------------------------------------------------------
# Fixture A — single-module MyBatis
# ---------------------------------------------------------------------------
def project_a(pid="a"):
    p = Project(pid)
    p.put("pom.xml", pom("single", "jar"))
    p.add_module("app", ".", ["app_order", "app_user"], ["com.demo.app"],
                 mapper_roots=("src/main/resources/mapper",))
    p.java_iface(".", "com.demo.app", "AppMapper")
    return p


# ---------------------------------------------------------------------------
# Fixture B — multi-module Maven (parent + core + biz), multi-level capable
# ---------------------------------------------------------------------------
def project_b(pid="b"):
    p = Project(pid)
    p.put("pom.xml", pom("parent", "pom", ["platform/core", "platform/biz"]))
    p.put("platform/pom.xml", pom("platform", "pom", ["core", "biz"]))
    # NOTE: parent declares platform/core & platform/biz directly; the extra
    # platform aggregator is exercised separately in the multi-level test.
    p.put("platform/core/pom.xml", pom("core", "jar"))
    p.put("platform/biz/pom.xml", pom("biz", "jar"))
    p.add_module("core", "platform/core", ["app_core"], ["com.demo.core"],
                 mapper_roots=("src/main/resources/mapper",))
    p.add_module("biz", "platform/biz", ["app_biz", "app_contract"], ["com.demo.biz"],
                 mapper_roots=("src/main/resources/mapper",), deps=("core",))
    p.java_iface("platform/core", "com.demo.core", "CoreMapper")
    p.java_iface("platform/biz", "com.demo.biz", "BizMapper")
    # F-32: declared mapper_roots are required to exist; create both resource
    # dirs so the multi-module fixture is valid (test assertions unchanged).
    (p.tmp / "platform/core/src/main/resources/mapper").mkdir(parents=True, exist_ok=True)
    (p.tmp / "platform/biz/src/main/resources/mapper").mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# Fixture C — Java + Vue mixed
# ---------------------------------------------------------------------------
def project_c(pid="c"):
    p = Project(pid)
    p.put("pom.xml", pom("mixed", "pom", ["backend"]))
    p.put("backend/pom.xml", pom("backend", "jar"))
    p.add_module("backend", "backend", ["app_asset"], ["com.demo.backend"],
                 mapper_roots=("src/main/resources/mapper",))
    p.add_module("web", "frontend", [], [], kind="frontend", source_roots=())
    p.put("frontend/package.json", '{"name":"web","version":"1.0.0"}')
    p.put("frontend/src/App.vue", "<template><div/></template>")
    p.java_iface("backend", "com.demo.backend", "AssetMapper")
    return p


class SqlExtractionTests(unittest.TestCase):
    """Pure production extract_tables() — task §5 read/write semantics."""

    def ops(self, sql):
        return {t["name"]: t["operation"] for t in mc.extract_tables(sql)}

    def test_join_reads_both(self):
        self.assertEqual(self.ops("SELECT a.x FROM app_a a JOIN app_b b ON a.id=b.id"),
                         {"APP_A": "READ", "APP_B": "READ"})

    def test_subquery_table(self):
        self.assertEqual(self.ops("SELECT x FROM app_a WHERE id IN (SELECT id FROM app_b)"),
                         {"APP_A": "READ", "APP_B": "READ"})

    def test_cte_source_not_alias(self):
        ops = self.ops("WITH t AS (SELECT id FROM app_b) SELECT x FROM app_a JOIN t ON app_a.id=t.id")
        self.assertEqual(ops, {"APP_A": "READ", "APP_B": "READ"})  # alias t excluded

    def test_union(self):
        self.assertEqual(self.ops("SELECT x FROM app_a UNION SELECT y FROM app_b"),
                         {"APP_A": "READ", "APP_B": "READ"})

    def test_insert_select_write_and_read(self):
        self.assertEqual(self.ops("INSERT INTO app_a SELECT * FROM app_b"),
                         {"APP_A": "WRITE", "APP_B": "READ"})

    def test_multi_table_update(self):
        self.assertEqual(self.ops("UPDATE app_a a JOIN app_b b ON a.id=b.id SET a.x=b.y"),
                         {"APP_A": "WRITE", "APP_B": "READ"})

    def test_replace_write(self):
        self.assertEqual(self.ops("REPLACE INTO app_a (x) VALUES (1)"), {"APP_A": "WRITE"})

    def test_merge_write_and_read(self):
        self.assertEqual(self.ops("MERGE INTO app_a USING app_b ON (app_a.id=app_b.id) "
                                  "WHEN MATCHED THEN UPDATE SET x=1"),
                         {"APP_A": "WRITE", "APP_B": "READ"})

    def test_schema_qualified_normalized(self):
        self.assertEqual(self.ops('SELECT x FROM "biz"."app_b"'), {"APP_B": "READ"})

    def test_backtick_identifier(self):
        self.assertEqual(self.ops("SELECT x FROM `app_a`"), {"APP_A": "READ"})

    def test_parameter_not_dynamic_table(self):
        t = mc.extract_tables("SELECT x FROM app_a WHERE id=#{id}")
        self.assertEqual(t[0]["name"], "APP_A")
        self.assertFalse(t[0]["dynamic"])

    def test_full_dynamic_table_flagged(self):
        t = mc.extract_tables("SELECT x FROM ${tableName}")
        self.assertTrue(t[0]["dynamic"])

    def test_single_delete_write(self):
        self.assertEqual(self.ops("DELETE FROM app_a WHERE id=1"), {"APP_A": "WRITE"})


class FixtureATests(unittest.TestCase):
    """Single-module MyBatis — scenarios 1, 9, 10, 11, 12, 15."""

    def test_01_own_select_compliant(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "get", "SELECT x FROM app_order WHERE id=#{id}")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertIn("COMPLIANT", classifications(art))
        self.assertNotIn("ARCH_003_VIOLATION:", out)

    def test_09_dynamic_condition_still_identified(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper",
                         [("select", "dyn", "SELECT x FROM app_order <where><if test='id!=null'>AND id=#{id}</if></where>")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        f = findings_by_sql(art, "dyn")[0]
        self.assertEqual(f["table"], "app_order")
        self.assertEqual(f["classification"], "COMPLIANT")

    def test_10_dynamic_table_unknown_not_pass(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "dyn", "SELECT x FROM ${tableName}")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)  # UNKNOWN exit
        self.assertIn("UNKNOWN", classifications(art))
        self.assertNotIn("COMPLIANT", classifications(art))

    def test_11_include_resolved(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              '<?xml version="1.0"?>\n<mapper namespace="com.demo.app.AppMapper">\n'
              '  <sql id="cols">x, y</sql>\n'
              '  <select id="inc">SELECT <include refid="cols"/> FROM app_order</select>\n</mapper>\n')
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "inc")[0]["table"], "app_order")

    def test_12_unresolved_include_not_silent(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              '<?xml version="1.0"?>\n<mapper namespace="com.demo.app.AppMapper">\n'
              '  <select id="bad">SELECT <include refid="missing"/> FROM app_order</select>\n</mapper>\n')
        rc, out, err, art = p.run()
        self.assertNotEqual(rc, 0)  # must not silently PASS
        self.assertTrue(any("INCLUDE" in r for r in struct_rules(art))
                        or "UNKNOWN" in classifications(art), out)

    def test_15_unknown_table_owner_unknown(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "u", "SELECT x FROM mystery_table")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("UNKNOWN", classifications(art))


class FixtureBTests(unittest.TestCase):
    """Multi-module Maven — scenarios 2,3,4,5,6,7,8,13,14,16,17,18,19,20."""

    def _core_mapper(self, p, statements, ns="com.demo.core.CoreMapper"):
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml", mapper_xml(ns, statements))

    def test_02_cross_select_review(self):
        p = project_b()
        self._core_mapper(p, [("select", "cr", "SELECT x FROM app_contract")])
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)  # READ → REVIEW, not hard fail
        self.assertIn("CROSS_MODULE_READ:", out)
        self.assertIn("CROSS_MODULE_READ", classifications(art))

    def test_03_cross_update_block(self):
        p = project_b()
        self._core_mapper(p, [("update", "cu", "UPDATE app_contract SET x=1")])
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, out + err)
        self.assertIn("ARCH_003_VIOLATION:", out)
        self.assertIn("ARCH_003_VIOLATION", classifications(art))

    def test_04_multi_join_own_and_cross(self):
        p = project_b()
        self._core_mapper(p, [("select", "j", "SELECT c.x FROM app_contract c JOIN app_core k ON c.id=k.id")])
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        fs = findings_by_sql(art, "j")
        by_table = {f["table"].upper(): f["classification"] for f in fs}
        self.assertEqual(by_table["APP_CONTRACT"], "CROSS_MODULE_READ")
        self.assertEqual(by_table["APP_CORE"], "COMPLIANT")

    def test_05_subquery_cross(self):
        p = project_b()
        self._core_mapper(p, [("select", "sq", "SELECT x FROM app_core WHERE id IN (SELECT id FROM app_biz)")])
        rc, out, err, art = p.run()
        self.assertIn("CROSS_MODULE_READ", classifications(art))

    def test_06_cte_cross(self):
        p = project_b()
        self._core_mapper(p, [("select", "cte", "WITH t AS (SELECT id FROM app_biz) SELECT x FROM app_core JOIN t ON app_core.id=t.id")])
        rc, out, err, art = p.run()
        self.assertIn("CROSS_MODULE_READ", classifications(art))

    def test_07_insert_select_write_violation_and_read(self):
        p = project_b()
        self._core_mapper(p, [("insert", "is", "INSERT INTO app_biz SELECT * FROM app_contract")])
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, out + err)
        fs = findings_by_sql(art, "is")
        by_table = {f["table"].upper(): (f["operation"], f["classification"]) for f in fs}
        self.assertEqual(by_table["APP_BIZ"], ("WRITE", "ARCH_003_VIOLATION"))
        self.assertEqual(by_table["APP_CONTRACT"], ("READ", "CROSS_MODULE_READ"))

    def test_08_multi_table_write(self):
        p = project_b()
        self._core_mapper(p, [("update", "mw", "UPDATE app_core a JOIN app_biz b ON a.id=b.id SET a.x=b.y")])
        rc, out, err, art = p.run()
        fs = findings_by_sql(art, "mw")
        by_table = {f["table"].upper(): (f["operation"], f["classification"]) for f in fs}
        self.assertEqual(by_table["APP_CORE"], ("WRITE", "COMPLIANT"))
        self.assertEqual(by_table["APP_BIZ"], ("READ", "CROSS_MODULE_READ"))
        self.assertEqual(rc, 0, out + err)  # cross READ → review, not hard fail

    def test_13_namespace_conflict(self):
        p = project_b()
        # core mapper file but namespace points at biz package → conflict
        self._core_mapper(p, [("select", "ok", "SELECT x FROM app_core")], ns="com.demo.biz.BizMapper")
        rc, out, err, art = p.run()
        self.assertTrue(any("NAMESPACE" in r for r in struct_rules(art)), out)

    def test_14_mapper_root_missing(self):
        p = project_b()
        p.add_module("ghost", "platform/ghost", ["app_ghost"], ["com.demo.ghost"],
                     mapper_roots=("src/main/resources/mapper",))
        p.put("platform/ghost/pom.xml", pom("ghost", "jar"))
        # no mapper dir created → declared mapper root absent
        rc, out, err, art = p.run()
        self.assertTrue(rc == 2 or (art and any("MAPPER_ROOT_MISSING" in r or "MAPPER" in r
                                                for r in struct_rules(art))), out)

    def test_16_duplicate_owned_tables(self):
        p = project_b()
        # add app_core also to biz → duplicate ownership across modules
        p.modules = []
        p.add_module("core", "platform/core", ["app_core"], ["com.demo.core"],
                     mapper_roots=("src/main/resources/mapper",))
        p.add_module("biz", "platform/biz", ["app_core", "app_biz"], ["com.demo.biz"],
                     mapper_roots=("src/main/resources/mapper",))
        self._core_mapper(p, [("select", "ok", "SELECT x FROM app_core")])
        rc, out, err, art = p.run()
        self.assertTrue(rc in (2, 3) or (art and any("DUPLICATE_TABLE_OWNER" in r or "TABLE" in r
                                                     for r in struct_rules(art))), out)

    def test_17_active_exception_existing(self):
        p = project_b()
        self._core_mapper(p, [("select", "cr", "SELECT x FROM app_contract")])
        p.exceptions([{"id": "EX-1", "source_module": "core", "target_module": "biz",
                       "target_table": "app_contract", "operation": "READ",
                       "expires_at": "2099-01-01"}])
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("EXISTING_EXCEPTION", classifications(art))
        self.assertEqual(art["summary"]["existing_exception_count"], 1)

    def test_18_expired_exception_block(self):
        p = project_b()
        self._core_mapper(p, [("select", "cr", "SELECT x FROM app_contract")])
        p.exceptions([{"id": "EX-1", "source_module": "core", "target_module": "biz",
                       "target_table": "app_contract", "operation": "READ",
                       "expires_at": "2000-01-01"}])
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, out + err)
        self.assertIn("EXPIRED_EXCEPTION", classifications(art))
        self.assertIn("EXPIRED_EXCEPTION:", out)
        self.assertEqual(art["summary"]["expired_exception_count"], 1)

    def test_19_zero_scan_blocked(self):
        p = project_b()  # modules declare mapper_roots but no XML files at all
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, out + err)
        self.assertIn("BLOCKED", out)  # frozen contract: BLOCKED via stdout+exit, no artifact

    def test_20_multilevel_maven(self):
        p = Project("ml")
        p.put("pom.xml", pom("root", "pom", ["group"]))
        p.put("group/pom.xml", pom("group", "pom", ["sub"]))
        p.put("group/sub/pom.xml", pom("sub", "jar"))
        p.add_module("sub", "group/sub", ["app_sub"], ["com.demo.sub"],
                     mapper_roots=("src/main/resources/mapper",))
        p.java_iface("group/sub", "com.demo.sub", "SubMapper")
        p.put("group/sub/src/main/resources/mapper/SubMapper.xml",
              mapper_xml("com.demo.sub.SubMapper", [("select", "g", "SELECT x FROM app_sub")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(art["summary"]["scanned_files"], 1)
        self.assertIn("COMPLIANT", classifications(art))
        # aggregator topology recorded (root + group are aggregators)
        aggs = {t["path"] for t in art.get("maven_topology", []) if t["is_aggregator"]}
        self.assertIn("group", aggs)


class FixtureCTests(unittest.TestCase):
    """Java + Vue mixed — vue module ignored, java mapper still scanned."""

    def test_mixed_vue_ignored_java_scanned(self):
        p = project_c()
        p.put("backend/src/main/resources/mapper/AssetMapper.xml",
              mapper_xml("com.demo.backend.AssetMapper", [("select", "g", "SELECT x FROM app_asset")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(art["summary"]["scanned_files"], 1)
        self.assertIn("COMPLIANT", classifications(art))


class ProtocolTests(unittest.TestCase):
    """Frozen gate/baseline consumption contract — task §7/§8/§10."""

    def test_mybatis_disabled_skipped(self):
        p = project_a()
        p.mybatis = False
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "g", "SELECT x FROM app_order")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("SKIPPED", out)  # frozen contract: SKIPPED via stdout+exit, no artifact

    def test_finding_schema_fields(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("update", "cu", "UPDATE app_contract SET x=1")]))
        rc, out, err, art = p.run()
        required = {"rule_id", "source_module", "target_module", "table", "operation",
                    "classification", "file", "line", "sql_id", "evidence", "exception_status"}
        for f in art["findings"]:
            self.assertTrue(required.issubset(f.keys()), f.keys())
            self.assertFalse(os.path.isabs(f["file"]), "file must be project-root-relative")
            self.assertTrue(f["file"].startswith("platform/"))

    def test_summary_schema_fields(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "g", "SELECT x FROM app_order")]))
        rc, out, err, art = p.run()
        required = {"scanned_files", "parsed_files", "failed_files", "read_count", "write_count",
                    "unknown_count", "new_violation_count", "existing_exception_count",
                    "expired_exception_count"}
        self.assertTrue(required.issubset(art["summary"].keys()), art["summary"].keys())

    def test_artifact_tool_identity(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "g", "SELECT x FROM app_order")]))
        rc, out, err, art = p.run()
        self.assertEqual(art["checker"], "mapper-check")
        self.assertIn("version", art)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertIn("summary", art)
        self.assertIn("findings", art)

    def test_large_output_markers_not_lost(self):
        # >5000 chars of findings: every violation marker must still be present
        p = project_b()
        stmts = [("update", f"cu{i}", f"UPDATE app_contract SET x={i}") for i in range(60)]
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", stmts))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4)
        self.assertGreater(len(out), 5000)
        for i in range(60):
            self.assertIn(f"sql_id=cu{i}", out)
        self.assertEqual(art["summary"]["new_violation_count"], 60)


class GateIntegrationTests(unittest.TestCase):
    """§10: feed REAL mapper subprocess output to the FROZEN gate/baseline logic.

    gate-check.run_checker maps exit!=0 -> status FAIL, and classify_gate checks
    FAIL before any output text. The frozen mapper text branch only yields REVIEW,
    so hard violations (WRITE/expired/UNKNOWN/BLOCKED) surface as FAIL — the
    blocking, non-PASS equivalent (gate-check.py has no mapper BLOCK branch).
    """

    def _gate(self, p):
        rc, out, err, art = p.run()
        cr = {"status": "PASS" if rc == 0 else "FAIL", "output": out[:5000], "exit_code": rc}
        return rc, gate.classify_gate("mapper", cr, "ci"), art, out

    def _core(self, p, stmts):
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", stmts))

    def test_gate_classification_matrix(self):
        cases = []
        p = project_b(); self._core(p, [("select", "ok", "SELECT x FROM app_core")]); cases.append(("compliant", p, "PASS"))
        p = project_b(); self._core(p, [("select", "cr", "SELECT x FROM app_contract")]); cases.append(("new_READ", p, "REVIEW"))
        p = project_b(); self._core(p, [("update", "cu", "UPDATE app_contract SET x=1")]); cases.append(("new_WRITE", p, "FAIL"))
        p = project_b(); self._core(p, [("select", "cr", "SELECT x FROM app_contract")])
        p.exceptions([{"id": "EX", "source_module": "core", "target_module": "biz",
                       "target_table": "app_contract", "operation": "READ", "expires_at": "2000-01-01"}])
        cases.append(("expired", p, "FAIL"))
        p = project_a(); p.put("src/main/resources/mapper/AppMapper.xml",
                               mapper_xml("com.demo.app.AppMapper", [("select", "d", "SELECT x FROM ${t}")]))
        cases.append(("UNKNOWN", p, "FAIL"))
        cases.append(("BLOCKED_zero", project_b(), "FAIL"))
        p = project_a(); p.mybatis = False
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "g", "SELECT x FROM app_order")]))
        cases.append(("SKIPPED", p, "PASS"))
        for name, p, expect in cases:
            with self.subTest(case=name):
                rc, g, art, out = self._gate(p)
                self.assertEqual(g, expect, f"{name}: rc={rc} gate={g}\n{out[:400]}")

    def test_unknown_and_blocked_never_pass(self):
        p = project_a(); p.put("src/main/resources/mapper/AppMapper.xml",
                               mapper_xml("com.demo.app.AppMapper", [("select", "d", "SELECT x FROM ${t}")]))
        _, g, _, _ = self._gate(p); self.assertNotEqual(g, "PASS")
        _, g, _, _ = self._gate(project_b()); self.assertNotEqual(g, "PASS")

    def test_baseline_consumes_mapper_findings(self):
        p = project_b(); self._core(p, [("update", "cu", "UPDATE app_contract SET x=1")])
        rc, g, art, out = self._gate(p)
        edges = base.normalize_arch_findings(art["findings"])
        self.assertEqual(len(edges), 1)
        e = edges[0]
        self.assertEqual(e["rule"], "ARCH-003")
        self.assertEqual(e["source"], "core")
        self.assertEqual(e["target"], "biz")
        self.assertEqual(e["classification"], "ARCH_003_VIOLATION")
        self.assertTrue(e["id"].startswith("ARCH-003:core:biz"))

    def test_large_read_marker_survives_gate_truncation(self):
        p = project_b()
        self._core(p, [("select", f"cr{i}", f"SELECT x FROM app_contract WHERE id={i}") for i in range(80)])
        rc, g, art, out = self._gate(p)
        self.assertGreater(len(out), 5000)
        self.assertIn("CROSS_MODULE", out[:5000])  # classification marker before truncation
        self.assertEqual(g, "REVIEW")


class MapperRootCompletenessTests(unittest.TestCase):
    """F-32 — required mapper_roots must exist; partial success must not mask a
    missing required root; optional ('?' suffix) roots and disabled MyBatis differ."""

    def test_single_required_root_missing_blocks(self):
        p = project_b()  # core+biz dirs exist
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        p.add_module("ghost", "platform/ghost", ["app_ghost"], ["com.demo.ghost"],
                     mapper_roots=("src/main/resources/mapper",))
        p.put("platform/ghost/pom.xml", pom("ghost", "jar"))  # root dir absent
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, out + err)  # BLOCKED despite core scanning fine
        self.assertIn("MAPPER_ROOT_MISSING", out)

    def test_one_of_multiple_roots_missing_blocks(self):
        p = project_a()
        p.modules = []
        p.add_module("app", ".", ["app_order"], ["com.demo.app"],
                     mapper_roots=("src/main/resources/mapper", "src/main/resources/extra"))
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "g", "SELECT x FROM app_order")]))
        rc, out, err, art = p.run()  # 'extra' root absent
        self.assertEqual(rc, 2, out + err)
        self.assertIn("MAPPER_ROOT_MISSING", out)

    def test_all_roots_missing_blocks(self):
        p = project_a()  # declares mapper_root but no dir / no files created
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, out + err)
        self.assertIn("MAPPER_ROOT_MISSING", out)

    def test_optional_root_missing_not_blocked(self):
        p = project_a()
        p.modules = []
        p.add_module("app", ".", ["app_order"], ["com.demo.app"],
                     mapper_roots=("src/main/resources/mapper", "src/main/resources/optional?"))
        p.put("src/main/resources/mapper/AppMapper.xml",
              mapper_xml("com.demo.app.AppMapper", [("select", "g", "SELECT x FROM app_order")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)  # optional absent -> WARN, not BLOCKED
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertIn("MAPPER_ROOT_OPTIONAL_MISSING", struct_rules(art))
        self.assertNotIn("MAPPER_ROOT_MISSING", struct_rules(art))

    def test_mybatis_disabled_missing_root_skipped(self):
        p = project_a()
        p.mybatis = False  # no mapper dir created
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("SKIPPED", out)  # skip precedes root validation


class UnassignedMapperTests(unittest.TestCase):
    """F-33 — candidate discovery finds MyBatis XML outside declared mapper_roots;
    ordinary XML is not mistaken for a Mapper; multi-owner is ambiguous."""

    def test_unassigned_mapper_blocked(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        # stray mapper under resources but NOT under .../mapper root; cross WRITE
        p.put("platform/core/src/main/resources/stray/StrayMapper.xml",
              mapper_xml("com.demo.core.StrayMapper", [("update", "w", "UPDATE app_contract SET x=1")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 2, out + err)
        self.assertIn("MAPPER_UNASSIGNED", out)

    def test_ordinary_xml_not_flagged(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        p.put("platform/core/src/main/resources/spring.xml",
              '<?xml version="1.0"?>\n<beans><bean id="x"/></beans>\n')
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("MAPPER_UNASSIGNED", struct_rules(art))

    def test_multi_module_ownership_conflict(self):
        p = Project("conf")
        p.put("pom.xml", pom("conf", "jar"))
        p.add_module("m1", ".", ["app_one"], ["com.demo.m1"], mapper_roots=("shared/mapper",))
        p.add_module("m2", ".", ["app_two"], ["com.demo.m2"], mapper_roots=("shared/mapper",))
        p.put("shared/mapper/M.xml",
              mapper_xml("com.demo.m1.M", [("select", "g", "SELECT x FROM app_one")]))
        rc, out, err, art = p.run()
        self.assertNotEqual(rc, 0)  # not silently first-module
        self.assertIn("MODULE_AMBIGUOUS", out)

    def test_namespace_dir_conflict(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.biz.BizMapper", [("select", "g", "SELECT x FROM app_core")]))
        rc, out, err, art = p.run()
        self.assertIn("NAMESPACE_CONFLICT", struct_rules(art))

    def test_configured_mapper_normal(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(art["summary"]["scanned_files"], 1)
        self.assertIn("COMPLIANT", classifications(art))


class IncludeCycleTests(unittest.TestCase):
    """F-34 — include call-stack cycle/depth detection -> UNKNOWN, never silent;
    legal nesting and shared fragments still resolve."""

    def _put(self, p, body):
        p.put("src/main/resources/mapper/AppMapper.xml",
              '<?xml version="1.0"?>\n<mapper namespace="com.demo.app.AppMapper">\n'
              + body + '\n</mapper>\n')

    def test_direct_cycle_unknown(self):
        p = project_a()
        self._put(p, '  <sql id="a">SELECT x FROM <include refid="a"/></sql>\n'
                     '  <select id="cyc"><include refid="a"/></select>')
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("INCLUDE_CYCLE", struct_rules(art))
        self.assertIn("UNKNOWN", classifications(art))

    def test_indirect_cycle_unknown(self):
        p = project_a()
        self._put(p, '  <sql id="a">SELECT x FROM <include refid="b"/></sql>\n'
                     '  <sql id="b">app_order WHERE id IN (<include refid="a"/>)</sql>\n'
                     '  <select id="cyc"><include refid="a"/></select>')
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("INCLUDE_CYCLE", struct_rules(art))

    def test_depth_exceeded_unknown(self):
        p = project_a()
        frags = []
        for i in range(25):
            nxt = f'<include refid="f{i+1}"/>' if i < 24 else 'app_order'
            frags.append(f'  <sql id="f{i}">SELECT x FROM {nxt}</sql>')
        frags.append('  <select id="deep"><include refid="f0"/></select>')
        self._put(p, "\n".join(frags))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("INCLUDE_DEPTH_EXCEEDED", struct_rules(art))

    def test_legal_nested_resolves(self):
        p = project_a()
        self._put(p, '  <sql id="base">app_order</sql>\n'
                     '  <sql id="mid">SELECT x FROM <include refid="base"/></sql>\n'
                     '  <select id="ok"><include refid="mid"/></select>')
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "ok")[0]["classification"], "COMPLIANT")

    def test_legal_shared_fragment(self):
        p = project_a()
        self._put(p, '  <sql id="cols">x, y</sql>\n'
                     '  <select id="s1">SELECT <include refid="cols"/> FROM app_order</select>\n'
                     '  <select id="s2">SELECT <include refid="cols"/> FROM app_user</select>')
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "s1")[0]["classification"], "COMPLIANT")
        self.assertEqual(findings_by_sql(art, "s2")[0]["classification"], "COMPLIANT")


class MultiTableWriteTests(unittest.TestCase):
    """F-35 — multi-table UPDATE/DELETE alias->real-table write targeting."""

    def ops(self, sql):
        return {t["name"]: t["operation"] for t in mc.extract_tables(sql)}

    def test_update_join_table_write_unit(self):
        self.assertEqual(self.ops("UPDATE app_core a JOIN app_biz b ON a.id=b.id SET b.status=1"),
                         {"APP_CORE": "READ", "APP_BIZ": "WRITE"})

    def test_update_multi_write_unit(self):
        self.assertEqual(self.ops("UPDATE app_core a JOIN app_biz b ON a.id=b.id SET a.x=1, b.y=2"),
                         {"APP_CORE": "WRITE", "APP_BIZ": "WRITE"})

    def test_delete_single_target_alias_unit(self):
        self.assertEqual(self.ops("DELETE b FROM app_core a JOIN app_biz b ON a.id=b.id"),
                         {"APP_CORE": "READ", "APP_BIZ": "WRITE"})

    def test_delete_multi_target_alias_unit(self):
        self.assertEqual(self.ops("DELETE a,b FROM app_core a JOIN app_biz b ON a.id=b.id"),
                         {"APP_CORE": "WRITE", "APP_BIZ": "WRITE"})

    def test_schema_qualified_backtick_multi_unit(self):
        self.assertEqual(self.ops("UPDATE `app_core` a JOIN `biz`.`app_biz` b ON a.id=b.id SET b.x=1"),
                         {"APP_CORE": "READ", "APP_BIZ": "WRITE"})

    def test_unknown_alias_unknown_unit(self):
        t = mc.extract_tables("UPDATE app_core a JOIN app_biz b ON a.id=b.id SET z.x=1")
        self.assertTrue(any(x["dynamic"] and x["operation"] == "WRITE" for x in t))

    def _core(self, p, sql, tag="update", sid="mw"):
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [(tag, sid, sql)]))

    def test_update_left_table_write_integration(self):
        p = project_b()
        self._core(p, "UPDATE app_core a JOIN app_biz b ON a.id=b.id SET a.x=1")
        rc, out, err, art = p.run()
        by = {f["table"].upper(): (f["operation"], f["classification"])
              for f in findings_by_sql(art, "mw")}
        self.assertEqual(by["APP_CORE"], ("WRITE", "COMPLIANT"))
        self.assertEqual(by["APP_BIZ"], ("READ", "CROSS_MODULE_READ"))
        self.assertEqual(rc, 0, out + err)

    def test_update_join_table_write_integration(self):
        p = project_b()
        self._core(p, "UPDATE app_core a JOIN app_biz b ON a.id=b.id SET b.status=1")
        rc, out, err, art = p.run()
        by = {f["table"].upper(): (f["operation"], f["classification"])
              for f in findings_by_sql(art, "mw")}
        self.assertEqual(by["APP_CORE"], ("READ", "COMPLIANT"))
        self.assertEqual(by["APP_BIZ"], ("WRITE", "ARCH_003_VIOLATION"))
        self.assertEqual(rc, 4, out + err)

    def test_delete_target_alias_integration(self):
        p = project_b()
        self._core(p, "DELETE b FROM app_core a JOIN app_biz b ON a.id=b.id", tag="delete")
        rc, out, err, art = p.run()
        by = {f["table"].upper(): (f["operation"], f["classification"])
              for f in findings_by_sql(art, "mw")}
        self.assertEqual(by["APP_BIZ"], ("WRITE", "ARCH_003_VIOLATION"))
        self.assertEqual(by["APP_CORE"], ("READ", "COMPLIANT"))
        self.assertEqual(rc, 4, out + err)

    def test_unknown_alias_unknown_integration(self):
        p = project_b()
        self._core(p, "UPDATE app_core a JOIN app_biz b ON a.id=b.id SET z.x=1")
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("UNKNOWN", classifications(art))


class GateLinkageP2B1Tests(unittest.TestCase):
    """§8 — feed the NEW P2-B.1 failure modes' real subprocess output to the
    frozen gate classify_gate; none may PASS (gate has no mapper BLOCK branch,
    so non-zero exit -> FAIL is the blocking equivalent)."""

    def _gate(self, p):
        rc, out, err, art = p.run()
        cr = {"status": "PASS" if rc == 0 else "FAIL", "output": out[:5000], "exit_code": rc}
        return rc, gate.classify_gate("mapper", cr, "ci"), art, out

    def test_root_missing_non_pass(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        p.add_module("ghost", "platform/ghost", ["app_ghost"], ["com.demo.ghost"],
                     mapper_roots=("src/main/resources/mapper",))
        p.put("platform/ghost/pom.xml", pom("ghost", "jar"))
        rc, g, art, out = self._gate(p)
        self.assertNotEqual(g, "PASS")
        self.assertIn("MAPPER_ROOT_MISSING", out)

    def test_unassigned_non_pass(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        p.put("platform/core/src/main/resources/stray/StrayMapper.xml",
              mapper_xml("com.demo.core.StrayMapper", [("update", "w", "UPDATE app_contract SET x=1")]))
        rc, g, art, out = self._gate(p)
        self.assertNotEqual(g, "PASS")
        self.assertIn("MAPPER_UNASSIGNED", out)

    def test_include_cycle_unknown_non_pass(self):
        p = project_a()
        p.put("src/main/resources/mapper/AppMapper.xml",
              '<?xml version="1.0"?>\n<mapper namespace="com.demo.app.AppMapper">\n'
              '  <sql id="a">SELECT x FROM <include refid="a"/></sql>\n'
              '  <select id="cyc"><include refid="a"/></select>\n</mapper>\n')
        rc, g, art, out = self._gate(p)
        self.assertEqual(rc, 3)
        self.assertNotEqual(g, "PASS")
        self.assertIn("UNKNOWN", classifications(art))

    def test_multi_update_real_write_gate_fail(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("update", "mw", "UPDATE app_core a JOIN app_biz b ON a.id=b.id SET b.status=1")]))
        rc, g, art, out = self._gate(p)
        self.assertEqual(rc, 4)
        self.assertNotEqual(g, "PASS")
        biz = [f for f in art["findings"] if f["table"].upper() == "APP_BIZ"][0]
        self.assertEqual((biz["operation"], biz["classification"]), ("WRITE", "ARCH_003_VIOLATION"))

    def test_multi_delete_real_write_gate_fail(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("delete", "md", "DELETE b FROM app_core a JOIN app_biz b ON a.id=b.id")]))
        rc, g, art, out = self._gate(p)
        self.assertEqual(rc, 4)
        self.assertNotEqual(g, "PASS")
        biz = [f for f in art["findings"] if f["table"].upper() == "APP_BIZ"][0]
        self.assertEqual((biz["operation"], biz["classification"]), ("WRITE", "ARCH_003_VIOLATION"))

    def test_large_write_marker_survives_gate_truncation(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("update", f"cu{i}", f"UPDATE app_contract SET x={i}") for i in range(60)]))
        rc, g, art, out = self._gate(p)
        self.assertGreater(len(out), 5000)
        self.assertIn("ARCH_003_VIOLATION", out[:5000])
        self.assertNotEqual(g, "PASS")


# ---------------------------------------------------------------------------
# P2-B.2 — F-36 MySQL multi-table DELETE form B (DELETE FROM targets USING refs)
# ---------------------------------------------------------------------------
class MultiDeleteUsingTests(unittest.TestCase):
    def ops(self, sql):
        return {r["name"]: r["operation"] for r in mc.extract_tables(sql)}

    def test_form_b_real_tables_multi_write(self):
        ops = self.ops("DELETE FROM app_core, app_biz USING app_core a JOIN app_biz b ON a.id=b.id")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)
        self.assertEqual(ops.get("APP_BIZ"), mc.WRITE)

    def test_form_b_aliases_multi_write(self):
        ops = self.ops("DELETE FROM a, b USING app_core a JOIN app_biz b ON a.id=b.id")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)
        self.assertEqual(ops.get("APP_BIZ"), mc.WRITE)
        self.assertNotIn("A", ops)
        self.assertNotIn("B", ops)

    def test_form_b_schema_qualified_targets(self):
        ops = self.ops("DELETE FROM core.app_core, biz.app_biz "
                       "USING core.app_core a JOIN biz.app_biz b ON a.id=b.id")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)
        self.assertEqual(ops.get("APP_BIZ"), mc.WRITE)

    def test_form_b_backtick_identifiers(self):
        ops = self.ops("DELETE FROM `app_core`, `app_biz` "
                       "USING `app_core` a JOIN `app_biz` b ON a.id=b.id")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)
        self.assertEqual(ops.get("APP_BIZ"), mc.WRITE)

    def test_form_b_single_target(self):
        ops = self.ops("DELETE FROM app_core USING app_core a JOIN app_biz b ON a.id=b.id")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)
        self.assertEqual(ops.get("APP_BIZ"), mc.READ)

    def test_form_b_unknown_target_unknown(self):
        ops = self.ops("DELETE FROM zzz USING app_core a JOIN app_biz b ON a.id=b.id")
        self.assertIn(mc._DYN, ops)
        self.assertEqual(ops.get("APP_CORE"), mc.READ)
        self.assertEqual(ops.get("APP_BIZ"), mc.READ)

    def test_form_a_multi_target_regression(self):
        ops = self.ops("DELETE a, b FROM app_core a JOIN app_biz b ON a.id=b.id")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)
        self.assertEqual(ops.get("APP_BIZ"), mc.WRITE)

    def test_single_table_delete_regression(self):
        ops = self.ops("DELETE FROM app_core WHERE id=1")
        self.assertEqual(ops.get("APP_CORE"), mc.WRITE)

    def test_form_b_cross_module_dual_write(self):
        p = project_b()
        # both delete targets are owned by biz -> two cross-module WRITEs
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("delete", "d", "DELETE FROM app_biz, app_contract "
                           "USING app_biz a JOIN app_contract b ON a.id=b.id")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 4, out + err)
        writes = [f for f in art["findings"]
                  if f["operation"] == "WRITE" and f["classification"] == "ARCH_003_VIOLATION"]
        self.assertEqual({f["table"] for f in writes}, {"app_biz", "app_contract"})


# ---------------------------------------------------------------------------
# P2-B.2 — F-37 cross-namespace include resolution (global fragment index)
# ---------------------------------------------------------------------------
class CrossNamespaceIncludeTests(unittest.TestCase):
    CORE = "platform/core/src/main/resources/mapper/CoreMapper.xml"
    BIZ = "platform/biz/src/main/resources/mapper/BizMapper.xml"
    QCOLS = "com.demo.biz.BizMapper.cols"

    def test_local_fragment(self):
        p = project_b()
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "cols", "app_core"),
               ("select", "x", 'SELECT * FROM <include refid="cols"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual([(f["table"], f["classification"]) for f in art["findings"]],
                         [("app_core", "COMPLIANT")])

    def test_external_namespace_fragment(self):
        p = project_b()
        p.put(self.BIZ, mapper_xml("com.demo.biz.BizMapper", [("sql", "cols", "app_biz")]))
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("select", "x", f'SELECT * FROM <include refid="{self.QCOLS}"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual([(f["table"], f["classification"]) for f in art["findings"]],
                         [("app_biz", "CROSS_MODULE_READ")])

    def test_external_same_name_no_local_fallback(self):
        p = project_b()
        p.put(self.BIZ, mapper_xml("com.demo.biz.BizMapper", [("sql", "cols", "app_biz")]))
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "cols", "app_core"),
               ("select", "x", f'SELECT * FROM <include refid="{self.QCOLS}"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        tables = {f["table"] for f in art["findings"]}
        self.assertIn("app_biz", tables)       # external fragment wins
        self.assertNotIn("app_core", tables)   # never the local same-name

    def test_external_fragment_missing_unknown(self):
        p = project_b()
        p.put(self.BIZ, mapper_xml("com.demo.biz.BizMapper", [("sql", "other", "app_biz")]))
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("select", "x", f'SELECT * FROM <include refid="{self.QCOLS}"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("UNKNOWN", classifications(art))

    def test_local_same_name_external_target_missing_unknown(self):
        p = project_b()
        # no biz mapper file; core has a LOCAL cols but the qualified refid
        # targets biz.cols which does not exist -> UNKNOWN, no local fallback
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "cols", "app_core"),
               ("select", "x", f'SELECT * FROM <include refid="{self.QCOLS}"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("UNKNOWN", classifications(art))
        self.assertFalse(any(f["table"] == "app_core" for f in art["findings"]))

    def test_nested_cross_namespace_include(self):
        p = project_b()
        # core.stmt -> biz.A -> core.B (= app_core): cross-namespace nesting
        p.put(self.BIZ, mapper_xml("com.demo.biz.BizMapper",
              [("sql", "A", '<include refid="com.demo.core.CoreMapper.B"/>')]))
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "B", "app_core"),
               ("select", "x", 'SELECT * FROM <include refid="com.demo.biz.BizMapper.A"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual([(f["table"], f["classification"]) for f in art["findings"]],
                         [("app_core", "COMPLIANT")])

    def test_nested_local_refid_inside_external_fragment(self):
        p = project_b()
        # biz.A includes short refid B which must resolve in the BIZ namespace
        p.put(self.BIZ, mapper_xml("com.demo.biz.BizMapper",
              [("sql", "A", '<include refid="B"/>'), ("sql", "B", "app_biz")]))
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("select", "x", 'SELECT * FROM <include refid="com.demo.biz.BizMapper.A"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual([(f["table"], f["classification"]) for f in art["findings"]],
                         [("app_biz", "CROSS_MODULE_READ")])

    def test_multi_level_include(self):
        p = project_b()
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "f1", '<include refid="f2"/>'),
               ("sql", "f2", '<include refid="f3"/>'),
               ("sql", "f3", "app_core"),
               ("select", "x", 'SELECT * FROM <include refid="f1"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(art["findings"][0]["table"], "app_core")

    def test_cross_namespace_cycle_unknown(self):
        p = project_b()
        p.put(self.BIZ, mapper_xml("com.demo.biz.BizMapper",
              [("sql", "B", '<include refid="com.demo.core.CoreMapper.A"/>')]))
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "A", '<include refid="com.demo.biz.BizMapper.B"/>'),
               ("select", "x", 'SELECT * FROM <include refid="A"/>')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("INCLUDE_CYCLE", out)

    def test_depth_exceeded_unknown(self):
        p = project_b()
        stmts = [("sql", f"f{i}", f'<include refid="f{i+1}"/>') for i in range(25)]
        stmts += [("sql", "f25", "app_core"),
                  ("select", "x", 'SELECT * FROM <include refid="f0"/>')]
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper", stmts))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3, out + err)
        self.assertIn("INCLUDE_DEPTH_EXCEEDED", out)

    def test_merge_with_fragment_no_regression(self):
        p = project_b()
        p.put(self.CORE, mapper_xml("com.demo.core.CoreMapper",
              [("sql", "src", "SELECT id FROM app_biz"),
               ("update", "m", 'MERGE INTO app_core t USING (<include refid="src"/>) s '
                'ON (t.id = s.id) WHEN MATCHED THEN UPDATE SET t.x = 1')]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, out + err)
        got = {(f["table"], f["operation"], f["classification"]) for f in art["findings"]}
        self.assertIn(("app_core", "WRITE", "COMPLIANT"), got)
        self.assertIn(("app_biz", "READ", "CROSS_MODULE_READ"), got)


# ---------------------------------------------------------------------------
# P2-B.2 — F-38 UNKNOWN count consistency (summary == COUNT(findings UNKNOWN))
# ---------------------------------------------------------------------------
class UnknownCountTests(unittest.TestCase):
    def _run_json(self, p):
        cfg = p.write_config()
        r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg), "--json"],
                           capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout)

    def _assert_consistent(self, rep):
        counted = sum(1 for f in rep["findings"] if f["classification"] == "UNKNOWN")
        self.assertEqual(rep["summary"]["unknown_count"], counted)

    def test_completed_summary_equals_unknown_findings(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("select", "a", "SELECT x FROM ghost1"),
                          ("select", "b", "SELECT y FROM ghost2"),
                          ("select", "c", 'SELECT * FROM <include refid="nope"/>')]))
        rc, rep = self._run_json(p)
        self.assertEqual(rep["execution_status"], "COMPLETED")
        self.assertGreater(rep["summary"]["unknown_count"], 0)
        self._assert_consistent(rep)

    def test_unassigned_blocked_count_consistent(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM app_core")]))
        p.put("platform/core/src/main/resources/stray/StrayMapper.xml",
              mapper_xml("com.demo.core.StrayMapper", [("update", "w", "UPDATE app_biz SET x=1")]))
        rc, rep = self._run_json(p)
        self.assertEqual(rep["execution_status"], "BLOCKED")
        self.assertEqual(rc, 2)                  # BLOCKED, not UNKNOWN exit 3
        self.assertEqual(rep["summary"]["unknown_count"], 1)
        self._assert_consistent(rep)

    def test_skipped_zero_unknown(self):
        p = project_b()
        p.mybatis = False
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "g", "SELECT x FROM ghost1")]))
        rc, rep = self._run_json(p)
        self.assertEqual(rep["execution_status"], "SKIPPED")
        self.assertEqual(rep["summary"]["unknown_count"], 0)
        self.assertEqual(rep["findings"], [])
        self._assert_consistent(rep)

    def test_no_double_count_single_unknown(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "a", "SELECT x FROM ghost1")]))
        rc, rep = self._run_json(p)
        unknowns = [f for f in rep["findings"] if f["classification"] == "UNKNOWN"]
        self.assertEqual(len(unknowns), 1)
        self.assertEqual(rep["summary"]["unknown_count"], 1)
        self._assert_consistent(rep)

    def test_gate_unknown_not_pass(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper", [("select", "a", "SELECT x FROM ghost1")]))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 3)
        # real subprocess output fed through the frozen gate consumption logic
        cr = {"status": "PASS" if rc == 0 else "FAIL", "output": out[:5000], "exit_code": rc}
        self.assertEqual(cr["status"], "FAIL")    # UNKNOWN must not PASS
        self.assertEqual(gate.classify_gate("mapper", cr, "ci"), "FAIL")


# ---------------------------------------------------------------------------
# P2-B.2 — real Gate linkage for the new grammar / include behaviour
# ---------------------------------------------------------------------------
class TestDynamicSqlAck(unittest.TestCase):
    """2026-12-03 dynamic_sql_acks：按 file:sql_id 精确豁免「动态 SQL 认不出表」。

    语义：命中的发现保留（classification=ACK_DYNAMIC、可见性不变），
    但不计入 unknown_count（F-38 单一计数源只数 UNKNOWN）→ exit 3 不触发。
    未命中的动态语句行为不变（UNKNOWN + unknown_count>0）。"""

    def _run_with_acks(self, acks):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("update", "createTable", "CREATE TABLE ${tableName} (id bigint)"),
                          ("select", "otherDyn", "SELECT x FROM ${ghost}")]))
        cfg = p.write_config()
        # 在 governance 段注入 dynamic_sql_acks
        text = cfg.read_text(encoding="utf-8")
        assert "governance:" in text
        lines = text.splitlines(keepends=True)
        inject = ("governance:\n  mode: observe\n"
                  "  checker_settings:\n"
                  "    mapper:\n"
                  "      dynamic_sql_acks:\n")
        for a in acks:
            inject += f"        - \"{a}\"\n"
        text = text.replace("governance:\n  mode: observe\n", inject)
        cfg.write_text(text, encoding="utf-8")
        r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg), "--json"],
                           capture_output=True, text=True)
        rep = json.loads(r.stdout)
        return r.returncode, rep

    def test_acked_dynamic_not_counted_but_visible(self):
        rc, rep = self._run_with_acks(
            ["platform/core/src/main/resources/mapper/CoreMapper.xml:createTable"])
        self.assertEqual(rep["execution_status"], "COMPLETED")
        acked = [f for f in rep["findings"]
                 if f.get("sql_id") == "createTable" and f["classification"] == "ACK_DYNAMIC"]
        self.assertTrue(acked, "acked statement must remain visible as ACK_DYNAMIC")
        # 未 ack 的动态语句仍是 UNKNOWN 并计数（fail-closed 不失守）
        unknown = [f for f in rep["findings"]
                   if f.get("sql_id") == "otherDyn" and f["classification"] == "UNKNOWN"]
        self.assertTrue(unknown)
        self.assertEqual(rep["summary"]["unknown_count"],
                         sum(1 for f in rep["findings"] if f["classification"] == "UNKNOWN"))
        # unknown>0（otherDyn 未豁免）→ exit 3；单独验证计数一致性即可，不要求 exit 0
        self.assertEqual(rc, 3)

    def test_full_ack_clears_unknown(self):
        rc, rep = self._run_with_acks(
            ["platform/core/src/main/resources/mapper/CoreMapper.xml:createTable",
             "platform/core/src/main/resources/mapper/CoreMapper.xml:otherDyn"])
        self.assertEqual(rep["summary"]["unknown_count"], 0, rep["summary"])
        self.assertEqual(rc, 0)
        self.assertEqual(rep["summary"]["total_findings"],
                         sum(1 for f in rep["findings"] if f["classification"] == "ACK_DYNAMIC"))


class GateLinkageP2B2Tests(unittest.TestCase):
    def _gate(self, p):
        rc, out, err, art = p.run()
        cr = {"status": "PASS" if rc == 0 else "FAIL", "output": out[:5000], "exit_code": rc}
        return rc, gate.classify_gate("mapper", cr, "ci"), art, out

    def test_form_b_dual_cross_write_gate_fail(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("delete", "d", "DELETE FROM app_biz, app_contract "
                           "USING app_biz a JOIN app_contract b ON a.id=b.id")]))
        rc, g, art, out = self._gate(p)
        self.assertEqual(rc, 4)
        self.assertNotEqual(g, "PASS")

    def test_cross_namespace_include_gate_review(self):
        p = project_b()
        p.put("platform/biz/src/main/resources/mapper/BizMapper.xml",
              mapper_xml("com.demo.biz.BizMapper", [("sql", "cols", "app_biz")]))
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("select", "x", 'SELECT * FROM <include refid="com.demo.biz.BizMapper.cols"/>')]))
        rc, g, art, out = self._gate(p)
        self.assertEqual(rc, 0)
        self.assertIn("CROSS_MODULE_READ", out)
        self.assertEqual(g, "REVIEW")

    def test_unresolved_include_unknown_gate_fail(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("select", "x", 'SELECT * FROM <include refid="com.demo.biz.BizMapper.cols"/>')]))
        rc, g, art, out = self._gate(p)
        self.assertEqual(rc, 3)
        self.assertNotEqual(g, "PASS")

    def test_large_dual_write_marker_survives_truncation(self):
        p = project_b()
        p.put("platform/core/src/main/resources/mapper/CoreMapper.xml",
              mapper_xml("com.demo.core.CoreMapper",
                         [("delete", f"d{i}", "DELETE FROM app_biz, app_contract "
                           f"USING app_biz a JOIN app_contract b ON a.id=b.id AND a.k={i}")
                          for i in range(60)]))
        rc, g, art, out = self._gate(p)
        self.assertGreater(len(out), 5000)
        self.assertIn("ARCH_003_VIOLATION", out[:5000])
        self.assertNotEqual(g, "PASS")


# ---- B4: Mapper shared infrastructure & SQL semantic classification (ADR-0003) --
# Real-subprocess fixtures for shared-read / system-table / field-name / SQL-shape /
# multi-schema / gate-consumption. No RuoYi or business hardcoding.

def b4_project(pid="b4"):
    p = Project(pid)
    p.put("pom.xml", pom("parent", "pom", ["system", "biz", "common"]))
    for m in ("system", "biz", "common"):
        p.put(f"{m}/pom.xml", pom(m, "jar"))
    p.add_module("system", "system", ["sys_user", "sys_dept", "sys_dict_data"],
                 ["com.demo.system"], mapper_roots=("src/main/resources/mapper",))
    p.add_module("biz", "biz", ["biz_table"], ["com.demo.biz"],
                 mapper_roots=("src/main/resources/mapper",), deps=("system",))
    p.add_module("common", "common", [], ["com.demo.common"],
                 mapper_roots=("src/main/resources/mapper",))
    p.java_iface("system", "com.demo.system", "SysMapper")
    p.java_iface("biz", "com.demo.biz", "BizMapper")
    p.java_iface("common", "com.demo.common", "CommonMapper")
    for m in ("system", "biz", "common"):
        (p.tmp / m / "src/main/resources/mapper").mkdir(parents=True, exist_ok=True)
    return p


def b4_run(p, mapper_settings=""):
    cfg = p.write_config()
    if mapper_settings:
        cfg.write_text(cfg.read_text()
                       + "  checker_settings:\n    mapper: {" + mapper_settings + "}\n")
    r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg)],
                       capture_output=True, text=True)
    art_path = p.tmp / ".aegis/assessments/architecture/p3c-scan.json"
    art = json.loads(art_path.read_text()) if art_path.is_file() else None
    return r.returncode, r.stdout, r.stderr, art


def b4_dyn_mapper(ns, sid, body, tag="update"):
    return ('<?xml version="1.0"?>\n<mapper namespace="%s">\n'
            '  <%s id="%s">%s</%s>\n</mapper>\n' % (ns, tag, sid, body, tag))


SHARED_CFG = "shared_read_tables: [sys_user, sys_dept, sys_dict_data]"


class TestB4MapperSemantic(unittest.TestCase):
    def _gate(self, rc, out):
        cr = {"status": "PASS" if rc == 0 else "FAIL", "output": out[:5000], "exit_code": rc}
        return gate.classify_gate("mapper", cr, "ci")

    def _biz(self, p, statements):
        p.put("biz/src/main/resources/mapper/BizMapper.xml",
              mapper_xml("com.demo.biz.mapper.BizMapper", statements))

    # --- B4-A shared read ---
    def test_shared_read_compliant(self):
        p = b4_project("b4sr")
        self._biz(p, [("select", "r", "SELECT user_name FROM sys_user")])
        rc, out, err, art = b4_run(p, SHARED_CFG)
        self.assertEqual(rc, 0, out + err)
        f = findings_by_sql(art, "r")[0]
        self.assertEqual(f["classification"], "SHARED_READ")
        self.assertNotIn("CROSS_MODULE_READ:", out)
        self.assertEqual(self._gate(rc, out), "PASS")

    def test_shared_read_write_still_blocked(self):
        p = b4_project("b4sw")
        self._biz(p, [("update", "w", "UPDATE sys_user SET user_name = 'x'")])
        rc, out, err, art = b4_run(p, SHARED_CFG)
        self.assertEqual(rc, 4, out + err)
        self.assertEqual(findings_by_sql(art, "w")[0]["classification"], "ARCH_003_VIOLATION")
        self.assertIn("ARCH_003_VIOLATION:", out)
        self.assertNotEqual(self._gate(rc, out), "PASS")

    def test_shared_read_module_restriction(self):
        p = b4_project("b4sm")
        self._biz(p, [("select", "r", "SELECT user_name FROM sys_user")])
        p.put("common/src/main/resources/mapper/CommonMapper.xml",
              mapper_xml("com.demo.common.mapper.CommonMapper",
                         [("select", "c", "SELECT user_name FROM sys_user")]))
        # only common is authorized; biz read falls through to CROSS_MODULE_READ
        rc, out, err, art = b4_run(p, SHARED_CFG + ", shared_read_modules: [common]")
        self.assertEqual(findings_by_sql(art, "r")[0]["classification"], "CROSS_MODULE_READ")
        self.assertEqual(findings_by_sql(art, "c")[0]["classification"], "SHARED_READ")

    def test_shared_read_unknown_module_structure(self):
        p = b4_project("b4su")
        self._biz(p, [("select", "r", "SELECT user_name FROM sys_user")])
        rc, out, err, art = b4_run(p, SHARED_CFG + ", shared_read_modules: [ghost]")
        self.assertIn("SHARED_READ_MODULE_UNKNOWN", struct_rules(art))

    def test_non_shared_table_cross_module_not_masked(self):
        p = b4_project("b4ns")
        # only sys_user is shared; sys_dept is NOT registered -> still cross-module
        self._biz(p, [("select", "r", "SELECT dept_name FROM sys_dept")])
        rc, out, err, art = b4_run(p, "shared_read_tables: [sys_user]")
        self.assertEqual(findings_by_sql(art, "r")[0]["classification"], "CROSS_MODULE_READ")
        self.assertIn("CROSS_MODULE_READ:", out)
        self.assertEqual(self._gate(rc, out), "REVIEW")

    # --- B4-B system tables ---
    def test_system_read_information_schema(self):
        p = b4_project("b4is")
        self._biz(p, [("select", "i", "SELECT table_name FROM information_schema.tables")])
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "i")[0]["classification"], "SYSTEM_READ")
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_system_read_dual(self):
        p = b4_project("b4du")
        self._biz(p, [("select", "d", "SELECT 1 FROM dual")])
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "d")[0]["classification"], "SYSTEM_READ")

    def test_system_write_not_silent_pass(self):
        p = b4_project("b4dw")
        self._biz(p, [("update", "w", "UPDATE dual SET x = 1")])
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 3, out + err)
        self.assertEqual(findings_by_sql(art, "w")[0]["classification"], "UNKNOWN")
        self.assertNotEqual(self._gate(rc, out), "PASS")

    def test_system_tables_configurable(self):
        p = b4_project("b4sc")
        self._biz(p, [("select", "s", "SELECT x FROM sys_config")])
        rc, out, err, art = b4_run(p, "system_tables: [sys_config]")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "s")[0]["classification"], "SYSTEM_READ")

    # --- B4-C field-name-as-table (MyBatis dynamic affixes) ---
    def test_field_name_set_tag_not_table(self):
        p = b4_project("b4fs")
        p.put("biz/src/main/resources/mapper/BizMapper.xml",
              b4_dyn_mapper("com.demo.biz.mapper.BizMapper", "u",
                            'update biz_table <set><if test="v != null">x = #{v},</if>'
                            '<if test="w != null">y = #{w},</if></set> where id = #{id}'))
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        tables = {f["table"] for f in findings_by_sql(art, "u")}
        self.assertEqual(tables, {"biz_table"})
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_field_name_trim_tag_not_table(self):
        p = b4_project("b4ft")
        p.put("biz/src/main/resources/mapper/BizMapper.xml",
              b4_dyn_mapper("com.demo.biz.mapper.BizMapper", "u",
                            'update biz_table <trim prefix="SET" suffixOverrides=",">'
                            'x = #{v}, y = #{w},</trim> where id = #{id}'))
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "u")}, {"biz_table"})

    def test_setless_update_unknown_not_field_tables(self):
        p = b4_project("b4sl")
        self._biz(p, [("update", "u", "update biz_table x = 1 where id = 1")])
        rc, out, err, art = b4_run(p)
        self.assertNotEqual(rc, 0)            # fail-closed, never PASS
        self.assertIn("UNKNOWN", classifications(art))
        self.assertNotIn("x", {f["table"] for f in art["findings"]})

    def test_where_tag_leading_and_stripped(self):
        p = b4_project("b4wh")
        p.put("biz/src/main/resources/mapper/BizMapper.xml",
              b4_dyn_mapper("com.demo.biz.mapper.BizMapper", "s",
                            'select x from biz_table <where><if test="id != null">'
                            'AND id = #{id}</if></where>', tag="select"))
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(findings_by_sql(art, "s")[0]["table"], "biz_table")

    # --- B4-C SQL shapes (production extract_tables) ---
    def test_sql_shapes_battery(self):
        cases = {
            "WITH c AS (SELECT id FROM biz_table) SELECT id FROM c": {"BIZ_TABLE": "READ"},
            "SELECT a.x FROM biz_table a JOIN sys_user b ON a.id=b.id":
                {"BIZ_TABLE": "READ", "SYS_USER": "READ"},
            "SELECT id FROM biz_table UNION SELECT id FROM sys_user":
                {"BIZ_TABLE": "READ", "SYS_USER": "READ"},
            "INSERT INTO biz_table (a) SELECT a FROM sys_user":
                {"BIZ_TABLE": "WRITE", "SYS_USER": "READ"},
            "UPDATE biz_table a JOIN sys_user b ON a.id=b.id SET a.x=b.y":
                {"BIZ_TABLE": "WRITE", "SYS_USER": "READ"},
            "DELETE biz_table FROM biz_table JOIN sys_user ON biz_table.id=sys_user.id":
                {"BIZ_TABLE": "WRITE", "SYS_USER": "READ"},
            "REPLACE INTO biz_table (a) VALUES (1)": {"BIZ_TABLE": "WRITE"},
            "MERGE INTO biz_table USING sys_user ON biz_table.id=sys_user.id "
            "WHEN MATCHED THEN UPDATE SET biz_table.x=1":
                {"BIZ_TABLE": "WRITE", "SYS_USER": "READ"},
        }
        for sql, want in cases.items():
            got = {t["name"]: t["operation"] for t in mc.extract_tables(sql)}
            self.assertEqual(got, want, sql)

    def test_dynamic_table_unknown_even_with_shared(self):
        p = b4_project("b4dy")
        self._biz(p, [("select", "d", "SELECT x FROM ${tableName}")])
        rc, out, err, art = b4_run(p, SHARED_CFG)
        self.assertEqual(rc, 3, out + err)
        self.assertIn("UNKNOWN", classifications(art))

    def test_multi_schema_same_name_resolves_bare_owner(self):
        # ownership is schema-agnostic (bare name): db1/db2.biz_table -> biz owner
        p = b4_project("b4ms")
        self._biz(p, [("select", "m",
                       "SELECT a.x FROM db1.biz_table a JOIN db2.biz_table b ON a.id=b.id")])
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        f = findings_by_sql(art, "m")[0]
        self.assertEqual(f["table"], "db1.biz_table")
        self.assertEqual(f["classification"], "COMPLIANT")
        ops = {t["name"] for t in mc.extract_tables(
            "SELECT a.x FROM db1.biz_table a JOIN db2.biz_table b ON a.id=b.id")}
        self.assertEqual(ops, {"BIZ_TABLE"})   # dedup by bare name (documented)

    # --- multi-checker gate consumption (frozen contract preserved) ---
    def test_gate_consumes_shared_read_as_pass(self):
        p = b4_project("b4g1")
        self._biz(p, [("select", "r", "SELECT user_name FROM sys_user")])
        rc, out, err, art = b4_run(p, SHARED_CFG)
        self.assertEqual(self._gate(rc, out), "PASS")
        self.assertNotIn("CROSS_MODULE", out[:5000])

    def test_gate_consumes_cross_module_write_as_non_pass(self):
        p = b4_project("b4g2")
        self._biz(p, [("update", "w", "UPDATE sys_user SET user_name = 'x'")])
        rc, out, err, art = b4_run(p, SHARED_CFG)
        self.assertEqual(rc, 4)
        self.assertIn("ARCH_003_VIOLATION", out[:5000])
        self.assertNotEqual(self._gate(rc, out), "PASS")

    def test_gate_consumes_cross_module_read_as_review(self):
        p = b4_project("b4g3")
        self._biz(p, [("select", "r", "SELECT dept_name FROM sys_dept")])
        rc, out, err, art = b4_run(p)   # no shared config
        self.assertEqual(rc, 0)
        self.assertIn("CROSS_MODULE_READ", out[:5000])
        self.assertEqual(self._gate(rc, out), "REVIEW")


class TestB4DynamicAffixClosure(unittest.TestCase):
    """B4 historical closure (master-exec §4): explicit <foreach> open/close and
    complex <trim> prefixOverrides/suffixOverrides coverage. These exercise the
    _apply_dynamic_tag affix restoration (ADR-0003 D4) end-to-end through the real
    mapper-check subprocess, proving column names are never misread as tables and
    that an empty dynamic body contributes no keyword."""

    def _biz_dyn(self, p, sid, body, tag="update"):
        p.put("biz/src/main/resources/mapper/BizMapper.xml",
              b4_dyn_mapper("com.demo.biz.mapper.BizMapper", sid, body, tag=tag))

    # --- <foreach> open/close ---
    def test_foreach_open_close_in_select(self):
        p = b4_project("b4fe1")
        self._biz_dyn(p, "s",
                      'select x from biz_table where id in '
                      '<foreach collection="ids" item="id" open="(" close=")" '
                      'separator=",">#{id}</foreach>', tag="select")
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "s")}, {"biz_table"})
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_foreach_insert_values_open_close(self):
        p = b4_project("b4fe2")
        self._biz_dyn(p, "i",
                      'insert into biz_table (a) values '
                      '<foreach collection="list" item="it" open="(" close=")" '
                      'separator=",">(#{it.a})</foreach>', tag="insert")
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        f = findings_by_sql(art, "i")[0]
        self.assertEqual(f["table"], "biz_table")
        self.assertEqual(f["operation"], "WRITE")
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_foreach_empty_body_no_keyword(self):
        p = b4_project("b4fe3")
        # empty foreach contributes no open/close keyword; SELECT stays valid
        self._biz_dyn(p, "s",
                      'select x from biz_table '
                      '<foreach collection="ids" item="id" open="(" close=")"></foreach>',
                      tag="select")
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "s")}, {"biz_table"})

    # --- complex <trim> prefixOverrides / suffixOverrides ---
    def test_trim_prefix_overrides_where(self):
        p = b4_project("b4tr1")
        self._biz_dyn(p, "s",
                      'select x from biz_table '
                      '<trim prefix="WHERE" prefixOverrides="AND |OR ">'
                      '<if test="id != null">AND id = #{id}</if></trim>', tag="select")
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "s")}, {"biz_table"})
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_trim_suffix_overrides_set(self):
        p = b4_project("b4tr2")
        self._biz_dyn(p, "u",
                      'update biz_table <trim prefix="SET" suffixOverrides=",">'
                      'x = #{v}, y = #{w},</trim> where id = #{id}')
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "u")}, {"biz_table"})
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_trim_prefix_and_suffix_overrides_combined(self):
        p = b4_project("b4tr3")
        # leading comma stripped by prefixOverrides, trailing by suffixOverrides
        self._biz_dyn(p, "u",
                      'update biz_table <trim prefix="SET" prefixOverrides="," '
                      'suffixOverrides=",">, x = #{v}, y = #{w},</trim> where id = #{id}')
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "u")}, {"biz_table"})
        self.assertNotIn("x", {f["table"] for f in art["findings"]})
        self.assertNotIn("y", {f["table"] for f in art["findings"]})

    def test_trim_empty_body_no_keyword(self):
        p = b4_project("b4tr4")
        # empty trim body => prefix WHERE omitted; SELECT remains compliant
        self._biz_dyn(p, "s",
                      'select x from biz_table <trim prefix="WHERE"></trim>', tag="select")
        rc, out, err, art = b4_run(p)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual({f["table"] for f in findings_by_sql(art, "s")}, {"biz_table"})


if __name__ == "__main__":
    unittest.main(verbosity=2)