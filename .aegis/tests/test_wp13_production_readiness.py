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

from tests.test_wp12_scheduler_skipped import (  # noqa: E402
    _WP12Harness, _write, _commit)
from java_fixture import build_java_project  # noqa: E402
from core.engine.baseline_stage import run_baseline_compare  # noqa: E402
from core.engine.result import CheckerOutcome, GateState  # noqa: E402
from core.engine.source_pipeline import SOURCE_CHECKER_IDS  # noqa: E402
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
from core.engine.run import apply_baseline_policy  # noqa: E402
from core.baseline.proposal import BASELINE_FORMAL  # noqa: E402
from core.baseline.model import SCAN_COMPLETE  # noqa: E402
from types import SimpleNamespace  # noqa: E402
import test_e2e_fixtures as ef  # noqa: E402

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


def _set_mode(cfg, mode, observe_non_blocking=None):
    p = Path(cfg)
    text = p.read_text(encoding="utf-8").replace("  mode: observe", f"  mode: {mode}")
    if observe_non_blocking is not None:
        flag = "true" if observe_non_blocking else "false"
        text = text.replace(f"  mode: {mode}",
                            f"  mode: {mode}\n  observe_non_blocking: {flag}")
    p.write_text(text, encoding="utf-8")


class TestWP03BaselineAwareGate(ef._Fixture):
    """WP-03: governance.mode + baseline-aware gate over the REAL CLI and the
    REAL baseline propose/approve/apply lifecycle (Java + MyBatis fixture)."""

    # Reuse Fixture2's real debt/propose/approve helpers WITHOUT inheriting its
    # test methods (thin unbound delegation).
    def build_debt(self):
        return ef.Fixture2HistoricalDebt.build_debt(self)

    def propose(self, cfg):
        return ef.Fixture2HistoricalDebt.propose(self, cfg)

    def approve_apply(self, prop):
        return ef.Fixture2HistoricalDebt.approve_apply(self, prop)

    def _init_baseline(self):
        cfg = self.build_debt()
        prop, _ = self.propose(cfg)
        self.approve_apply(prop)
        return cfg

    def test_01_enforce_historical_unchanged_not_blocking(self):
        cfg = self._init_baseline()
        _set_mode(cfg, "enforce")
        rc, j, out, err = ef.run_cli(self.root, cfg)
        self.assertIsNotNone(j, err[:400])
        self.assertEqual(j["overall"], GateState.REVIEW, err[:400])
        self.assertEqual(rc, 0)
        gov = j["evidence"]["governance"]
        self.assertEqual(gov["mode"], "enforce")
        self.assertIn("GATE_HISTORICAL_RELAXED", gov["policy"])
        comp = j["evidence"]["baseline"]["comparison"]
        hist = comp["view_counts"].get("UNCHANGED", 0) + comp["view_counts"].get("EXISTING", 0)
        self.assertGreater(hist, 0)

    def test_02_enforce_new_finding_blocks(self):
        cfg = self._init_baseline()
        _set_mode(cfg, "enforce")
        ef.write_cross_mapper(self.root,
                              "core/src/main/resources/mapper/NewCrossMapper.xml",
                              "com.demo.core.mapper.NewCrossMapper", "app_core")
        ef.git(self.root, "add", "-A")
        ef.git(self.root, "commit", "-m", "new cross write", "--no-verify")
        rc, j, out, err = ef.run_cli(self.root, cfg)
        self.assertEqual(j["overall"], GateState.FAIL, err[:400])
        self.assertIn("GATE_NEW_OR_EXPANDED", j["evidence"]["governance"]["policy"])

    def test_03_enforce_without_baseline_strict(self):
        cfg = self.build_debt()
        _set_mode(cfg, "enforce")
        rc, j, out, err = ef.run_cli(self.root, cfg)
        self.assertEqual(j["overall"], GateState.FAIL, err[:400])
        self.assertIn("GATE_NO_TRUSTED_BASELINE", j["evidence"]["governance"]["policy"])

    def test_04_observe_opt_in_non_blocking(self):
        cfg = self.build_debt()
        _set_mode(cfg, "observe", observe_non_blocking=True)
        rc, j, out, err = ef.run_cli(self.root, cfg)
        self.assertEqual(j["overall"], GateState.REVIEW, err[:400])
        self.assertEqual(rc, 0)
        self.assertIn("GATE_OBSERVE_NON_BLOCKING", j["evidence"]["governance"]["policy"])

    def test_05_observe_default_strict_compat(self):
        cfg = self.build_debt()  # mode: observe, no opt-in flag
        rc, j, out, err = ef.run_cli(self.root, cfg)
        self.assertEqual(j["overall"], GateState.FAIL, err[:400])
        self.assertIn("GATE_OBSERVE_STRICT", j["evidence"]["governance"]["policy"])

    def test_06_observe_non_blocking_still_blocks_integrity(self):
        cfg = self._init_baseline()
        _set_mode(cfg, "observe", observe_non_blocking=True)
        bp = self.root / ef.BASELINE_REL
        bp.write_text("corrupt: [\n", encoding="utf-8")
        rc, j, out, err = ef.run_cli(self.root, cfg)
        self.assertEqual(j["overall"], GateState.BLOCKED, err[:400])
        self.assertIn("GATE_BASELINE_UNTRUSTED", j["evidence"]["governance"]["policy"])

    def test_07_file_change_does_not_silently_hide_history(self):
        cfg = self._init_baseline()
        _set_mode(cfg, "enforce")
        extra = self.root / "biz/src/main/resources/mapper/BizCrossMapper.xml"
        if extra.exists():
            # Rewriting a historical finding's file must NOT be claimed RESOLVED:
            # the engine surfaces it as NOT_COMPARABLE (+NEW), so enforce must not
            # silently exempt it.
            extra.write_text(extra.read_text(encoding="utf-8").replace("app_core", "app_biz"),
                             encoding="utf-8")
            ef.git(self.root, "add", "-A")
            ef.git(self.root, "commit", "-m", "rewrite debt", "--no-verify")
        rc, j, out, err = ef.run_cli(self.root, cfg)
        comp = j["evidence"]["baseline"]["comparison"]
        self.assertEqual(comp["view_counts"].get("RESOLVED", 0), 0)
        self.assertIn(j["overall"], (GateState.FAIL, GateState.UNKNOWN), err[:400])
        self.assertNotEqual(j["overall"], GateState.REVIEW)

    def test_08_ai_cannot_apply_baseline(self):
        cfg = self.build_debt()
        prop, _ = self.propose(cfg)
        bp = self.root / ef.BASELINE_REL
        res = ef.B.apply_proposal(prop, baseline_path=bp, project_root=str(self.root),
                                  acting_principal="human-lead",
                                  trust_root=ef.tf.trust_root(),
                                  ledger=ef.tf.fresh_ledger())
        self.assertFalse(res.ok)
        self.assertFalse(bp.exists())

    def test_09_policy_matrix(self):
        def bl(state=BASELINE_FORMAL, block=False, counts=None, severity="LOW",
               unresolved=False):
            return SimpleNamespace(
                state=state, block=block,
                comparison={"scan_state": SCAN_COMPLETE, "view_counts": counts or {},
                            "unresolved_scope": [{}] if unresolved else []},
                findings=({"severity": severity},) if severity else ())

        def gov(mode, opt=False):
            return SimpleNamespace(mode=mode, observe_non_blocking=opt)

        core_fail = [CheckerOutcome(checker_id="arch", state=GateState.FAIL)]
        ok = SimpleNamespace(active=True, state=GateState.PASS)
        fail_sg = SimpleNamespace(active=True, state=GateState.FAIL)
        call = apply_baseline_policy
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(), governance=gov("enforce"),
                              source_gate=fail_sg)[0], GateState.BLOCKED)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(block=True), governance=gov("enforce"),
                              source_gate=ok)[0], GateState.BLOCKED)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"UNCHANGED": 3}),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.REVIEW)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"NEW": 1}),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.FAIL)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"EXPANDED": 1}),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.FAIL)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"NOT_COMPARABLE": 1}),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.UNKNOWN)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(state="NOT_INITIALIZED", counts={}),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.FAIL)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(), governance=gov("observe", True),
                              source_gate=ok)[0], GateState.REVIEW)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(), governance=gov("observe", False),
                              source_gate=ok)[0], GateState.FAIL)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"UNCHANGED": 3}, severity="CRITICAL"),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.FAIL)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"RESOLVED": 3}),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.REVIEW)
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=core_fail,
                              bl_stage=bl(counts={"UNCHANGED": 3}, unresolved=True),
                              governance=gov("enforce"), source_gate=ok)[0],
                         GateState.UNKNOWN)
        domain_fail = core_fail + [CheckerOutcome(checker_id="security",
                                                  state=GateState.FAIL)]
        self.assertEqual(call(raw_overall=GateState.FAIL, outcomes=domain_fail,
                              bl_stage=bl(), governance=gov("observe", True),
                              source_gate=ok)[0], GateState.FAIL)


class TestWP04MainChainE2E(_WP12Harness):
    """WP-04: real CLI main-chain E2E with COMPLETE final-result assertions
    (per-checker state + source gate + baseline + overall + exit code)."""

    def _build_java_custom(self, *, mapper_xml=True, debt=False, cross_table=None):
        build_java_project(self.src, project_id="wp12", debt=debt, git=True)
        if not mapper_xml:
            for p in list(self.src.rglob("*.xml")):
                if "/resources/" in str(p).replace("\\", "/"):
                    p.unlink()
            _commit(self.src, "remove mapper xml")
        if cross_table:
            ef.write_cross_mapper(self.src,
                                  "core/src/main/resources/mapper/CrossMapper.xml",
                                  "com.demo.core.mapper.CrossMapper", cross_table)
            _commit(self.src, "cross write")
        return self._clone()

    def _run_cli(self, cfg, base, head, env=None):
        args = [sys.executable, str(self.scripts / "aegis.py"), "run",
                "--config", str(cfg), "--mode", "full", "--json"]
        p = subprocess.run(args, cwd=str(AEGIS), env=env or self._env(base, head),
                           capture_output=True, text=True, timeout=240)
        return p, json.loads(p.stdout)

    def test_01_normal_pr_full_gate(self):
        cfg, base, head = self._build_java_custom(mapper_xml=True)
        p, d = self._run_cli(cfg, base, head)
        out = {o["checker_id"]: o for o in d["outcomes"]}
        for cid in ("asset", "arch", "health"):
            self.assertEqual(out[cid]["state"], GateState.PASS, f"{cid}: {out[cid]}")
        self.assertIn(out["mapper"]["state"], (GateState.PASS, GateState.SKIPPED))
        sg = d["evidence"]["source_gate"]
        self.assertTrue(sg["active"])
        self.assertEqual(sg["state"], GateState.PASS, sg["issues"])
        self.assertEqual(d["evidence"]["baseline"]["state"], "NOT_INITIALIZED")
        self.assertEqual(d["overall"], GateState.PASS, p.stdout[:600] + p.stderr[:400])
        self.assertEqual(p.returncode, 0)

    def test_02_violation_pr_mapper_fail(self):
        cfg, base, head = self._build_java_custom(mapper_xml=True, cross_table="app_common")
        p, d = self._run_cli(cfg, base, head)
        out = {o["checker_id"]: o for o in d["outcomes"]}
        self.assertEqual(out["mapper"]["state"], GateState.FAIL, out["mapper"])
        # Scan is trustworthy (Source Gate PASS) yet the checker really failed.
        self.assertEqual(d["evidence"]["source_gate"]["state"], GateState.PASS)
        self.assertTrue(any(f.get("checker_id") == "mapper" for f in d["findings"]),
                        "mapper finding anchor missing")
        self.assertEqual(d["overall"], GateState.FAIL, p.stdout[:600])
        self.assertEqual(p.returncode, 2)

    def test_03_java_no_mapper_xml_no_false_block(self):
        cfg, base, head = self._build_java_custom(mapper_xml=False)
        p, d = self._run_cli(cfg, base, head)
        out = {o["checker_id"]: o for o in d["outcomes"]}
        self.assertEqual(out["mapper"]["state"], GateState.SKIPPED)
        self.assertEqual(out["mapper"]["reason"], "EMPTY_SOURCE_SCOPE")
        sg = d["evidence"]["source_gate"]
        self.assertNotEqual(sg["state"], GateState.BLOCKED, sg["issues"])
        self.assertNotIn("BASELINE_ARTIFACT_MISSING:mapper", ";".join(d["issues"]))
        self.assertNotEqual(d["overall"], GateState.BLOCKED, p.stdout[:600])
        self.assertEqual(p.returncode, 0)

    def test_04_asset_legacy_write_failure_blocks_final_gate(self):
        cfg, base, head = self._build_java_custom(mapper_xml=True)
        env = self._env(base, head)
        bad = self.base_dir / "bad_runtime"
        bad.write_text("not a dir", encoding="utf-8")
        env["AEGIS_RUNTIME_ROOT"] = str(bad)
        p, d = self._run_cli(cfg, base, head, env=env)
        self.assertEqual(d["overall"], GateState.BLOCKED, p.stdout[:600])
        self.assertEqual(p.returncode, 3)


class TestWP05WorkflowConvergence(unittest.TestCase):
    """WP-05: the deployed trusted gate (.github) and the reusable template
    (.aegis/runners) share one authoritative security contract; the deployed
    gate resolves exactly one non-fork PR and fails closed otherwise."""

    def _load(self, p):
        return yaml.safe_load(Path(p).read_text(encoding="utf-8"))

    def _deployed(self):
        return self._load(AEGIS.parent / ".github/workflows/aegis-trusted-gate.yml")

    def _template(self):
        return self._load(AEGIS / "runners/github-actions/aegis-trusted-approval.yml")

    def test_key_invariants_consistent(self):
        deployed, template = self._deployed(), self._template()
        self.assertIn("workflow_run", deployed.get("on", deployed.get(True)))
        self.assertIn("workflow_run", template.get("on", template.get(True)))
        d_job = deployed["jobs"]["trusted-gate"]
        t_job = template["jobs"]["trusted-gate"]
        d_run = next(s for s in d_job["steps"]
                     if s.get("name", "").startswith("Run AEGIS trusted gate"))
        t_run = next(s for s in t_job["steps"]
                     if s.get("name", "").startswith("Gate "))
        # Both explicitly pass the trusted config (never rely on a default file).
        for run in (d_run["run"], t_run["run"]):
            self.assertIn("--config .aegis/aegis-project.yaml", run)
        # Both isolate the untrusted source from the runtime artifacts.
        self.assertIn("AEGIS_RUNTIME_ROOT", d_run["env"])
        self.assertIn("AEGIS_RUNTIME_ROOT", t_job.get("env", {}))
        self.assertIn("pr-source", d_run["env"]["AEGIS_SOURCE_ROOT"])
        self.assertIn("pr-source", t_run["env"]["AEGIS_SOURCE_ROOT"])
        # No step executes a script out of the untrusted PR source dir.
        for job in (d_job, t_job):
            for s in job["steps"]:
                run = str(s.get("run", ""))
                self.assertNotIn("bash pr-source", run)
                self.assertNotIn("python3 pr-source", run)
        # Both pin a trusted core checkout (default branch / protected ref).
        self.assertTrue(any("Checkout trusted core" in s.get("name", "")
                            for s in d_job["steps"]))
        self.assertTrue(any("TRUSTED AEGIS core" in s.get("name", "")
                            for s in t_job["steps"]))

    def test_deployed_resolves_exactly_one_nonfork_pr(self):
        deployed = self._deployed()
        resolve = next(s for s in deployed["jobs"]["trusted-gate"]["steps"]
                       if s.get("id") == "pr")
        run = resolve["run"]
        for token in ("PR_COUNT", "FORK_PR_UNSUPPORTED", "HEAD SHA mismatch",
                      ".pull_requests[0].number", ".base.repo.id", ".head.repo.id"):
            self.assertIn(token, run, token)

    def test_deployed_gate_has_no_pull_request_trigger(self):
        on = self._deployed().get("on", self._deployed().get(True))
        self.assertNotIn("pull_request", on)
        self.assertNotIn("pull_request_target", on)


if __name__ == "__main__":
    unittest.main()