"""AEGIS v1.1 B2 — logical module topology & multi-prefix classification tests.

Fixtures A–J (card §5) plus config-level wiring tests. All fixtures are neutral
(com.example.*), built in tempfile dirs; no real business repo, no DB. Scan-level
assertions drive the real arch-check pipeline (run_check / CLI subprocess);
config-level assertions drive core.loader.load_config.
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
AEGIS_DIR = TESTS_DIR.parent
SCRIPT = AEGIS_DIR / "scripts" / "arch-check.py"
sys.path.insert(0, str(AEGIS_DIR))
from core.loader import load_config  # noqa: E402
from core.models import Module  # noqa: E402


def _load_arch():
    spec = importlib.util.spec_from_file_location("arch_check_b2", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


arch = _load_arch()

POM_AGG = ('<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0">'
           '<modelVersion>4.0.0</modelVersion><artifactId>{a}</artifactId>'
           '<packaging>pom</packaging><modules>{m}</modules></project>')
POM_JAR = ('<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0">'
           '<modelVersion>4.0.0</modelVersion><artifactId>{a}</artifactId>'
           '<packaging>jar</packaging></project>')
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


def _put(root, rel, content):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def _config(root, pid, modules_yaml):
    _put(root, ".aegis/aegis-project.yaml", CONFIG_TMPL.format(pid=pid, modules=modules_yaml))
    return root / ".aegis" / "aegis-project.yaml"


def _java(pkg, cls, body="public String ping() { return \"pong\"; }", iface=False):
    kind = "interface" if iface else "class"
    return f"package {pkg};\n\npublic {kind} {cls} {{\n    {body}\n}}\n"


def _maven_single_jar(root, rel="platform/core"):
    """root -> platform -> core (one physical jar at platform/core)."""
    _put(root, "pom.xml", POM_AGG.format(a="root", m="<module>platform</module>"))
    _put(root, "platform/pom.xml", POM_AGG.format(a="platform", m="<module>core</module>"))
    _put(root, f"{rel}/pom.xml", POM_JAR.format(a="core"))


class TopologyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-b2-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _empty_codes(self, report):
        return [sf for sf in report["structure_findings"] if sf["code"] == "MODULE_EMPTY"]

    def _reason_codes(self, report):
        return [r["code"] for r in report["reasons"]]


# ---- Fixture A: one module_path, two source_roots, two logical modules ----

class TestFixtureA(TopologyCase):
    MODULES = """  - module_id: svc
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/service"]
    package_prefix: com.example.service
    allowed_dependencies: []
  - module_id: mapper
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/mapper"]
    package_prefix: com.example.mapper
    allowed_dependencies: []
"""

    def test_two_logical_modules_one_physical_path(self):
        _maven_single_jar(self.root)
        _put(self.root, "platform/core/src/main/java/com/example/service/SvcA.java",
             _java("com.example.service", "SvcA"))
        _put(self.root, "platform/core/src/main/java/com/example/mapper/MapperA.java",
             _java("com.example.mapper", "MapperA", "String sel(Long id);", iface=True))
        cfg = _config(self.root, "fixture-a", self.MODULES)
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(self._empty_codes(report), [])
        files, owner, amb = arch.collect_java_files(load_config(cfg).config)
        self.assertEqual(amb, [])
        by_name = {Path(k).name: v for k, v in owner.items()}
        self.assertEqual(by_name["SvcA.java"], "svc")
        self.assertEqual(by_name["MapperA.java"], "mapper")
        self.assertEqual(report["summary"]["modules_scanned"], 2)


# ---- Fixture B: one module_path, three business sub-domains ----

class TestFixtureB(TopologyCase):
    MODULES = """  - module_id: svc
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/service"]
    package_prefix: com.example.service
    allowed_dependencies: []
  - module_id: mapper
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/mapper"]
    package_prefix: com.example.mapper
    allowed_dependencies: []
  - module_id: domain
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/domain"]
    package_prefix: com.example.domain
    allowed_dependencies: []
"""

    def test_three_subdomains_all_scanned(self):
        _maven_single_jar(self.root)
        for sub, cls in (("service", "SvcA"), ("mapper", "MapperA"), ("domain", "DomainA")):
            _put(self.root, f"platform/core/src/main/java/com/example/{sub}/{cls}.java",
                 _java(f"com.example.{sub}", cls))
        cfg = _config(self.root, "fixture-b", self.MODULES)
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(self._empty_codes(report), [])
        self.assertEqual(report["summary"]["modules_scanned"], 3)
        self.assertEqual(report["summary"]["files_scanned"], 3)


# ---- Fixture C: overlapping source_roots -> AMBIGUOUS (fail-closed) ----

class TestFixtureC(TopologyCase):
    MODULES = """  - module_id: alpha
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.alpha
    allowed_dependencies: []
  - module_id: beta
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.beta
    allowed_dependencies: []
"""

    def test_equal_specificity_overlap_blocked(self):
        _maven_single_jar(self.root)
        _put(self.root, "platform/core/src/main/java/com/example/alpha/A.java",
             _java("com.example.alpha", "A"))
        cfg = _config(self.root, "fixture-c", self.MODULES)
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertIn("SOURCE_ROOT_AMBIGUOUS", self._reason_codes(report))
        files, owner, amb = arch.collect_java_files(load_config(cfg).config)
        self.assertTrue(amb)
        self.assertEqual(owner, {})  # no silent selection

    def test_nested_overlap_different_specificity_deterministic(self):
        # wide root (src/main/java) vs specific root (.../service): longest wins,
        # NOT ambiguous (card §2 req 4 deterministic priority).
        modules = """  - module_id: wide
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example
    allowed_dependencies: []
  - module_id: svc
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/service"]
    package_prefix: com.example.service
    allowed_dependencies: []
"""
        _maven_single_jar(self.root)
        _put(self.root, "platform/core/src/main/java/com/example/service/SvcA.java",
             _java("com.example.service", "SvcA"))
        _put(self.root, "platform/core/src/main/java/com/example/other/OtherA.java",
             _java("com.example.other", "OtherA"))
        cfg = _config(self.root, "fixture-c-nested", modules)
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        files, owner, amb = arch.collect_java_files(load_config(cfg).config)
        self.assertEqual(amb, [])
        by_name = {Path(k).name: v for k, v in owner.items()}
        self.assertEqual(by_name["SvcA.java"], "svc")     # longest root
        self.assertEqual(by_name["OtherA.java"], "wide")  # only wide contains it


# ---- Fixture D: multiple package_prefixes, longest segment match ----

class TestFixtureD(unittest.TestCase):
    def test_multi_prefix_one_module_longest_segment(self):
        modules = [
            Module(module_id="base", module_path=Path("/x"),
                   package_prefix="com.example"),
            Module(module_id="svc", module_path=Path("/x"),
                   package_prefixes=("com.example.service", "com.example.service.impl",
                                     "com.example.mapper", "com.example.domain")),
        ]
        classify = arch.build_classifier(modules)
        self.assertEqual(classify("com.example.service.A"), "svc")
        self.assertEqual(classify("com.example.service.impl.B"), "svc")
        self.assertEqual(classify("com.example.mapper.C"), "svc")
        self.assertEqual(classify("com.example.domain.D"), "svc")
        self.assertEqual(classify("com.example.Top"), "base")  # longest boundary


# ---- Fixture E: singular package_prefix backward compatibility ----

class TestFixtureE(TopologyCase):
    def test_singular_prefix_old_config_unchanged(self):
        _maven_single_jar(self.root)
        _put(self.root, "platform/core/src/main/java/com/example/core/CoreA.java",
             _java("com.example.core", "CoreA"))
        cfg = _config(self.root, "fixture-e", """  - module_id: core
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.core
    allowed_dependencies: []
""")
        result = load_config(cfg)
        self.assertTrue(result.ok, [i.to_dict() for i in result.issues])
        assert result.config is not None
        mod = result.config.module("core")
        self.assertEqual(mod.effective_package_prefixes, ("com.example.core",))
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(self._empty_codes(report), [])


# ---- Fixture F: package_prefix + package_prefixes both present (union) ----

class TestFixtureF(unittest.TestCase):
    def test_both_present_merge_by_union(self):
        mod = Module(module_id="svc", module_path=Path("/x"),
                     package_prefix="com.example.core",
                     package_prefixes=("com.example.mapper", "com.example.domain"))
        self.assertEqual(mod.effective_package_prefixes,
                         ("com.example.core", "com.example.domain", "com.example.mapper"))
        classify = arch.build_classifier([mod])
        self.assertEqual(classify("com.example.core.A"), "svc")
        self.assertEqual(classify("com.example.mapper.B"), "svc")
        self.assertEqual(classify("com.example.domain.C"), "svc")

    def test_both_present_config_loads(self):
        with tempfile.TemporaryDirectory(prefix="aegis-b2-f-") as td:
            root = Path(td)
            _maven_single_jar(root)
            _put(root, "platform/core/src/main/java/com/example/core/A.java",
                 _java("com.example.core", "A"))
            _put(root, "platform/core/src/main/java/com/example/mapper/B.java",
                 _java("com.example.mapper", "B", "String s();", iface=True))
            cfg = _config(root, "fixture-f", """  - module_id: svc
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.core
    package_prefixes: [com.example.mapper]
    allowed_dependencies: []
""")
            result = load_config(cfg)
            self.assertTrue(result.ok, [i.to_dict() for i in result.issues])
            assert result.config is not None
            self.assertEqual(result.config.module("svc").effective_package_prefixes,
                             ("com.example.core", "com.example.mapper"))
            report = arch.run_check(cfg)
            self.assertEqual(report["execution_status"], "COMPLETED")
            self.assertEqual(report["summary"]["files_mapped"], 2)


# ---- Fixture G: prefix boundary mis-match ----

class TestFixtureG(unittest.TestCase):
    def test_service_does_not_match_services(self):
        modules = [Module(module_id="svc", module_path=Path("/x"),
                          package_prefix="com.example.service")]
        classify = arch.build_classifier(modules)
        self.assertEqual(classify("com.example.service.A"), "svc")
        self.assertIsNone(classify("com.example.services.A"))
        self.assertIsNone(classify("com.example.serviceextra.A"))

    def test_multi_prefix_boundary(self):
        modules = [Module(module_id="svc", module_path=Path("/x"),
                          package_prefixes=("com.example.service", "com.example.mapper"))]
        classify = arch.build_classifier(modules)
        self.assertIsNone(classify("com.example.services.A"))
        self.assertIsNone(classify("com.example.mappers.A"))
        self.assertEqual(classify("com.example.mapper.A"), "svc")


# ---- Fixture H: undeclared source never auto-attributed ----

class TestFixtureH(TopologyCase):
    def test_stray_file_outside_source_roots_not_collected(self):
        _maven_single_jar(self.root)
        _put(self.root, "platform/core/src/main/java/com/example/service/SvcA.java",
             _java("com.example.service", "SvcA"))
        # stray file under the physical module but OUTSIDE the declared root
        _put(self.root, "platform/core/src/main/java/com/example/stray/Stray.java",
             _java("com.example.stray", "Stray"))
        cfg = _config(self.root, "fixture-h", """  - module_id: svc
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/service"]
    package_prefix: com.example.service
    allowed_dependencies: []
""")
        files, owner, amb = arch.collect_java_files(load_config(cfg).config)
        names = {Path(k).name for k in owner}
        self.assertIn("SvcA.java", names)
        self.assertNotIn("Stray.java", names)  # never attributed to nearest module
        self.assertEqual(len(files), 1)

    def test_undeclared_maven_leaf_not_scanned(self):
        _put(self.root, "pom.xml", POM_AGG.format(
            a="root", m="<module>platform</module><module>extra</module>"))
        _put(self.root, "platform/pom.xml", POM_AGG.format(a="platform", m="<module>core</module>"))
        _put(self.root, "platform/core/pom.xml", POM_JAR.format(a="core"))
        _put(self.root, "extra/pom.xml", POM_JAR.format(a="extra"))
        _put(self.root, "platform/core/src/main/java/com/example/service/SvcA.java",
             _java("com.example.service", "SvcA"))
        _put(self.root, "extra/src/main/java/com/example/extra/ExtraA.java",
             _java("com.example.extra", "ExtraA"))
        cfg = _config(self.root, "fixture-h-leaf", """  - module_id: svc
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/service"]
    package_prefix: com.example.service
    allowed_dependencies: []
""")
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        codes = [sf["code"] for sf in report["structure_findings"]]
        self.assertIn("UNDECLARED_MAVEN_MODULE", codes)
        files, owner, _ = arch.collect_java_files(load_config(cfg).config)
        self.assertNotIn("ExtraA.java", {Path(k).name for k in owner})


# ---- Fixture I: shared physical module, all logical modules have source ----

class TestFixtureI(TopologyCase):
    def test_no_module_empty_when_all_logical_modules_have_source(self):
        _maven_single_jar(self.root)
        modules = []
        for sub in ("service", "mapper", "domain"):
            _put(self.root, f"platform/core/src/main/java/com/example/{sub}/X.java",
                 _java(f"com.example.{sub}", "X"))
            modules.append(f"""  - module_id: {sub}
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java/com/example/{sub}"]
    package_prefix: com.example.{sub}
    allowed_dependencies: []
""")
        cfg = _config(self.root, "fixture-i", "".join(modules))
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(self._empty_codes(report), [])
        self.assertEqual(report["summary"]["modules_scanned"], 3)
        # CLI subprocess agrees (real arch-check.py)
        proc = subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg), "--json"],
                              cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cli = json.loads(proc.stdout)
        self.assertEqual([sf for sf in cli["structure_findings"]
                          if sf["code"] == "MODULE_EMPTY"], [])


# ---- Fixture J: cross-module dependency classification stays correct ----

class TestFixtureJ(TopologyCase):
    MODULES = """  - module_id: core
    module_path: "platform/core"
    kind: java
    source_roots: ["src/main/java"]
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

    def test_normal_reverse_and_public_library_classification(self):
        _put(self.root, "pom.xml", POM_AGG.format(
            a="root", m="<module>platform</module><module>common</module>"))
        _put(self.root, "platform/pom.xml", POM_AGG.format(
            a="platform", m="<module>core</module><module>biz</module>"))
        for rel in ("platform/core", "platform/biz", "common"):
            _put(self.root, f"{rel}/pom.xml", POM_JAR.format(a=rel.split("/")[-1]))
        _put(self.root, "platform/core/src/main/java/com/example/core/ICoreService.java",
             _java("com.example.core", "ICoreService", "String describe();", iface=True))
        _put(self.root, "platform/core/src/main/java/com/example/core/CoreMapper.java",
             _java("com.example.core", "CoreMapper", "String selectById(Long id);", iface=True))
        _put(self.root, "common/src/main/java/com/example/common/CommonHelper.java",
             _java("com.example.common", "CommonHelper"))
        # biz -> core public service (allowed direction, public) = COMPLIANT
        # biz -> core mapper (allowed direction, non-public WRITE) = NEW_VIOLATION
        _put(self.root, "platform/biz/src/main/java/com/example/biz/BizServiceImpl.java",
             "package com.example.biz;\n\n"
             "import com.example.core.ICoreService;\n"
             "import com.example.core.CoreMapper;\n"
             "import javax.annotation.Resource;\n\n"
             "public class BizServiceImpl {\n"
             "    @Resource\n    private ICoreService coreService;\n"
             "    @Resource\n    private CoreMapper coreMapper;\n}\n")
        # core -> biz (reverse, disallowed direction) = NEW_VIOLATION
        _put(self.root, "platform/core/src/main/java/com/example/core/CoreServiceImpl.java",
             "package com.example.core;\n\n"
             "import com.example.biz.IBizService;\n\n"
             "public class CoreServiceImpl {\n"
             "    @org.springframework.beans.factory.annotation.Autowired\n"
             "    private IBizService bizService;\n}\n")
        _put(self.root, "platform/biz/src/main/java/com/example/biz/IBizService.java",
             _java("com.example.biz", "IBizService", "String name();", iface=True))
        cfg = _config(self.root, "fixture-j", self.MODULES)
        report = arch.run_check(cfg)
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(self._empty_codes(report), [])
        edges = {(f["source_module"], f["target_module"], f["target_type"]): f["classification"]
                 for f in report["findings"] if f["rule"] in ("ARCH-002", "ARCH-GENERAL")}
        self.assertEqual(edges[("biz", "core", "ICoreService")], "COMPLIANT")
        self.assertEqual(edges[("biz", "core", "CoreMapper")], "NEW_VIOLATION")
        self.assertEqual(edges[("core", "biz", "IBizService")], "NEW_VIOLATION")


# ---- Config-level wiring (Schema/Loader/Validator/Model) ----

class TestConfigWiring(unittest.TestCase):
    def _load(self, modules_yaml):
        with tempfile.TemporaryDirectory(prefix="aegis-b2-cfg-") as td:
            root = Path(td)
            (root / "m").mkdir()
            cfg = _config(root, "cfg-wiring", modules_yaml)
            return load_config(cfg)

    def test_plural_only_valid(self):
        r = self._load("""  - module_id: svc
    module_path: "m"
    kind: java
    source_roots: ["src"]
    package_prefixes: [com.example.service, com.example.mapper]
    allowed_dependencies: []
""")
        self.assertTrue(r.ok, [i.to_dict() for i in r.issues])
        assert r.config is not None
        self.assertEqual(r.config.module("svc").package_prefixes,
                         ("com.example.service", "com.example.mapper"))
        self.assertIsNone(r.config.module("svc").package_prefix)

    def test_cross_module_identical_prefix_conflict(self):
        r = self._load("""  - module_id: a
    module_path: "m"
    kind: java
    source_roots: ["src"]
    package_prefix: com.example.shared
    allowed_dependencies: []
  - module_id: b
    module_path: "m"
    kind: java
    source_roots: ["src"]
    package_prefixes: [com.example.shared]
    allowed_dependencies: []
""")
        self.assertFalse(r.ok)
        self.assertIn("PACKAGE_PREFIX_CONFLICT", [i.code for i in r.issues])

    def test_nested_prefix_cross_module_legal(self):
        r = self._load("""  - module_id: a
    module_path: "m"
    kind: java
    source_roots: ["src"]
    package_prefix: com.example
    allowed_dependencies: []
  - module_id: b
    module_path: "m"
    kind: java
    source_roots: ["src"]
    package_prefix: com.example.sub
    allowed_dependencies: []
""")
        self.assertTrue(r.ok, [i.to_dict() for i in r.issues])

    def test_to_dict_exposes_prefixes(self):
        r = self._load("""  - module_id: svc
    module_path: "m"
    kind: java
    source_roots: ["src"]
    package_prefix: com.example.core
    package_prefixes: [com.example.mapper]
    allowed_dependencies: []
""")
        self.assertTrue(r.ok)
        assert r.config is not None
        d = r.config.module("svc").to_dict()
        self.assertEqual(d["package_prefix"], "com.example.core")
        self.assertEqual(d["package_prefixes"], ["com.example.mapper"])
        self.assertEqual(d["effective_package_prefixes"],
                         ["com.example.core", "com.example.mapper"])


if __name__ == "__main__":
    unittest.main()