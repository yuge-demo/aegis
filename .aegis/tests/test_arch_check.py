"""AEGIS v1.1 P2-A — project-aware architecture checker tests.

Independent fixtures (all in tempfile dirs, no real business repo, no DB):
  A. single-module Maven
  B. multi-module Maven with a multi-level aggregator (platform -> core/biz)
  C. Java + Vue (frontend) mixed project

Coverage: normal/disallowed/reverse dependencies, cycles, historical
exceptions + match failure, the seven injection forms (the actual v1.0.0
embedded test preserved, print-only checks upgraded to assertions;
packages/classes neutralized), empty source
dirs, missing config, multi-level aggregators, multi-module package
prefixes, and scanning from a different working directory.
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
AEGIS_DIR = TESTS_DIR.parent
SCRIPT = AEGIS_DIR / "scripts" / "arch-check.py"

sys.path.insert(0, str(AEGIS_DIR))
from core.models import Module  # noqa: E402


def _load_arch():
    spec = importlib.util.spec_from_file_location("arch_check_p2a", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


arch = _load_arch()


# ---- fixture builders ----

POM_AGG = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <artifactId>{artifact}</artifactId>
  <packaging>pom</packaging>
  <modules>
{modules}
  </modules>
</project>
"""

POM_JAR = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <artifactId>{artifact}</artifactId>
  <packaging>jar</packaging>
</project>
"""

CONFIG_TMPL = """schema_version: 1
project:
  project_id: {pid}
  project_name: {pid}
  root: ".."
technology:
  java:
    enabled: true
    build_tool: maven
modules:
{modules}
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""

MODULES_B = """  - module_id: core
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
    mapper_roots: ["src/main/resources/mapper"]
    package_prefix: com.example.core
    owned_tables: [app_core]
    allowed_dependencies: [common]
    public_services: [ICoreService]
  - module_id: biz
    module_path: "platform/biz"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.biz
    owned_tables: [app_biz]
    allowed_dependencies: [core, common]
  - module_id: common
    module_path: "common"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.common
    owned_tables: [app_common]
    allowed_dependencies: []
"""

JAVA_B = {
    "platform/core/src/main/java/com/example/core/ICoreService.java":
        "package com.example.core;\n\npublic interface ICoreService {\n    String describe();\n}\n",
    "platform/core/src/main/java/com/example/core/CoreMapper.java":
        "package com.example.core;\n\npublic interface CoreMapper {\n    String selectById(Long id);\n}\n",
    "platform/core/src/main/java/com/example/core/CoreServiceImpl.java":
        "package com.example.core;\n\n"
        "import com.example.common.CommonHelper;\n"
        "import com.example.biz.IBizService;\n"
        "import org.springframework.beans.factory.annotation.Autowired;\n\n"
        "public class CoreServiceImpl implements ICoreService {\n"
        "    @Autowired\n"
        "    private CommonHelper commonHelper;\n\n"
        "    @Autowired\n"
        "    private IBizService bizService;\n\n"
        "    public String describe() { return commonHelper.help(); }\n"
        "}\n",
    "platform/biz/src/main/java/com/example/biz/IBizService.java":
        "package com.example.biz;\n\npublic interface IBizService {\n    String name();\n}\n",
    "platform/biz/src/main/java/com/example/biz/BizServiceImpl.java":
        "package com.example.biz;\n\n"
        "import com.example.core.ICoreService;\n"
        "import com.example.core.CoreMapper;\n"
        "import javax.annotation.Resource;\n\n"
        "public class BizServiceImpl implements IBizService {\n"
        "    private final ICoreService coreService;\n\n"
        "    @Resource\n"
        "    private CoreMapper coreMapper;\n\n"
        "    public BizServiceImpl(ICoreService coreService) {\n"
        "        this.coreService = coreService;\n"
        "    }\n\n"
        "    public String name() { return coreService.describe(); }\n"
        "}\n",
    "common/src/main/java/com/example/common/CommonHelper.java":
        "package com.example.common;\n\npublic class CommonHelper {\n"
        "    public String help() { return \"ok\"; }\n}\n",
}

XML_B = {
    "platform/core/src/main/resources/mapper/CoreMapper.xml":
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<mapper namespace="com.example.core.CoreMapper">\n'
        '    <select id="selectById" resultType="string">\n'
        '        SELECT name FROM app_core WHERE id = #{id}\n'
        '    </select>\n'
        '    <insert id="insertBiz">\n'
        '        INSERT INTO app_biz (name) VALUES (#{name})\n'
        '    </insert>\n'
        '</mapper>\n',
}


def _put(root: Path, rel: str, content: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def _config(root: Path, pid: str, modules_yaml: str) -> Path:
    path = root / ".aegis" / "aegis-project.yaml"
    _put(root, ".aegis/aegis-project.yaml",
         CONFIG_TMPL.format(pid=pid, modules=modules_yaml))
    return path


def _exceptions(root: Path, body: str) -> Path:
    path = root / ".aegis" / "assessments" / "architecture" / "exceptions.yaml"
    _put(root, ".aegis/assessments/architecture/exceptions.yaml", body)
    return path


def build_fixture_a(tmp: Path) -> Path:
    """Single-module Maven: root pom is the module itself (jar, no <modules>)."""
    _put(tmp, "pom.xml", POM_JAR.format(artifact="demo-single"))
    _put(tmp, "src/main/java/com/example/core/CoreService.java",
         "package com.example.core;\n\npublic class CoreService {\n"
         "    public String ping() { return \"pong\"; }\n}\n")
    return _config(tmp, "fixture-a", """  - module_id: core
    module_path: "."
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.core
    allowed_dependencies: []
""")


def build_fixture_b(tmp: Path) -> Path:
    """Multi-module Maven, multi-level aggregator: root -> platform -> core/biz."""
    _put(tmp, "pom.xml", POM_AGG.format(
        artifact="demo-root",
        modules="    <module>platform</module>\n    <module>common</module>"))
    _put(tmp, "platform/pom.xml", POM_AGG.format(
        artifact="demo-platform",
        modules="    <module>core</module>\n    <module>biz</module>"))
    _put(tmp, "platform/core/pom.xml", POM_JAR.format(artifact="demo-core"))
    _put(tmp, "platform/biz/pom.xml", POM_JAR.format(artifact="demo-biz"))
    _put(tmp, "common/pom.xml", POM_JAR.format(artifact="demo-common"))
    for rel, content in JAVA_B.items():
        _put(tmp, rel, content)
    for rel, content in XML_B.items():
        _put(tmp, rel, content)
    return _config(tmp, "fixture-b", MODULES_B)


def build_fixture_c(tmp: Path) -> Path:
    """Java + Vue mixed: Maven backend + non-Maven frontend module."""
    _put(tmp, "pom.xml", POM_AGG.format(
        artifact="demo-mixed", modules="    <module>backend</module>"))
    _put(tmp, "backend/pom.xml", POM_JAR.format(artifact="demo-backend"))
    _put(tmp, "backend/src/main/java/com/example/backend/BackendService.java",
         "package com.example.backend;\n\npublic class BackendService {\n"
         "    public String ok() { return \"yes\"; }\n}\n")
    _put(tmp, "frontend/package.json", '{"name": "demo-frontend", "version": "1.0.0"}\n')
    _put(tmp, "frontend/src/App.vue",
         "<template><div>hello</div></template>\n<script>export default {}</script>\n")
    return _config(tmp, "fixture-c", """  - module_id: backend
    module_path: "backend"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.backend
    allowed_dependencies: []
  - module_id: frontend
    module_path: "frontend"
    kind: frontend
""")


def build_fixture_readonly(tmp: Path) -> Path:
    """One disallowed service-interface edge (READ only, no mapper/XML WRITE)."""
    _put(tmp, "pom.xml", POM_AGG.format(
        artifact="demo-ro",
        modules="    <module>left</module>\n    <module>right</module>"))
    _put(tmp, "left/pom.xml", POM_JAR.format(artifact="demo-left"))
    _put(tmp, "right/pom.xml", POM_JAR.format(artifact="demo-right"))
    _put(tmp, "right/src/main/java/com/example/right/IRightService.java",
         "package com.example.right;\n\npublic interface IRightService {\n    String go();\n}\n")
    _put(tmp, "left/src/main/java/com/example/left/LeftClient.java",
         "package com.example.left;\n\n"
         "import com.example.right.IRightService;\n"
         "import org.springframework.beans.factory.annotation.Autowired;\n\n"
         "public class LeftClient {\n"
         "    @Autowired\n"
         "    private IRightService rightService;\n}\n")
    return _config(tmp, "fixture-ro", """  - module_id: left
    module_path: "left"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.left
    allowed_dependencies: []
  - module_id: right
    module_path: "right"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.right
    allowed_dependencies: [left]
    public_services: [IRightService]
""")


def _sig(report):
    return sorted((f["rule"], f["source_module"], f["target_module"],
                   f["target_type"], f["classification"], f["file"], f["line"])
                  for f in report["findings"])


def _find(report, **kw):
    out = []
    for f in report["findings"]:
        if all(f.get(k) == v for k, v in kw.items()):
            out.append(f)
    return out


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-p2a-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)


# ---- historical regression: import must not execute business scans ----

class TestImportSafety(FixtureCase):
    def test_import_has_no_side_effects(self):
        """v1.0.0 crashed at import time (test_three_cases opened zichan
        files). P2-A module import must be inert: no crash, no artifact."""
        old = os.getcwd()
        os.chdir(self.root)
        try:
            mod = _load_arch()
            self.assertFalse((self.root / arch.ARTIFACT_RELPATH).exists())
            self.assertTrue(callable(mod.run_check))
        finally:
            os.chdir(old)


# ---- Maven structure discovery ----

class TestMavenDiscovery(FixtureCase):
    def test_single_module_root_is_leaf_not_aggregator(self):
        build_fixture_a(self.root)
        mv = arch.discover_maven(self.root)
        self.assertTrue(mv["present"])
        self.assertEqual(set(mv["nodes"]), {"."})
        self.assertFalse(mv["nodes"]["."]["is_aggregator"])

    def test_multi_level_aggregator_tree(self):
        build_fixture_b(self.root)
        mv = arch.discover_maven(self.root)
        self.assertEqual(set(mv["nodes"]),
                         {".", "platform", "platform/core", "platform/biz", "common"})
        self.assertTrue(mv["nodes"]["."]["is_aggregator"])
        self.assertTrue(mv["nodes"]["platform"]["is_aggregator"])
        for leaf in ("platform/core", "platform/biz", "common"):
            self.assertFalse(mv["nodes"][leaf]["is_aggregator"])

    def test_aggregator_never_configured_as_business_module(self):
        cfg = build_fixture_b(self.root)
        text = cfg.read_text(encoding="utf-8")
        text = text.replace('module_path: "platform/core"', 'module_path: "."')
        cfg.write_text(text, encoding="utf-8")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("AGGREGATOR_AS_MODULE",
                      [r["code"] for r in report["reasons"]])

    def test_undeclared_maven_leaf_reported_as_info(self):
        build_fixture_b(self.root)
        _put(self.root, "ghost/pom.xml", POM_JAR.format(artifact="demo-ghost"))
        root_pom = self.root / "pom.xml"
        root_pom.write_text(root_pom.read_text(encoding="utf-8").replace(
            "<module>common</module>",
            "<module>common</module>\n    <module>ghost</module>"), encoding="utf-8")
        cfg = self.root / ".aegis" / "aegis-project.yaml"
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        codes = [s["code"] for s in report["structure_findings"]]
        self.assertIn("UNDECLARED_MAVEN_MODULE", codes)


class TestLibraryTargets(FixtureCase):
    def setUp(self):
        super().setUp()
        self.cfg = build_fixture_readonly(self.root)
        self.modules = """  - module_id: left
    module_path: "left"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.left
    allowed_dependencies: [right]
  - module_id: right
    module_path: "right"
    kind: library
    source_roots: ["src/main/java"]
    package_prefixes: [com.example.right]
    public_services: [IRightService]
"""

    def test_library_beats_broad_java_prefix_for_import_and_injection(self):
        modules = self.modules.replace("package_prefix: com.example.left",
                                       "package_prefix: com.example")
        _config(self.root, "fixture-ro", modules)
        report = arch.run_check(self.cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(report["summary"]["files_scanned"], 1)
        self.assertEqual(report["import_graph"], {"left": ["right"]})
        self.assertEqual(report["injection_graph"], {"left": ["right"]})
        self.assertEqual(len(_find(report, target_module="right", reason="PUBLIC_SERVICE")), 2)

    def test_library_still_requires_allowed_direction(self):
        _config(self.root, "fixture-ro", self.modules.replace("[right]", "[]"))
        report = arch.run_check(self.cfg)
        self.assertEqual(len(_find(report, target_module="right",
                                   classification="NEW_VIOLATION",
                                   reason="DISALLOWED_DIRECTION")), 2)

    def test_library_cannot_satisfy_source_mapping(self):
        modules = self.modules.replace("com.example.left", "com.example.other")
        _config(self.root, "fixture-ro", modules.replace("com.example.right", "com.example"))
        report = arch.run_check(self.cfg)
        self.assertEqual(report["execution_status"], "UNKNOWN")
        self.assertEqual(report["reasons"][0]["code"], "PACKAGE_MAPPING_EMPTY")


# ---- fixture B: adjudication accuracy ----

class TestFixtureBAdjudication(FixtureCase):
    def setUp(self):
        super().setUp()
        self.cfg = build_fixture_b(self.root)
        self.report = arch.run_check(self.cfg)

    def test_completed_and_scanned(self):
        self.assertEqual(self.report["execution_status"], "COMPLETED")
        s = self.report["summary"]
        self.assertEqual(s["modules_scanned"], 3)
        self.assertEqual(s["files_scanned"], 6)
        self.assertEqual(s["files_mapped"], 6)

    def test_normal_public_service_dependency_compliant(self):
        hits = _find(self.report, source_module="biz", target_module="core",
                     target_type="ICoreService", classification="COMPLIANT",
                     dependency_type="CONSTRUCTOR")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["reason"], "PUBLIC_SERVICE")

    def test_reverse_disallowed_direction_is_new_violation(self):
        hits = _find(self.report, source_module="core", target_module="biz",
                     classification="NEW_VIOLATION")
        self.assertTrue(hits)
        for f in hits:
            self.assertEqual(f["reason"], "DISALLOWED_DIRECTION")
            self.assertEqual(f["status"], "NEW")

    def test_mapper_bypass_is_new_violation_write(self):
        hits = _find(self.report, source_module="biz", target_module="core",
                     target_type="CoreMapper", classification="NEW_VIOLATION",
                     dependency_type="FIELD_RESOURCE")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["reason"], "NON_PUBLIC_INTERFACE")
        self.assertEqual(hits[0]["operation"], "WRITE")

    def test_allowed_non_public_direction_is_informational(self):
        hits = _find(self.report, source_module="core", target_module="common",
                     target_type="CommonHelper", classification="CROSS_MODULE")
        self.assertTrue(hits)

    def test_injection_and_import_cycles_detected(self):
        self.assertEqual(self.report["summary"]["injection_cycles"], 1)
        self.assertEqual(self.report["summary"]["import_cycles"], 1)
        cyc = self.report["cycles"]["injection"][0]
        self.assertEqual(set(cyc[:-1]), {"core", "biz"})
        self.assertEqual(cyc[0], cyc[-1])

    def test_arch003_cross_owner_table_write(self):
        hits = _find(self.report, rule="ARCH-003", table="app_biz")
        self.assertEqual(len(hits), 1)
        f = hits[0]
        self.assertEqual(f["source_module"], "core")
        self.assertEqual(f["target_module"], "biz")
        self.assertEqual(f["operation"], "WRITE")
        self.assertEqual(f["classification"], "EXISTING_UNREGISTERED")
        self.assertEqual(f["namespace_module"], "core")

    def test_every_finding_has_file_and_line_evidence(self):
        self.assertTrue(self.report["findings"])
        for f in self.report["findings"]:
            self.assertFalse(os.path.isabs(f["file"]))
            self.assertTrue((self.root / f["file"]).is_file(), f["file"])
            self.assertIsInstance(f["line"], int)
            self.assertGreaterEqual(f["line"], 1)

    def test_summary_counts_consistent_with_findings(self):
        s = self.report["summary"]
        fs = self.report["findings"]
        self.assertEqual(s["total_findings"], len(fs))
        for cls, key in (("NEW_VIOLATION", "new_violations"),
                         ("EXISTING_EXCEPTION", "existing_exceptions"),
                         ("COMPLIANT", "compliant"),
                         ("CROSS_MODULE", "cross_module")):
            self.assertEqual(s[key], sum(1 for f in fs if f["classification"] == cls))

    def test_allowed_dependencies_never_generate_edges(self):
        """common allows nothing and depends on nothing: no edge may exist
        merely because some module lists it in allowed_dependencies."""
        self.assertFalse(_find(self.report, source_module="common"))
        self.assertFalse(_find(self.report, source_module="biz",
                               target_module="common"))


# ---- exceptions: v1.0.0 key semantics preserved ----

EXC_CORE_MAPPER = """exceptions:
  - source_module: biz
    target_module: core
    target_class: CoreMapper
    reason: legacy direct mapper access
"""


class TestExceptions(FixtureCase):
    def setUp(self):
        super().setUp()
        self.cfg = build_fixture_b(self.root)

    def test_missing_exceptions_file_warns_but_completes(self):
        report = arch.run_check(self.cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        codes = [s["code"] for s in report["structure_findings"]]
        self.assertIn("EXCEPTIONS_FILE_MISSING", codes)
        self.assertEqual(report["summary"]["existing_exceptions"], 0)

    def test_historical_exception_matches_v1_key(self):
        _exceptions(self.root, EXC_CORE_MAPPER)
        report = arch.run_check(self.cfg)
        hits = _find(report, source_module="biz", target_module="core",
                     target_type="CoreMapper", classification="EXISTING_EXCEPTION")
        self.assertEqual(len(hits), 2)  # import edge + @Resource field edge
        self.assertEqual(report["summary"]["existing_exceptions"], 2)
        self.assertFalse(_find(report, target_type="CoreMapper",
                               classification="NEW_VIOLATION"))

    def test_exception_match_failure_wrong_class(self):
        _exceptions(self.root, EXC_CORE_MAPPER.replace("CoreMapper", "CoreMapperX"))
        report = arch.run_check(self.cfg)
        self.assertEqual(report["summary"]["existing_exceptions"], 0)
        self.assertTrue(_find(report, target_type="CoreMapper",
                              classification="NEW_VIOLATION"))

    def test_exception_match_failure_wrong_source(self):
        _exceptions(self.root, EXC_CORE_MAPPER.replace("source_module: biz",
                                                       "source_module: common"))
        report = arch.run_check(self.cfg)
        self.assertEqual(report["summary"]["existing_exceptions"], 0)

    def test_expired_exception_still_reported(self):
        _exceptions(self.root, EXC_CORE_MAPPER + "    expires: 2000-01-01\n")
        report = arch.run_check(self.cfg)
        hits = _find(report, target_type="CoreMapper",
                     classification="EXPIRED_EXCEPTION")
        self.assertEqual(len(hits), 2)
        self.assertEqual(report["summary"]["expired_exceptions"], 2)
        # the two CoreMapper edges left NEW_VIOLATION; IBizService pair remains
        self.assertEqual(report["summary"]["new_violations"], 2)
        self.assertEqual(report["summary"]["total_findings"], 9)

    def test_expired_exception_emits_gate_marker(self):
        # gate-check (frozen) escalates only on stdout NEW_VIOLATION/WRITE;
        # an expired suppression must therefore surface as a gate marker,
        # otherwise a project whose only findings are expired would PASS.
        _exceptions(self.root, EXC_CORE_MAPPER + "    expires: 2000-01-01\n")
        report = arch.run_check(self.cfg)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            arch.print_report(report)
        out = buf.getvalue()
        self.assertIn("reason=EXPIRED_EXCEPTION", out)
        self.assertIn("NEW_VIOLATION", out)
        self.assertIn("WRITE", out)  # expired WRITE suppression -> BLOCK path

    def test_operation_narrowing_blocks_mismatch(self):
        _exceptions(self.root, EXC_CORE_MAPPER + "    operation: READ\n")
        report = arch.run_check(self.cfg)
        # CoreMapper edges are WRITE; a READ-only exception must not match
        self.assertEqual(report["summary"]["existing_exceptions"], 0)

    def test_file_narrowing_blocks_mismatch(self):
        _exceptions(self.root, EXC_CORE_MAPPER + "    file: no/such/File.java\n")
        report = arch.run_check(self.cfg)
        self.assertEqual(report["summary"]["existing_exceptions"], 0)

    def test_arch003_exception_by_table_key(self):
        _exceptions(self.root, """exceptions:
  - rule: ARCH-003
    source_module: core
    target_module: biz
    target_class: app_biz
""")
        report = arch.run_check(self.cfg)
        hits = _find(report, rule="ARCH-003", classification="EXISTING_EXCEPTION")
        self.assertEqual(len(hits), 1)

    def test_invalid_registry_blocks(self):
        _exceptions(self.root, "exceptions:\n  - source_module: biz\n")
        report = arch.run_check(self.cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("EXCEPTIONS_INVALID", [r["code"] for r in report["reasons"]])

    def test_non_list_registry_blocks(self):
        _exceptions(self.root, "exceptions: not-a-list\n")
        report = arch.run_check(self.cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")

    def test_bad_expiry_blocks(self):
        _exceptions(self.root, EXC_CORE_MAPPER + "    expires: yesterday\n")
        report = arch.run_check(self.cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")


# ---- zero-scan protection ----

class TestZeroScanProtection(FixtureCase):
    def test_missing_config_blocked(self):
        report = arch.run_check(self.root / "no-such-config.yaml")
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("CONFIG_INVALID", [r["code"] for r in report["reasons"]])

    def test_empty_modules_blocked(self):
        cfg = _config(self.root, "fixture-empty", "[]")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")

    def test_missing_source_root_blocked(self):
        cfg = build_fixture_b(self.root)
        import shutil
        shutil.rmtree(self.root / "common" / "src")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("SOURCE_ROOT_MISSING", [r["code"] for r in report["reasons"]])

    def test_all_sources_empty_blocked(self):
        _put(self.root, "pom.xml", POM_JAR.format(artifact="demo-empty"))
        (self.root / "src/main/java").mkdir(parents=True)
        cfg = _config(self.root, "fixture-empty-src", """  - module_id: core
    module_path: "."
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.core
""")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("ALL_SOURCES_EMPTY", [r["code"] for r in report["reasons"]])

    def test_unmappable_packages_unknown(self):
        _put(self.root, "pom.xml", POM_JAR.format(artifact="demo-unmapped"))
        _put(self.root, "src/main/java/com/other/Thing.java",
             "package com.other;\npublic class Thing {}\n")
        cfg = _config(self.root, "fixture-unmapped", """  - module_id: core
    module_path: "."
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.core
""")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "UNKNOWN")
        self.assertIn("PACKAGE_MAPPING_EMPTY", [r["code"] for r in report["reasons"]])

    def test_java_module_without_prefix_blocked(self):
        _put(self.root, "pom.xml", POM_JAR.format(artifact="demo-noprefix"))
        _put(self.root, "src/main/java/com/example/core/A.java",
             "package com.example.core;\npublic class A {}\n")
        cfg = _config(self.root, "fixture-noprefix", """  - module_id: core
    module_path: "."
    kind: java
    source_roots: ["src/main/java"]
""")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("PACKAGE_PREFIX_MISSING", [r["code"] for r in report["reasons"]])

    def test_blocked_run_never_writes_artifact(self):
        cfg = build_fixture_b(self.root)
        import shutil
        shutil.rmtree(self.root / "common" / "src")
        sentinel = self.root / arch.ARTIFACT_RELPATH
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text('{"sentinel": true}', encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = arch.main(["--config", str(cfg)])
        self.assertEqual(rc, arch.EXIT_BLOCKED)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), '{"sentinel": true}')


# ---- fixture C: Java + Vue mixed ----

class TestMixedProject(FixtureCase):
    def test_mixed_project_completed_java_only_scan(self):
        cfg = build_fixture_c(self.root)
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(report["summary"]["modules_scanned"], 1)
        self.assertEqual(report["summary"]["files_scanned"], 1)
        for f in report["findings"]:
            self.assertTrue(f["file"].startswith("backend/"))
        codes = [s["code"] for s in report["structure_findings"]]
        self.assertNotIn("MODULE_PATH_MISSING", codes)
        self.assertNotIn("MODULE_OUTSIDE_MAVEN_TREE", codes)


# ---- original v1.0.0 injection test, preserved and hardened ----
# The ACTUAL v1.0.0 embedded test_injection_forms code (git HEAD
# 5c8f833e:.aegis/scripts/arch-check.py), preserved verbatim except:
#   * business packages/classes neutralized (com.ruoyi.* -> com.example.*,
#     StArrivalAcceptHeadMapper -> ArrivalMapper, ContractMainMapper ->
#     UserMapper, IContractMainService -> IUserService,
#     IPurchaseOrderService -> IOrderService)
#   * temp file name neutralized.
# v1.0.0 only PRINTED per-form PASS/FAIL and detected 6/7 forms on this
# code: it contains no unannotated public constructor, so CONSTRUCTOR
# never fired. P2-A upgrades the print-only check to real assertions and
# covers CONSTRUCTOR separately below (new coverage, not a weakening).

ORIGINAL_TEST_CODE = '''\
package com.example.system.service.impl;

import org.springframework.beans.factory.annotation.Autowired;
import javax.annotation.Resource;
import lombok.RequiredArgsConstructor;
import com.example.system.mapper.ArrivalMapper;
import com.example.system.mapper.UserMapper;
import com.example.system.service.IUserService;
import com.example.system.service.IOrderService;
import java.util.List;

@RequiredArgsConstructor
public class TestInjectionService {

    // Form 1: @Autowired field
    @Autowired
    private ArrivalMapper mapper1;

    // Form 2: @Resource field
    @Resource
    private UserMapper mapper2;

    // Form 3: Constructor (no annotation, single param)
    private final IOrderService service1;
    private final ArrivalMapper mapper3;

    // Form 4: @Autowired constructor
    @Autowired
    public TestInjectionService(IUserService svc, ArrivalMapper m3) {}

    // Form 5: @Autowired setter
    @Autowired
    public void setService(IUserService s) {}

    // Form 6: @Resource setter
    @Resource
    public void setMapper(UserMapper m) {}

    // Form 7: @RequiredArgsConstructor (Lombok) — generates constructor for final fields
    private final ArrivalMapper requiredField;
}
'''

ORIGINAL_EXPECTED = {
    "FIELD_AUTOWIRED": [("ArrivalMapper", "mapper1")],
    "FIELD_RESOURCE": [("UserMapper", "mapper2")],
    "CONSTRUCTOR_AUTOWIRED": [("IUserService", "svc"), ("ArrivalMapper", "m3")],
    "SETTER_AUTOWIRED": [("IUserService", "s")],
    "SETTER_RESOURCE": [("UserMapper", "m")],
    "LOMBOK_REQUIRED_ARGS": [("IOrderService", "service1"),
                             ("ArrivalMapper", "mapper3"),
                             ("ArrivalMapper", "requiredField")],
}

PLAIN_CTOR_CODE = (
    "package com.example.system.service.impl;\n"
    "import com.example.system.mapper.UserMapper;\n"
    "public class PlainCtorService {\n"
    "    private final UserMapper userMapper;\n"
    "    public PlainCtorService(UserMapper userMapper) {\n"
    "        this.userMapper = userMapper;\n"
    "    }\n"
    "}\n"
)


class TestInjectionFormsPreserved(unittest.TestCase):
    """The original v1.0.0 injection test, preserved and hardened."""

    def _parse_original(self, tmp: str):
        p = Path(tmp) / "TestInjectionService.java"
        p.write_text(ORIGINAL_TEST_CODE, encoding="utf-8")
        return arch.parse_java_file(p, lambda fqn: None)

    def test_original_matrix_all_forms(self):
        with tempfile.TemporaryDirectory(prefix="aegis-p2a-inj-") as tmp:
            pf = self._parse_original(tmp)
            forms_found = {}
            for inj in pf["injections"]:
                forms_found.setdefault(inj["form"], []).append(
                    (inj["type_name"], inj["field_name"]))
            for form, expected in ORIGINAL_EXPECTED.items():
                self.assertIn(form, forms_found, f"{form} NOT DETECTED")
                for pair in expected:
                    self.assertIn(pair, forms_found[form],
                                  f"{form}: missing {pair}")
            # exactly the 6 forms v1.0.0 detected on this code
            self.assertEqual(set(forms_found), set(ORIGINAL_EXPECTED))

    def test_original_matrix_line_numbers(self):
        with tempfile.TemporaryDirectory(prefix="aegis-p2a-inj-") as tmp:
            pf = self._parse_original(tmp)
            lines = ORIGINAL_TEST_CODE.splitlines()
            for inj in pf["injections"]:
                self.assertGreaterEqual(inj["line"], 1)
                self.assertLessEqual(inj["line"], len(lines))
            for imp, line in pf["imports"]:
                self.assertIn("import " + imp, lines[line - 1])

    def test_constructor_without_annotation(self):
        """P2-A addition: the form the original code never exercised — an
        unannotated public constructor (v1.0.0 regex labels it CONSTRUCTOR).
        Together with the 6 forms above, all 7 forms are covered."""
        with tempfile.TemporaryDirectory(prefix="aegis-p2a-inj-") as tmp:
            p = Path(tmp) / "PlainCtorService.java"
            p.write_text(PLAIN_CTOR_CODE, encoding="utf-8")
            pf = arch.parse_java_file(p, lambda fqn: None)
            ctor = [i for i in pf["injections"] if i["form"] == "CONSTRUCTOR"]
            self.assertEqual([(i["type_name"], i["field_name"]) for i in ctor],
                             [("UserMapper", "userMapper")])
            self.assertEqual(ctor[0]["line"], 5)
            self.assertIn("public PlainCtorService(",
                          PLAIN_CTOR_CODE.splitlines()[4])

    def test_strip_comments_preserves_line_count(self):
        code = "package x;\n/* block\ncomment\nspanning */\nimport y.Z;\nclass C {}\n"
        self.assertEqual(len(arch.strip_comments(code).splitlines()),
                         len(code.splitlines()))

    def test_block_comment_does_not_shift_evidence_lines(self):
        code = ("package com.example.line;\n"
                "/* multi\n   line\n   comment */\n"
                "import com.example.other.OtherService;\n"
                "import org.springframework.beans.factory.annotation.Autowired;\n"
                "public class LineClient {\n"
                "    @Autowired\n"
                "    private OtherService otherService;\n"
                "}\n")
        with tempfile.TemporaryDirectory(prefix="aegis-p2a-inj-") as tmp:
            root = Path(tmp)
            p = root / "LineClient.java"
            p.write_text(code, encoding="utf-8")
            modules = [Module(module_id="line", module_path=root,
                              package_prefix="com.example.line"),
                       Module(module_id="other", module_path=root,
                              package_prefix="com.example.other")]
            parsed = arch.parse_java_file(p, arch.build_classifier(modules))
            inj = next(i for i in parsed["injections"] if i["form"] == "FIELD_AUTOWIRED")
            self.assertIn("@Autowired", code.splitlines()[inj["line"] - 1])


# ---- package prefix mapping ----

class TestPrefixMapping(FixtureCase):
    def test_longest_prefix_wins_and_boundary_aware(self):
        modules = [
            Module(module_id="alpha", module_path=self.root,
                   package_prefix="com.example"),
            Module(module_id="beta", module_path=self.root,
                   package_prefix="com.example.sub"),
        ]
        classify = arch.build_classifier(modules)
        self.assertEqual(classify("com.example.sub.Thing"), "beta")
        self.assertEqual(classify("com.example.Top"), "alpha")
        # sibling prefix must NOT match (v1.0.0 raw startswith bug)
        self.assertEqual(classify("com.example.submarine.X"), "alpha")
        self.assertIsNone(classify("org.other.X"))


# ---- run-directory independence ----

class TestRunDirectoryIndependence(FixtureCase):
    def test_in_process_scan_ignores_cwd(self):
        cfg = build_fixture_b(self.root)
        baseline = _sig(arch.run_check(cfg))
        other = tempfile.TemporaryDirectory(prefix="aegis-p2a-cwd-")
        self.addCleanup(other.cleanup)
        old = os.getcwd()
        os.chdir(other.name)
        try:
            self.assertEqual(_sig(arch.run_check(cfg)), baseline)
        finally:
            os.chdir(old)

    def test_subprocess_from_unrelated_cwd(self):
        cfg = build_fixture_b(self.root)
        expected = _sig(arch.run_check(cfg))
        other = tempfile.TemporaryDirectory(prefix="aegis-p2a-cwd-")
        self.addCleanup(other.cleanup)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--config", str(cfg), "--json"],
            cwd=other.name, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(_sig(report), expected)
        self.assertEqual(report["project_root"], str(self.root))

    def test_default_config_discovery_from_project_cwd(self):
        build_fixture_b(self.root)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("COMPLETED", proc.stdout)


# ---- frozen consumer contracts ----

class TestGateMarkerContract(FixtureCase):
    def test_write_violation_emits_gate_block_markers(self):
        cfg = build_fixture_b(self.root)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--config", str(cfg)],
            cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("NEW_VIOLATION", proc.stdout)
        self.assertIn("WRITE", proc.stdout)

    def test_read_only_violation_emits_review_markers(self):
        cfg = build_fixture_readonly(self.root)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--config", str(cfg)],
            cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("NEW_VIOLATION", proc.stdout)
        self.assertNotIn("WRITE", proc.stdout)

    def test_compliant_run_emits_no_gate_markers(self):
        # Regression: the zero-count summary line used to print the literal
        # NEW_VIOLATION token, so gate-check's substring match escalated a
        # fully compliant project to REVIEW. Markers are per-finding only.
        cfg = build_fixture_a(self.root)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--config", str(cfg)],
            cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("NEW_VIOLATION", proc.stdout)
        self.assertNotIn("WRITE", proc.stdout)


class TestArtifactContract(FixtureCase):
    def test_completed_run_writes_baseline_compatible_artifact(self):
        cfg = build_fixture_b(self.root)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = arch.main(["--config", str(cfg)])
        self.assertEqual(rc, arch.EXIT_COMPLETED)
        artifact = self.root / arch.ARTIFACT_RELPATH
        self.assertTrue(artifact.is_file())
        data = json.loads(artifact.read_text(encoding="utf-8"))
        for key in ("total_findings", "new_violations", "existing_exceptions",
                    "import_cycles", "injection_cycles"):
            self.assertIn(key, data["summary"])
        self.assertIn("compliant", data["summary"])
        self.assertTrue(data["findings"])
        for f in data["findings"]:
            for key in ("rule", "classification", "source_module", "target_module",
                        "file", "target_type", "status"):
                self.assertIn(key, f)
            # baseline-check hash_file joins file against its cwd (project root)
            self.assertFalse(os.path.isabs(f["file"]))
            self.assertTrue((self.root / f["file"]).is_file())


if __name__ == "__main__":
    unittest.main()
