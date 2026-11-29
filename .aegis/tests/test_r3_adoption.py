#!/usr/bin/env python3
"""AEGIS v1.1 R3 — governance-domain adoption vs missing-component tests.

Adoption is a PROJECT governance decision (governance.adopted_domains or the
domain registry file's presence), never the executing agent's. `required`
(intrinsic core checkers) and `adopted` (opt-in domains) stay separate. Covers
all seven domains across: unadopted, adopted-normal, adopted+script-missing,
adopted+registry-missing, adopted+registry-corrupt, adopted+crash; plus unknown
checker fail-closed and the frozen default_registry contract.

Real production scripts + classifier; normal/corrupt runs use the real scripts
dir (domain scripts import core), script-missing/crash use a temp dir with a
self-contained stub so the real scripts are never mutated.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.engine import (  # noqa: E402
    GateState, DOMAIN_SPECS, default_registry, full_registry, is_adopted,
)
from core.engine.scheduler import run_checker, schedule_checkers  # noqa: E402
from core.engine.registry import CheckerRegistry  # noqa: E402

SCRIPTS = AEGIS / "scripts"
REGSRC = AEGIS / "governance" / "registries"
DOMAIN_IDS = ["arch_role", "business", "contract", "quality", "debt",
              "security", "behavior"]

CONFIG = """schema_version: 1
project:
  project_id: r3proj
  project_name: r3proj
  root: ".."
technology:
  java: {enabled: true, build_tool: maven}
  mybatis: {enabled: false}
modules:
  - module_id: core
    module_path: "."
    kind: java
    source_roots: ["src/main/java"]
    package_prefix: com.demo
    owned_tables: []
    allowed_dependencies: []
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""


class TestAdoptionSemantics(unittest.TestCase):
    def test_required_and_adopted_are_separate(self):
        for spec in DOMAIN_SPECS:
            self.assertFalse(spec.required, spec.checker_id)  # frozen opt-in
            self.assertIsNotNone(spec.adopted_registry_relpath, spec.checker_id)
        for spec in default_registry().all():
            self.assertIsNone(spec.adopted_registry_relpath, spec.checker_id)

    def test_default_registry_stays_core_four(self):
        self.assertEqual([s.checker_id for s in default_registry().all()],
                         ["arch", "mapper", "asset", "health"])

    def test_is_adopted_core_checker_false(self):
        for spec in default_registry().all():
            self.assertFalse(is_adopted(spec, AEGIS, DOMAIN_IDS))

    def test_full_registry_unified_eleven(self):
        self.assertEqual(len(full_registry().all()), 11)


class TestUnknownChecker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r3unk-")
        self.root = Path(self.tmp.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        shutil.copy(SCRIPTS / "gate-check.py", self.scripts / "gate-check.py")
        self.project = self.root / "proj"
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_requested_checker_blocked(self):
        outs = schedule_checkers(full_registry(), self.scripts, self.project, {},
                                 only=["no_such_checker"], project_id="r3proj")
        self.assertEqual(len(outs), 1)
        self.assertEqual(outs[0].state, GateState.BLOCKED)
        self.assertEqual(outs[0].reason, "UNKNOWN_CHECKER")

    def test_unknown_adopted_domain_blocked(self):
        outs = schedule_checkers(CheckerRegistry([]), self.scripts, self.project,
                                 {}, adopted_domains=["bogus_domain"],
                                 project_id="r3proj")
        self.assertEqual(outs[0].state, GateState.BLOCKED)
        self.assertEqual(outs[0].reason, "UNKNOWN_CHECKER")


class TestSevenDomains(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r3-")
        self.root = Path(self.tmp.name)
        self.project = self.root / "proj"
        (self.project / ".aegis").mkdir(parents=True)
        (self.project / ".aegis" / "aegis-project.yaml").write_text(
            CONFIG, encoding="utf-8")
        # temp scripts dir for script-missing / crash scenarios (real scripts
        # are never mutated); real classifier copied in.
        self.tmp_scripts = self.root / "scripts"
        self.tmp_scripts.mkdir()
        shutil.copy(SCRIPTS / "gate-check.py", self.tmp_scripts / "gate-check.py")

    def tearDown(self):
        self.tmp.cleanup()

    def _set_registry(self, spec, kind):
        reg = self.project / spec.adopted_registry_relpath
        if kind == "valid":
            reg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REGSRC / Path(spec.adopted_registry_relpath).name, reg)
        elif kind == "corrupt":
            reg.parent.mkdir(parents=True, exist_ok=True)
            reg.write_text("invariants: [\n", encoding="utf-8")
        else:  # absent
            if reg.exists():
                reg.unlink()

    def _run(self, spec, scenario, adopted_domains=None):
        if scenario == "unadopted":
            self._set_registry(spec, "absent")
            scripts = SCRIPTS
        elif scenario == "normal":
            self._set_registry(spec, "valid")
            scripts = SCRIPTS
        elif scenario == "corrupt":
            self._set_registry(spec, "corrupt")
            scripts = SCRIPTS
        elif scenario == "registry_missing":
            self._set_registry(spec, "absent")
            adopted_domains = [spec.checker_id]
            scripts = SCRIPTS
        elif scenario == "script_missing":
            self._set_registry(spec, "valid")  # adopted via presence
            scripts = self.tmp_scripts        # domain script absent here
        elif scenario == "crash":
            self._set_registry(spec, "valid")
            (self.tmp_scripts / spec.script).write_text(
                "import sys\nsys.exit(1)\n", encoding="utf-8")
            scripts = self.tmp_scripts
        else:
            raise ValueError(scenario)
        return run_checker(spec, scripts, self.project, {}, run_id="r3run",
                           project_id="r3proj", adopted_domains=adopted_domains)

    def test_all_domains_all_scenarios(self):
        specs = {s.checker_id: s for s in DOMAIN_SPECS}
        for cid in DOMAIN_IDS:
            spec = specs[cid]
            with self.subTest(domain=cid, scenario="unadopted"):
                out = self._run(spec, "unadopted")
                self.assertEqual(out.state, GateState.SKIPPED, out.reason)
                self.assertFalse(out.adopted)
            with self.subTest(domain=cid, scenario="normal"):
                out = self._run(spec, "normal")
                self.assertTrue(out.adopted)
                self.assertNotEqual(out.state, GateState.SKIPPED, out.reason)
                self.assertNotIn(out.reason, ("NOT_ADOPTED", "TOOL_MISSING",
                                              "ADOPTED_REGISTRY_MISSING"))
            with self.subTest(domain=cid, scenario="script_missing"):
                out = self._run(spec, "script_missing")
                self.assertEqual(out.state, GateState.BLOCKED, out.reason)
                self.assertEqual(out.reason, "TOOL_MISSING")
                self.assertTrue(out.adopted)
            with self.subTest(domain=cid, scenario="registry_missing"):
                out = self._run(spec, "registry_missing")
                self.assertEqual(out.state, GateState.BLOCKED, out.reason)
                self.assertEqual(out.reason, "ADOPTED_REGISTRY_MISSING")
            with self.subTest(domain=cid, scenario="corrupt"):
                out = self._run(spec, "corrupt")
                self.assertEqual(out.state, GateState.BLOCKED, out.reason)
            with self.subTest(domain=cid, scenario="crash"):
                out = self._run(spec, "crash")
                self.assertEqual(out.state, GateState.BLOCKED, out.reason)
                self.assertTrue(out.adopted)


class TestConfigDrivenAdoption(unittest.TestCase):
    """Adoption declared in governance.adopted_domains flows loader -> engine."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r3cfg-")
        self.project = Path(self.tmp.name)
        (self.project / ".aegis").mkdir(parents=True)
        (self.project / "src" / "main" / "java").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _config(self, adopted):
        cfg = CONFIG + "  adopted_domains: [" + ", ".join(adopted) + "]\n"
        p = self.project / ".aegis" / "aegis-project.yaml"
        p.write_text(cfg, encoding="utf-8")
        return p

    def _find(self, result, cid):
        return next(o for o in result.outcomes if o.checker_id == cid)

    def test_adopted_via_config_registry_missing_blocked(self):
        from core.engine.run import run_governance
        cfg = self._config(["business"])  # declared, but no registry file
        result = run_governance(cfg, only=["business"])
        out = self._find(result, "business")
        self.assertEqual(out.state, GateState.BLOCKED, out.reason)
        self.assertEqual(out.reason, "ADOPTED_REGISTRY_MISSING")
        self.assertTrue(out.adopted)
        self.assertEqual(result.overall, GateState.BLOCKED)

    def test_adopted_via_config_with_registry_executes(self):
        from core.engine.run import run_governance
        cfg = self._config(["business"])
        reg = self.project / ".aegis" / "governance" / "registries"
        reg.mkdir(parents=True)
        shutil.copy(REGSRC / "business.yaml", reg / "business.yaml")
        result = run_governance(cfg, only=["business"])
        out = self._find(result, "business")
        self.assertTrue(out.adopted)
        self.assertNotEqual(out.state, GateState.SKIPPED, out.reason)

    def test_unknown_adopted_domain_via_config_blocked(self):
        from core.engine.run import run_governance
        cfg = self._config(["bogus_domain"])
        result = run_governance(cfg, only=["business"])
        out = self._find(result, "bogus_domain")
        self.assertEqual(out.state, GateState.BLOCKED)
        self.assertEqual(out.reason, "UNKNOWN_CHECKER")


if __name__ == "__main__":
    unittest.main()
