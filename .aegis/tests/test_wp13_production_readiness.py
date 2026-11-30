"""AEGIS v1.1.0 — WP-13 production-readiness tests (EQ-09: real execution).

Covers the card's P0 work packages with REAL subprocess checkers / the REAL
engine chain; no in-process shortcut stands in for the production path.

WP-01: asset-check.py dual-root artifact write fix — runtime-root routing,
       auto-create, read-only trusted core, legacy write failure -> BLOCKED
       (never a bare crash), single-root compatibility, baseline reads the
       runtime artifact.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
SCRIPTS = AEGIS / "scripts"
ASSET = SCRIPTS / "asset-check.py"

LEG_REL = ".aegis/assessments/architecture/p3a-scan.json"
ART_REL = ".aegis/assessments/architecture/phase3-asset-gate.json"

_CLEAN_ENV_KEYS = ("AEGIS_RUNTIME_ROOT", "AEGIS_SOURCE_ROOT")


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in _CLEAN_ENV_KEYS}
    env.update({k: str(v) for k, v in extra.items()})
    return env


class Project:
    """Minimal real Java + MyBatis fixture project (config + sources + sql)."""

    def __init__(self, pid="wp13"):
        self.root = Path(tempfile.mkdtemp(prefix=f"wp13_{pid}_"))
        self.pid = pid

    def write(self, rel, content):
        f = self.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
        return f

    def build(self, with_mapper_xml=False):
        self.write(".aegis/aegis-project.yaml", (
            "schema_version: 1\n"
            f"project:\n  project_id: \"{self.pid}\"\n  project_name: \"{self.pid}\"\n  root: \"..\"\n"
            "technology:\n  java: {enabled: true, build_tool: maven}\n"
            "modules:\n"
            "  - module_id: core\n    module_path: \"core\"\n    kind: java\n"
            "    source_roots: [\"src/main/java\"]\n"
            "    test_roots: [\"src/test/java\"]\n"
            "    mapper_roots: [\"src/main/resources/mapper\"]\n"
        ))
        self.write("core/src/main/java/com/demo/UserService.java",
                   "package com.demo;\npublic class UserService { public int f(){ return 1; } }\n")
        self.write("core/src/test/java/com/demo/UserServiceTest.java",
                   "package com.demo;\npublic class UserServiceTest { }\n")
        self.write("sql/schema.sql",
                   "CREATE TABLE IF NOT EXISTS app_core (id INT PRIMARY KEY);\n")
        if with_mapper_xml:
            self.write("core/src/main/resources/mapper/UserMapper.xml",
                       "<?xml version=\"1.0\"?><mapper namespace=\"UserMapper\">"
                       "<select id=\"x\">select 1</select></mapper>\n")
        return self

    @property
    def config(self):
        return self.root / ".aegis/aegis-project.yaml"

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


def _run_asset(project, env, cwd=None):
    r = subprocess.run([sys.executable, str(ASSET), "scan",
                        "--config", str(project.config), "--json"],
                       capture_output=True, text=True,
                       cwd=str(cwd or project.root), env=env, timeout=180)
    return r


class TestWP01AssetDualRoot(unittest.TestCase):
    def setUp(self):
        self.projects = []

    def tearDown(self):
        for p in self.projects:
            p.cleanup()

    def project(self, **kw):
        p = Project().build(**kw)
        self.projects.append(p)
        return p

    def test_01_runtime_root_receives_artifacts_core_untouched(self):
        p = self.project()
        runtime = p.root.parent / (p.root.name + "_runtime")
        r = _run_asset(p, clean_env(AEGIS_RUNTIME_ROOT=runtime))
        self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
        self.assertTrue((runtime / LEG_REL).is_file(), "legacy must land in runtime")
        self.assertTrue((runtime / ART_REL).is_file(), "canonical must land in runtime")
        # Trusted core is never written.
        self.assertFalse((p.root / LEG_REL).exists(), "legacy leaked into trusted core")
        self.assertFalse((p.root / ART_REL).exists(), "canonical leaked into trusted core")
        legacy = json.loads((runtime / LEG_REL).read_text())
        self.assertEqual(set(legacy), {"version", "checker", "execution_status",
                                       "reverse_index", "wildcard_consumers",
                                       "missing_fixtures", "seed_uniqueness_issues",
                                       "ddl_idempotency_issues", "ddl_ownership"})

    def test_02_runtime_root_auto_created(self):
        p = self.project()
        runtime = p.root.parent / (p.root.name + "_rt_autocreate") / "nested" / "deep"
        self.assertFalse(runtime.exists())
        r = _run_asset(p, clean_env(AEGIS_RUNTIME_ROOT=runtime))
        self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
        self.assertTrue((runtime / LEG_REL).is_file())

    def test_03_read_only_trusted_core_still_writes_runtime(self):
        p = self.project()
        runtime = p.root.parent / (p.root.name + "_rt_ro")
        arch_dir = p.root / ".aegis/assessments/architecture"
        arch_dir.mkdir(parents=True, exist_ok=True)
        mode = arch_dir.stat().st_mode
        try:
            os.chmod(arch_dir, 0o555)
            r = _run_asset(p, clean_env(AEGIS_RUNTIME_ROOT=runtime))
            self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
            self.assertTrue((runtime / LEG_REL).is_file())
            self.assertFalse((p.root / LEG_REL).exists())
        finally:
            os.chmod(arch_dir, mode)

    def test_04_legacy_write_failure_is_blocked_not_crash(self):
        p = self.project()
        # A runtime path that is a regular FILE: mkdir/atomic write cannot succeed.
        bad = p.root.parent / (p.root.name + "_rt_bad")
        bad.write_text("not a dir", encoding="utf-8")
        r = _run_asset(p, clean_env(AEGIS_RUNTIME_ROOT=bad))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("BLOCKED", r.stdout)
        self.assertIn("ASSET_ARTIFACT_WRITE_FAILED", r.stdout)
        # Real crash (traceback) is what we fixed; must not appear.
        self.assertNotIn("Traceback (most recent call last)", r.stderr)

    def test_05_single_root_compatibility(self):
        p = self.project()
        r = _run_asset(p, clean_env())  # no AEGIS_RUNTIME_ROOT -> project root
        self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
        self.assertTrue((p.root / LEG_REL).is_file())
        self.assertTrue((p.root / ART_REL).is_file())

    def test_06_baseline_consumer_reads_runtime_artifact(self):
        p = self.project()
        runtime = p.root.parent / (p.root.name + "_rt_bl")
        r = _run_asset(p, clean_env(AEGIS_RUNTIME_ROOT=runtime))
        self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
        probe = (
            "import json,sys\n"
            f"sys.path.insert(0, {str(AEGIS)!r})\n"
            "from core.engine.baseline_stage import _read_artifact\n"
            f"a=_read_artifact(__import__('pathlib').Path({str(p.root)!r}), {LEG_REL!r})\n"
            "print(json.dumps({'ok': isinstance(a, dict), 'keys': sorted(a) if a else []}))\n"
        )
        env = clean_env(AEGIS_RUNTIME_ROOT=runtime)
        rr = subprocess.run([sys.executable, "-c", probe], capture_output=True,
                            text=True, cwd=str(p.root), env=env, timeout=60)
        self.assertEqual(rr.returncode, 0, rr.stderr)
        out = json.loads(rr.stdout)
        self.assertTrue(out["ok"])
        self.assertIn("reverse_index", out["keys"])


if __name__ == "__main__":
    unittest.main()