"""WP-H integration: domain checkers wired into the unified engine.

Proves the WIRING (not each domain's internals, which their own suites cover):
  * full_registry() = core-four + seven opt-in domains; default_registry() stays
    the stable core-four contract (frozen test_engine assertion preserved).
  * `aegis run` (run_governance) schedules domains through the SAME scheduler /
    classifier; an unadopted domain is SKIPPED (never a false PASS).
  * A malformed domain registry is BLOCKED end-to-end through the engine
    (fail-closed), and the aggregate gate reflects it.
  * The unified CLI `status` lists every registered checker.

Real subprocesses + real production scripts; no mocks.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

AEGIS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS))

from core.engine import (  # noqa: E402
    GateState, default_registry, full_registry, DOMAIN_SPECS,
)
from core.engine.run import run_governance  # noqa: E402

SCRIPTS = AEGIS / "scripts"
DOMAIN_IDS = ["arch_role", "business", "contract", "quality", "debt",
              "security", "behavior"]
CORE_IDS = ["arch", "mapper", "asset", "health"]

CONFIG = """schema_version: 1
project:
  project_id: intproj
  project_name: intproj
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


class TestFullRegistry(unittest.TestCase):
    def test_default_registry_stays_core_four(self):
        self.assertEqual([s.checker_id for s in default_registry().all()], CORE_IDS)

    def test_full_registry_is_core_plus_domains(self):
        ids = [s.checker_id for s in full_registry().all()]
        self.assertEqual(ids, CORE_IDS + DOMAIN_IDS)
        self.assertEqual(len(ids), 11)

    def test_domains_are_opt_in(self):
        for spec in DOMAIN_SPECS:
            self.assertFalse(spec.required, spec.checker_id)
            self.assertIsNotNone(spec.artifact_relpath, spec.checker_id)

    def test_no_duplicate_ids(self):
        ids = [s.checker_id for s in full_registry().all()]
        self.assertEqual(len(ids), len(set(ids)))


class TestUnifiedDomainRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-engine-int-")
        self.project = Path(self.tmp.name)
        (self.project / ".aegis").mkdir(parents=True)
        self.config = self.project / ".aegis" / "aegis-project.yaml"
        self.config.write_text(CONFIG, encoding="utf-8")
        (self.project / "src" / "main" / "java").mkdir(parents=True)
        # real git history so the quality checker has a repo to inspect
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        subprocess.run(["git", "init", "-q"], cwd=self.project, env=env,
                       capture_output=True)
        (self.project / "a.txt").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.project, env=env,
                       capture_output=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.project,
                       env=env, capture_output=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _find_outcome(self, result, cid):
        return next(o for o in result.outcomes if o.checker_id == cid)

    def test_unadopted_domains_are_skipped_not_pass(self):
        result = run_governance(self.config, only=DOMAIN_IDS)
        # registry-driven domains with no registry adopted -> SKIPPED
        for cid in ["arch_role", "business", "contract", "debt", "security",
                    "behavior"]:
            out = self._find_outcome(result, cid)
            self.assertEqual(out.state, GateState.SKIPPED, f"{cid}: {out.reason}")
        # nothing blocking when no domain is adopted
        self.assertNotIn(result.overall, (GateState.FAIL, GateState.BLOCKED))

    def test_malformed_business_registry_blocks_end_to_end(self):
        reg = self.project / ".aegis" / "governance" / "registries"
        reg.mkdir(parents=True)
        (reg / "business.yaml").write_text("invariants: [\n", encoding="utf-8")
        result = run_governance(self.config, only=["business"])
        out = self._find_outcome(result, "business")
        self.assertEqual(out.state, GateState.BLOCKED, out.reason)
        self.assertEqual(result.overall, GateState.BLOCKED)

    def test_cli_status_lists_all_checkers(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "aegis.py"), "status",
             "--config", str(self.config)],
            capture_output=True, text=True, cwd=self.project)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for cid in CORE_IDS + DOMAIN_IDS:
            self.assertIn(cid, proc.stdout)


if __name__ == "__main__":
    unittest.main()
