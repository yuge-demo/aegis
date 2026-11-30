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
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
SCRIPTS = AEGIS / "scripts"
ASSET = SCRIPTS / "asset-check.py"

for _p in (str(AEGIS), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.test_wp12_scheduler_skipped import _WP12Harness  # noqa: E402
from core.engine.baseline_stage import run_baseline_compare  # noqa: E402
from core.engine.result import CheckerOutcome, GateState  # noqa: E402
from core.engine.source_pipeline import SOURCE_CHECKER_IDS  # noqa: E402
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402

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


class TestWP02BaselineLegitimateSkipped(_WP12Harness):
    """WP-02: baseline manifest distinguishes legitimate SKIPPED from missing
    evidence, over the REAL dual-root chain (real scheduler + real artifacts)."""

    def _baseline(self, base, head, r, source_gate=None):
        with mock.patch.dict(os.environ, self._env(base, head), clear=False):
            return run_baseline_compare(
                r.config, Path(r.config.project_root), r.outcomes, r.run_id,
                mode="full", source_gate=source_gate, source_manifest=r.pre_manifest)

    def _manifest(self, bl):
        return yaml.safe_load(Path(bl.manifest_path).read_text(encoding="utf-8"))

    def _state(self, m, cid):
        return next(s for s in m["checker_states"] if s["checker_id"] == cid)

    def test_01_java_no_mapper_xml_baseline_does_not_require_mapper_artifact(self):
        cfg, base, head = self._build_java(mapper_xml=False)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        bl = self._baseline(base, head, r)
        joined = ";".join(bl.issues)
        self.assertNotIn("BASELINE_ARTIFACT_MISSING:mapper", joined)
        self.assertNotIn("BASELINE_CHECKER_SELF_SKIPPED:mapper", joined)
        self.assertFalse(bl.block, joined)
        m = self._manifest(bl)
        self.assertIn("mapper", m["skipped_checkers"])
        self.assertNotIn("mapper", m["required_checkers"])
        st = self._state(m, "mapper")
        self.assertEqual(st["applicability"], "EMPTY_SOURCE_SCOPE")
        self.assertFalse(st["artifact_required"])
        self.assertIsNone(st["artifact_digest"])

    def test_02_java_with_mapper_xml_baseline_requires_mapper_artifact(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        bl = self._baseline(base, head, r)
        m = self._manifest(bl)
        self.assertIn("mapper", m["required_checkers"])
        self.assertNotIn("mapper", m["skipped_checkers"])
        st = self._state(m, "mapper")
        self.assertEqual(st["applicability"], "APPLICABLE")
        self.assertTrue(st["artifact_required"])
        self.assertTrue(st["artifact_digest"])

    def test_03_all_legit_skipped_manifest_requires_no_artifacts(self):
        cfg, base, head = self._build_bin_only()
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        bl = self._baseline(base, head, r)
        joined = ";".join(bl.issues)
        self.assertNotIn("BASELINE_ARTIFACT_MISSING", joined)
        self.assertNotIn("BASELINE_CHECKER_SELF_SKIPPED", joined)
        m = self._manifest(bl)
        self.assertEqual(sorted(m["skipped_checkers"]),
                         sorted(["arch", "mapper", "asset", "health"]))
        self.assertEqual(m["required_checkers"], [])

    def test_04_skipped_and_executed_mix(self):
        cfg, base, head = self._build_java(mapper_xml=False)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        m = self._manifest(self._baseline(base, head, r))
        self.assertIn("mapper", m["skipped_checkers"])
        for cid in ("arch", "asset", "health"):
            self.assertIn(cid, m["required_checkers"], cid)

    def test_05_missing_required_checker_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        r.outcomes = [o for o in r.outcomes if o.checker_id != "arch"]
        bl = self._baseline(base, head, r)
        self.assertIn("BASELINE_REQUIRED_CHECKER_MISSING:arch", ";".join(bl.issues))
        self.assertTrue(bl.block)

    def test_06_forged_skip_on_nonempty_scope_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        # Trusted manifest really HAS mapper XML, so a skip claim is a forgery.
        r.outcomes = [
            (CheckerOutcome(checker_id="mapper", state=GateState.SKIPPED,
                            required=True, applicable=False,
                            reason="EMPTY_SOURCE_SCOPE")
             if o.checker_id == "mapper" else o)
            for o in r.outcomes
        ]
        bl = self._baseline(base, head, r)
        self.assertIn("BASELINE_CHECKER_SELF_SKIPPED:mapper", ";".join(bl.issues))
        self.assertTrue(bl.block)

    def test_07_missing_artifact_on_executed_checker_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        (self.runtime / ARTIFACT_RELPATHS["arch"]).unlink()
        bl = self._baseline(base, head, r)
        self.assertIn("BASELINE_ARTIFACT_MISSING:arch", ";".join(bl.issues))
        self.assertTrue(bl.block)

    def test_08_baseline_compare_reads_manifest(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        bl = self._baseline(base, head, r)
        self.assertIsNotNone(bl.comparison)
        self.assertEqual(bl.freshness_status, "COMPLETE")
        self.assertNotEqual(bl.baseline_status, "")

    def test_09_baseline_compare_never_writes_formal_baseline(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        bp = Path(r.config.project_root) / ".aegis/assessments/architecture/baseline.yaml"
        self.assertFalse(bp.exists())
        self._baseline(base, head, r)
        self.assertFalse(bp.exists(), "compare must stay read-only (no auto-apply)")


if __name__ == "__main__":
    unittest.main()