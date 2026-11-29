"""Independent tests for the AEGIS project configuration foundation (I-01).

All fixtures live in tempfile.TemporaryDirectory — no real business repository
is touched. Covers the 15 mandated scenarios plus security/boundary extras.

Run:
    python3 -m unittest discover -s .aegis/tests -t .aegis -v
    python3 .aegis/tests/test_project_config.py -v
"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

# Bootstrap import path from THIS FILE's location (never cwd).
_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))

from core import (  # noqa: E402
    Category,
    Code,
    ConfigValidationError,
    load_config,
    load_config_or_raise,
)
from core import loader as loader_mod  # noqa: E402
from core import models as models_mod  # noqa: E402
from core import validator as validator_mod  # noqa: E402

SINGLE_MODULE = """\
schema_version: 1
project:
  project_id: demo-single
  project_name: Demo Single Module
  root: ".."
technology:
  java: {enabled: true, version: "17", build_tool: maven}
modules:
  - module_id: core
    module_path: "."
    kind: java
    source_roots: ["src/main/java"]
    test_roots: ["src/test/java"]
    package_prefix: com.example.core
    owned_tables: [app_user, app_order]
    allowed_dependencies: []
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
    - id: test
      argv: ["mvn", "-B", "test"]
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""


def write_config(tmp: str, text: str, rel: str = ".aegis/aegis-project.yaml") -> Path:
    path = Path(tmp) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def codes(result):
    return {i.code for i in result.issues}


def categories(result):
    return {i.category for i in result.issues}


def ok_config(result):
    """Assert success and narrow Optional[ProjectConfig] for type checkers."""
    assert result.config is not None, result.issues
    return result.config


def ok_module(cfg, module_id):
    m = cfg.module(module_id)
    assert m is not None, module_id
    return m


def ok_command(cfg, command_id):
    c = cfg.command(command_id)
    assert c is not None, command_id
    return c


class ConfigTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-i01-")
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def load(self, text: str, **kwargs):
        return load_config(write_config(self.tmp, text), **kwargs)


class TestValidShapes(ConfigTestBase):
    """Mandated scenarios 1-4: valid single/multi-module/mixed/python configs."""

    def test_01_single_module_maven(self):
        r = self.load(SINGLE_MODULE)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(cfg.project_root, Path(self.tmp))
        self.assertEqual(cfg.project_id, "demo-single")
        self.assertEqual(len(cfg.modules), 1)
        m = ok_module(cfg, "core")
        self.assertEqual(m.module_path, Path(self.tmp))
        self.assertEqual(m.source_roots, (Path(self.tmp) / "src/main/java",))
        self.assertEqual(m.test_roots, (Path(self.tmp) / "src/test/java",))
        self.assertEqual(ok_command(cfg, "build").argv, ("mvn", "-B", "package"))
        self.assertEqual(ok_command(cfg, "build").working_dir, Path(self.tmp))
        self.assertEqual(cfg.governance.mode, "observe")

    def test_02_multi_module_maven(self):
        text = """\
schema_version: 1
project: {project_id: demo-multi, project_name: Demo Multi, root: ".."}
technology:
  java: {enabled: true, build_tool: maven}
modules:
  - module_id: parent
    module_path: "."
    kind: library
  - module_id: service-a
    module_path: "modules/service-a"
    source_roots: ["src/main/java"]
    test_roots: ["src/test/java"]
    mapper_roots: ["src/main/resources/mapper"]
    package_prefix: com.example.a
    owned_tables: [app_user]
    allowed_dependencies: [parent]
  - module_id: service-b
    module_path: "modules/service-b"
    source_roots: ["src/main/java"]
    owned_tables: [app_order]
    allowed_dependencies: [parent, service-a]
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  applicable_profiles: [java-spring]
"""
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(len(cfg.modules), 3)
        b = ok_module(cfg, "service-b")
        self.assertEqual(b.module_path, Path(self.tmp) / "modules/service-b")
        self.assertEqual(b.source_roots,
                         (Path(self.tmp) / "modules/service-b/src/main/java",))
        self.assertEqual(b.allowed_dependencies, ("parent", "service-a"))
        self.assertEqual(ok_module(cfg, "service-a").mapper_roots,
                         (Path(self.tmp) / "modules/service-a/src/main/resources/mapper",))

    def test_03_java_vue_mixed(self):
        text = """\
schema_version: 1
project: {project_id: demo-mixed, project_name: Demo Mixed, root: ".."}
technology:
  java: {enabled: true, version: "17", build_tool: maven}
  frontend: {enabled: true, framework: vue, language: typescript, package_manager: npm}
  mybatis: {enabled: true}
modules:
  - module_id: backend
    module_path: "backend"
    kind: java
    source_roots: ["src/main/java"]
    mapper_roots: ["src/main/resources/mapper"]
    owned_tables: [app_user]
  - module_id: frontend
    module_path: "frontend"
    kind: frontend
    source_roots: ["src"]
    allowed_dependencies: [backend]
build:
  commands:
    - id: backend-build
      argv: ["mvn", "-B", "package"]
      working_dir: "backend"
    - id: frontend-build
      argv: ["npm", "run", "build"]
      working_dir: "frontend"
governance:
  applicable_profiles: [java-spring, vue-typescript]
"""
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(ok_command(cfg, "frontend-build").working_dir,
                         Path(self.tmp) / "frontend")
        self.assertEqual(ok_command(cfg, "backend-build").working_dir,
                         Path(self.tmp) / "backend")
        self.assertEqual(cfg.governance.applicable_profiles,
                         ("java-spring", "vue-typescript"))
        self.assertTrue(cfg.technology["mybatis"]["enabled"])
        # mybatis defaults materialized
        self.assertEqual(cfg.technology["mybatis"]["mapper_discovery"], "explicit")

    def test_04_python_project(self):
        text = """\
schema_version: 1
project: {project_id: demo-py, project_name: Demo Python, root: ".."}
technology:
  python: {enabled: true, version: "3.12", build_tool: uv}
modules:
  - module_id: app
    module_path: "."
    kind: python
    source_roots: ["src"]
    test_roots: ["tests"]
build:
  commands:
    - id: test
      argv: ["python", "-m", "pytest", "-q"]
      working_dir: "."
governance:
  mode: review
"""
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(cfg.modules[0].kind, "python")
        self.assertEqual(ok_command(cfg, "test").argv, ("python", "-m", "pytest", "-q"))
        self.assertEqual(cfg.governance.mode, "review")


class TestLoadFailures(ConfigTestBase):
    """Mandated scenarios 5-6 plus parse-safety extras."""

    def test_05_missing_config(self):
        r = load_config(Path(self.tmp) / "nope.yaml")
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertEqual(codes(r), {Code.CONFIG_NOT_FOUND})
        self.assertEqual(categories(r), {Category.ENVIRONMENT})

    def test_06_yaml_parse_error(self):
        r = self.load("project: [unclosed\n  bad: : :\n")
        self.assertFalse(r.ok)
        self.assertIn(Code.YAML_PARSE_ERROR, codes(r))
        self.assertEqual(categories(r), {Category.STRUCTURE})

    def test_empty_file_is_not_a_mapping(self):
        r = self.load("")
        self.assertIn(Code.NOT_A_MAPPING, codes(r))

    def test_yaml_python_tag_rejected_and_not_executed(self):
        marker = Path(self.tmp) / "pwned"
        text = (
            "schema_version: 1\n"
            "project:\n"
            f"  evil: !!python/object/apply:os.system ['touch {marker}']\n"
        )
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn(Code.YAML_PARSE_ERROR, codes(r))
        self.assertFalse(marker.exists(), "safe_load must never execute config content")

    def test_load_config_or_raise(self):
        with self.assertRaises(ConfigValidationError) as ctx:
            load_config_or_raise(write_config(self.tmp, "schema_version: 99\n"))
        self.assertTrue(ctx.exception.issues)
        cfg = load_config_or_raise(write_config(self.tmp, SINGLE_MODULE))
        self.assertEqual(cfg.project_id, "demo-single")


class TestSemanticRules(ConfigTestBase):
    """Mandated scenarios 7-9, 12 plus reference/uniqueness extras."""

    def _two_modules(self, extra_a: str = "", extra_b: str = "") -> str:
        return (
            "schema_version: 1\n"
            "project: {project_id: demo-sem, project_name: Demo Sem}\n"
            "modules:\n"
            "  - module_id: alpha\n"
            '    module_path: "alpha"\n'
            f"{extra_a}"
            "  - module_id: beta\n"
            '    module_path: "beta"\n'
            f"{extra_b}"
        )

    def test_07_duplicate_module_id(self):
        text = self._two_modules().replace("module_id: beta", "module_id: alpha")
        r = self.load(text)
        self.assertIn(Code.DUPLICATE_MODULE_ID, codes(r))
        self.assertFalse(r.ok)

    def test_08_unknown_dependency(self):
        r = self.load(self._two_modules(extra_a="    allowed_dependencies: [ghost]\n"))
        self.assertIn(Code.UNKNOWN_DEPENDENCY, codes(r))

    def test_09_self_dependency(self):
        r = self.load(self._two_modules(extra_a="    allowed_dependencies: [alpha]\n"))
        self.assertIn(Code.SELF_DEPENDENCY, codes(r))

    def test_12_duplicate_owned_tables_across_modules(self):
        r = self.load(self._two_modules(
            extra_a="    owned_tables: [app_user]\n",
            extra_b="    owned_tables: [app_user]\n"))
        self.assertIn(Code.DUPLICATE_TABLE_OWNER, codes(r))

    def test_duplicate_owned_tables_within_module(self):
        r = self.load(self._two_modules(
            extra_a="    owned_tables: [app_user, app_user]\n"))
        self.assertIn(Code.DUPLICATE_TABLE_OWNER, codes(r))

    def test_duplicate_command_id(self):
        text = SINGLE_MODULE.replace(
            "    - id: test\n      argv: [\"mvn\", \"-B\", \"test\"]\n",
            "    - id: build\n      argv: [\"mvn\", \"-B\", \"test\"]\n")
        r = self.load(text)
        self.assertIn(Code.DUPLICATE_COMMAND_ID, codes(r))

    def test_duplicate_profile(self):
        text = SINGLE_MODULE.replace("[java-spring]", "[java-spring, java-spring]")
        r = self.load(text)
        self.assertIn(Code.DUPLICATE_PROFILE, codes(r))

    def test_project_id_pattern(self):
        r = self.load(SINGLE_MODULE.replace("demo-single", "Bad ID!"))
        self.assertIn(Code.PATTERN_MISMATCH, codes(r))

    def test_missing_required_fields(self):
        r = self.load("schema_version: 1\nproject: {project_name: X}\nmodules: []\n")
        self.assertIn(Code.REQUIRED_FIELD_MISSING, codes(r))  # project_id
        self.assertIn(Code.MIN_ITEMS, codes(r))               # modules empty

    def test_schema_version_enum(self):
        r = self.load(SINGLE_MODULE.replace("schema_version: 1", "schema_version: 2"))
        self.assertIn(Code.INVALID_ENUM, codes(r))
        r2 = self.load(SINGLE_MODULE.replace("schema_version: 1\n", ""))
        self.assertIn(Code.REQUIRED_FIELD_MISSING, codes(r2))


class TestPathSemantics(ConfigTestBase):
    """Mandated scenarios 10-11 plus containment extras."""

    def test_10_project_root_resolution_and_cwd_independence(self):
        # Default root ".." resolves against the config file's directory.
        path = write_config(self.tmp, SINGLE_MODULE)
        other = tempfile.TemporaryDirectory(prefix="aegis-i01-cwd-")
        self.addCleanup(other.cleanup)
        old_cwd = os.getcwd()
        try:
            os.chdir(other.name)  # hostile cwd must not influence resolution
            r = load_config(path)
        finally:
            os.chdir(old_cwd)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(ok_config(r).project_root, Path(self.tmp))

        # Custom root relative to config dir.
        text = SINGLE_MODULE.replace('root: ".."', 'root: "../workspace"')
        r2 = self.load(text)
        self.assertTrue(r2.ok, r2.issues)
        self.assertEqual(ok_config(r2).project_root, Path(self.tmp) / "workspace")

        # Config nested deeper: root "../.." climbs two levels.
        p3 = write_config(self.tmp, SINGLE_MODULE.replace('root: ".."', 'root: "../.."'),
                          rel="nested/.aegis/aegis-project.yaml")
        r3 = load_config(p3)
        self.assertTrue(r3.ok, r3.issues)
        self.assertEqual(ok_config(r3).project_root, Path(self.tmp))

    def test_11_module_path_escape(self):
        r = self.load(SINGLE_MODULE.replace('module_path: "."', 'module_path: "../outside"'))
        self.assertFalse(r.ok)
        self.assertIn(Code.MODULE_ESCAPE, codes(r))
        self.assertEqual(categories(r), {Category.PATH})
        # Normalized traversal that lexically escapes is also caught.
        r2 = self.load(SINGLE_MODULE.replace(
            'module_path: "."', 'module_path: "a/../../outside"'))
        self.assertIn(Code.MODULE_ESCAPE, codes(r2))

    def test_source_root_escape(self):
        r = self.load(SINGLE_MODULE.replace(
            'source_roots: ["src/main/java"]', 'source_roots: ["../../etc"]'))
        self.assertIn(Code.ROOT_ESCAPE, codes(r))

    def test_working_dir_escape(self):
        r = self.load(SINGLE_MODULE.replace('working_dir: "."', 'working_dir: "../.."'))
        self.assertIn(Code.WORKING_DIR_ESCAPE, codes(r))

    def test_absolute_paths_rejected(self):
        r = self.load(SINGLE_MODULE.replace('module_path: "."', 'module_path: "/etc"'))
        self.assertIn(Code.ABSOLUTE_PATH_NOT_ALLOWED, codes(r))
        r2 = self.load(SINGLE_MODULE.replace('root: ".."', 'root: "~/elsewhere"'))
        self.assertIn(Code.ABSOLUTE_PATH_NOT_ALLOWED, codes(r2))

    def test_15_governance_paths_and_modes(self):
        # Defaults resolve under project root; P1 creates no baseline file.
        r = self.load(SINGLE_MODULE)
        self.assertTrue(r.ok, r.issues)
        g = ok_config(r).governance
        self.assertEqual(g.baseline_path,
                         Path(self.tmp) / ".aegis/assessments/architecture/baseline.yaml")
        self.assertEqual(g.exceptions_path,
                         Path(self.tmp) / ".aegis/assessments/architecture/exceptions.yaml")
        self.assertFalse(g.baseline_path.exists(), "P1 must not create a baseline")
        # Custom paths.
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  mode: enforce\n  baseline_path: state/base.yaml\n"
            "  exceptions_path: state/exc.yaml")
        r2 = self.load(text)
        self.assertTrue(r2.ok, r2.issues)
        self.assertEqual(ok_config(r2).governance.baseline_path, Path(self.tmp) / "state/base.yaml")
        self.assertEqual(ok_config(r2).governance.mode, "enforce")
        # Escaping governance path rejected.
        r3 = self.load(SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  mode: observe\n  baseline_path: ../outside.yaml"))
        self.assertIn(Code.GOVERNANCE_PATH_ESCAPE, codes(r3))
        # Invalid mode rejected; all three valid modes accepted.
        for mode in ("observe", "review", "enforce"):
            rm = self.load(SINGLE_MODULE.replace("mode: observe", f"mode: {mode}"))
            self.assertTrue(rm.ok, rm.issues)
            self.assertEqual(ok_config(rm).governance.mode, mode)
        rbad = self.load(SINGLE_MODULE.replace("mode: observe", "mode: yolo"))
        self.assertIn(Code.INVALID_ENUM, codes(rbad))


class TestSchemaPolicy(ConfigTestBase):
    """Mandated scenarios 13-14 plus defaults and secret policy."""

    def test_13_unknown_fields_rejected(self):
        text = SINGLE_MODULE + "bogus_top: 1\n"
        r = self.load(text)
        self.assertIn(Code.UNKNOWN_FIELD, codes(r))
        nested = SINGLE_MODULE.replace("project_name: Demo Single Module",
                                     "project_name: Demo Single Module\n  bogus_nested: 2")
        r2 = self.load(nested)
        self.assertIn(Code.UNKNOWN_FIELD, codes(r2))
        fields = {i.field for i in r2.issues if i.code == Code.UNKNOWN_FIELD}
        self.assertIn("project.bogus_nested", fields)

    def test_14_argv_structure(self):
        base = SINGLE_MODULE
        r = self.load(base.replace('argv: ["mvn", "-B", "package"]', 'argv: []'))
        self.assertIn(Code.MIN_ITEMS, codes(r))
        r2 = self.load(base.replace('argv: ["mvn", "-B", "package"]', 'argv: "mvn package"'))
        self.assertIn(Code.TYPE_MISMATCH, codes(r2))
        r3 = self.load(base.replace('argv: ["mvn", "-B", "package"]', 'argv: ["mvn", 123]'))
        self.assertIn(Code.TYPE_MISMATCH, codes(r3))
        r4 = self.load(base.replace('argv: ["mvn", "-B", "package"]', 'argv: ["mvn", "   "]'))
        self.assertIn(Code.INVALID_ARGV, codes(r4))
        # Arguments containing spaces stay single argv items (no shell splitting).
        r5 = self.load(base.replace('argv: ["mvn", "-B", "package"]',
                                    'argv: ["mvn", "-Dtest=Some Test", "package"]'))
        self.assertTrue(r5.ok, r5.issues)
        self.assertEqual(ok_command(ok_config(r5), "build").argv[1], "-Dtest=Some Test")

    def test_secret_key_rejected(self):
        text = SINGLE_MODULE.replace("project_name: Demo Single Module",
                                     "project_name: Demo Single Module\n  db_password: hunter2")
        r = self.load(text)
        self.assertIn(Code.SECRET_IN_CONFIG, codes(r))
        self.assertFalse(r.ok)

    def test_secret_value_rejected(self):
        text = SINGLE_MODULE.replace(
            "project_name: Demo Single Module",
            'project_name: "postgres://admin:***@db.internal/prod"')
        r = self.load(text)
        self.assertIn(Code.SECRET_IN_CONFIG, codes(r))
        pem = SINGLE_MODULE.replace(
            "project_name: Demo Single Module",
            'project_name: "-----BEGIN RSA PRIVATE KEY-----\\nMIIE..."')
        r2 = self.load(pem)
        self.assertIn(Code.SECRET_IN_CONFIG, codes(r2))

    def test_defaults_materialized(self):
        text = """\
schema_version: 1
project: {project_id: demo-def, project_name: Demo Defaults}
modules:
  - module_id: core
    module_path: "."
"""
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(cfg.project_root, Path(self.tmp))  # root default ".."
        self.assertEqual(cfg.governance.mode, "observe")
        self.assertEqual(cfg.governance.applicable_profiles, ())
        cs = cfg.governance.checker_settings
        self.assertEqual(cs["gate"]["zero_files_policy"], "BLOCKED")
        self.assertEqual(cs["gate"]["skipped_policy"], "BLOCKED")
        self.assertTrue(cs["arch"]["enabled"])
        self.assertEqual(cs["arch"]["timeout_seconds"], 60)
        self.assertEqual(cfg.modules[0].kind, "java")
        self.assertEqual(cfg.modules[0].source_roots, ())
        self.assertEqual(cfg.technology, {})

    def test_technology_enabled_default_false(self):
        text = SINGLE_MODULE.replace(
            "java: {enabled: true, version: \"17\", build_tool: maven}", "java: {}")
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        self.assertFalse(ok_config(r).technology["java"]["enabled"])

    def test_result_serializable(self):
        r = self.load(SINGLE_MODULE)
        json.dumps(r.to_dict())  # must not raise
        bad = self.load("schema_version: 99\n")
        d = json.loads(json.dumps(bad.to_dict()))
        self.assertFalse(d["ok"])
        self.assertIsNone(d["config"])


class TestEnvironment(ConfigTestBase):
    """Environment-missing category is distinct from structure/path errors."""

    def test_environment_checks_optional_and_distinct(self):
        # Without check_environment, missing dirs are NOT probed (lexical only).
        r = self.load(SINGLE_MODULE)
        self.assertTrue(r.ok, r.issues)
        # With check_environment and a missing module dir -> ENVIRONMENT issue,
        # config still built, ok stays False (never disguised as PASS).
        text = SINGLE_MODULE.replace('module_path: "."', 'module_path: "missing-mod"')
        r2 = self.load(text, check_environment=True)
        self.assertFalse(r2.ok)
        self.assertIsNotNone(r2.config)
        self.assertEqual(codes(r2), {Code.MODULE_PATH_MISSING})
        self.assertEqual(categories(r2), {Category.ENVIRONMENT})
        # Create the dir -> clean.
        (Path(self.tmp) / "missing-mod").mkdir()
        r3 = self.load(text, check_environment=True)
        self.assertTrue(r3.ok, r3.issues)

    def test_project_root_missing(self):
        text = SINGLE_MODULE.replace('root: ".."', 'root: "../does-not-exist"')
        r = self.load(text, check_environment=True)
        self.assertIn(Code.PROJECT_ROOT_MISSING, codes(r))
        self.assertEqual(categories(r), {Category.ENVIRONMENT})

    def test_profile_existence_against_core(self):
        # java-spring ships with the core; a bogus profile is ENVIRONMENT-missing.
        (Path(self.tmp)).mkdir(exist_ok=True)
        r = self.load(SINGLE_MODULE, check_environment=True)
        self.assertTrue(r.ok, r.issues)
        text = SINGLE_MODULE.replace("[java-spring]", "[no-such-profile]")
        r2 = self.load(text, check_environment=True)
        self.assertIn(Code.PROFILE_MISSING, codes(r2))

    def test_yaml_dependency_missing_is_environment(self):
        saved = loader_mod.yaml
        try:
            loader_mod.yaml = None
            r = self.load(SINGLE_MODULE)
        finally:
            loader_mod.yaml = saved
        self.assertFalse(r.ok)
        self.assertEqual(codes(r), {Code.YAML_DEPENDENCY_MISSING})
        self.assertEqual(categories(r), {Category.ENVIRONMENT})


class TestCoreSafety(unittest.TestCase):
    """Static acceptance: core never uses cwd, never executes code, safe YAML only."""

    def test_no_cwd_no_exec_safe_yaml_only(self):
        core_dir = Path(loader_mod.__file__).resolve().parent
        forbidden_calls = {"eval", "exec", "compile", "os.system", "os.getcwd",
                           "os.popen", "os.execv", "os.execve", "os.spawnl",
                           "yaml.load", "yaml.full_load", "yaml.unsafe_load"}
        forbidden_imports = {"subprocess", "pty", "ctypes", "multiprocessing"}
        checked = 0
        for py in sorted(core_dir.glob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], forbidden_imports,
                                         f"{py.name} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0],
                                     forbidden_imports, f"{py.name} imports {node.module}")
                elif isinstance(node, ast.Call):
                    name = ast.unparse(node.func)
                    self.assertNotIn(name, forbidden_calls,
                                     f"{py.name} calls forbidden {name}")
            checked += 1
        self.assertGreaterEqual(checked, 4)
        # safe_load must be the actual parse entry point.
        self.assertIn("yaml.safe_load",
                      (core_dir / "loader.py").read_text(encoding="utf-8"))
        self.assertIn("yaml.safe_load",
                      (core_dir / "validator.py").read_text(encoding="utf-8"))

    def test_schema_and_validator_agree_on_modes(self):
        schema = validator_mod.load_schema()
        mode_spec = schema["fields"]["governance"]["fields"]["mode"]
        self.assertEqual(mode_spec["enum"], ["observe", "review", "enforce"])
        self.assertEqual(schema["unknown_fields_policy"], "reject")
        self.assertEqual(schema["fields"]["schema_version"]["enum"], [1])


class TestDuplicateKeyDetection(ConfigTestBase):
    """F-26: duplicate mapping keys rejected at any depth; alias/merge semantics."""

    _MODULES_BLOCK = (
        "modules:\n"
        '  - module_id: core\n'
        '    module_path: "."\n'
        "    kind: java\n"
        '    source_roots: ["src/main/java"]\n'
        '    test_roots: ["src/test/java"]\n'
        "    package_prefix: com.example.core\n"
        "    owned_tables: [app_user, app_order]\n"
        "    allowed_dependencies: []\n"
    )

    def _dup_issue(self, r):
        dups = [i for i in r.issues if i.code == Code.DUPLICATE_YAML_KEY]
        self.assertEqual(len(dups), 1, r.issues)
        return dups[0]

    def test_duplicate_project_id_rejected(self):
        text = SINGLE_MODULE.replace(
            "  project_id: demo-single\n",
            "  project_id: demo-single\n  project_id: demo-other\n")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertEqual(categories(r), {Category.STRUCTURE})
        issue = self._dup_issue(r)
        self.assertIn("'project_id'", issue.message)
        self.assertEqual(issue.message.count("line "), 2)  # both locations given

    def test_duplicate_governance_mode_rejected(self):
        text = SINGLE_MODULE.replace(
            "  mode: observe\n", "  mode: observe\n  mode: enforce\n")
        r = self.load(text)
        self.assertFalse(r.ok)
        issue = self._dup_issue(r)
        self.assertIn("'mode'", issue.message)

    def test_nested_duplicate_field_rejected(self):
        text = SINGLE_MODULE.replace(
            'technology:\n  java: {enabled: true, version: "17", build_tool: maven}\n',
            "technology:\n  java:\n    enabled: true\n"
            '    version: "17"\n    build_tool: maven\n    enabled: false\n')
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'enabled'", self._dup_issue(r).message)

    def test_same_field_name_different_mappings_ok(self):
        # Same field name AND same value in sibling mappings must not be
        # flagged (per-mapping detection, not a global key set).
        new_block = (
            "modules:\n"
            '  - module_id: alpha\n    module_path: "alpha"\n    kind: java\n'
            '    source_roots: ["src/main/java"]\n'
            '  - module_id: beta\n    module_path: "beta"\n    kind: java\n'
            '    source_roots: ["src/main/java"]\n'
        )
        text = SINGLE_MODULE.replace(self._MODULES_BLOCK, new_block)
        self.assertIn("alpha", text)
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(len(ok_config(r).modules), 2)
        # 'enabled' under two different technology entries is also legal.
        text2 = SINGLE_MODULE.replace(
            'technology:\n  java: {enabled: true, version: "17", build_tool: maven}\n',
            'technology:\n  java: {enabled: true, version: "17", build_tool: maven}\n'
            "  python: {enabled: false}\n")
        r2 = self.load(text2)
        self.assertTrue(r2.ok, r2.issues)

    def test_alias_scalar_value_ok(self):
        text = SINGLE_MODULE.replace(
            'project:\n  project_id: demo-single\n  project_name: Demo Single Module\n  root: ".."\n',
            'project:\n  project_id: &pid demo-alias\n  project_name: *pid\n  root: ".."\n')
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(ok_config(r).project_name, "demo-alias")

    def test_duplicate_key_via_alias_rejected(self):
        text = SINGLE_MODULE.replace(
            'project:\n  project_id: demo-single\n  project_name: Demo Single Module\n  root: ".."\n',
            'project:\n  &k project_id: demo-x\n  *k : other\n'
            '  project_name: Demo\n  root: ".."\n')
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'project_id'", self._dup_issue(r).message)

    def test_merge_key_override_ok(self):
        new_block = (
            "modules:\n"
            "  - &base\n"
            "    module_id: alpha\n"
            '    module_path: "alpha"\n'
            "    kind: java\n"
            "  - <<: *base\n"
            "    module_id: beta\n"
            '    module_path: "beta"\n'
        )
        text = SINGLE_MODULE.replace(self._MODULES_BLOCK, new_block)
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(ok_module(cfg, "beta").kind, "java")  # merged default

    def test_merge_multiple_sources_earlier_wins(self):
        new_block = (
            "modules:\n"
            '  - &m1 {module_id: alpha, module_path: "alpha", kind: java}\n'
            '  - &m2 {module_id: beta, module_path: "beta", kind: frontend}\n'
            "  - <<: [*m1, *m2]\n"
            "    module_id: gamma\n"
            '    module_path: "gamma"\n'
        )
        text = SINGLE_MODULE.replace(self._MODULES_BLOCK, new_block)
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(ok_module(ok_config(r), "gamma").kind, "java")

    def test_duplicate_explicit_key_with_merge_rejected(self):
        new_block = (
            "modules:\n"
            '  - &m1 {module_id: alpha, module_path: "alpha", kind: java}\n'
            "  - <<: *m1\n"
            "    module_id: beta\n"
            "    module_id: gamma\n"
            '    module_path: "beta"\n'
        )
        text = SINGLE_MODULE.replace(self._MODULES_BLOCK, new_block)
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'module_id'", self._dup_issue(r).message)

    def test_duplicate_inside_merge_source_rejected(self):
        new_block = (
            "modules:\n"
            "  - &m1\n"
            "    module_id: alpha\n"
            "    module_id: alpha2\n"
            '    module_path: "alpha"\n'
            "  - <<: *m1\n"
            "    module_id: beta\n"
            '    module_path: "beta"\n'
        )
        text = SINGLE_MODULE.replace(self._MODULES_BLOCK, new_block)
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'module_id'", self._dup_issue(r).message)

    def test_duplicate_inside_inline_flow_merge_source_rejected(self):
        # flatten_mapping splices anonymous inline sources into the parent
        # without constructing them standalone — the pre-pass must walk them.
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  <<: {mode: observe, mode: enforce}")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'mode'", self._dup_issue(r).message)

    def test_duplicate_inside_inline_block_merge_source_rejected(self):
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  <<:\n    mode: observe\n    mode: enforce")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'mode'", self._dup_issue(r).message)

    def test_duplicate_inside_inline_merge_sequence_rejected(self):
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  <<: [{mode: observe}, {mode: review, mode: enforce}]")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIn("'mode'", self._dup_issue(r).message)

    def test_inline_merge_override_without_duplicates_ok(self):
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  <<: {mode: enforce}\n  mode: observe")
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(ok_config(r).governance.mode, "observe")

    def test_python_tag_still_rejected_and_not_executed(self):
        marker = Path(self.tmp) / "pwned-p11"
        text = SINGLE_MODULE + (
            "evil: !!python/object/apply:os.system ['touch " + str(marker) + "']\n")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.YAML_PARSE_ERROR, codes(r))
        self.assertFalse(marker.exists(), "safe constructors must not execute tags")

    def test_template_still_loads(self):
        template = (_AEGIS_DIR.parent / "templates" / "project"
                    / "aegis-project.yaml.template")
        self.assertTrue(template.is_file())
        r = self.load(template.read_text(encoding="utf-8"))
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(len(ok_config(r).modules), 2)

    def test_duplicate_keys_accumulate_single_issue_and_fail_closed(self):
        # Two duplicates in different mappings: first detected rejects the
        # document (fail-closed), no partial config is ever returned.
        text = SINGLE_MODULE.replace(
            "  project_id: demo-single\n",
            "  project_id: demo-single\n  project_id: demo-other\n")
        text = text.replace("  mode: observe\n", "  mode: observe\n  mode: review\n")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.DUPLICATE_YAML_KEY, codes(r))


class TestEncodingAndReadErrors(ConfigTestBase):
    """F-27: invalid UTF-8, BOM, empty, missing and unreadable files."""

    def test_invalid_utf8_bytes_structured(self):
        p = write_config(self.tmp, SINGLE_MODULE)
        p.write_bytes(b"schema_version: 1\nproject:\n  project_name: \xff\xfe\n")
        r = load_config(p)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertEqual(codes(r), {Code.CONFIG_ENCODING_ERROR})
        self.assertEqual(categories(r), {Category.STRUCTURE})
        msg = r.issues[0].message
        self.assertIn("UTF-8", msg)
        self.assertNotIn("UnicodeDecodeError", msg)  # no raw exception leak
        self.assertNotIn("Traceback", msg)

    def test_encoding_error_never_escapes(self):
        p = write_config(self.tmp, SINGLE_MODULE)
        p.write_bytes(b"\xff\xfe\xfa")
        r = load_config(p)  # must RETURN, not raise
        self.assertFalse(r.ok)
        with self.assertRaises(ConfigValidationError) as ctx:
            load_config_or_raise(p)
        self.assertEqual(ctx.exception.issues[0].code, Code.CONFIG_ENCODING_ERROR)

    def test_empty_file_not_a_mapping(self):
        r = self.load("")
        self.assertFalse(r.ok)
        self.assertEqual(codes(r), {Code.NOT_A_MAPPING})
        self.assertEqual(categories(r), {Category.STRUCTURE})

    def test_normal_utf8_chinese_ok(self):
        text = SINGLE_MODULE.replace("Demo Single Module", "示例项目")
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(ok_config(r).project_name, "示例项目")

    def test_utf8_bom_tolerated(self):
        p = write_config(self.tmp, SINGLE_MODULE)
        p.write_bytes(b"\xef\xbb\xbf" + SINGLE_MODULE.encode("utf-8"))
        r = load_config(p)
        self.assertTrue(r.ok, r.issues)
        self.assertEqual(ok_config(r).project_id, "demo-single")

    def test_missing_file_environment(self):
        r = load_config(Path(self.tmp) / "does-not-exist.yaml")
        self.assertFalse(r.ok)
        self.assertEqual(codes(r), {Code.CONFIG_NOT_FOUND})
        self.assertEqual(categories(r), {Category.ENVIRONMENT})

    @unittest.skipIf(os.geteuid() == 0, "root bypasses file permissions")
    def test_unreadable_file_environment(self):
        p = write_config(self.tmp, SINGLE_MODULE)
        p.chmod(0o000)
        try:
            r = load_config(p)
        finally:
            p.chmod(0o600)
        self.assertFalse(r.ok)
        self.assertEqual(codes(r), {Code.CONFIG_READ_ERROR})
        self.assertEqual(categories(r), {Category.ENVIRONMENT})


class TestDeepImmutability(ConfigTestBase):
    """F-28: recursive freezing, input isolation, JSON serialization."""

    def test_top_level_mapping_mutation_fails(self):
        cfg = ok_config(self.load(SINGLE_MODULE))
        # Any-typed views: the mutations below are deliberately illegal at
        # runtime (that is what the test proves); casts keep Pyright honest.
        tech: Any = cfg.technology
        settings: Any = cfg.governance.checker_settings
        with self.assertRaises(TypeError):
            tech["java"] = {}
        with self.assertRaises(TypeError):
            settings["gate"] = {}

    def test_deep_mapping_mutation_fails(self):
        cfg = ok_config(self.load(SINGLE_MODULE))
        tech: Any = cfg.technology
        settings: Any = cfg.governance.checker_settings
        with self.assertRaises(TypeError):
            tech["java"]["enabled"] = False
        with self.assertRaises(TypeError):
            settings["gate"]["zero_files_policy"] = "PASS"

    def test_nested_list_mutation_fails(self):
        cfg = ok_config(self.load(SINGLE_MODULE))
        m = ok_module(cfg, "core")
        self.assertIsInstance(m.owned_tables, tuple)
        tables: Any = m.owned_tables
        with self.assertRaises(AttributeError):
            tables.append("intruder")
        with self.assertRaises(TypeError):
            tables[0] = "intruder"
        c = ok_command(cfg, "build")
        self.assertIsInstance(c.argv, tuple)
        argv: Any = c.argv
        with self.assertRaises(AttributeError):
            argv.append("intruder")
        # A list handed in directly is frozen too.
        m2 = models_mod.Module(module_id="m2", module_path=Path(self.tmp),
                               source_roots=cast(Any, ["src"]))
        self.assertIsInstance(m2.source_roots, tuple)

    def test_original_input_mutation_isolated(self):
        raw: dict = {"gate": {"zero_files_policy": "BLOCKED", "skipped_policy": "BLOCKED"}}
        g = models_mod.Governance(checker_settings=raw)
        raw["gate"]["zero_files_policy"] = "PASS"
        raw["extra"] = 1
        self.assertEqual(g.checker_settings["gate"]["zero_files_policy"], "BLOCKED")
        self.assertNotIn("extra", g.checker_settings)
        # deep_freeze copies at every level.
        d: dict = {"a": {"b": [1, 2]}}
        f = models_mod.deep_freeze(d)
        d["a"]["b"].append(3)
        d["a"]["c"] = 9
        self.assertEqual(f["a"]["b"], (1, 2))
        self.assertNotIn("c", f["a"])

    def test_model_json_serializable(self):
        r = self.load(SINGLE_MODULE)
        cfg = ok_config(r)
        d = json.loads(json.dumps(cfg.to_dict()))
        self.assertEqual(d["project_id"], "demo-single")
        self.assertEqual(d["governance"]["checker_settings"]["gate"]
                         ["zero_files_policy"], "BLOCKED")
        self.assertEqual(d["modules"][0]["owned_tables"], ["app_user", "app_order"])
        # Existing interfaces stay serializable.
        json.dumps(r.to_dict())
        json.dumps(cfg.summary())
        json.dumps(cfg.governance.to_dict())

    def test_serialization_deterministic(self):
        cfg = ok_config(self.load(SINGLE_MODULE))
        s1 = json.dumps(cfg.to_dict(), sort_keys=True)
        s2 = json.dumps(cfg.to_dict(), sort_keys=True)
        self.assertEqual(s1, s2)
        self.assertEqual(json.dumps(cfg.to_dict()), json.dumps(cfg.to_dict()))
        cfg2 = ok_config(self.load(SINGLE_MODULE))
        self.assertEqual(json.dumps(cfg2.to_dict(), sort_keys=True), s1)

    def test_frozen_dataclass_preserved(self):
        cfg = ok_config(self.load(SINGLE_MODULE))
        # Deliberately illegal rebindings (Any views) — frozen must raise.
        cfg_any: Any = cfg
        m_any: Any = ok_module(cfg, "core")
        c_any: Any = ok_command(cfg, "build")
        g_any: Any = cfg.governance
        with self.assertRaises(dataclasses.FrozenInstanceError):
            cfg_any.project_id = "other"
        with self.assertRaises(dataclasses.FrozenInstanceError):
            m_any.module_id = "other"
        with self.assertRaises(dataclasses.FrozenInstanceError):
            c_any.id = "other"
        with self.assertRaises(dataclasses.FrozenInstanceError):
            g_any.mode = "enforce"

    def test_deep_freeze_and_thaw_roundtrip(self):
        original = {"l": [{"x": 1}], "t": (1, 2), "s": "keep"}
        frozen = models_mod.deep_freeze(original)
        self.assertIsInstance(frozen, MappingProxyType)
        self.assertIsInstance(frozen["l"], tuple)
        self.assertIsInstance(frozen["l"][0], MappingProxyType)
        self.assertEqual(models_mod.thaw(frozen),
                         {"l": [{"x": 1}], "t": [1, 2], "s": "keep"})
        self.assertEqual(frozen["s"], "keep")


class TestRecursiveAliasProtection(ConfigTestBase):
    """P1.1.1: cyclic YAML aliases must be rejected as structured STRUCTURE
    issues (RECURSIVE_YAML_ALIAS) — never a leaking RecursionError. Legal
    shared aliases and standard merge semantics must stay valid."""

    def test_self_merge_cycle_rejected(self):
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance: &g\n  <<: *g\n  mode: observe")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.RECURSIVE_YAML_ALIAS, codes(r))
        self.assertEqual(categories(r), {Category.STRUCTURE})

    def test_mapping_self_reference_rejected(self):
        text = SINGLE_MODULE.replace(
            "  project_name: Demo Single Module",
            "  project_name: Demo Single Module\n  self_ref: &p\n    inner: *p")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.RECURSIVE_YAML_ALIAS, codes(r))
        self.assertEqual(categories(r), {Category.STRUCTURE})

    def test_sequence_self_reference_rejected(self):
        text = SINGLE_MODULE.replace(
            "modules:\n  - module_id: core",
            "modules: &m\n  - *m\n  - module_id: core")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.RECURSIVE_YAML_ALIAS, codes(r))
        self.assertEqual(categories(r), {Category.STRUCTURE})

    def test_nested_cyclic_alias_rejected(self):
        r = self.load(SINGLE_MODULE + "cycle: &c\n  inner:\n    back: *c\n")
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.RECURSIVE_YAML_ALIAS, codes(r))
        self.assertEqual(categories(r), {Category.STRUCTURE})

    def test_cyclic_merge_sequence_rejected(self):
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance: &g\n  <<: [*g]\n  mode: observe")
        r = self.load(text)
        self.assertFalse(r.ok)
        self.assertIsNone(r.config)
        self.assertIn(Code.RECURSIVE_YAML_ALIAS, codes(r))

    def test_shared_non_cyclic_alias_still_valid(self):
        # The SAME anchored sequence node is referenced by two modules
        # (diamond sharing, not a cycle) — must stay valid.
        text = SINGLE_MODULE.replace(
            '    source_roots: ["src/main/java"]',
            '    source_roots: &src ["src/main/java"]')
        text = text.replace(
            "build:\n",
            "  - module_id: api\n"
            '    module_path: "."\n'
            "    kind: java\n"
            "    source_roots: *src\n"
            '    test_roots: ["src/test/java"]\n'
            "    package_prefix: com.example.api\n"
            "    owned_tables: []\n"
            "    allowed_dependencies: []\n"
            "build:\n")
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(ok_module(cfg, "core").source_roots,
                         ok_module(cfg, "api").source_roots)

    def test_shared_merge_source_still_valid(self):
        # One anchored module mapping merged into a second module: the base
        # node is visited twice (sequence item + merge source) but is never
        # its own ancestor — legal shared merge, must stay valid.
        text = SINGLE_MODULE.replace(
            "modules:\n  - module_id: core",
            "modules:\n  - &base\n    module_id: core")
        text = text.replace(
            "build:\n",
            "  - <<: *base\n"
            "    module_id: api\n"
            "    package_prefix: com.example.api\n"
            "    owned_tables: []\n"
            "build:\n")
        r = self.load(text)
        self.assertTrue(r.ok, r.issues)
        cfg = ok_config(r)
        self.assertEqual(ok_module(cfg, "api").source_roots,
                         ok_module(cfg, "core").source_roots)

    def test_normal_merge_semantics_unchanged(self):
        # Explicit key legally overrides the merged default.
        text = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  <<: {mode: enforce}\n  mode: observe")
        cfg = ok_config(self.load(text))
        self.assertEqual(cfg.governance.mode, "observe")
        # Several merge sources: the earlier source wins.
        text2 = SINGLE_MODULE.replace(
            "governance:\n  mode: observe",
            "governance:\n  <<: [{mode: review}, {mode: enforce}]")
        cfg2 = ok_config(self.load(text2))
        self.assertEqual(cfg2.governance.mode, "review")

    def test_load_config_never_raises_on_cyclic_inputs(self):
        cyclic_texts = [
            SINGLE_MODULE.replace("governance:\n  mode: observe",
                                  "governance: &g\n  <<: *g\n  mode: observe"),
            SINGLE_MODULE.replace("  project_name: Demo Single Module",
                                  "  project_name: Demo Single Module\n"
                                  "  self_ref: &p\n    inner: *p"),
            SINGLE_MODULE.replace("modules:\n  - module_id: core",
                                  "modules: &m\n  - *m\n  - module_id: core"),
            SINGLE_MODULE + "cycle: &c\n  inner:\n    back: *c\n",
            SINGLE_MODULE.replace("governance:\n  mode: observe",
                                  "governance: &g\n  <<: [*g]\n  mode: observe"),
        ]
        for text in cyclic_texts:
            r = self.load(text)  # must return, never raise RecursionError
            self.assertFalse(r.ok)
            self.assertIsNone(r.config)
            self.assertIn(Code.RECURSIVE_YAML_ALIAS, codes(r))
            with self.assertRaises(ConfigValidationError):
                load_config_or_raise(write_config(self.tmp, text))

    def test_recursive_alias_fail_closed_with_line(self):
        r = self.load(SINGLE_MODULE + "cycle: &c\n  inner:\n    back: *c\n")
        self.assertEqual(len(r.issues), 1)
        issue = r.issues[0]
        self.assertEqual(issue.category, Category.STRUCTURE)
        self.assertEqual(issue.code, Code.RECURSIVE_YAML_ALIAS)
        self.assertIn("line", issue.message)


class PyYAML604MergeRegressionTests(ConfigTestBase):
    """Keep YAML merge precedence stable across PyYAML 6.0.3 and 6.0.4+."""

    _MODULES_BLOCK = (
        "modules:\\n"
        '  - module_id: core\\n'
        '    module_path: "."\\n'
        "    kind: java\\n"
        '    source_roots: ["src/main/java"]\\n'
        '    test_roots: ["src/test/java"]\\n'
        "    package_prefix: com.example.core\\n"
        "    owned_tables: [app_user, app_order]\\n"
        "    allowed_dependencies: []\\n"
    )

    def test_multicharacter_keys_first_source_wins(self):
        text = SINGLE_MODULE.replace(
            self._MODULES_BLOCK,
            "modules:\\n"
            '  - &m1 {module_id: alpha, module_path: "alpha", kind: java}\\n'
            '  - &m2 {module_id: beta, module_path: "beta", kind: frontend}\\n'
            "  - <<: [*m1, *m2]\\n"
            "    module_id: gamma\\n"
            '    module_path: "gamma"\\n')
        result = self.load(text)
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(ok_module(ok_config(result), "gamma").kind, "java")

    def test_repeated_alias_first_source_wins(self):
        text = SINGLE_MODULE.replace(
            "governance:\\n  mode: observe",
            "governance:\\n  <<: [{mode: review}, {mode: enforce}, {mode: review}]")
        result = self.load(text)
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(ok_config(result).governance.mode, "review")

    def test_explicit_key_overrides_merge_regardless_of_position(self):
        for fields in (
            "  <<: [{mode: enforce}]\\n  mode: review",
            "  mode: review\\n  <<: [{mode: enforce}]",
        ):
            with self.subTest(fields=fields):
                text = SINGLE_MODULE.replace(
                    "governance:\\n  mode: observe", "governance:\\n" + fields)
                result = self.load(text)
                self.assertTrue(result.ok, result.issues)
                self.assertEqual(ok_config(result).governance.mode, "review")

    def test_nested_merge_preserves_first_source(self):
        text = SINGLE_MODULE.replace(
            "governance:\\n  mode: observe",
            "governance:\\n"
            "  <<: [{mode: review}, {mode: enforce}]\\n"
            "  mode: observe")
        result = self.load(text)
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(ok_config(result).governance.mode, "observe")


if __name__ == "__main__":
    unittest.main(verbosity=2)
