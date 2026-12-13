"""End-to-end Java, Vue, and Python workspace behavior."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from core.engine.run import run_governance
from core.loader import load_config_or_raise
from tests.java_fixture import build_java_project, git_init_commit

CLI = Path(__file__).resolve().parents[1] / "scripts/aegis.py"

PYTHON_CONFIG = """schema_version: 1
project: {project_id: jobs, project_name: Jobs, root: ".."}
technology:
  python: {enabled: true}
modules:
  - module_id: worker
    module_path: "."
    kind: python
    source_roots: ["src"]
    test_roots: ["tests"]
governance:
  mode: observe
  applicable_profiles: [python]
"""


def python_project(root):
    cfg = root / ".aegis/aegis-project.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(PYTHON_CONFIG)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src/job.py").write_text("def increment(x):\n    return x + 1\n")
    (root / "tests/test_job.py").write_text("def test_add():\n    assert 1 + 1 == 2\n")
    git_init_commit(root)
    return cfg


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.py = python_project(self.root / "jobs")
        self.java = build_java_project(self.root / "service", project_id="service")
        self.manifest = self.root / "workspace.yaml"
        self.manifest.write_text("schema_version: 1\nprojects:\n"
                                 "  - jobs/.aegis/aegis-project.yaml\n"
                                 "  - service/.aegis/aegis-project.yaml\n")

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(CLI), *args, "--workspace", str(self.manifest)],
                              capture_output=True, text=True, env=env, cwd=self.root.parent)

    def test_candidate_version_matches_install_lock(self):
        from core.install.lock import AEGIS_VERSION
        p = subprocess.run([sys.executable, str(CLI), "--version"], text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), f"AEGIS {AEGIS_VERSION}")
        self.assertTrue(AEGIS_VERSION.startswith("2.0."))

    def test_python_scope_ignores_local_virtualenv_but_not_parent_named_build(self):
        config = python_project(self.root / "build/worker")
        lib = config.parent.parent / "src/.venv/lib"
        lib.mkdir(parents=True)
        (lib / "vendor.py").write_text("def incomplete(:")
        result = run_governance(config)
        self.assertEqual(result.overall, "PASS", result.issues)
        self.assertEqual(result.evidence["coverage"]["health"]["covered"], 1)

    def test_status_then_run_mixed_and_aggregate_dashboard(self):
        p = self.cli("workspace", "status", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([x["project_id"] for x in json.loads(p.stdout)["projects"]], ["jobs", "service"])
        self.assertFalse((self.py.parent / "state").exists())
        p = self.cli("workspace", "run", "--project-jobs", "2", "--jobs", "3", "--json")
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout[:600])
        result = json.loads(p.stdout)
        self.assertEqual(result["overall"], "PASS")
        jobs, service = result["projects"]
        self.assertEqual(jobs["coverage"]["health"]["covered"], 1)
        self.assertEqual(service["coverage"]["health"]["covered"], 7)
        self.assertNotEqual(jobs["run_id"], service["run_id"])
        html = self.root / "work.html"
        p = self.cli("dashboard", "--out", str(html))
        self.assertEqual(p.returncode, 0, p.stderr)
        for row in (jobs, service):
            self.assertIn(row["run_id"], html.read_text())

    def test_duplicate_id_root_extra_fields_or_ambiguous_pr_fail_before_work(self):
        original = self.manifest.read_text()
        for text in (original + "  - jobs/.aegis/aegis-project.yaml\n",
                     original + "execute: true\n", "schema_version: 1\nprojects: []\n",
                     original + "schema_version: 1\n"):
            self.manifest.write_text(text)
            p = self.cli("workspace", "run")
            self.assertEqual(p.returncode, 1)
            self.assertIn("AEGIS_WORKSPACE_ERROR", p.stderr)
        self.manifest.write_text(original)
        p = self.cli("workspace", "run", env=dict(os.environ, AEGIS_SOURCE_ROOT=str(self.root)))
        self.assertEqual(p.returncode, 1)
        self.py.write_text(PYTHON_CONFIG.replace("project_id: jobs", "project_id: service"))
        self.assertEqual(self.cli("workspace", "run").returncode, 1)
        self.assertFalse((self.java.parent / "state").exists())

    def test_python_parse_failure_blocks_workspace_but_other_project_finishes(self):
        (self.root / "jobs/src/job.py").write_text("def incomplete(:\n")
        p = self.cli("workspace", "run", "--json", "--project-jobs", "2")
        self.assertEqual(p.returncode, 3, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["overall"], "BLOCKED")
        self.assertEqual([r["overall"] for r in result["projects"]], ["BLOCKED", "PASS"])

    def test_distinct_cache_entries_in_a_shared_runtime(self):
        runtime = self.root / "runtime"
        env = dict(os.environ, AEGIS_RUNTIME_ROOT=str(runtime))
        args = ("workspace", "run", "--mode", "incremental", "--cache-dir", str(self.root / "cache"),
                "--project-jobs", "2", "--jobs", "2", "--json")
        for expected_hits in ([0, 0], [1, 7]):
            proc = self.cli(*args, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout[:500])
            rows = json.loads(proc.stdout)["projects"]
            self.assertEqual([row["cache"]["hits"] for row in rows], expected_hits)
            for row in rows:
                trace = json.loads((runtime / row["development_trace"]).read_text())
                self.assertEqual(trace["project_id"], row["project_id"])
                self.assertEqual(trace["trace_id"], trace["verification_evidence"]["trace_id"])
        self.assertFalse((self.java.parent / "state").exists())
        self.assertFalse((self.py.parent / "state").exists())

    def test_python_complexity_and_async_do_not_execute_the_source(self):
        load_config_or_raise(self.py, check_environment=True)
        (self.root / "jobs/src/job.py").write_text(
            'raise RuntimeError("never import me")\nasync def risky(a,b,c,d,e,f):\n' +
            "    if a:\n        return b\n" * 16)
        result = run_governance(self.py, jobs=2)
        self.assertEqual(result.overall, "REVIEW", result.issues)
        report = json.loads((self.root / "jobs" / result.evidence["artifacts"]["health"]).read_text())
        finding, = report["findings"]
        self.assertEqual(finding["language"], "python")
        self.assertEqual(finding["signals"]["complexity"], 17)
        self.assertEqual(finding["signals"]["max_parameters"], 6)
        self.assertEqual(finding["method_count"], 1)

    def test_vue_typescript_and_python_modules_in_one_repo(self):
        self.py.write_text(PYTHON_CONFIG.replace("technology:\n", "technology:\n"
                           "  frontend: {enabled: true, language: typescript, framework: vue}\n")
                           .replace("governance:\n", "  - module_id: client\n    module_path: ui\n"
                                    "    kind: frontend\n    source_roots: [src]\n    test_roots: [tests]\n"
                                    "governance:\n").replace("[python]", "[python, vue-typescript]"))
        ui = self.root / "jobs/ui"
        (ui / "src").mkdir(parents=True)
        (ui / "tests").mkdir()
        (ui / "src/index.ts").write_text("export const main = () => 1;")
        (ui / "src/Main.vue").write_text("<template><div>Hi</div></template>")
        git_init_commit(self.root / "jobs", "add frontend")
        r = run_governance(self.py, jobs=2)
        self.assertEqual(r.overall, "PASS", r.issues)
        self.assertEqual(r.evidence["coverage"]["health"]["covered"], 3)
