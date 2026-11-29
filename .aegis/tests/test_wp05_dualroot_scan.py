"""WP-05 FINAL P0-A end-to-end proof: trusted engine scans UNTRUSTED PR source.

Devil's-advocate T5.1: the biggest false-PASS was checkers scanning the trusted
checkout while PR source sat unread. These tests prove the dual-root chain
(loader env rebase -> checker scan_root -> artifact runtime isolation) actually
scans the PR source tree, detects a violation that exists ONLY in the PR, and
never confuses the trusted core for the scan target. Single-root (no env) keeps
scanning the trusted project_root, preserving historical behavior.

All fixtures are tempfile dirs; no real repo, no DB, no PR code execution.
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
AEGIS_DIR = TESTS_DIR.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.loader import load_config  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, AEGIS_DIR / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


arch = _load("arch_check_wp05_dr", "scripts/arch-check.py")

CONFIG = """schema_version: 1
project:
  project_id: dr-proof
  project_name: dr-proof
  root: ".."
technology:
  java:
    enabled: true
    build_tool: maven
modules:
  - module_id: core
    module_path: "core"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.core
    allowed_dependencies: []
  - module_id: biz
    module_path: "biz"
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.example.biz
    allowed_dependencies: [core]
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""

POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <artifactId>{a}</artifactId>
  <packaging>jar</packaging>
</project>
"""

CLEAN_CORE = ("package com.example.core;\n\npublic class CoreService {\n"
              "    public String ping() { return \"pong\"; }\n}\n")
# core (allowed_dependencies: []) importing biz => disallowed dependency violation.
EVIL_CORE = ("package com.example.core;\n\nimport com.example.biz.IBizService;\n\n"
             "public class CoreService {\n    private IBizService biz;\n"
             "    public String ping() { return biz.name(); }\n}\n")
BIZ = ("package com.example.biz;\n\npublic interface IBizService {\n"
       "    String name();\n}\n")


def _put(root, rel, content):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def _source_tree(root, evil):
    _put(root, "core/pom.xml", POM.format(a="core"))
    _put(root, "biz/pom.xml", POM.format(a="biz"))
    _put(root, "core/src/main/java/com/example/core/CoreService.java",
         EVIL_CORE if evil else CLEAN_CORE)
    _put(root, "biz/src/main/java/com/example/biz/IBizService.java", BIZ)


class DualRootScanProof(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in
                     ("AEGIS_SOURCE_ROOT", "AEGIS_RUNTIME_ROOT")}
        os.environ.pop("AEGIS_SOURCE_ROOT", None)
        os.environ.pop("AEGIS_RUNTIME_ROOT", None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.trusted = base / "trusted-core"
        self.pr = base / "pr-source-data"
        self.runtime = base / "runtime"
        self.trusted.mkdir()
        self.pr.mkdir()
        # trusted core carries a CLEAN source tree; PR carries the violation.
        _put(self.trusted, ".aegis/aegis-project.yaml", CONFIG)
        _source_tree(self.trusted, evil=False)
        _source_tree(self.pr, evil=True)
        self.config = self.trusted / ".aegis" / "aegis-project.yaml"

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _dependency_findings(self, report):
        out = []
        for f in report.get("findings", []):
            blob = json_blob(f)
            if "CoreService.java" in blob and ("depend" in blob.lower()
                                              or "ARCH-00" in blob):
                out.append(f)
        return out

    def test_single_root_scans_trusted_clean(self):
        cfg = load_config(self.config).config
        self.assertEqual(cfg.scan_root, self.trusted)
        files, _owner, _amb = arch.collect_java_files(cfg)
        self.assertTrue(files)
        self.assertTrue(all(self.trusted in Path(f).parents for f in files))
        report = arch.run_check(self.config)
        self.assertEqual(self._dependency_findings(report), [])

    def test_dual_root_rebases_modules_to_pr(self):
        os.environ["AEGIS_SOURCE_ROOT"] = str(self.pr)
        cfg = load_config(self.config).config
        self.assertEqual(cfg.scan_root, self.pr)
        self.assertEqual(cfg.project_root, self.trusted)  # identity stays trusted
        for m in cfg.modules:
            self.assertTrue(self.pr in Path(m.module_path).parents)
            for sr in m.source_roots:
                self.assertTrue(self.pr in Path(sr).parents)
        # governance paths stay anchored to the trusted root.
        self.assertTrue(self.trusted in Path(cfg.governance.exceptions_path).parents)

    def test_dual_root_arch_detects_pr_only_violation(self):
        os.environ["AEGIS_SOURCE_ROOT"] = str(self.pr)
        cfg = load_config(self.config).config
        files, _owner, _amb = arch.collect_java_files(cfg)
        self.assertTrue(files)
        self.assertTrue(all(self.pr in Path(f).parents for f in files),
                        "checker must scan PR source, not trusted core")
        report = arch.run_check(self.config)
        self.assertEqual(str(report["project_root"]), str(self.trusted))
        self.assertTrue(self._dependency_findings(report),
                        "PR-only disallowed dependency must be detected")

    def test_dual_root_artifact_isolated_to_runtime(self):
        os.environ["AEGIS_SOURCE_ROOT"] = str(self.pr)
        os.environ["AEGIS_RUNTIME_ROOT"] = str(self.runtime)
        report = arch.run_check(self.config)
        err = arch.write_artifact(report, Path(report["project_root"]))
        self.assertIsNone(err)
        rel = arch.ARTIFACT_RELPATH
        self.assertTrue((self.runtime / rel).is_file())
        self.assertFalse((self.trusted / rel).exists())
        self.assertFalse((self.pr / rel).exists())

    def test_empty_pr_source_blocked_not_pass(self):
        # WP-C: an empty PR source tree must fail-closed (BLOCKED), never PASS.
        empty = Path(self.tmp.name) / "empty-pr"
        empty.mkdir()
        os.environ["AEGIS_SOURCE_ROOT"] = str(empty)
        cfg = load_config(self.config).config
        self.assertEqual(cfg.scan_root, empty)
        files, _owner, _amb = arch.collect_java_files(cfg)
        self.assertEqual(files, [])
        report = arch.run_check(self.config)
        self.assertIn(report["execution_status"], ("BLOCKED", "UNKNOWN"))
        self.assertTrue(report["reasons"], "empty PR must fail-closed with a reason")


def json_blob(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()