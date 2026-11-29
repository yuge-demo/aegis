"""WP-E debt-check behavioural tests.

Style mirrors tests/test_mapper_check.py and tests/test_engine.py:
  * every behavioural test builds a TEMPORARY project (tempfile) and runs the
    REAL scripts/debt-check.py as a subprocess — no mocks, no monkeypatching;
  * assertions are on real exit codes, the written artifact
    (.aegis/assessments/debt/debt-scan.json) and stdout;
  * hyphenated script loaded via importlib only for in-process unit checks;
  * dates are computed relative to date.today() so the suite never rots.

Covers (task acceptance): lifecycle transitions, reintroduction detection
(incl. file-migration fallback), expired exception, overdue review, missing
linkage fail-closed, registry absent = SKIPPED, malformed = BLOCKED,
clean = PASS, plus identity-reuse and artifact-contract checks.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

import yaml

AEGIS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_ROOT))

SCRIPT = AEGIS_ROOT / "scripts" / "debt-check.py"
ARTIFACT_REL = ".aegis/assessments/debt/debt-scan.json"
REGISTRY_REL = ".aegis/governance/registries/debt.yaml"

from core.debt import (  # noqa: E402
    TRANSITIONS,
    load_debt_registry,
    valid_transition,
)
from core.debt.lifecycle import check_debt_lifecycle  # noqa: E402

TODAY = datetime.date.today()
CREATED = (TODAY - datetime.timedelta(days=60)).isoformat()
FUTURE = (TODAY + datetime.timedelta(days=30)).isoformat()
PAST = (TODAY - datetime.timedelta(days=10)).isoformat()

CONFIG = """schema_version: 1
project:
  project_id: debtfixture
  project_name: Debt Fixture
  root: ".."
technology:
  java: {enabled: true, build_tool: maven}
modules:
  - module_id: app
    module_path: "."
    source_roots: ["src"]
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


def debt_item(**over):
    base = {
        "id": "DEBT-0001",
        "title": "Fixture debt",
        "priority": "medium",
        "owner": "team-a",
        "created": CREATED,
        "fix_condition": "remove the hack",
        "review_date": FUTURE,
        "status": "open",
    }
    base.update(over)
    return base


def exception_item(**over):
    base = {
        "id": "EXC-0001",
        "reason": "fixture exception",
        "created": CREATED,
        "expires": FUTURE,
        "review_condition": "re-evaluate at expiry",
        "status": "active",
    }
    base.update(over)
    return base


def registry_text(debts=(), exceptions=()):
    return yaml.safe_dump({"version": 1, "debts": list(debts),
                           "exceptions": list(exceptions)}, sort_keys=False)


def resolved_history(evidence=("test:tests/test_debt_check.py",)):
    return [{"status": "open", "date": CREATED},
            {"status": "resolved", "date": CREATED,
             "evidence": list(evidence)}]


class Project:
    """Temporary fixture project (real files, real checker subprocess)."""

    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aegis-debt-"))
        self.addCleanup = None  # set by the test via track()

    def track(self, testcase):
        testcase.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        return self

    def put(self, rel, text):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def write_config(self):
        return self.put(".aegis/aegis-project.yaml", CONFIG)

    def write_registry(self, text):
        return self.put(REGISTRY_REL, text)

    def run(self, *extra):
        cfg = self.write_config()
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config", str(cfg), *extra],
            capture_output=True, text=True, cwd=str(AEGIS_ROOT), timeout=120)
        art_path = self.tmp / ARTIFACT_REL
        art = json.loads(art_path.read_text()) if art_path.is_file() else None
        return r.returncode, r.stdout, r.stderr, art


def codes(art):
    return {f["classification"] for f in art["findings"]
            if f["severity"] != "info"}


def infos(art):
    return {f["classification"] for f in art["findings"]
            if f["severity"] == "info"}


class TestRegistryAbsent(unittest.TestCase):
    def test_absent_registry_is_skipped_exit0(self):
        p = Project().track(self)
        p.put("src/App.java", "class App {}\n")
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertEqual(art["summary"]["unknown_count"], 0)
        self.assertEqual(art["summary"]["scanned_files"], 0)
        self.assertEqual(json.loads(out), art)  # --json prints the artifact

    def test_text_mode_still_writes_artifact(self):
        p = Project().track(self)
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0, err)
        self.assertIn("[debt-check]", out)
        self.assertIsNotNone(art)
        self.assertEqual(art["execution_status"], "SKIPPED")


class TestMalformedBlocked(unittest.TestCase):
    def _blocked(self, text, expected_code):
        p = Project().track(self)
        p.write_registry(text)
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 4, f"expected BLOCKED exit 4: {err}\n{out}")
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any(expected_code in r for r in art["reasons"]),
                        f"{expected_code} not in {art['reasons']}")
        return art

    def test_yaml_syntax_error(self):
        self._blocked("debts: [unclosed\n", "REGISTRY_PARSE_ERROR")

    def test_missing_required_field(self):
        item = debt_item()
        del item["owner"]
        self._blocked(registry_text([item]), "REGISTRY_MISSING_FIELD")

    def test_bad_status_enum(self):
        self._blocked(registry_text([debt_item(status="done")]),
                      "REGISTRY_BAD_ENUM")

    def test_bad_priority_enum(self):
        self._blocked(registry_text([debt_item(priority="urgent")]),
                      "REGISTRY_BAD_ENUM")

    def test_duplicate_debt_id(self):
        self._blocked(registry_text([debt_item(), debt_item()]),
                      "REGISTRY_DUPLICATE_ID")

    def test_duplicate_id_across_debts_and_exceptions(self):
        self._blocked(registry_text([debt_item()],
                                    [exception_item(id="DEBT-0001")]),
                      "REGISTRY_DUPLICATE_ID")

    def test_bad_date(self):
        self._blocked(registry_text([debt_item(created="not-a-date")]),
                      "REGISTRY_BAD_DATE")

    def test_review_before_created(self):
        self._blocked(registry_text([debt_item(created=FUTURE,
                                               review_date=CREATED)]),
                      "REGISTRY_BAD_DATE")

    def test_invalid_regex_pattern(self):
        item = debt_item(status="resolved", resolution_evidence=["x"],
                         patterns=["("])
        self._blocked(registry_text([item]), "REGISTRY_BAD_PATTERN")

    def test_duplicate_yaml_keys_rejected(self):
        # F-26 reuse: the frozen AEGIS SafeLoader rejects duplicate keys.
        text = ("version: 1\ndebts: []\nexceptions: []\nversion: 2\n")
        self._blocked(text, "REGISTRY_PARSE_ERROR")

    def test_unknown_top_level_key(self):
        self._blocked("version: 1\ndebts: []\nsurprises: []\n",
                      "REGISTRY_UNKNOWN_KEY")

    def test_non_mapping_root(self):
        self._blocked("- just\n- a\n- list\n", "REGISTRY_BAD_TYPE")

    def test_bad_version(self):
        self._blocked("version: 99\ndebts: []\n", "REGISTRY_BAD_VERSION")

    def test_malformed_never_partially_scanned(self):
        # One valid + one invalid item: the whole registry is BLOCKED, the
        # valid item is NOT silently scanned (fail-closed).
        bad = debt_item(id="DEBT-0002", status="bogus")
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(), bad]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 4)
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertEqual(art["summary"]["debts_total"], 0)


class TestCleanPass(unittest.TestCase):
    def test_clean_open_debt_is_completed_exit0(self):
        p = Project().track(self)
        p.put("src/App.java", "class App {}\n")
        p.put("tests/test_app.py", "def test_ok(): pass\n")
        item = debt_item(links={
            "files": ["src/App.java"],
            "tests": ["tests/test_app.py"],
            "adrs": ["ADR-0008"],
            "findings": ["afid1:" + "a" * 64],
        })
        p.write_registry(registry_text([item]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["blocking_count"], 0)
        self.assertEqual(art["summary"]["unknown_count"], 0)
        self.assertEqual(codes(art), set())
        self.assertIn("DEBT_OPEN", infos(art))

    def test_empty_registry_is_completed(self):
        p = Project().track(self)
        p.write_registry(registry_text())
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_finding_ids_reuse_frozen_afid1_identity(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item()]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        for f in art["findings"]:
            self.assertTrue(f["finding_id"].startswith("afid1:"), f)
            self.assertEqual(len(f["finding_id"]), len("afid1:") + 64)

    def test_identity_stable_across_runs(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item()]))
        rc1, _, _, art1 = p.run("--json")
        rc2, _, _, art2 = p.run("--json")
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertEqual([f["finding_id"] for f in art1["findings"]],
                         [f["finding_id"] for f in art2["findings"]])


class TestLifecycle(unittest.TestCase):
    def test_transition_graph_unit(self):
        legal = {("open", "accepted"), ("open", "resolved"),
                 ("accepted", "open"), ("accepted", "resolved"),
                 ("resolved", "reintroduced"),
                 ("reintroduced", "open"), ("reintroduced", "resolved")}
        for a in TRANSITIONS:
            for b in TRANSITIONS:
                self.assertEqual(valid_transition(a, b), (a, b) in legal,
                                 f"{a} -> {b}")

    def test_resolved_without_evidence_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(status="resolved")]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_MISSING_RESOLUTION_EVIDENCE", codes(art))

    def test_resolved_with_history_and_evidence_passes(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            status="resolved", resolution_evidence=["commit:abc1234"],
            history=resolved_history())]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertIn("DEBT_RESOLVED", infos(art))

    def test_illegal_history_transition_blocks(self):
        p = Project().track(self)
        hist = [{"status": "open", "date": CREATED},
                {"status": "reintroduced", "date": CREATED}]
        p.write_registry(registry_text([debt_item(
            status="reintroduced", history=hist)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_INVALID_TRANSITION", codes(art))

    def test_history_end_must_match_status(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            status="resolved", resolution_evidence=["x"],
            history=[{"status": "open", "date": CREATED}])]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_INVALID_TRANSITION", codes(art))

    def test_resolved_history_entry_needs_evidence(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            status="resolved", resolution_evidence=["x"],
            history=resolved_history(evidence=()))]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_MISSING_RESOLUTION_EVIDENCE", codes(art))

    def test_reintroduced_status_with_proof_passes(self):
        p = Project().track(self)
        hist = resolved_history() + [
            {"status": "reintroduced", "date": PAST}]
        p.write_registry(registry_text([debt_item(
            status="reintroduced", history=hist)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertIn("DEBT_REINTRODUCED", infos(art))

    def test_reintroduced_without_history_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(status="reintroduced")]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_INVALID_TRANSITION", codes(art))

    def test_lifecycle_unit_overdue_only_for_non_resolved(self):
        item = debt_item(status="resolved", review_date=PAST,
                         resolution_evidence=["x"], history=resolved_history())
        self.assertEqual(check_debt_lifecycle(item, TODAY), [])
        item2 = debt_item(status="open", review_date=PAST)
        problems = check_debt_lifecycle(item2, TODAY)
        self.assertEqual([p["code"] for p in problems], ["DEBT_REVIEW_OVERDUE"])


class TestReintroduction(unittest.TestCase):
    def _resolved_with_pattern(self, pattern="legacyHack", file="src/App.java"):
        spec = {"pattern": pattern}
        if file:
            spec["file"] = file
        return debt_item(status="resolved",
                         resolution_evidence=["commit:abc1234"],
                         history=resolved_history(), patterns=[spec])

    def test_reappeared_pattern_is_detected_exit2(self):
        p = Project().track(self)
        p.put("src/App.java", "class App { void legacyHack() {} }\n")
        p.write_registry(registry_text([self._resolved_with_pattern()]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertIn("DEBT_REINTRODUCTION_DETECTED", codes(art))
        self.assertEqual(art["summary"]["reintroduction_detected_count"], 1)
        hit = [f for f in art["findings"]
               if f["classification"] == "DEBT_REINTRODUCTION_DETECTED"][0]
        self.assertEqual(hit["file"], "src/App.java")
        self.assertEqual(hit["line"], 1)
        # history preserved: the resolved record is still in the artifact
        self.assertIn("DEBT_RESOLVED", infos(art))

    def test_migration_fallback_detects_reappearance_elsewhere(self):
        # The scoped file was DELETED (refactor/migration); the pattern
        # reappears in a different file. Detection must not vanish.
        p = Project().track(self)
        p.put("src/Other.java", "class Other { void legacyHack() {} }\n")
        p.write_registry(registry_text([self._resolved_with_pattern()]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_REINTRODUCTION_DETECTED", codes(art))
        hit = [f for f in art["findings"]
               if f["classification"] == "DEBT_REINTRODUCTION_DETECTED"][0]
        self.assertEqual(hit["file"], "src/Other.java")

    def test_unscoped_pattern_uses_linked_files(self):
        p = Project().track(self)
        p.put("src/App.java", "class App { void legacyHack() {} }\n")
        item = self._resolved_with_pattern(file=None)
        item["links"] = {"files": ["src/App.java"]}
        p.write_registry(registry_text([item]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_REINTRODUCTION_DETECTED", codes(art))

    def test_fixed_in_place_file_is_not_reintroduction(self):
        # File still exists but the pattern is gone: existence alone is NOT
        # reintroduction.
        p = Project().track(self)
        p.put("src/App.java", "class App { void cleanMethod() {} }\n")
        p.write_registry(registry_text([self._resolved_with_pattern()]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["reintroduction_detected_count"], 0)

    def test_open_debt_pattern_is_not_scanned(self):
        p = Project().track(self)
        p.put("src/App.java", "class App { void legacyHack() {} }\n")
        p.write_registry(registry_text([debt_item(
            patterns=[{"pattern": "legacyHack", "file": "src/App.java"}])]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["summary"]["scanned_files"], 0)


class TestOverdueReview(unittest.TestCase):
    def test_overdue_open_debt_is_review_finding_exit0(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(review_date=PAST)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertIn("DEBT_REVIEW_OVERDUE", codes(art))
        self.assertEqual(art["summary"]["overdue_review_count"], 1)
        self.assertEqual(art["summary"]["blocking_count"], 0)
        hit = [f for f in art["findings"]
               if f["classification"] == "DEBT_REVIEW_OVERDUE"][0]
        self.assertEqual(hit["severity"], "review")

    def test_overdue_accepted_debt_flagged(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(status="accepted",
                                                  review_date=PAST)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertIn("DEBT_REVIEW_OVERDUE", codes(art))

    def test_future_review_is_clean(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(review_date=FUTURE)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(codes(art), set())


class TestExceptions(unittest.TestCase):
    def test_expired_active_exception_blocks_exit2(self):
        p = Project().track(self)
        p.write_registry(registry_text([], [exception_item(expires=PAST)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("EXCEPTION_EXPIRED", codes(art))
        self.assertEqual(art["summary"]["expired_exception_count"], 1)
        self.assertIn("EXCEPTION_ACTIVE", infos(art))

    def test_active_future_exception_is_clean(self):
        p = Project().track(self)
        p.write_registry(registry_text([], [exception_item(expires=FUTURE)]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(codes(art), set())

    def test_closed_expired_exception_preserved_not_flagged(self):
        p = Project().track(self)
        p.write_registry(registry_text([], [exception_item(
            expires=PAST, status="closed")]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(codes(art), set())
        self.assertIn("EXCEPTION_CLOSED", infos(art))

    def test_exception_requires_review_condition(self):
        p = Project().track(self)
        exc = exception_item()
        del exc["review_condition"]
        p.write_registry(registry_text([], [exc]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 4, err)
        self.assertTrue(any("REGISTRY_MISSING_FIELD" in r
                            for r in art["reasons"]))

    def test_exception_unknown_debt_id_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([], [exception_item(
            debt_id="DEBT-9999")]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))

    def test_exception_valid_debt_id_passes(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item()],
                                       [exception_item(debt_id="DEBT-0001")]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(codes(art), set())


class TestLinkageFailClosed(unittest.TestCase):
    def test_missing_linked_file_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"files": ["src/Ghost.java"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))
        self.assertEqual(art["summary"]["broken_link_count"], 1)

    def test_resolved_debt_tolerates_deleted_file(self):
        # Deletion can BE the fix; reintroduction scanning covers reappearance.
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            status="resolved", resolution_evidence=["x"],
            history=resolved_history(),
            links={"files": ["src/Ghost.java"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(codes(art), set())

    def test_path_escape_link_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"files": ["../outside.java"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))

    def test_malformed_finding_id_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"findings": ["not-an-afid"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))

    def test_malformed_commit_sha_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"commits": ["zzz-not-hex"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))

    def test_commit_in_non_git_project_is_unknown_exit3(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"commits": ["abc1234"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 3, err)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertIn("DEBT_LINK_UNKNOWN", codes(art))
        self.assertEqual(art["summary"]["unknown_count"], 1)
        self.assertEqual(art["summary"]["blocking_count"], 0)

    def test_unknown_adr_id_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"adrs": ["ADR-9999"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))

    def test_missing_test_link_blocks(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item(
            links={"tests": ["tests/test_ghost.py"]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))


@unittest.skipUnless(shutil.which("git"), "git binary required")
class TestGitCommitLinkage(unittest.TestCase):
    def _git_project(self):
        p = Project().track(self)
        env_cmds = [
            ["git", "init", "-q"],
            ["git", "config", "user.email", "fixture@example.com"],
            ["git", "config", "user.name", "Fixture"],
        ]
        p.put("src/App.java", "class App {}\n")
        for cmd in env_cmds:
            subprocess.run(cmd, cwd=str(p.tmp), capture_output=True,
                           text=True, timeout=60, check=True)
        subprocess.run(["git", "add", "."], cwd=str(p.tmp),
                       capture_output=True, text=True, timeout=60, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "fixture"],
                       cwd=str(p.tmp), capture_output=True, text=True,
                       timeout=60, check=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(p.tmp),
                             capture_output=True, text=True, timeout=60,
                             check=True).stdout.strip()
        return p, sha

    def test_real_commit_link_passes(self):
        p, sha = self._git_project()
        p.write_registry(registry_text([debt_item(links={"commits": [sha]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(codes(art), set())

    def test_nonexistent_commit_link_blocks(self):
        p, _ = self._git_project()
        p.write_registry(registry_text([debt_item(
            links={"commits": ["deadbeef" * 5]})]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 2, err)
        self.assertIn("DEBT_LINK_BROKEN", codes(art))


class TestCliContract(unittest.TestCase):
    def test_invalid_config_blocked_no_artifact(self):
        p = Project().track(self)
        p.put(".aegis/aegis-project.yaml", "schema_version: 1\n")  # no project
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "scan", "--config",
             str(p.tmp / ".aegis/aegis-project.yaml"), "--json"],
            capture_output=True, text=True, cwd=str(AEGIS_ROOT), timeout=120)
        self.assertEqual(r.returncode, 4)
        report = json.loads(r.stdout)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertFalse((p.tmp / ARTIFACT_REL).exists())

    def test_registry_escape_blocked(self):
        p = Project().track(self)
        outside = p.tmp.parent / (p.tmp.name + "-outside.yaml")
        outside.write_text(registry_text([debt_item()]))
        self.addCleanup(outside.unlink, missing_ok=True)
        rc, out, err, art = p.run("--registry", str(outside), "--json")
        self.assertEqual(rc, 4, err)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("escape" in r for r in art["reasons"]))

    def test_explicit_missing_registry_blocked(self):
        p = Project().track(self)
        rc, out, err, art = p.run("--registry",
                                  str(p.tmp / "no-such-registry.yaml"), "--json")
        self.assertEqual(rc, 4, err)
        self.assertEqual(art["execution_status"], "BLOCKED")

    def test_explicit_alternate_registry_location(self):
        p = Project().track(self)
        alt = p.put("governance/debt-elsewhere.yaml",
                    registry_text([debt_item()]))
        rc, out, err, art = p.run("--registry", str(alt), "--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["registry_path"], str(alt.resolve()))

    def test_summary_contract_keys(self):
        p = Project().track(self)
        p.write_registry(registry_text([debt_item()]))
        rc, out, err, art = p.run("--json")
        self.assertEqual(rc, 0, err)
        for key in ("scanned_files", "findings_count", "unknown_count"):
            self.assertIn(key, art["summary"])
        self.assertEqual(art["summary"]["findings_count"], len(art["findings"]))
        self.assertEqual(json.loads(out), art)


class TestExampleRegistry(unittest.TestCase):
    """The shipped example must be structurally valid and evaluate clean."""

    EXAMPLE = AEGIS_ROOT / "governance" / "registries" / "debt.yaml"

    def test_example_loads_without_errors(self):
        loaded = load_debt_registry(self.EXAMPLE)
        self.assertTrue(loaded["ok"], loaded["errors"])
        self.assertGreaterEqual(len(loaded["debts"]), 3)
        self.assertGreaterEqual(len(loaded["exceptions"]), 2)

    def test_example_evaluates_clean_in_process(self):
        # Real evaluate() over the real example; project root = the AEGIS
        # framework dir (the example governs AEGIS itself). No artifact is
        # written by evaluate() — the real repo stays untouched.
        spec = importlib.util.spec_from_file_location("_debt_check", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cfg = types.SimpleNamespace(project_root=AEGIS_ROOT,
                                    project_id="aegis-example", modules=())
        report = mod.evaluate(cfg, self.EXAMPLE, TODAY)
        self.assertEqual(report["execution_status"], "COMPLETED",
                         report["findings"])
        self.assertEqual(report["summary"]["blocking_count"], 0)
        self.assertEqual(report["summary"]["unknown_count"], 0)
        self.assertEqual(report["summary"]["reintroduction_detected_count"], 0)
        # resolved + closed history is preserved in the artifact population
        self.assertIn("DEBT_RESOLVED", infos(report))
        self.assertIn("EXCEPTION_CLOSED", infos(report))


if __name__ == "__main__":
    unittest.main()