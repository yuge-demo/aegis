"""WP-12 — FINAL SCHEDULER SKIPPED INTEGRATION CLOSURE.

Closes the real Scheduler -> Source Pipeline -> aggregate_gate empty-scope loop.
Two legitimate SKIPPED kinds are distinguished and both require trusted evidence:

  * NOT_APPLICABLE      — the project technology does not use the checker.
  * EMPTY_SOURCE_SCOPE  — the technology applies, but the trusted Source Manifest
                          contains no file in the checker's PRIMARY scan scope.

Every scenario drives the REAL production chain — full_registry(),
schedule_checkers() (real subprocess scans over a real dual-root git fixture),
finalize_source_scan() and aggregate_gate() — never a hand-built CheckerOutcome
standing in for the scheduler. The structural attack scenarios (forged skip /
deleted outcome / deleted artifact / deleted manifest) start from REAL scheduler
output and then mutate it, exactly as an attacker would. One scenario group runs
the real CLI ``aegis.py run --mode full --json`` end to end.

Scenarios (card §4 1-10):
  1  Java project, no Mapper XML      -> mapper legitimate EMPTY_SOURCE_SCOPE SKIPPED
  2  Java project, with Mapper XML    -> mapper really executes
  3  Java files present               -> arch may NOT claim EMPTY_SOURCE_SCOPE
  4  SQL only, no other assets        -> asset decided by its real applicable scope
  5  checker script missing (non-empty scope) -> BLOCKED (TOOL_MISSING)
  6  artifact missing (non-empty scope)       -> BLOCKED (REQUIRED_ARTIFACT_MISSING)
  7  agent forges EMPTY_SOURCE_SCOPE (non-empty scope) -> BLOCKED (SELF_SKIPPED)
  8  delete checker outcome (non-empty scope) -> BLOCKED (REQUIRED_OUTCOME_MISSING)
  9  delete Source Manifest                   -> BLOCKED (SOURCE_MANIFEST_MISSING)
  10 all checkers legitimate SKIPPED          -> explicit SKIPPED, never a fake PASS
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
for _p in (str(_AEGIS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from java_fixture import build_java_project, _write, CONFIG_TMPL  # noqa: E402
from core.engine.scheduler import schedule_checkers  # noqa: E402
from core.engine.source_pipeline import (  # noqa: E402
    begin_source_scan, finalize_source_scan, SOURCE_CHECKER_IDS)
from core.engine.registry import full_registry  # noqa: E402
from core.engine.result import GateState, aggregate_gate, CheckerOutcome  # noqa: E402
from core.engine.artifact import new_run_id  # noqa: E402
from core.engine.change_evidence import build_trusted_change_evidence  # noqa: E402
from core.engine.coverage import primary_applicable_paths  # noqa: E402
from core.loader import load_config_or_raise  # noqa: E402

_GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
_REG = full_registry()


def _revparse(root):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                          capture_output=True, text=True).stdout.strip()


def _commit(root, msg):
    subprocess.run(["git", "add", "."], cwd=root, env=_GIT_ENV, capture_output=True)
    subprocess.run(["git", "commit", "-qm", msg], cwd=root, env=_GIT_ENV,
                   capture_output=True)


class _WP12Harness(unittest.TestCase):
    """Real dual-root git fixture + real production chain runner."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="hermes-wp12-")
        self.base_dir = Path(self._tmp.name)
        self.src = self.base_dir / "src"
        self.core = self.base_dir / "core"
        self.runtime = self.base_dir / "runtime"
        self.scripts = _AEGIS_DIR / "scripts"

    def tearDown(self):
        self._tmp.cleanup()

    # -- fixture variants ---------------------------------------------------
    def _build_java(self, mapper_xml=True):
        build_java_project(self.src, project_id="wp12", debt=False, git=True)
        if not mapper_xml:
            # Remove MyBatis Mapper XML (under resources trees); keep Java + SQL
            # + Maven pom.xml. pom.xml is NOT a mapper primary target.
            for p in list(self.src.rglob("*.xml")):
                if "/resources/" in str(p).replace("\\", "/"):
                    p.unlink()
            _commit(self.src, "remove mapper xml")
        return self._clone()

    def _build_sql_only(self):
        (self.src / ".aegis").mkdir(parents=True, exist_ok=True)
        (self.src / ".aegis" / "aegis-project.yaml").write_text(
            CONFIG_TMPL.format(pid="wp12"), encoding="utf-8")
        _write(self.src, "sql/schema.sql",
               "CREATE TABLE app_core (id BIGINT PRIMARY KEY, name VARCHAR(64));\n")
        subprocess.run(["git", "init", "-q"], cwd=self.src, env=_GIT_ENV,
                       capture_output=True)
        _commit(self.src, "sql only")
        return self._clone()

    def _build_bin_only(self):
        (self.src / ".aegis").mkdir(parents=True, exist_ok=True)
        (self.src / ".aegis" / "aegis-project.yaml").write_text(
            CONFIG_TMPL.format(pid="wp12"), encoding="utf-8")
        (self.src / "data.bin").write_bytes(b"\x00\x01binary\x02")
        subprocess.run(["git", "init", "-q"], cwd=self.src, env=_GIT_ENV,
                       capture_output=True)
        _commit(self.src, "bin only")
        return self._clone()

    def _clone(self):
        base = _revparse(self.src)
        # A benign change OUTSIDE every checker scope (.md) so base != head and
        # the trusted PR identity is valid, without altering any applicable scope.
        _write(self.src, "NOTES.md", "# benign change\n")
        _commit(self.src, "benign change")
        subprocess.run(["git", "clone", "-q", str(self.src), str(self.core)],
                       capture_output=True)
        head = _revparse(self.core)
        return self.core / ".aegis" / "aegis-project.yaml", base, head

    def _env(self, base, head):
        env = dict(os.environ)
        env.update({
            "AEGIS_REPOSITORY_ID": "123", "AEGIS_REPOSITORY": "yuge-demo/aegis",
            "AEGIS_WORKFLOW_RUN_ID": "999", "AEGIS_RUN_ATTEMPT": "1",
            "AEGIS_PR_NUMBER": "42", "AEGIS_PR_BASE_SHA": base,
            "AEGIS_PR_HEAD_SHA": head, "AEGIS_TRUSTED_CORE_SHA": head,
            "AEGIS_SOURCE_ROOT": str(self.src),
            "AEGIS_RUNTIME_ROOT": str(self.runtime),
        })
        return env

    # -- the REAL chain: full_registry / schedule_checkers / finalize / aggregate
    def _chain(self, cfg, base, head, only=None, scripts=None, mutate=None):
        with mock.patch.dict(os.environ, self._env(base, head), clear=False):
            config = load_config_or_raise(cfg)
            project_root = Path(config.project_root)
            reg = full_registry()
            run_id = new_run_id()
            trusted_pr = build_trusted_change_evidence(project_root)
            pre_manifest = begin_source_scan(config)
            source_context = None
            if pre_manifest is not None:
                source_context = {
                    "manifest": pre_manifest,
                    "source_root": config.source_root,
                    "trusted_core_sha": trusted_pr.get("trusted_core_sha") or "",
                    "source_commit_sha": trusted_pr.get("head_sha") or "",
                    "pr_number": trusted_pr.get("pr_number") or "",
                    "repository_id": trusted_pr.get("repository_id") or "",
                    "base_sha": trusted_pr.get("base_sha") or "",
                }
            technology = {
                k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                                else getattr(v, "enabled", False))}
                for k, v in config.technology.items()}
            outcomes = schedule_checkers(
                reg, scripts or self.scripts, project_root, technology,
                mode="ci", only=only, run_id=run_id,
                project_id=config.project_id,
                adopted_domains=list(config.governance.adopted_domains),
                source_context=source_context)
            if mutate is not None:
                mutate(outcomes, pre_manifest, config, run_id)
            source_gate = finalize_source_scan(
                config, run_id, outcomes, pre_manifest, trusted_pr=trusted_pr)
            final = list(outcomes)
            if source_gate.active:
                final.append(source_gate.to_outcome(run_id, config.project_id))
            overall = aggregate_gate(final)
            return SimpleNamespace(
                config=config, outcomes=outcomes, source_gate=source_gate,
                overall=overall, pre_manifest=pre_manifest, run_id=run_id,
                trusted_pr=trusted_pr, final=final)

    def _oc(self, outcomes, cid):
        return next(o for o in outcomes if o.checker_id == cid)


class TestWP12EmptyScopeIntegration(_WP12Harness):
    """Scenarios 1-4, 10 — real scheduler execution + real final gate."""

    def test_01_java_no_mapper_xml_mapper_legitimate_skipped(self):
        cfg, base, head = self._build_java(mapper_xml=False)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        mapper = self._oc(r.outcomes, "mapper")
        self.assertEqual(mapper.state, GateState.SKIPPED)
        self.assertEqual(mapper.reason, "EMPTY_SOURCE_SCOPE")
        self.assertFalse(mapper.applicable)
        # trusted manifest really has no mapper primary target (pom.xml excluded)
        self.assertEqual(primary_applicable_paths("mapper", r.pre_manifest), [])
        # no ZERO_SCAN anywhere, source gate not blocked by the empty mapper
        self.assertNotIn("ZERO_SCAN", ";".join(r.source_gate.issues))
        self.assertTrue(r.source_gate.coverage["mapper"]["empty_source_scope"])
        # arch still really runs (Java present) -> overall not a fake skip
        arch = self._oc(r.outcomes, "arch")
        self.assertNotEqual(arch.reason, "EMPTY_SOURCE_SCOPE")
        self.assertNotEqual(r.overall, GateState.BLOCKED)

    def test_02_java_with_mapper_xml_mapper_really_executes(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        mapper = self._oc(r.outcomes, "mapper")
        self.assertNotEqual(mapper.reason, "EMPTY_SOURCE_SCOPE")
        self.assertTrue(mapper.applicable)
        self.assertIsNotNone(mapper.artifact)
        self.assertGreater(len(primary_applicable_paths("mapper", r.pre_manifest)), 0)
        cov = r.source_gate.coverage["mapper"]
        self.assertFalse(cov["empty_source_scope"])
        self.assertGreater(cov["primary_applicable_count"], 0)
        self.assertNotEqual(r.overall, GateState.BLOCKED)

    def test_03_java_present_arch_not_empty_source_scope(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        arch = self._oc(r.outcomes, "arch")
        self.assertNotEqual(arch.reason, "EMPTY_SOURCE_SCOPE")
        self.assertTrue(arch.applicable)
        self.assertGreater(len(primary_applicable_paths("arch", r.pre_manifest)), 0)
        self.assertFalse(r.source_gate.coverage["arch"]["empty_source_scope"])

    def test_04_sql_only_asset_decided_by_real_scope(self):
        cfg, base, head = self._build_sql_only()
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS))
        asset = self._oc(r.outcomes, "asset")
        # SQL is in asset's real applicable scope -> asset must NOT empty-skip.
        self.assertGreater(len(primary_applicable_paths("asset", r.pre_manifest)), 0)
        self.assertNotEqual(asset.reason, "EMPTY_SOURCE_SCOPE")
        self.assertFalse(r.source_gate.coverage["asset"]["empty_source_scope"])
        # checkers with no applicable files legitimately empty-skip
        for cid in ("arch", "mapper", "health"):
            o = self._oc(r.outcomes, cid)
            self.assertEqual(o.reason, "EMPTY_SOURCE_SCOPE", cid)
            self.assertEqual(o.state, GateState.SKIPPED, cid)

    def test_10_all_legitimate_skipped_no_fake_pass(self):
        cfg, base, head = self._build_bin_only()
        # FULL registry: every source checker empty-skips, governance not adopted.
        r = self._chain(cfg, base, head, only=None)
        for cid in SOURCE_CHECKER_IDS:
            o = self._oc(r.outcomes, cid)
            self.assertEqual(o.state, GateState.SKIPPED, cid)
            self.assertFalse(o.applicable, cid)
        self.assertEqual(r.source_gate.state, GateState.SKIPPED)
        self.assertFalse(r.source_gate.to_outcome(r.run_id, "wp12").applicable)
        # explicit SKIPPED, never a manufactured PASS
        self.assertEqual(r.overall, GateState.SKIPPED)
        self.assertNotEqual(r.overall, GateState.PASS)


class TestWP12StructuralAttacks(_WP12Harness):
    """Scenarios 5-9 — non-empty scope fail-closed; real scheduler output mutated."""

    def test_05_script_missing_nonempty_scope_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        # Work on a COPY of the scripts dir; remove arch-check.py (trusted code
        # itself is untouched). arch scope is non-empty (Java present).
        copy = self.base_dir / "scripts_copy"
        shutil.copytree(self.scripts, copy)
        arch_spec = _REG.get("arch")
        assert arch_spec is not None
        (copy / arch_spec.script).unlink()
        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS), scripts=copy)
        arch = self._oc(r.outcomes, "arch")
        self.assertEqual(arch.state, GateState.BLOCKED)
        self.assertEqual(arch.reason, "TOOL_MISSING")
        self.assertEqual(r.overall, GateState.BLOCKED)

    def test_06_artifact_missing_nonempty_scope_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)

        def mutate(outcomes, pre_manifest, config, run_id):
            arch_spec = _REG.get("arch")
            assert arch_spec is not None and arch_spec.artifact_relpath
            (self.runtime / arch_spec.artifact_relpath).unlink()

        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS), mutate=mutate)
        self.assertEqual(r.source_gate.state, GateState.BLOCKED)
        self.assertIn("REQUIRED_ARTIFACT_MISSING:arch", r.source_gate.issues)
        self.assertEqual(r.overall, GateState.BLOCKED)

    def test_07_forged_empty_source_scope_nonempty_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)

        def mutate(outcomes, pre_manifest, config, run_id):
            # ATTACK: replace the real arch outcome with a forged empty-scope SKIP
            # while the trusted manifest still lists Java files in arch scope.
            for i, o in enumerate(outcomes):
                if o.checker_id == "arch":
                    outcomes[i] = CheckerOutcome(
                        checker_id="arch", state=GateState.SKIPPED,
                        applicable=False, reason="EMPTY_SOURCE_SCOPE",
                        required=True, run_id=run_id, project_id="wp12")

        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS), mutate=mutate)
        self.assertGreater(len(primary_applicable_paths("arch", r.pre_manifest)), 0)
        self.assertEqual(r.source_gate.state, GateState.BLOCKED)
        self.assertIn("REQUIRED_CHECKER_SELF_SKIPPED:arch", r.source_gate.issues)
        self.assertEqual(r.overall, GateState.BLOCKED)

    def test_08_delete_outcome_nonempty_scope_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)

        def mutate(outcomes, pre_manifest, config, run_id):
            outcomes[:] = [o for o in outcomes if o.checker_id != "arch"]

        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS), mutate=mutate)
        self.assertEqual(r.source_gate.state, GateState.BLOCKED)
        self.assertIn("REQUIRED_OUTCOME_MISSING:arch", r.source_gate.issues)
        self.assertEqual(r.overall, GateState.BLOCKED)

    def test_09_delete_source_manifest_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=True)

        def mutate(outcomes, pre_manifest, config, run_id):
            # ATTACK: strip the trusted manifest file list.
            pre_manifest.pop("files", None)

        r = self._chain(cfg, base, head, only=list(SOURCE_CHECKER_IDS), mutate=mutate)
        self.assertEqual(r.source_gate.state, GateState.BLOCKED)
        self.assertIn("SOURCE_MANIFEST_MISSING", r.source_gate.issues)
        self.assertEqual(r.overall, GateState.BLOCKED)


class TestWP12RealCLI(_WP12Harness):
    """Scenario 1/2 through the REAL CLI end to end (aegis.py run --mode full)."""

    def _run_cli(self, cfg, base, head):
        import json
        args = [sys.executable, str(self.scripts / "aegis.py"), "run",
                "--config", str(cfg), "--mode", "full", "--json"]
        p = subprocess.run(args, cwd=str(_AEGIS_DIR), env=self._env(base, head),
                           capture_output=True, text=True, timeout=240)
        return p, json.loads(p.stdout)

    def test_11_cli_java_no_mapper_xml_mapper_skipped_gate_not_blocked(self):
        cfg, base, head = self._build_java(mapper_xml=False)
        p, d = self._run_cli(cfg, base, head)
        sg = d["evidence"]["source_gate"]
        self.assertTrue(sg["active"])
        # The empty mapper scope must NOT block the Source Gate, and no ZERO_SCAN.
        self.assertNotEqual(sg["state"], "BLOCKED", sg["issues"])
        self.assertNotIn("ZERO_SCAN", ";".join(sg["issues"]))
        self.assertTrue(sg["coverage"]["mapper"]["empty_source_scope"])
        mapper = next(o for o in d["outcomes"] if o["checker_id"] == "mapper")
        self.assertEqual(mapper["state"], "SKIPPED")
        self.assertEqual(mapper["reason"], "EMPTY_SOURCE_SCOPE")
        self.assertFalse(mapper["applicable"])

    def test_12_cli_java_with_mapper_xml_mapper_executes(self):
        cfg, base, head = self._build_java(mapper_xml=True)
        p, d = self._run_cli(cfg, base, head)
        sg = d["evidence"]["source_gate"]
        self.assertNotEqual(sg["state"], "BLOCKED", sg["issues"])
        self.assertFalse(sg["coverage"]["mapper"]["empty_source_scope"])
        self.assertGreater(sg["coverage"]["mapper"]["primary_applicable_count"], 0)
        mapper = next(o for o in d["outcomes"] if o["checker_id"] == "mapper")
        self.assertNotEqual(mapper["reason"], "EMPTY_SOURCE_SCOPE")
        self.assertTrue(mapper["applicable"])
        self.assertGreater(mapper["scanned_files"], 0)


if __name__ == "__main__":
    unittest.main()