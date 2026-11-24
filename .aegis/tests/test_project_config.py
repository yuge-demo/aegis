"""Independent tests for the AEGIS project configuration foundation (I-01).

All fixtures live in tempfile.TemporaryDirectory — no real business repository
is touched. Covers the 15 mandated scenarios plus security/boundary extras.

Run:
    python3 -m unittest discover -s .aegis/tests -t .aegis -v
    python3 .aegis/tests/test_project_config.py -v
"""

from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
