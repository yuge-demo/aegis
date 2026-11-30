"""WP-01 — Trusted Change Evidence Provider tests (real Git fixtures).

Proves: PR identity comes only from trusted runner env; base/head commits are
verified; the trusted base..head diff is the authority (a forged empty supplied
diff cannot shrink scope); an invalid/unverifiable PR context is fail-closed;
local single-root mode (no PR context) keeps historical behavior unchanged.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.engine import change_evidence as CE
from core.engine.risk import resolve_change_evidence, change_evidence_digest

_PR_ENV = list(CE.PR_ENV_KEYS.values())


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True,
                          env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1",
                               "GIT_CONFIG_GLOBAL": os.devnull})


def _make_repo(root: Path):
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    (root / "A.java").write_text("class A{}\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD").stdout.strip()
    (root / "B.java").write_text("class B{}\n")
    (root / "A.java").write_text("class A{ /* changed */ }\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "head")
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    return base, head


def _ctx(base, head, **over):
    c = {"repository_id": "999", "repository": "org/repo", "workflow_run_id": "123",
         "run_attempt": "1", "pr_number": "7", "base_sha": base, "head_sha": head,
         "trusted_core_sha": "c" * 40}
    c.update(over)
    return c


class _EnvGuard(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in _PR_ENV}
        for k in _PR_ENV:
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestProviderIdentity(_EnvGuard):
    def test_no_env_returns_none(self):
        self.assertIsNone(CE.load_trusted_pr_context())

    def test_env_injection_present(self):
        os.environ["AEGIS_PR_BASE_SHA"] = "a" * 40
        os.environ["AEGIS_PR_HEAD_SHA"] = "b" * 40
        ctx = CE.load_trusted_pr_context()
        self.assertIsNotNone(ctx)
        assert ctx is not None
        self.assertEqual(ctx["base_sha"], "a" * 40)
        self.assertEqual(ctx["head_sha"], "b" * 40)

    def test_validate_good(self):
        self.assertEqual(CE.validate_pr_context(_ctx("a" * 40, "b" * 40)), [])

    def test_validate_bad_sha(self):
        issues = CE.validate_pr_context(_ctx("zzz", "b" * 40))
        self.assertIn("PR_BASE_SHA_INVALID", issues)

    def test_validate_base_equals_head(self):
        self.assertIn("PR_BASE_EQUALS_HEAD",
                      CE.validate_pr_context(_ctx("a" * 40, "a" * 40)))

    def test_validate_bad_pr_number(self):
        self.assertIn("PR_NUMBER_INVALID",
                      CE.validate_pr_context(_ctx("a" * 40, "b" * 40, pr_number="x")))

    def test_validate_missing_repo_id(self):
        self.assertIn("REPOSITORY_ID_INVALID",
                      CE.validate_pr_context(_ctx("a" * 40, "b" * 40, repository_id="")))

    def test_validate_none(self):
        self.assertEqual(CE.validate_pr_context(None), ["PR_CONTEXT_MISSING"])


class TestTrustedDiff(_EnvGuard):
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.base, self.head = _make_repo(self.root)

    def tearDown(self):
        self._tmp.cleanup()
        super().tearDown()

    def test_verify_commits_exist(self):
        self.assertEqual(CE.verify_pr_commits(self.root, self.base, self.head), [])

    def test_verify_missing_commit(self):
        issues = CE.verify_pr_commits(self.root, "d" * 40, self.head)
        self.assertIn("PR_BASE_COMMIT_MISSING", issues)

    def test_trusted_diff_files(self):
        diff, files, ok = CE.trusted_pr_diff(self.root, self.base, self.head)
        self.assertTrue(ok)
        self.assertIn("A.java", files)
        self.assertIn("B.java", files)
        self.assertIn("class B", diff)

    def test_build_ok(self):
        ev = CE.build_trusted_change_evidence(self.root, _ctx(self.base, self.head))
        self.assertTrue(ev["present"])
        self.assertTrue(ev["ok"])
        self.assertEqual(ev["provenance"], "trusted-pr")
        self.assertIn("B.java", ev["files"])

    def test_build_invalid_context_fail_closed(self):
        ev = CE.build_trusted_change_evidence(self.root, _ctx("zzz", self.head))
        self.assertTrue(ev["present"])
        self.assertFalse(ev["ok"])
        self.assertEqual(ev["provenance"], "trusted-pr-invalid")

    def test_build_local_no_pr(self):
        ev = CE.build_trusted_change_evidence(self.root, None)
        self.assertFalse(ev["present"])
        self.assertTrue(ev["ok"])
        self.assertEqual(ev["provenance"], "local-no-pr")


class TestResolveIntegration(_EnvGuard):
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.base, self.head = _make_repo(self.root)
        # leave working tree clean at head (PR checkout state)

    def tearDown(self):
        self._tmp.cleanup()
        super().tearDown()

    def test_local_mode_unchanged(self):
        ev = resolve_change_evidence(self.root, None, "")
        self.assertNotIn("base_sha", ev)
        self.assertEqual(ev["provenance"], "git+supplied")

    def test_trusted_pr_authority_union(self):
        tp = CE.build_trusted_change_evidence(self.root, _ctx(self.base, self.head))
        # forged EMPTY supplied diff/files must NOT shrink the trusted scope
        ev = resolve_change_evidence(self.root, [], "", trusted_pr=tp)
        self.assertIn("A.java", ev["files"])
        self.assertIn("B.java", ev["files"])
        self.assertEqual(ev["base_sha"], self.base)
        self.assertEqual(ev["head_sha"], self.head)
        self.assertEqual(ev["pr_number"], "7")
        self.assertFalse(ev["uncertain"])
        self.assertTrue(ev["provenance"].startswith("trusted-pr+git+supplied"))

    def test_invalid_pr_forces_uncertain(self):
        tp = CE.build_trusted_change_evidence(self.root, _ctx("zzz", self.head))
        ev = resolve_change_evidence(self.root, None, "", trusted_pr=tp)
        self.assertTrue(ev["uncertain"])

    def test_digest_binds_pr_identity(self):
        tp = CE.build_trusted_change_evidence(self.root, _ctx(self.base, self.head))
        ev_pr = resolve_change_evidence(self.root, [], "", trusted_pr=tp)
        ev_local = resolve_change_evidence(self.root, [], "")
        d_pr = change_evidence_digest(ev_pr)
        d_local = change_evidence_digest(ev_local)
        self.assertNotEqual(d_pr, d_local)
        # changing the PR head changes the digest (approval binds exact PR)
        tp2 = CE.build_trusted_change_evidence(self.root, _ctx(self.base, self.head, pr_number="8"))
        ev_pr2 = resolve_change_evidence(self.root, [], "", trusted_pr=tp2)
        self.assertNotEqual(d_pr, change_evidence_digest(ev_pr2))

    def test_local_digest_stable_without_pr(self):
        ev1 = resolve_change_evidence(self.root, None, "")
        ev2 = resolve_change_evidence(self.root, None, "")
        self.assertEqual(change_evidence_digest(ev1), change_evidence_digest(ev2))


if __name__ == "__main__":
    unittest.main()