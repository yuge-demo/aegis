"""WP-08 — end-to-end attack tests over the REAL main chain.

Real git fixture (dual-root: trusted core clone + untrusted PR source), real
checkers as subprocesses, real CLI ``aegis.py run --mode full --json``. No empty
registry, no mocked artifact path. Covers the card §9 scenarios that exercise the
full trusted pipeline:

  A. normal PR        -> source gate PASS, gate not FAIL/BLOCKED
  B. violation PR     -> mapper detects the cross-module WRITE, CLI blocks
  C. forged empty diff-> upstream empty changed-files/diff cannot shrink the
                         trusted change set; risk tier not lowered
  G. baseline         -> compare is read-only; formal baseline never written

Manifest / artifact / runtime / replay attacks (D/E/F) are proven against real
manifests and artifacts in test_wp02/04/05 (source gate, identity, TOCTOU).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_AEGIS_DIR = _TESTS_DIR.parent
if str(_AEGIS_DIR) not in sys.path:
    sys.path.insert(0, str(_AEGIS_DIR))
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from java_fixture import build_java_project, _write, MAPPER_DEBT_EXTRA  # noqa: E402

_GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
_BENIGN_JAVA = {
    # modify an EXISTING class (comment only): a real trusted change that adds no
    # untested source, no cross-module dependency and no SQL -> all checkers PASS.
    "common/src/main/java/com/example/common/CommonHelper.java":
        "package com.example.common;\n\n// benign documentation change\n"
        "public class CommonHelper {\n"
        "    public String help() { return \"ok\"; }\n}\n",
}


def _revparse(root):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                          capture_output=True, text=True).stdout.strip()


def _commit(root, msg):
    subprocess.run(["git", "add", "."], cwd=root, env=_GIT_ENV, capture_output=True)
    subprocess.run(["git", "commit", "-qm", msg], cwd=root, env=_GIT_ENV,
                   capture_output=True)


class TestE2ETrustedPipeline(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base_dir = Path(self._tmp.name)
        self.src = self.base_dir / "src"
        self.core = self.base_dir / "core"
        self.runtime = self.base_dir / "runtime"

    def tearDown(self):
        self._tmp.cleanup()

    def _build(self, head_kind="benign"):
        # base = clean project; head = benign change or cross-module violation
        build_java_project(self.src, project_id="wp08", debt=False, git=True)
        base = _revparse(self.src)
        if head_kind == "violation":
            for rel, content in MAPPER_DEBT_EXTRA.items():
                _write(self.src, rel, content)
        else:
            for rel, content in _BENIGN_JAVA.items():
                _write(self.src, rel, content)
        _commit(self.src, "head")
        head = _revparse(self.src)
        # trusted core = clone sharing the base/head commits; holds the config
        subprocess.run(["git", "clone", "-q", str(self.src), str(self.core)],
                       capture_output=True)
        cfg = self.core / ".aegis" / "aegis-project.yaml"
        return cfg, base, head

    def _run(self, cfg, base, head, extra_args=(), supply_empty=False):
        env = dict(os.environ)
        env.update({
            "AEGIS_REPOSITORY_ID": "123", "AEGIS_REPOSITORY": "yuge-demo/aegis",
            "AEGIS_WORKFLOW_RUN_ID": "999", "AEGIS_RUN_ATTEMPT": "1",
            "AEGIS_PR_NUMBER": "42", "AEGIS_PR_BASE_SHA": base,
            "AEGIS_PR_HEAD_SHA": head, "AEGIS_TRUSTED_CORE_SHA": head,
            "AEGIS_SOURCE_ROOT": str(self.src),
            "AEGIS_RUNTIME_ROOT": str(self.runtime),
        })
        args = [sys.executable, str(_AEGIS_DIR / "scripts" / "aegis.py"),
                "run", "--config", str(cfg), "--mode", "full", "--json"]
        if supply_empty:
            ef = self.base_dir / "empty-changed.txt"
            ef.write_text("", encoding="utf-8")
            df = self.base_dir / "empty.diff"
            df.write_text("", encoding="utf-8")
            args += ["--changed-files", str(ef), "--diff-file", str(df)]
        args += list(extra_args)
        p = subprocess.run(args, cwd=str(_AEGIS_DIR), env=env,
                           capture_output=True, text=True, timeout=240)
        return p, json.loads(p.stdout)

    def test_A_normal_pr_source_gate_pass(self):
        cfg, base, head = self._build("benign")
        p, d = self._run(cfg, base, head)
        sg = d["evidence"]["source_gate"]
        self.assertTrue(sg["active"])
        self.assertEqual(sg["state"], "PASS", sg["issues"])
        self.assertTrue(sg["pre_post_consistent"])
        self.assertTrue(d["evidence"]["change_evidence"]["trusted_pr_ok"])
        # every applicable checker really executed (no BLOCKED / UNKNOWN / missing):
        # the trusted pipeline faithfully scanned the PR source.
        for o in d["outcomes"]:
            if o.get("applicable"):
                self.assertNotIn(o["state"], ("BLOCKED", "UNKNOWN"), o)
        # the violation-free structural checkers PASS on a benign change
        for cid in ("arch", "mapper", "health"):
            o = next(x for x in d["outcomes"] if x["checker_id"] == cid)
            self.assertEqual(o["state"], "PASS", o)
        # the trusted change set really contains the benign modified file
        self.assertTrue(any("CommonHelper.java" in f
                            for f in d["evidence"]["change_evidence"]["files"]))

    def test_B_violation_pr_gate_fail(self):
        cfg, base, head = self._build("violation")
        p, d = self._run(cfg, base, head)
        # the real mapper checker must detect the cross-module WRITE
        mapper = next(o for o in d["outcomes"] if o["checker_id"] == "mapper")
        self.assertEqual(mapper["state"], "FAIL")
        # source gate itself still PASS (the source was faithfully scanned)
        self.assertEqual(d["evidence"]["source_gate"]["state"], "PASS")
        self.assertTrue(d["approval_required"])
        self.assertFalse(d["approval_satisfied"])
        self.assertEqual(p.returncode, 4)

    def test_C_forged_empty_diff_cannot_shrink_trusted_scope(self):
        cfg, base, head = self._build("violation")
        p, d = self._run(cfg, base, head, supply_empty=True)
        ce = d["evidence"]["change_evidence"]
        # trusted diff is authoritative: the real changed file is still present
        self.assertTrue(ce["trusted_pr_ok"])
        self.assertTrue(any("CoreCrossMapper.xml" in f for f in ce["files"]),
                        ce["files"])
        self.assertEqual(d["evidence"]["source_gate"]["state"], "PASS")
        mapper = next(o for o in d["outcomes"] if o["checker_id"] == "mapper")
        self.assertEqual(mapper["state"], "FAIL")
        # risk tier not lowered by the forged empty upstream diff
        self.assertTrue(any("RISK_FORCED:HIGH" in i for i in d["issues"]))
        self.assertEqual(p.returncode, 4)

    def test_G_baseline_compare_read_only(self):
        cfg, base, head = self._build("benign")
        # place a formal baseline in the trusted core; compare must not write it
        bp = self.core / ".aegis" / "assessments" / "architecture" / "baseline.yaml"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text("version: '0.3.0'\nproject_id: wp08\nfindings: []\n",
                      encoding="utf-8")
        before = bp.read_bytes()
        p, d = self._run(cfg, base, head)
        self.assertEqual(bp.read_bytes(), before)  # zero write to formal baseline

    def test_trusted_identity_bound_into_evidence(self):
        cfg, base, head = self._build("benign")
        p, d = self._run(cfg, base, head)
        ce = d["evidence"]["change_evidence"]
        self.assertEqual(ce["base_sha"], base)
        self.assertEqual(ce["head_sha"], head)
        self.assertEqual(ce["pr_number"], "42")
        self.assertEqual(ce["repository_id"], "123")
        self.assertTrue(ce["change_digest"].startswith("chg1:"))


if __name__ == "__main__":
    unittest.main()
