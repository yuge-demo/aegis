"""WP-D Code-Quality Governance — empirical tests for scripts/quality-check.py.

Style mirrors test_engine.py / test_mapper_check.py: tempfile fixtures, REAL
subprocess execution of the checker, REAL temporary git repositories with
crafted commit history for change-coupling tests, artifact read-back, and
importlib loading of the hyphenated script. No mocks on the execution path.

Coverage: cross-module change coupling (+ same-module / threshold / support
controls), hotspots, baseline trend regression, duplication heuristic,
complexity density proxy (not LOC), registry absent=SKIPPED, malformed=BLOCKED,
clean=COMPLETED, non-git / empty-history / corrupt-baseline fail-closed UNKNOWN
(never PASS), blocking exit 2, --json artifact parity, pure-logic unit checks.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS_ROOT = HERE.parent
sys.path.insert(0, str(AEGIS_ROOT))

SCRIPT = AEGIS_ROOT / "scripts" / "quality-check.py"
_spec = importlib.util.spec_from_file_location("quality_check_under_test", SCRIPT)
qc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qc)

from core.models import Module                      # noqa: E402
from core.engine.run import run_governance          # noqa: E402
from core.quality import baseline as qbaseline      # noqa: E402
from core.quality import complexity as qcomplexity  # noqa: E402
from core.quality import duplication as qdup        # noqa: E402
from core.quality import git_history as qgit        # noqa: E402
from core.quality import registry as qregistry      # noqa: E402

ARTIFACT_REL = ".aegis/assessments/quality/quality-scan.json"
BASELINE_REL = ".aegis/assessments/quality/quality-baseline.json"
REGISTRY_REL = ".aegis/governance/registries/quality.yaml"

GIT_ENV = dict(os.environ,
               GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0")

CONFIG_TEMPLATE = """schema_version: 1
project:
  project_id: {pid}
  project_name: {pid}
  root: ".."
modules:
  - module_id: alpha
    module_path: "alpha"
    kind: {kind}
    source_roots: ["src"]
  - module_id: beta
    module_path: "beta"
    kind: {kind}
    source_roots: ["src"]
governance:
  mode: observe
"""

CLEAN_ALPHA = "def add(a, b):\n    return a + b\n\n\ndef subtract(a, b):\n    return a - b\n"
CLEAN_BETA = "def multiply(a, b):\n    return a * b\n\n\ndef divide(a, b):\n    return a / b\n"

COPY_BODY = (
    "    first_value = record.alpha\n"
    "    second_value = record.beta\n"
    "    combined_value = first_value + second_value\n"
    "    adjusted_value = combined_value * record.factor\n"
    "    normalized_value = adjusted_value - record.offset\n"
    "    result_value = normalized_value / record.scale\n"
    "    return result_value\n"
)

TANGLED_PY = (
    "def tangled(value):\n"
    "    if value > 0:\n"
    "        if value > 1:\n"
    "            for index in range(value):\n"
    "                while index > 0:\n"
    "                    if index % 2 == 0:\n"
    "                        index -= 1\n"
    "    value += 1\n"
    "    return value\n"
)


def long_low_py() -> str:
    lines = ["def long_low(items):"]
    for i in range(24):
        lines.append(f"    total_{i} = items[{i}]")
    lines.append("    if items:")
    lines.append("        total_0 = 1")
    lines.append("    return total_0")
    return "\n".join(lines) + "\n"


def make_registry(cc_min=3, cc_sev="advisory", cc_enabled=True, min_support=0.0,
                  hotspot_min=5, dup_lines=6, dup_tokens=30, density=0.30,
                  min_func_lines=8, regression_sev="advisory", tolerance=0.0,
                  baseline_enabled=True, max_commits=200,
                  phd_sev="advisory", phd_enabled=True) -> str:
    return f"""version: 1
checker: quality
settings:
  change_coupling:
    enabled: {str(cc_enabled).lower()}
    max_commits: {max_commits}
    min_cochange_commits: {cc_min}
    min_support: {min_support}
    cross_module_severity: {cc_sev}
  hotspots:
    enabled: true
    min_changes: {hotspot_min}
    top: 20
    severity: advisory
  duplication:
    enabled: true
    min_block_lines: {dup_lines}
    min_block_tokens: {dup_tokens}
    severity: advisory
  private_helper_dup:
    enabled: {str(phd_enabled).lower()}
    min_arity: 1
    severity: {phd_sev}
  complexity:
    enabled: true
    max_branch_density: {density}
    min_function_lines: {min_func_lines}
    severity: advisory
  baseline:
    enabled: {str(baseline_enabled).lower()}
    path: {BASELINE_REL}
    regression_severity: {regression_sev}
    tolerance: {tolerance}
"""


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(cwd), *args],
                            capture_output=True, text=True, env=GIT_ENV)
    assert result.returncode == 0, f"git {args} failed: {result.stderr}"
    return result.stdout.strip()


class QualityProject:
    """Tempfile project: real git repo + frozen-config-shaped YAML + registry."""

    def __init__(self, pid: str = "qfixture", git_repo: bool = True,
                 kind: str = "python"):
        self.tmp = Path(tempfile.mkdtemp(prefix=f"wpd_{pid}_"))
        self.pid = pid
        (self.tmp / ".aegis").mkdir(parents=True)
        (self.tmp / "alpha" / "src").mkdir(parents=True)
        (self.tmp / "beta" / "src").mkdir(parents=True)
        if git_repo:
            git(self.tmp, "init", "-q", "-b", "main")
            git(self.tmp, "config", "user.email", "fixture@example.com")
            git(self.tmp, "config", "user.name", "Fixture")
            git(self.tmp, "config", "commit.gpgsign", "false")
        self.put(".aegis/aegis-project.yaml",
                 CONFIG_TEMPLATE.format(pid=pid, kind=kind))

    def put(self, rel: str, content: str) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def commit(self, files: dict, msg: str) -> None:
        for rel, content in files.items():
            self.put(rel, content)
        git(self.tmp, "add", "--", *files.keys())
        git(self.tmp, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", msg)

    def write_registry(self, text: str) -> None:
        self.put(REGISTRY_REL, text)

    def run(self, *extra: str):
        cfg = self.tmp / ".aegis/aegis-project.yaml"
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config", str(cfg), *extra],
            capture_output=True, text=True, cwd=self.tmp)
        artifact_path = self.tmp / ARTIFACT_REL
        artifact = (json.loads(artifact_path.read_text(encoding="utf-8"))
                    if artifact_path.is_file() else None)
        return result.returncode, result.stdout, result.stderr, artifact

    def baseline_bytes(self):
        path = self.tmp / BASELINE_REL
        return path.read_bytes() if path.is_file() else None


def clean_history(project: QualityProject) -> None:
    """Three commits, every pair below threshold, every file below hotspot."""
    project.commit({"alpha/src/alpha_one.py": CLEAN_ALPHA,
                    "beta/src/beta_one.py": CLEAN_BETA}, "initial")
    project.commit({"alpha/src/alpha_one.py": CLEAN_ALPHA + "# touch\n"}, "touch a")
    project.commit({"beta/src/beta_one.py": CLEAN_BETA + "# touch\n"}, "touch b")


def findings_of(artifact: dict, classification: str) -> list:
    return [f for f in artifact["findings"]
            if f["classification"] == classification]


class ChangeCouplingTests(unittest.TestCase):
    def _coupling_project(self, **registry_kwargs) -> QualityProject:
        project = QualityProject("coupling")
        project.write_registry(make_registry(hotspot_min=50, **registry_kwargs))
        project.commit({
            "alpha/src/shared_a.py": "def shared_a():\n    return 1\n",
            "beta/src/shared_b.py": "def shared_b():\n    return 2\n",
            "alpha/src/inner_1.py": "def inner_one():\n    return 1\n",
            "alpha/src/inner_2.py": "def inner_two():\n    return 2\n",
        }, "initial")
        for i in range(4):
            project.commit({
                "alpha/src/shared_a.py":
                    f"def shared_a():\n    return 1\n# revision {i}\n",
                "beta/src/shared_b.py":
                    f"def shared_b():\n    return 2\n# revision {i}\n",
            }, f"cross co-change {i}")
        for i in range(4):
            project.commit({
                "alpha/src/inner_1.py":
                    f"def inner_one():\n    return 1\n# inner {i}\n",
                "alpha/src/inner_2.py":
                    f"def inner_two():\n    return 2\n# inner {i}\n",
            }, f"same-module co-change {i}")
        return project

    def test_cross_module_pair_detected(self):
        project = self._coupling_project()
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["execution_status"], "COMPLETED_WITH_FINDINGS")
        cross = findings_of(artifact, "CROSS_MODULE_COUPLING")
        self.assertEqual(len(cross), 1)
        evidence = cross[0]["evidence"]
        self.assertEqual(evidence["file_a"], "alpha/src/shared_a.py")
        self.assertEqual(evidence["file_b"], "beta/src/shared_b.py")
        self.assertEqual(evidence["module_a"], "alpha")
        self.assertEqual(evidence["module_b"], "beta")
        self.assertEqual(evidence["cochange_commits"], 5)
        self.assertEqual(evidence["support"], 1.0)
        self.assertEqual(cross[0]["severity"], "advisory")
        # same-module pair co-changed just as often but is NOT cross-module
        self.assertEqual(artifact["metrics"]["same_module_coupling_pairs"], 1)
        self.assertEqual(artifact["metrics"]["cross_module_coupling_pairs"], 1)
        self.assertEqual(artifact["git"]["commits_analyzed"], 9)

    def test_cross_module_blocking_severity_exits_2(self):
        project = self._coupling_project(cc_sev="blocking")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 2, err)
        self.assertEqual(artifact["execution_status"], "COMPLETED_WITH_FINDINGS")
        cross = findings_of(artifact, "CROSS_MODULE_COUPLING")
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0]["severity"], "blocking")

    def test_below_threshold_not_flagged(self):
        project = self._coupling_project(cc_min=6)
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "CROSS_MODULE_COUPLING"), [])
        self.assertEqual(artifact["metrics"]["cross_module_coupling_pairs"], 0)

    def test_support_threshold_filters_one_sided_pairs(self):
        # both files also change alone 6 times: support = 4 / 10 = 0.4
        project = QualityProject("support")
        project.write_registry(make_registry(hotspot_min=50, min_support=0.9,
                                             baseline_enabled=False))
        project.commit({
            "alpha/src/shared_a.py": "def shared_a():\n    return 1\n",
            "beta/src/shared_b.py": "def shared_b():\n    return 2\n",
        }, "initial")
        for i in range(3):
            project.commit({
                "alpha/src/shared_a.py":
                    f"def shared_a():\n    return 1\n# rev {i}\n",
                "beta/src/shared_b.py":
                    f"def shared_b():\n    return 2\n# rev {i}\n",
            }, f"co {i}")
        for i in range(6):
            project.commit({"beta/src/shared_b.py":
                            f"def shared_b():\n    return 2\n# solo {i}\n"},
                           f"solo b {i}")
        for i in range(6):
            project.commit({"alpha/src/shared_a.py":
                            f"def shared_a():\n    return 1\n# solo {i}\n"},
                           f"solo a {i}")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "CROSS_MODULE_COUPLING"), [])
        # lowering the support threshold surfaces the same pair
        project.write_registry(make_registry(hotspot_min=50, min_support=0.3,
                                             baseline_enabled=False))
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        cross = findings_of(artifact, "CROSS_MODULE_COUPLING")
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0]["evidence"]["support"], 0.4)


class HotspotTests(unittest.TestCase):
    def test_hotspot_detected(self):
        project = QualityProject("hotspot")
        project.write_registry(make_registry())
        project.commit({"alpha/src/busy.py": "def busy():\n    return 0\n"},
                       "initial")
        for i in range(5):
            project.commit({"alpha/src/busy.py":
                            f"def busy():\n    return 0\n# revision {i}\n"},
                           f"change {i}")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)  # advisory by default
        self.assertEqual(artifact["execution_status"], "COMPLETED_WITH_FINDINGS")
        hot = findings_of(artifact, "HOTSPOT")
        self.assertEqual(len(hot), 1)
        self.assertEqual(hot[0]["evidence"]["file"], "alpha/src/busy.py")
        self.assertEqual(hot[0]["evidence"]["changes"], 6)
        self.assertEqual(artifact["metrics"]["hotspot_count"], 1)
        self.assertEqual(findings_of(artifact, "CROSS_MODULE_COUPLING"), [])


class DuplicationTests(unittest.TestCase):
    def test_cross_file_duplicate_block_detected(self):
        project = QualityProject("dup")
        project.write_registry(make_registry())
        project.commit({
            "alpha/src/copy_one.py": "def compute_one(record):\n" + COPY_BODY,
            "beta/src/copy_two.py": "def compute_two(record):\n" + COPY_BODY,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        dup = findings_of(artifact, "DUPLICATE_BLOCK")
        self.assertEqual(len(dup), 1)
        evidence = dup[0]["evidence"]
        files = {loc["file"] for loc in evidence["locations"]}
        self.assertEqual(files, {"alpha/src/copy_one.py", "beta/src/copy_two.py"})
        self.assertEqual(evidence["block_lines"], 7)
        self.assertIn("heuristic", evidence["heuristic"])
        self.assertEqual(dup[0]["severity"], "advisory")
        self.assertEqual(artifact["metrics"]["duplicate_block_groups"], 1)

    def test_same_file_repeat_is_not_a_finding(self):
        project = QualityProject("dupself")
        project.write_registry(make_registry())
        project.commit({
            "alpha/src/repeat.py":
                "def compute_one(record):\n" + COPY_BODY
                + "\n\ndef compute_two(record):\n" + COPY_BODY,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["execution_status"], "COMPLETED")
        self.assertEqual(findings_of(artifact, "DUPLICATE_BLOCK"), [])


class ComplexityTests(unittest.TestCase):
    def test_density_flagged_but_long_low_density_not(self):
        project = QualityProject("complexity")
        project.write_registry(make_registry())
        project.commit({
            "alpha/src/tangled.py": TANGLED_PY,
            "beta/src/long_low.py": long_low_py(),
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        flagged = findings_of(artifact, "COMPLEXITY_PROXY")
        self.assertEqual(len(flagged), 1)
        evidence = flagged[0]["evidence"]
        self.assertEqual(evidence["file"], "alpha/src/tangled.py")
        self.assertEqual(evidence["name"], "tangled")
        self.assertEqual(evidence["branch_points"], 5)
        self.assertEqual(evidence["body_lines"], 8)
        self.assertAlmostEqual(evidence["density"], 0.625, places=3)
        self.assertIn("NOT a mandate to split", flagged[0]["message"])
        # the long function has MORE lines but low density -> not flagged
        self.assertEqual(artifact["metrics"]["functions_analyzed"], 2)
        self.assertEqual(artifact["metrics"]["high_complexity_functions"], 1)

    def test_java_method_density_detected(self):
        project = QualityProject("javacx", kind="java")
        project.write_registry(make_registry())
        java = (
            "public class T {\n"
            "    public int t(int x) {\n"
            "        if (x > 0) {\n"
            "            if (x > 1) {\n"
            "                for (int i = 0; i < x; i++) {\n"
            "                    while (i > 0) {\n"
            "                        if (i % 2 == 0) {\n"
            "                            i--;\n"
            "                        }\n"
            "                    }\n"
            "                }\n"
            "            }\n"
            "        }\n"
            "        return x;\n"
            "    }\n"
            "}\n"
        )
        project.commit({"alpha/src/T.java": java}, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        flagged = findings_of(artifact, "COMPLEXITY_PROXY")
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["evidence"]["name"], "t")
        self.assertGreater(flagged[0]["evidence"]["density"], 0.30)


class BaselineTrendTests(unittest.TestCase):
    def test_parallel_engine_scans_cannot_publish_a_project_baseline(self):
        project = QualityProject("readonly")
        project.write_registry(make_registry())
        clean_history(project)
        cfg = project.tmp / ".aegis/aegis-project.yaml"

        def compare(_):
            result = run_governance(cfg, only=["quality"])
            path = project.tmp / result.evidence["artifacts"]["quality"]
            self.assertIn(result.run_id, path.parts)
            return json.loads(path.read_text())["baseline"]["action"]

        def check_read_only(action):
            before = project.baseline_bytes()
            with ThreadPoolExecutor(max_workers=2) as pool:
                actions = list(pool.map(compare, range(2)))
            self.assertEqual(project.baseline_bytes(), before)
            self.assertEqual(actions, [action, action])

        check_read_only("would_establish")
        self.assertEqual(project.run()[3]["baseline"]["action"], "established")
        check_read_only("would_update")
        project.write_registry(make_registry(hotspot_min=6))
        check_read_only("would_reestablish")

    def test_first_run_establishes_baseline(self):
        project = QualityProject("baseest")
        project.write_registry(make_registry())
        clean_history(project)
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["baseline"]["action"], "established")
        baseline_path = project.tmp / BASELINE_REL
        self.assertTrue(baseline_path.is_file())
        doc = json.loads(baseline_path.read_text(encoding="utf-8"))
        self.assertEqual(doc["schema_version"], 1)
        self.assertEqual(doc["metrics"]["cross_module_coupling_pairs"], 0)
        self.assertIn("settings_fingerprint", doc)

    def _regression_project(self, regression_sev: str) -> QualityProject:
        project = QualityProject("basereg")
        project.write_registry(make_registry(hotspot_min=50,
                                             regression_sev=regression_sev))
        clean_history(project)
        code, _, err, artifact = project.run()
        assert code == 0, err
        assert artifact["baseline"]["action"] == "established"
        # introduce cross-module coupling after the baseline was captured
        for i in range(4):
            project.commit({
                "alpha/src/reg_a.py":
                    f"def reg_a():\n    return {i}\n",
                "beta/src/reg_b.py":
                    f"def reg_b():\n    return {i}\n",
            }, f"regression co-change {i}")
        return project

    def test_regression_flagged_blocking_and_baseline_kept(self):
        project = self._regression_project("blocking")
        before = project.baseline_bytes()
        code, _, err, artifact = project.run()
        self.assertEqual(code, 2, err)
        regressions = findings_of(artifact, "QUALITY_REGRESSION")
        self.assertEqual(len(regressions), 1)
        self.assertEqual(regressions[0]["evidence"]["metric"],
                         "cross_module_coupling_pairs")
        self.assertEqual(regressions[0]["evidence"]["baseline"], 0)
        self.assertEqual(regressions[0]["evidence"]["current"], 1)
        self.assertEqual(regressions[0]["severity"], "blocking")
        self.assertEqual(artifact["baseline"]["action"], "kept")
        self.assertEqual(project.baseline_bytes(), before)  # not overwritten

    def test_regression_advisory_exits_0(self):
        project = self._regression_project("advisory")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(findings_of(artifact, "QUALITY_REGRESSION")), 1)
        self.assertEqual(artifact["baseline"]["action"], "kept")

    def test_improvement_updates_baseline(self):
        project = QualityProject("baseimp")
        project.write_registry(make_registry(hotspot_min=50))
        project.commit({
            "alpha/src/copy_one.py": "def compute_one(record):\n" + COPY_BODY,
            "beta/src/copy_two.py": "def compute_two(record):\n" + COPY_BODY,
        }, "initial")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["metrics"]["duplicate_block_groups"], 1)
        # remove the duplicated file and commit the deletion
        git(project.tmp, "rm", "-q", "--", "beta/src/copy_two.py")
        git(project.tmp, "-c", "core.hooksPath=/dev/null",
            "commit", "-q", "-m", "remove duplicate")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "QUALITY_REGRESSION"), [])
        self.assertEqual(artifact["baseline"]["action"], "updated")
        doc = json.loads((project.tmp / BASELINE_REL).read_text(encoding="utf-8"))
        self.assertEqual(doc["metrics"]["duplicate_block_groups"], 0)

    def test_settings_change_reestablishes_with_advisory_note(self):
        project = QualityProject("baseset")
        project.write_registry(make_registry())
        clean_history(project)
        code, _, err, _ = project.run()
        self.assertEqual(code, 0, err)
        project.write_registry(make_registry(hotspot_min=6))
        code, _, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["baseline"]["action"], "reestablished")
        notes = findings_of(artifact, "BASELINE_SETTINGS_CHANGED")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["severity"], "advisory")

    def test_corrupt_baseline_fail_closed_unknown(self):
        project = QualityProject("basecorrupt")
        project.write_registry(make_registry())
        clean_history(project)
        project.put(BASELINE_REL, "this is not json {{{")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 3, err)
        self.assertEqual(artifact["execution_status"], "UNKNOWN")
        unknown = findings_of(artifact, "UNKNOWN")
        self.assertEqual(len(unknown), 1)
        self.assertEqual(unknown[0]["evidence"]["code"], "BASELINE_UNREADABLE")
        self.assertEqual(artifact["baseline"]["action"], "unavailable")
        # corrupt file preserved, never silently overwritten
        self.assertEqual((project.tmp / BASELINE_REL).read_text(encoding="utf-8"),
                         "this is not json {{{")


class FailClosedTests(unittest.TestCase):
    def test_registry_absent_skipped_exit_0(self):
        project = QualityProject("absent")
        clean_history(project)
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["execution_status"], "SKIPPED")
        self.assertEqual(artifact["findings"], [])
        self.assertEqual(artifact["summary"]["findings_count"], 0)
        self.assertIsNotNone(artifact)  # artifact still written

    def test_malformed_registry_blocked_exit_4(self):
        project = QualityProject("malformed")
        clean_history(project)
        bad_registries = [
            "version: 1\nsettings: [a, b]\n",
            "version: 2\nsettings: {}\n",
            "version: 1\nsettings:\n  change_coupling:\n"
            "    min_cochange_commits: -3\n",
            "version: 1\nsettings:\n  change_coupling:\n"
            "    cross_module_severity: catastrophic\n",
            "version: 1\nsettings:\n  mystery_domain:\n    enabled: true\n",
            "version: 1\nsettings:\n  baseline:\n    path: ../escape.json\n",
            "version: 1\nsettings: {\n",
            "version: 1\nsettings:\n  hotspots:\n    min_changes: many\n",
            "- just\n- a list\n",
        ]
        for text in bad_registries:
            with self.subTest(registry=text.splitlines()[0]):
                project.write_registry(text)
                code, out, err, artifact = project.run()
                self.assertEqual(code, 4, f"{text!r} -> {out} {err}")
                self.assertEqual(artifact["execution_status"], "BLOCKED")
                self.assertTrue(artifact["reasons"])
                self.assertEqual(artifact["summary"]["findings_count"], 0)

    def test_explicit_registry_missing_blocked(self):
        project = QualityProject("explicitmiss")
        clean_history(project)
        code, _, err, artifact = project.run(
            "--registry", str(project.tmp / "no-such-registry.yaml"))
        self.assertEqual(code, 4, err)
        self.assertEqual(artifact["execution_status"], "BLOCKED")

    def test_explicit_registry_alternate_location_evaluates(self):
        project = QualityProject("explicitok")
        clean_history(project)
        custom = project.put("custom-quality.yaml", make_registry())
        code, _, err, artifact = project.run("--registry", str(custom))
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["execution_status"], "COMPLETED")
        self.assertEqual(artifact["registry_path"], str(custom.resolve()))

    def test_non_git_directory_fail_closed_unknown(self):
        project = QualityProject("nogit", git_repo=False)
        project.write_registry(make_registry())
        project.put("alpha/src/alpha_one.py", CLEAN_ALPHA)
        project.put("beta/src/beta_one.py", CLEAN_BETA)
        code, out, err, artifact = project.run()
        self.assertEqual(code, 3, err)
        self.assertNotEqual(artifact["execution_status"], "COMPLETED")
        self.assertEqual(artifact["execution_status"], "UNKNOWN")
        self.assertGreaterEqual(artifact["summary"]["unknown_count"], 1)
        unknown = findings_of(artifact, "UNKNOWN")
        self.assertEqual(unknown[0]["evidence"]["code"], "GIT_HISTORY_UNAVAILABLE")
        self.assertFalse(artifact["git"]["available"])

    def test_empty_git_history_fail_closed_unknown(self):
        project = QualityProject("emptyhist")  # git init, zero commits
        project.write_registry(make_registry())
        project.put("alpha/src/alpha_one.py", CLEAN_ALPHA)
        project.put("beta/src/beta_one.py", CLEAN_BETA)
        code, _, err, artifact = project.run()
        self.assertEqual(code, 3, err)
        self.assertEqual(artifact["execution_status"], "UNKNOWN")
        self.assertGreaterEqual(artifact["summary"]["unknown_count"], 1)

    def test_zero_scannable_files_blocked(self):
        project = QualityProject("zeroscan")
        project.write_registry(make_registry())
        # commits exist, but no file lives under any declared source root
        project.commit({"stray.py": "def stray():\n    return 0\n"}, "stray")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 4, err)
        self.assertEqual(artifact["execution_status"], "BLOCKED")
        self.assertEqual(artifact["summary"]["scanned_files"], 0)

    def test_invalid_config_blocked(self):
        project = QualityProject("badcfg")
        project.write_registry(make_registry())
        project.put(".aegis/aegis-project.yaml",
                    "schema_version: 1\nproject:\n  project_id: badcfg\n")
        code, _, err, artifact = project.run()
        self.assertEqual(code, 4, err)
        self.assertEqual(artifact["execution_status"], "BLOCKED")
        self.assertTrue(artifact["config_issues"])


class CleanAndArtifactTests(unittest.TestCase):
    def test_clean_project_completed_exit_0(self):
        project = QualityProject("clean")
        project.write_registry(make_registry())
        clean_history(project)
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(artifact["execution_status"], "COMPLETED")
        self.assertEqual(artifact["findings"], [])
        self.assertEqual(artifact["summary"],
                         {"scanned_files": 2, "findings_count": 0,
                          "unknown_count": 0})
        self.assertEqual(set(artifact["summary"].keys()),
                         {"scanned_files", "findings_count", "unknown_count"})
        self.assertTrue(artifact["git"]["available"])
        self.assertEqual(artifact["git"]["commits_analyzed"], 3)

    def test_json_flag_stdout_equals_artifact(self):
        project = QualityProject("jsonout")
        project.write_registry(make_registry())
        clean_history(project)
        code, out, err, artifact = project.run("--json")
        self.assertEqual(code, 0, err)
        printed = json.loads(out)
        self.assertEqual(printed, artifact)

    def test_exit_code_mapping(self):
        def report_with(status, severity=None):
            report = {"execution_status": status, "findings": []}
            if severity:
                report["findings"] = [{"severity": severity}]
            return report
        self.assertEqual(qc.exit_code(report_with("COMPLETED")), 0)
        self.assertEqual(qc.exit_code(report_with("SKIPPED")), 0)
        self.assertEqual(qc.exit_code(
            report_with("COMPLETED_WITH_FINDINGS", "advisory")), 0)
        self.assertEqual(qc.exit_code(
            report_with("COMPLETED_WITH_FINDINGS", "blocking")), 2)
        self.assertEqual(qc.exit_code(report_with("UNKNOWN")), 3)
        self.assertEqual(qc.exit_code(report_with("BLOCKED")), 4)


class PureLogicTests(unittest.TestCase):
    """Direct calls into production helpers — no mocks, no reimplementation."""

    def test_cochange_counts_and_frequencies(self):
        commits = [("h1", ("a.py", "b.py")), ("h2", ("a.py", "b.py")),
                   ("h3", ("a.py",))]
        pairs, oversized = qgit.cochange_counts(commits)
        self.assertEqual(pairs, {("a.py", "b.py"): 2})
        self.assertEqual(oversized, 0)
        self.assertEqual(qgit.change_frequencies(commits),
                         {"a.py": 3, "b.py": 2})

    def test_oversized_commit_skipped_for_pairing(self):
        many = tuple(f"f{i}.py" for i in range(qgit.MAX_FILES_PER_COMMIT + 1))
        commits = [("h1", many), ("h2", ("a.py", "b.py"))]
        pairs, oversized = qgit.cochange_counts(commits)
        self.assertEqual(oversized, 1)
        self.assertEqual(pairs, {("a.py", "b.py"): 1})
        self.assertEqual(qgit.change_frequencies(commits)["f0.py"], 1)

    def test_module_for_longest_prefix_wins(self):
        root = Path("/tmp/wp-fake-root")
        modules = (
            Module(module_id="outer", module_path=root / "alpha", kind="python"),
            Module(module_id="inner", module_path=root / "alpha" / "sub",
                   kind="python"),
        )
        self.assertEqual(
            qgit.module_for("alpha/src/f.py", modules, root), "outer")
        self.assertEqual(
            qgit.module_for("alpha/sub/f.py", modules, root), "inner")
        self.assertIsNone(qgit.module_for("elsewhere/f.py", modules, root))

    def test_normalize_lines_skips_noise_keeps_line_numbers(self):
        text = ("// comment\n"
                "\n"
                "{\n"
                "int x   =  1;\n"
                "# another comment\n"
                "}\n")
        kept = qdup.normalize_lines(text)
        self.assertEqual(len(kept), 1)
        lineno, normalized, tokens = kept[0]
        self.assertEqual(lineno, 4)
        self.assertEqual(normalized, "int x = 1;")
        self.assertGreaterEqual(tokens, 4)

    def test_branch_points_ignores_strings_and_comments(self):
        source = ('def f(x):\n'
                  '    s = "if for while && ||"\n'
                  '    # if for while\n'
                  '    if x and (x > 0 or x < 2):\n'
                  '        return x\n')
        masked = qcomplexity._mask_strings_comments(source, line_comment="#")
        # python 'and'/'or' are not in the keyword set; only the real 'if' counts
        self.assertEqual(qcomplexity.branch_points(masked), 1)
        c_source = ('int f(int x) {\n'
                    '    // if for while\n'
                    '    const char* s = "if for";\n'
                    '    if (x > 0 && x < 2 || x == 3) { return x; }\n'
                    '}\n')
        masked_c = qcomplexity._mask_strings_comments(c_source)
        self.assertEqual(qcomplexity.branch_points(masked_c), 3)  # if, &&, ||

    def test_compare_metrics_tolerance(self):
        base = {key: 2 for key in qbaseline.TRACKED_METRICS}
        current = dict(base, cross_module_coupling_pairs=3)
        self.assertEqual(
            len(qbaseline.compare_metrics(current, base, tolerance=0.0)), 1)
        # 3 <= 2 + 0.5*2 = 3 -> within tolerance
        self.assertEqual(
            qbaseline.compare_metrics(current, base, tolerance=0.5), [])
        current["cross_module_coupling_pairs"] = 4
        self.assertEqual(
            len(qbaseline.compare_metrics(current, base, tolerance=0.5)), 1)

    def test_registry_defaults_and_validation(self):
        settings, issues = qregistry.validate_registry(
            {"version": 1, "settings": {}}, Path("/tmp/wp-fake-root"))
        self.assertEqual(issues, [])
        self.assertEqual(settings["change_coupling"]["min_cochange_commits"], 3)
        self.assertEqual(settings["change_coupling"]["cross_module_severity"],
                         "advisory")
        self.assertEqual(settings["baseline"]["regression_severity"], "advisory")
        _, issues = qregistry.validate_registry(
            {"version": 1, "settings": {"hotspots": {"min_changes": 0}}},
            Path("/tmp/wp-fake-root"))
        self.assertTrue(any("min_changes" in issue for issue in issues))
        _, issues = qregistry.validate_registry(
            {"version": 1, "settings": {"change_coupling": {"min_support": 1.5}}},
            Path("/tmp/wp-fake-root"))
        self.assertTrue(any("min_support" in issue for issue in issues))

    def test_example_registry_shipped_is_valid(self):
        example = AEGIS_ROOT / "governance" / "registries" / "quality.yaml"
        settings, issues = qregistry.load_registry(example, AEGIS_ROOT)
        self.assertEqual(issues, [])
        self.assertEqual(settings["change_coupling"]["cross_module_severity"],
                         "advisory")


JAVA_HELPER_A = (
    "package demo.alpha;\n"
    "public class AlphaService {\n"
    "    private Long toLong(Object value) {\n"
    "        return value == null ? null : Long.valueOf(value.toString());\n"
    "    }\n"
    "}\n"
)

JAVA_HELPER_B = (
    "package demo.beta;\n"
    "public class BetaService {\n"
    "    private Long toLong(Object value) {\n"
    "        return value == null ? null : ((Number) value).longValue();\n"
    "    }\n"
    "}\n"
)


class PrivateHelperDupTests(unittest.TestCase):
    def test_cross_class_duplicate_helper_detected(self):
        project = QualityProject("phdup", kind="java")
        project.write_registry(make_registry())
        project.commit({
            "alpha/src/AlphaService.java": JAVA_HELPER_A,
            "beta/src/BetaService.java": JAVA_HELPER_B,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        helpers = findings_of(artifact, "DUPLICATE_HELPER")
        self.assertEqual(len(helpers), 1)
        self.assertEqual(helpers[0]["rule_id"], "EQ-17")
        self.assertEqual(helpers[0]["severity"], "advisory")
        evidence = helpers[0]["evidence"]
        self.assertEqual(evidence["helper"], "toLong#1")
        self.assertEqual(evidence["class_count"], 2)
        files = {loc["file"] for loc in evidence["locations"]}
        self.assertEqual(files, {"alpha/src/AlphaService.java",
                                 "beta/src/BetaService.java"})
        self.assertIn("reuse", helpers[0]["message"])
        self.assertEqual(artifact["metrics"]["private_helper_dup_groups"], 1)
        self.assertEqual(
            artifact["metrics"]["private_helper_dup_stats"]["files_scanned"], 2)

    def test_same_file_repeats_are_not_findings(self):
        # same-name private methods in ONE class are not a cross-class signal
        project = QualityProject("phdsame", kind="java")
        project.write_registry(make_registry())
        java = (
            "public class One {\n"
            "    private Long toLong(Object value) { return null; }\n"
            "    private Long toLong(String value) { return null; }\n"
            "}\n"
        )
        project.commit({"alpha/src/One.java": java}, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "DUPLICATE_HELPER"), [])

    def test_different_arity_is_not_a_match(self):
        # toLong#1 vs toLong#2 differ in arity -> no group
        project = QualityProject("phdarity", kind="java")
        project.write_registry(make_registry())
        java_b = (
            "public class BetaService {\n"
            "    private Long toLong(Object value, Long fallback) {\n"
            "        return fallback;\n"
            "    }\n"
            "}\n"
        )
        project.commit({
            "alpha/src/AlphaService.java": JAVA_HELPER_A,
            "beta/src/BetaService.java": java_b,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "DUPLICATE_HELPER"), [])

    def test_blocking_severity_fails_delivery(self):
        project = QualityProject("phdblock", kind="java")
        project.write_registry(make_registry(phd_sev="blocking"))
        project.commit({
            "alpha/src/AlphaService.java": JAVA_HELPER_A,
            "beta/src/BetaService.java": JAVA_HELPER_B,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 2, err)
        helpers = findings_of(artifact, "DUPLICATE_HELPER")
        self.assertEqual(len(helpers), 1)
        self.assertEqual(helpers[0]["severity"], "blocking")

    def test_disabled_check_emits_no_findings(self):
        project = QualityProject("phdoff", kind="java")
        project.write_registry(make_registry(phd_enabled=False))
        project.commit({
            "alpha/src/AlphaService.java": JAVA_HELPER_A,
            "beta/src/BetaService.java": JAVA_HELPER_B,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "DUPLICATE_HELPER"), [])
        self.assertNotIn("private_helper_dup_groups", artifact["metrics"])

    def test_zero_parameter_methods_are_ignored(self):
        # getter-style private helpers are noise; min_arity default 1 skips them
        project = QualityProject("phdzero", kind="java")
        project.write_registry(make_registry())
        java_b = (
            "public class BetaService {\n"
            "    private Long cacheValue() { return 1L; }\n"
            "}\n"
        )
        java_a = (
            "public class AlphaService {\n"
            "    private Long cacheValue() { return 2L; }\n"
            "}\n"
        )
        project.commit({
            "alpha/src/AlphaService.java": java_a,
            "beta/src/BetaService.java": java_b,
        }, "initial")
        code, out, err, artifact = project.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(findings_of(artifact, "DUPLICATE_HELPER"), [])


if __name__ == "__main__":
    unittest.main()
