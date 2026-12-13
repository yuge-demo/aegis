#!/usr/bin/env python3
"""AEGIS v1.1 P2-C — project-aware Health Checker (EQ-07) tests.

All fixtures are temporary projects built under tempfile; NOTHING depends on a
real business database or project tree. Three project shapes are exercised
(task §8):
  A. single-module Maven Java
  B. multi-module Maven Java (ruoyi-framework / ruoyi-admin must not be omitted)
  C. Java + Vue + TypeScript mixed

Behavioural tests run the REAL checker as a subprocess and read back the
machine-readable artifact it writes (phase4-health-gate.json), so the frozen
gate consumption contract (stdout <= 5000 chars, json.loads, execution_status)
is what is asserted — not an in-process shortcut. Scoring-model regression
guards call the preserved production functions directly.

Covers task §8 items 1-18 plus responsibility-evidence, historical consistency,
output protocol and baseline-compatibility checks.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "health-check.py"

_spec = importlib.util.spec_from_file_location("health_check_under_test", SCRIPT)
hc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hc)

# Frozen consumer (read-only): verify the real gate contract is honoured.
_gate_spec = importlib.util.spec_from_file_location(
    "gate_check_frozen", HERE.parent / "scripts" / "gate-check.py")
gate = importlib.util.module_from_spec(_gate_spec)
_gate_spec.loader.exec_module(gate)


def module_yaml(mid, path, kind="java", source_roots=("src/main/java",)):
    lines = [f"  - module_id: {mid}", f'    module_path: "{path}"', f"    kind: {kind}"]
    if source_roots:
        lines.append("    source_roots: [" + ", ".join(f'"{s}"' for s in source_roots) + "]")
    return "\n".join(lines) + "\n"


CONFIG_HEAD = """schema_version: 1
project:
  project_id: {pid}
  project_name: {pid}
  root: ".."
technology:
  java: {{enabled: {java}, build_tool: maven}}
{frontend}modules:
"""
FRONTEND_BLOCK = """  frontend: {enabled: true, framework: vue, language: typescript}
"""
CONFIG_TAIL = """governance:
  mode: observe
  applicable_profiles: [java-spring]
"""


class Project:
    """Temporary fixture project builder (no real project tree)."""

    def __init__(self, pid="fixture"):
        self.tmp = Path(tempfile.mkdtemp(prefix="p2c_" + pid + "_"))
        self.pid = pid
        self.modules = []
        self.java_enabled = True
        self.frontend = False

    def put(self, rel, content):
        f = self.tmp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
        return f

    def add_module(self, mid, path, kind="java", source_roots=("src/main/java",)):
        self.modules.append(module_yaml(mid, path, kind, source_roots))
        return self

    def java(self, path, package, name, body):
        rel = f"{path}/src/main/java/" + package.replace(".", "/") + f"/{name}.java"
        return self.put(rel, f"package {package};\n{body}\n")

    def write_config(self):
        cfg = CONFIG_HEAD.format(pid=self.pid, java=str(self.java_enabled).lower(),
                                 frontend=FRONTEND_BLOCK if self.frontend else "")
        cfg += "".join(self.modules) + CONFIG_TAIL
        return self.put(".aegis/aegis-project.yaml", cfg)

    def run(self, cwd=None):
        cfg = self.write_config()
        r = subprocess.run([sys.executable, str(SCRIPT), "scan", "--json", "--config", str(cfg)],
                           capture_output=True, text=True, cwd=cwd)
        art_path = self.tmp / ".aegis/assessments/architecture/phase4-health-gate.json"
        art = json.loads(art_path.read_text()) if art_path.is_file() else None
        return r.returncode, r.stdout, r.stderr, art

    def gate(self, stdout, rc):
        cr = {"status": "PASS" if rc == 0 else "FAIL", "output": stdout[:5000], "exit_code": rc}
        return gate.classify_gate("health", cr, "ci")


def multisvc(name="MultiRespServiceImpl", pkg="com.x.biz.service.impl"):
    return f"""import com.x.order.service.OrderService;
import com.x.asset.service.AssetService;
import com.x.contract.service.ContractService;
import com.x.system.service.SysUserService;
import com.x.remote.feign.RemoteUserClient;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.transaction.annotation.Transactional;
public class {name} {{
    @Autowired private OrderService orderService;
    @Autowired private AssetService assetService;
    @Autowired private ContractService contractService;
    @Autowired private SysUserService sysUserService;
    @Autowired private RemoteUserClient remoteUserClient;
    @Transactional
    public void syncAll() {{
        orderService.load();
        remoteUserClient.fetchUser(1);
        assetService.save();
    }}
}}"""


def simple_service(name="SimpleServiceImpl", pkg="com.x.simple.service.impl"):
    return f"""public class {name} {{
    public void doWork() {{ return; }}
}}"""


class FixtureTestCase(unittest.TestCase):
    def make(self, pid="fixture"):
        p = Project(pid)
        self.addCleanup(lambda: __import__("shutil").rmtree(p.tmp, ignore_errors=True))
        return p

    def finding(self, art, suffix):
        for f in art["findings"]:
            if f["file"].endswith(suffix):
                return f
        return None


# ---- §8 items 1-11: scan coverage / config-driven scope ----

class ScanCoverageTests(FixtureTestCase):
    def _multi(self):
        p = self.make("fixb")
        p.java("ruoyi-framework", "com.x.framework.service.impl", "FrameworkServiceImpl",
               simple_service("FrameworkServiceImpl"))
        p.java("ruoyi-admin", "com.x.admin.service.impl", "AdminServiceImpl",
               simple_service("AdminServiceImpl"))
        p.java("ruoyi-system", "com.x.system.service.impl", "SystemServiceImpl",
               simple_service("SystemServiceImpl"))
        p.add_module("ruoyi-framework", "ruoyi-framework")
        p.add_module("ruoyi-admin", "ruoyi-admin")
        p.add_module("ruoyi-system", "ruoyi-system")
        return p

    def test_01_all_modules_scanned(self):
        p = self._multi()
        rc, out, err, art = p.run()
        ids = {s["module_id"] for s in art["module_stats"]}
        self.assertEqual(ids, {"ruoyi-framework", "ruoyi-admin", "ruoyi-system"})
        self.assertEqual(art["summary"]["modules_applicable"], 3)

    def test_02_framework_not_omitted(self):
        p = self._multi()
        _, _, _, art = p.run()
        st = next(s for s in art["module_stats"] if s["module_id"] == "ruoyi-framework")
        self.assertGreaterEqual(st["files_scanned"], 1)
        self.assertEqual(st["status"], "PASS")

    def test_03_admin_not_omitted(self):
        p = self._multi()
        _, _, _, art = p.run()
        st = next(s for s in art["module_stats"] if s["module_id"] == "ruoyi-admin")
        self.assertGreaterEqual(st["files_scanned"], 1)

    def test_04_multi_module_source_paths(self):
        p = self._multi()
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["java"]["total"], 3)
        files = {f["file"] for f in art["findings"]} if art["findings"] else set()
        # all three project-relative paths present in module stats by_language
        for s in art["module_stats"]:
            self.assertEqual(s["by_language"].get("java"), 1)

    def test_05_multiple_source_roots(self):
        p = self.make("fixroots")
        p.java("mod-a", "com.x.a", "A", simple_service("A"))
        p.put("mod-a/src/extra/java/com/x/b/B.java", "package com.x.b;\n" + simple_service("B"))
        p.add_module("mod-a", "mod-a", source_roots=("src/main/java", "src/extra/java"))
        _, _, _, art = p.run()
        st = art["module_stats"][0]
        self.assertEqual(st["files_scanned"], 2)
        self.assertEqual(art["summary"]["java"]["total"], 2)

    def test_06_dedup_overlapping_roots(self):
        p = self.make("fixdedup")
        p.java("mod-a", "com.x", "A", simple_service("A"))
        p.add_module("mod-a", "mod-a", source_roots=("src/main/java", "src/main/java/com/x"))
        _, _, _, art = p.run()
        st = art["module_stats"][0]
        self.assertEqual(st["files_scanned"], 1)
        self.assertGreaterEqual(st["dedup_skipped"], 1)
        self.assertEqual(art["summary"]["java"]["total"], 1)

    def test_06b_dedup_cross_module(self):
        p = self.make("fixxdedup")
        p.java("shared", "com.x", "A", simple_service("A"))
        # two modules pointing at overlapping physical roots
        p.add_module("mod-a", "shared", source_roots=("src/main/java",))
        p.add_module("mod-b", "shared", source_roots=("src/main/java/com/x",))
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["java"]["total"], 1)

    def test_07_missing_root_blocked(self):
        p = self.make("fixmiss")
        p.java("mod-a", "com.x", "A", simple_service("A"))
        p.add_module("mod-a", "mod-a", source_roots=("src/main/java", "src/missing"))
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "BLOCKED")
        st = art["module_stats"][0]
        self.assertEqual(st["status"], "BLOCKED")
        self.assertTrue(any("missing" in r for r in st["reasons"]))

    def test_07b_missing_root_gate_blocked(self):
        p = self.make("fixmissg")
        p.java("mod-a", "com.x", "A", simple_service("A"))
        p.add_module("mod-a", "mod-a", source_roots=("src/main/java", "src/missing"))
        rc, out, err, art = p.run()
        self.assertEqual(p.gate(out, rc), "BLOCKED")

    def test_07c_one_module_failure_not_masked(self):
        p = self.make("fixmask")
        p.java("good", "com.x", "A", simple_service("A"))
        p.add_module("good", "good")
        p.add_module("bad", "bad", source_roots=("src/main/java",))  # bad root missing
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "BLOCKED")
        good = next(s for s in art["module_stats"] if s["module_id"] == "good")
        bad = next(s for s in art["module_stats"] if s["module_id"] == "bad")
        self.assertEqual(good["status"], "PASS")
        self.assertEqual(bad["status"], "BLOCKED")

    def test_08_zero_file_blocked(self):
        p = self.make("fixzero")
        (p.tmp / "mod-a/src/main/java").mkdir(parents=True)
        p.add_module("mod-a", "mod-a")
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("zero" in r for r in art["module_stats"][0]["reasons"]))

    def test_09_profile_disabled_skipped(self):
        p = self.make("fixskip")
        p.java("mod-a", "com.x", "A", simple_service("A"))
        p.add_module("mod-a", "mod-a")
        p.java_enabled = False
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "SKIPPED")
        st = art["module_stats"][0]
        self.assertEqual(st["status"], "SKIPPED")
        self.assertTrue(any("java" in r.lower() for r in st["reasons"]))

    def test_09b_frontend_disabled_skipped(self):
        p = self.make("fixskipfe")
        p.frontend = False
        p.put("ui/src/views/index.vue", "<template><div>x</div></template>\n<script>export default {}</script>")
        p.add_module("ui", "ui", kind="frontend", source_roots=("src",))
        rc, out, err, art = p.run()
        st = next(s for s in art["module_stats"] if s["module_id"] == "ui")
        self.assertEqual(st["status"], "SKIPPED")
        self.assertTrue(any("frontend" in r.lower() for r in st["reasons"]))

    def test_09c_python_kind_skipped(self):
        p = self.make("fixpy")
        p.put("pylib/src/main.py", "def f():\n    return 1\n")
        p.add_module("pylib", "pylib", kind="python", source_roots=("src",))
        rc, out, err, art = p.run()
        st = art["module_stats"][0]
        self.assertEqual(st["status"], "SKIPPED")
        self.assertTrue(any("python" in r.lower() for r in st["reasons"]))
        self.assertNotEqual(art["execution_status"], "PASS")  # not masquerading as PASS

    def test_10_generated_dirs_excluded(self):
        p = self.make("fixgen")
        p.java("mod-a", "com.x", "A", simple_service("A"))
        for gen in ("node_modules", "target", "dist", "build", ".git"):
            p.put(f"mod-a/src/main/java/{gen}/Gen.java", "public class Gen { public void g(){return;} }")
        p.add_module("mod-a", "mod-a")
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["java"]["total"], 1)
        self.assertEqual(art["module_stats"][0]["files_scanned"], 1)

    def test_11_different_cwd(self):
        p = self._multi()
        other = tempfile.mkdtemp(prefix="p2c_cwd_")
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        rc, out, err, art = p.run(cwd=other)
        self.assertEqual(rc, 0)
        self.assertEqual(art["summary"]["java"]["total"], 3)
        # project root resolved from config, not cwd
        self.assertEqual(Path(art["project_root"]).resolve(), p.tmp.resolve())

    def test_A_single_module_maven(self):
        p = self.make("fixa")
        p.put("pom.xml", "<project><artifactId>single</artifactId></project>")
        p.java(".", "com.x.single.service.impl", "SingleServiceImpl", simple_service("SingleServiceImpl"))
        p.add_module("single", ".", source_roots=("src/main/java",))
        rc, out, err, art = p.run()
        self.assertEqual(rc, 0)
        self.assertEqual(art["summary"]["java"]["total"], 1)
        self.assertEqual(art["summary"]["modules_applicable"], 1)

    def test_C_mixed_java_vue_ts(self):
        p = self.make("fixc")
        p.frontend = True
        p.java("backend", "com.x.svc.service.impl", "SvcServiceImpl", simple_service("SvcServiceImpl"))
        p.put("ui/src/views/index.vue", "<template><div>hi</div></template>\n<script>export default { data(){return{}} }</script>")
        p.put("ui/src/api/user.ts", "export function getUser(id: number) { return id; }\n")
        p.add_module("backend", "backend")
        p.add_module("ui", "ui", kind="frontend", source_roots=("src",))
        rc, out, err, art = p.run()
        self.assertEqual(art["summary"]["java"]["total"], 1)
        self.assertEqual(art["summary"]["vue"]["total"], 1)
        self.assertEqual(art["summary"]["typescript"]["total"], 1)

    def test_ts_scanned(self):
        p = self.make("fixts")
        p.frontend = True
        p.put("ui/src/util.ts", "export const add = (a: number, b: number) => a + b;\n")
        p.add_module("ui", "ui", kind="frontend", source_roots=("src",))
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["typescript"]["total"], 1)

    def test_tsx_scanned(self):
        p = self.make("fixtsx")
        p.frontend = True
        p.put("ui/src/Comp.tsx", "export const Comp = () => { return null; };\n")
        p.add_module("ui", "ui", kind="frontend", source_roots=("src",))
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["typescript"]["total"], 1)

    def test_module_stats_per_module(self):
        p = self._multi()
        _, _, _, art = p.run()
        for s in art["module_stats"]:
            self.assertIn("module_id", s)
            self.assertIn("files_scanned", s)
            self.assertIn("by_language", s)
            self.assertIn("status", s)

    def test_project_relative_paths(self):
        p = self.make("fixrel")
        p.java("mod-a", "com.x.service.impl", "RelServiceImpl", multisvc("RelServiceImpl"))
        p.add_module("mod-a", "mod-a")
        _, _, _, art = p.run()
        f = self.finding(art, "RelServiceImpl.java")
        self.assertIsNotNone(f)
        self.assertFalse(os.path.isabs(f["file"]))
        self.assertTrue(f["file"].startswith("mod-a/"))

    def test_no_hardwired_ruoyi(self):
        p = self.make("fixcustom")
        p.java("totally-custom", "com.acme.service.impl", "AcmeServiceImpl", simple_service("AcmeServiceImpl"))
        p.add_module("totally-custom", "totally-custom")
        rc, out, err, art = p.run()
        self.assertEqual(art["summary"]["java"]["total"], 1)

    def test_config_missing_blocked(self):
        p = self.make("fixnocfg")
        # run with a config path that does not exist
        r = subprocess.run([sys.executable, str(SCRIPT), "scan", "--json",
                            "--config", str(p.tmp / "nope.yaml")],
                           capture_output=True, text=True)
        rep = json.loads(r.stdout)
        self.assertEqual(rep["execution_status"], "BLOCKED")


# ---- §8 items 12-15 + §5: responsibility model & evidence ----

class ResponsibilityModelTests(FixtureTestCase):
    def test_12_large_cohesive_not_flagged(self):
        p = self.make("fixcohesive")
        body = "public class AssetCard {\n" + \
               "".join(f"    private String field{i};\n" for i in range(60)) + \
               "".join(f"    public String get{i}(){{return field{i};}}\n" for i in range(60)) + "}"
        p.java("asset", "com.x.asset.domain", "AssetCard", body)
        p.add_module("asset", "asset")
        _, _, _, art = p.run()
        f = self.finding(art, "AssetCard.java")
        if f:  # if reported at all, must NOT carry responsibility-confusion signals
            sigs = {o["signal"] for o in f["findings"]}
            self.assertNotIn("dependency_domain_spread", sigs)
            self.assertNotIn("remote_call_in_transaction", sigs)

    def test_13_large_multi_responsibility_review(self):
        p = self.make("fixmulti")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "MultiRespServiceImpl.java")
        self.assertIsNotNone(f)
        self.assertEqual(f["tier"], "REVIEW")
        sigs = {o["signal"] for o in f["findings"]}
        self.assertIn("dependency_domain_spread", sigs)
        self.assertIn("remote_call_in_transaction", sigs)

    def test_14_dependency_count_anomaly(self):
        p = self.make("fixdeps")
        imports = "".join(f"import com.x.d{i}.service.D{i}Service;\n" for i in range(13))
        fields = "".join(f"    @Autowired private D{i}Service d{i};\n" for i in range(13))
        body = imports + "import org.springframework.beans.factory.annotation.Autowired;\n" + \
               "public class ManyDepsServiceImpl {\n" + fields + "    public void work(){return;}\n}"
        p.java("biz", "com.x.biz.service.impl", "ManyDepsServiceImpl", body)
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "ManyDepsServiceImpl.java")
        self.assertIsNotNone(f)
        sigs = {o["signal"] for o in f["findings"]}
        self.assertIn("injected_dependency_count", sigs)

    def test_15_high_transaction_complexity(self):
        p = self.make("fixtxn")
        # NOTE: the preserved v0.5.0 method_length_variance is historically ~1.0
        # (its brace loop exits before the method body), so REVIEW here is driven by
        # real density signals (txn/throw/dep/import), NOT by fixing that function.
        imports = "".join(f"import com.x.d{i}.service.D{i}Service;\n" for i in range(45))
        deps = "".join(f"    @Autowired private D{i}Service d{i};\n" for i in range(15))
        methods = "".join(
            f"    @Transactional\n    public void tx{i}() {{ return; }}\n" for i in range(20))
        giant = "    public void giant() {\n" + "        throw new RuntimeException();\n" * 200 + "    }\n"
        body = imports + "import org.springframework.beans.factory.annotation.Autowired;\n" + \
               "import org.springframework.transaction.annotation.Transactional;\n" + \
               "public class TxHeavyServiceImpl {\n" + deps + methods + giant + "}"
        p.java("biz", "com.x.biz.service.impl", "TxHeavyServiceImpl", body)
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "TxHeavyServiceImpl.java")
        self.assertIsNotNone(f)
        self.assertEqual(f["signals"]["transactional_count"], 20)
        self.assertEqual(f["tier"], "REVIEW")

    def test_remote_in_transaction_evidence_lines(self):
        p = self.make("fixevline")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "MultiRespServiceImpl.java")
        obs = next(o for o in f["findings"] if o["signal"] == "remote_call_in_transaction")
        ev = obs["evidence"][0]
        self.assertIn("call_line", ev)
        self.assertIn("method_line", ev)
        self.assertGreater(ev["call_line"], 0)

    def test_domain_spread_evidence_imports(self):
        p = self.make("fixevdom")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "MultiRespServiceImpl.java")
        obs = next(o for o in f["findings"] if o["signal"] == "dependency_domain_spread")
        domains = {e["domain"] for e in obs["evidence"]}
        self.assertIn("com.x.order", domains)
        self.assertIn("com.x.asset", domains)
        self.assertGreaterEqual(obs["value"], 3)

    def test_mixed_stereotype_observation(self):
        p = self.make("fixmixed")
        body = """import org.springframework.stereotype.Service;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
@Service
@RestController
public class MixedServiceImpl {
    @GetMapping("/x")
    public String x() { return "x"; }
}"""
        p.java("biz", "com.x.biz.service.impl", "MixedServiceImpl", body)
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "MixedServiceImpl.java")
        self.assertIsNotNone(f)
        sigs = {o["signal"] for o in f["findings"]}
        self.assertIn("mixed_stereotype", sigs)

    def test_no_keyword_count_fake(self):
        # keywords only in comments/strings, no real injected field or call
        p = self.make("fixfake")
        body = """public class InnocentServiceImpl {
    // RemoteUserClient OrderService AssetService ContractService SysUserService
    // @Transactional remoteCall dependency domain
    public void work() {
        String s = "RemoteUserClient.fetchUser inside @Transactional";
        return;
    }
}"""
        p.java("biz", "com.x.biz.service.impl", "InnocentServiceImpl", body)
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "InnocentServiceImpl.java")
        if f:
            sigs = {o["signal"] for o in f["findings"]}
            self.assertNotIn("remote_call_in_transaction", sigs)
            self.assertNotIn("dependency_domain_spread", sigs)

    def test_max_tier_review_never_block(self):
        p = self.make("fixmax")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        tiers = {f["tier"] for f in art["findings"]}
        self.assertTrue(tiers <= {"INFO", "REVIEW"})
        self.assertNotIn("BLOCK", tiers)

    def test_observations_carry_evidence(self):
        p = self.make("fixev")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "MultiRespServiceImpl.java")
        for o in f["findings"]:
            self.assertIn("signal", o)
            self.assertIn("detail", o)
            self.assertTrue(o.get("evidence") or o.get("value") is not None)


# ---- §8 item 16 + §5/§7: historical scoring consistency ----

class HistoricalConsistencyTests(FixtureTestCase):
    def test_16_density_score_review_preserved(self):
        # Deterministic regression guard: the preserved density-adaptive model still
        # scores a genuine god-object REVIEW (thresholds NOT relaxed).
        signals = {"loc": 1000, "methods": 3, "autowired_deps": 15, "transactional_count": 20,
                   "import_count": 40, "throw_count": 30, "return_count": 0, "try_blocks": 0,
                   "fields": 0, "constructor_params": 8, "implements_interfaces": 0,
                   "public_methods": 3, "private_methods": 0, "method_length_variance": 6,
                   "is_service": True, "is_controller": False, "is_domain": False}
        score = hc.compute_java_score(signals)
        self.assertGreaterEqual(score, 12)
        self.assertEqual(hc.classify_tier({**signals, "score": score}, "java"), "REVIEW")

    def test_16d_low_density_not_over_flagged(self):
        signals = {"loc": 150, "methods": 10, "autowired_deps": 2, "transactional_count": 0,
                   "import_count": 5, "throw_count": 0, "return_count": 10, "try_blocks": 0,
                   "fields": 2, "constructor_params": 0, "implements_interfaces": 0,
                   "public_methods": 10, "private_methods": 0, "method_length_variance": 1,
                   "is_service": True, "is_controller": False, "is_domain": False}
        score = hc.compute_java_score(signals)
        self.assertEqual(hc.classify_tier({**signals, "score": score}, "java"), "INFO")

    def test_16b_info_stays_info_without_new_signals(self):
        p = self.make("fixinfo")
        p.java("biz", "com.x.biz.service.impl", "SimpleServiceImpl", simple_service())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "SimpleServiceImpl.java")
        # simple cohesive service: INFO, no responsibility observations
        if f:
            self.assertEqual(f["tier"], "INFO")
            self.assertEqual(f["findings"], [])

    def test_16c_bonus_never_downgrades(self):
        # base score (no responsibility) vs full score: full >= base, tier monotonic
        content = multisvc()
        import tempfile as tf
        d = Path(tf.mkdtemp(prefix="p2c_mono_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        fp = d / "MultiRespServiceImpl.java"
        fp.write_text("package com.x.biz.service.impl;\n" + content, encoding="utf-8")
        sig = hc.analyze_java_file(str(fp), d)
        base = hc.compute_java_score(sig)
        self.assertGreaterEqual(sig["score"], base)
        tier_order = {"INFO": 0, "REVIEW": 1}
        base_tier = hc.classify_tier({**sig, "score": base}, "java")
        self.assertGreaterEqual(tier_order[sig["tier"]], tier_order[base_tier])

    def test_vue_score_preserved(self):
        signals = {"loc": 1000, "script_loc": 700, "script_ratio": 0.7,
                   "reactive_refs": 30, "api_calls": 20, "component_imports": 10,
                   "watch_count": 8}
        score = hc.compute_vue_score(signals)
        self.assertGreater(score, 0)
        self.assertEqual(hc.classify_tier({**signals, "score": score}, "vue"), "REVIEW")

    def test_classify_tier_java_thresholds_unchanged(self):
        self.assertEqual(hc.classify_tier({"score": 12, "method_length_variance": 1}, "java"), "REVIEW")
        self.assertEqual(hc.classify_tier({"score": 11.9, "method_length_variance": 1}, "java"), "INFO")
        self.assertEqual(hc.classify_tier({"score": 7, "method_length_variance": 6}, "java"), "REVIEW")
        self.assertEqual(hc.classify_tier({"score": 7, "method_length_variance": 1}, "java"), "INFO")
        self.assertEqual(hc.classify_tier({"score": 0, "method_length_variance": 0}, "java"), "INFO")

    def test_classify_tier_vue_thresholds_unchanged(self):
        self.assertEqual(hc.classify_tier({"score": 8, "script_ratio": 0.1}, "vue"), "REVIEW")
        self.assertEqual(hc.classify_tier({"score": 5, "script_ratio": 0.7}, "vue"), "REVIEW")
        self.assertEqual(hc.classify_tier({"score": 5, "script_ratio": 0.3}, "vue"), "INFO")
        self.assertEqual(hc.classify_tier({"score": 0, "script_ratio": 0.1}, "vue"), "INFO")

    def test_eight_scenarios_preserved(self):
        # The embedded v0.5.0 8-scenario matrix still passes with project-aware analyzers.
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            results = hc.test_eight_scenarios()
        self.assertTrue(all(v == "PASS" for v in results.values()))


# ---- §8 items 17-18 + §6: output protocol & gate consumption ----

class OutputProtocolTests(FixtureTestCase):
    def _big(self, n=30):
        p = self.make("fixbig")
        for i in range(n):
            p.java(f"m{i}", f"com.x.biz{i}.service.impl", f"MultiResp{i}ServiceImpl",
                   multisvc(f"MultiResp{i}ServiceImpl", f"com.x.biz{i}.service.impl"))
            p.add_module(f"m{i}", f"m{i}")
        return p

    def test_17_stdout_gt5000_bounded(self):
        p = self._big(30)
        rc, out, err, art = p.run()
        self.assertGreater(art["summary"]["total_review"], 20)  # genuinely large
        self.assertLessEqual(len(out), 5000)
        json.loads(out)  # complete valid JSON

    def test_17b_findings_truncated_flag(self):
        p = self._big(30)
        rc, out, err, art = p.run()
        rep = json.loads(out)
        self.assertTrue(rep["findings_truncated"])
        self.assertLess(len(rep["findings"]), len(art["findings"]))

    def test_17c_artifact_full(self):
        p = self._big(30)
        rc, out, err, art = p.run()
        rep = json.loads(out)
        self.assertEqual(len(art["findings"]), art["summary"]["total_findings"])
        self.assertGreater(len(art["findings"]), len(rep["findings"]))

    def test_18_gate_consumes_pass(self):
        p = self.make("fixgpass")
        p.java("mod-a", "com.x.service.impl", "SimpleServiceImpl", simple_service())
        p.add_module("mod-a", "mod-a")
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "PASS")
        self.assertEqual(p.gate(out, rc), "PASS")

    def test_18b_gate_consumes_review(self):
        p = self.make("fixgrev")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertEqual(p.gate(out, rc), "REVIEW")

    def test_18c_gate_consumes_blocked(self):
        p = self.make("fixgblock")
        (p.tmp / "mod-a/src/main/java").mkdir(parents=True)
        p.add_module("mod-a", "mod-a")
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertEqual(p.gate(out, rc), "BLOCKED")

    def test_18d_gate_consumes_skipped(self):
        p = self.make("fixgskip")
        p.java("mod-a", "com.x", "A", simple_service("A"))
        p.add_module("mod-a", "mod-a")
        p.java_enabled = False
        rc, out, err, art = p.run()
        self.assertEqual(art["execution_status"], "SKIPPED")
        # frozen protocol: SKIPPED falls into else -> PASS at the gate (report keeps SKIPPED+reason)
        self.assertEqual(p.gate(out, rc), "PASS")

    def test_required_fields_present(self):
        p = self.make("fixfields")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        rc, out, err, art = p.run()
        self.assertIn("execution_status", art)
        self.assertIn("summary", art)
        f = self.finding(art, "MultiRespServiceImpl.java")
        for k in ("file", "module_id", "language", "loc", "method_count", "score", "tier", "findings"):
            self.assertIn(k, f)

    def test_execution_status_marker_in_first_5000(self):
        p = self._big(30)
        rc, out, err, art = p.run()
        self.assertIn("execution_status", out[:5000])
        rep = json.loads(out[:5000]) if len(out) <= 5000 else json.loads(out)
        self.assertIn(rep["execution_status"],
                      ("PASS", "COMPLETED_WITH_FINDINGS", "BLOCKED", "SKIPPED", "UNKNOWN"))

    def test_stdout_small_project_valid(self):
        p = self.make("fixsmall")
        p.java("mod-a", "com.x.service.impl", "SimpleServiceImpl", simple_service())
        p.add_module("mod-a", "mod-a")
        rc, out, err, art = p.run()
        rep = json.loads(out)
        self.assertEqual(rep["checker"], "health")
        self.assertFalse(rep["findings_truncated"])


# ---- §7: baseline compatibility (no auto-refresh) ----

class BaselineTests(FixtureTestCase):
    def test_no_auto_refresh_baseline(self):
        p = self.make("fixbase")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        p.run()
        # P2-C writes phase4-health-gate.json, NOT a formal phase4-scan.json baseline
        self.assertFalse((p.tmp / ".aegis/assessments/architecture/phase4-scan.json").exists())
        self.assertTrue((p.tmp / ".aegis/assessments/architecture/phase4-health-gate.json").exists())

    def test_existing_baseline_unchanged(self):
        p = self.make("fixbaseexist")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        # first run to learn the file's score/tier
        _, _, _, art1 = p.run()
        f1 = self.finding(art1, "MultiRespServiceImpl.java")
        rel = f1["file"]
        prev = {"java": [{"file": rel, "score": f1["score"], "tier": f1["tier"]}], "vue": []}
        p.put(".aegis/assessments/architecture/phase4-scan.json", json.dumps(prev))
        _, _, _, art2 = p.run()
        f2 = self.finding(art2, "MultiRespServiceImpl.java")
        self.assertEqual(f2["baseline_status"], "EXISTING_UNCHANGED")
        self.assertEqual(f2["tier"], "REVIEW")  # not downgraded

    def test_baseline_missing_marks_new(self):
        p = self.make("fixbasenew")
        p.java("biz", "com.x.biz.service.impl", "MultiRespServiceImpl", multisvc())
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        f = self.finding(art, "MultiRespServiceImpl.java")
        self.assertEqual(f["baseline_status"], "NEW")


# ============================================================================
# P2-C.1 — Extensible Analyzer Architecture (F-39 dispatch + registry + coverage)
# ============================================================================

def flex_config(pid, java=True, frontend=None, python=False, modules="",
                profiles="[java-spring]"):
    head = ('schema_version: 1\nproject:\n  project_id: %s\n  project_name: %s\n'
            '  root: ".."\ntechnology:\n' % (pid, pid))
    head += "  java: {enabled: %s, build_tool: maven}\n" % str(java).lower()
    if frontend:
        head += "  frontend: {enabled: %s, framework: %s, language: %s}\n" % (
            str(frontend.get("enabled", True)).lower(),
            frontend.get("framework", "none"), frontend.get("language", "typescript"))
    if python:
        head += "  python: {enabled: true}\n"
    head += "modules:\n" + modules
    head += "governance:\n  mode: observe\n  applicable_profiles: %s\n" % profiles
    return head


class FlexProject(Project):
    def __init__(self, pid, java=True, frontend=None, python=False,
                 profiles="[java-spring]"):
        super().__init__(pid)
        self._java = java
        self._frontend = frontend
        self._python = python
        self._profiles = profiles

    def write_config(self):
        cfg = flex_config(self.pid, self._java, self._frontend, self._python,
                          "".join(self.modules), self._profiles)
        return self.put(".aegis/aegis-project.yaml", cfg)


VUE_FILE = ("<template><div>{{ msg }}</div></template>\n<script setup>\n"
            "import { ref } from 'vue';\nconst msg = ref('hi');\n</script>\n")
TS_FILE = "export function add(a: number, b: number): number { return a + b; }\n"
JS_FILE = ("import { helper } from './util';\n"
           "export function load(){ const x = helper(); if(x){ return x; } return null; }\n")
JSX_FILE = "export default function App(){ return <div>hi</div>; }\n"


class P2C1DispatchTests(FixtureTestCase):
    """Task §7 fixtures A–L via the REAL subprocess checker + frozen gate."""

    def flex(self, pid, **kw):
        p = FlexProject(pid, **kw)
        self.addCleanup(lambda: __import__("shutil").rmtree(p.tmp, ignore_errors=True))
        return p

    def _fe(self, p):
        p.add_module("ui", "ui", kind="frontend", source_roots=("src",))

    # A. Vue + JavaScript — .js must NOT be missed (F-39 core).
    def test_A_vue_javascript(self):
        p = self.flex("p2c1a", java=False,
                      frontend={"framework": "vue", "language": "javascript"})
        self._fe(p)
        p.put("ui/src/App.vue", VUE_FILE)
        p.put("ui/src/main.js", JS_FILE)
        p.put("ui/src/util.js", JS_FILE)
        rc, out, err, art = p.run()
        self.assertEqual(art["summary"]["vue"]["total"], 1)
        self.assertEqual(art["summary"]["javascript"]["total"], 2)
        self.assertEqual(art["summary"]["analyzed_files"], 3)
        self.assertEqual(art["summary"]["discovered_files"], 3)
        self.assertTrue(art["summary"]["coverage_complete"])
        self.assertEqual(art["execution_status"], "PASS")
        self.assertEqual(p.gate(out, rc), "PASS")

    # B. Vue + TypeScript.
    def test_B_vue_typescript(self):
        p = self.flex("p2c1b", java=False,
                      frontend={"framework": "vue", "language": "typescript"})
        self._fe(p)
        p.put("ui/src/App.vue", VUE_FILE)
        p.put("ui/src/app.ts", TS_FILE)
        p.put("ui/src/app2.tsx", TS_FILE)
        _, out, _, art = p.run()
        self.assertEqual(art["summary"]["vue"]["total"], 1)
        self.assertEqual(art["summary"]["typescript"]["total"], 2)
        self.assertTrue(art["summary"]["coverage_complete"])

    # C. React + JavaScript — .jsx must NOT be skipped (F-39 core).
    def test_C_react_javascript(self):
        p = self.flex("p2c1c", java=False,
                      frontend={"framework": "react", "language": "javascript"})
        self._fe(p)
        p.put("ui/src/App.jsx", JSX_FILE)
        p.put("ui/src/index.jsx", JSX_FILE)
        p.put("ui/src/main.js", JS_FILE)
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["javascript"]["total"], 3)
        self.assertEqual(art["summary"]["vue"]["total"], 0)
        self.assertTrue(art["summary"]["coverage_complete"])
        files = {s["by_language"].get("javascript") for s in art["module_stats"]}
        self.assertIn(3, files)

    # D. React + TypeScript — .tsx scanned.
    def test_D_react_typescript(self):
        p = self.flex("p2c1d", java=False,
                      frontend={"framework": "react", "language": "typescript"})
        self._fe(p)
        p.put("ui/src/App.tsx", TS_FILE)
        p.put("ui/src/main.ts", TS_FILE)
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["typescript"]["total"], 2)
        self.assertTrue(art["summary"]["coverage_complete"])

    # E. Pure JavaScript (framework none) incl. .mjs/.cjs.
    def test_E_pure_javascript(self):
        p = self.flex("p2c1e", java=False,
                      frontend={"framework": "none", "language": "javascript"})
        self._fe(p)
        p.put("ui/src/a.js", JS_FILE)
        p.put("ui/src/b.mjs", JS_FILE)
        p.put("ui/src/c.cjs", JS_FILE)
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["javascript"]["total"], 3)
        self.assertTrue(art["summary"]["coverage_complete"])

    # F. Pure TypeScript incl. .mts/.cts.
    def test_F_pure_typescript(self):
        p = self.flex("p2c1f", java=False,
                      frontend={"framework": "none", "language": "typescript"})
        self._fe(p)
        p.put("ui/src/a.ts", TS_FILE)
        p.put("ui/src/b.mts", TS_FILE)
        p.put("ui/src/c.cts", TS_FILE)
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["typescript"]["total"], 3)
        self.assertTrue(art["summary"]["coverage_complete"])

    # G. Java + Vue + TypeScript mixed.
    def test_G_java_vue_ts(self):
        p = self.flex("p2c1g", java=True,
                      frontend={"framework": "vue", "language": "typescript"})
        p.java("biz", "com.x.biz.service.impl", "BizServiceImpl", simple_service("BizServiceImpl"))
        p.add_module("biz", "biz")
        self._fe(p)
        p.put("ui/src/App.vue", VUE_FILE)
        p.put("ui/src/app.ts", TS_FILE)
        _, _, _, art = p.run()
        self.assertEqual(art["summary"]["java"]["total"], 1)
        self.assertEqual(art["summary"]["vue"]["total"], 1)
        self.assertEqual(art["summary"]["typescript"]["total"], 1)
        self.assertTrue(art["summary"]["coverage_complete"])
        self.assertEqual(art["summary"]["framework_adapter_counts"].get("spring"), 1)

    # I. Unsupported language source file → recorded, NOT silent PASS.
    def test_I_unsupported_language(self):
        p = self.flex("p2c1i", java=True)
        p.java("biz", "com.x.biz", "Biz", simple_service("Biz"))
        p.put("biz/src/main/java/com/x/biz/tool.py", "print('hi')\n")
        p.add_module("biz", "biz")
        rc, out, _, art = p.run()
        self.assertEqual(art["summary"]["unsupported_files"], 1)
        self.assertFalse(art["summary"]["coverage_complete"])
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertEqual(p.gate(out, rc), "REVIEW")
        self.assertTrue(any(d["file"].endswith("tool.py")
                            for d in art["coverage"]["unsupported_detail"]))

    # J. Config-enabled language without an analyzer → must NOT PASS.
    def test_J_enabled_language_missing_analyzer(self):
        p = self.flex("p2c1j", java=False, python=True)
        p.add_module("svc", "svc", kind="python", source_roots=("src",))
        p.put("svc/src/app.py", "print('hi')\n")
        # Python now ships as a built-in. Simulate an incomplete installation.
        from unittest.mock import patch
        with patch.dict(hc.REGISTRY):
            hc.REGISTRY.pop("python")
            art = hc.scan_project(p.write_config())
            rc, out = 0, hc.gate_stdout(art)
        self.assertIn("python", art["summary"]["missing_analyzer_languages"])
        self.assertNotEqual(art["execution_status"], "PASS")
        self.assertEqual(p.gate(out, rc), "REVIEW")

    # K. Profile not enabled → SKIPPED with a reason.
    def test_K_profile_disabled_skipped(self):
        p = self.flex("p2c1k", java=False)
        p.java("biz", "com.x.biz", "Biz", simple_service("Biz"))
        p.add_module("biz", "biz")
        _, _, _, art = p.run()
        self.assertEqual(art["execution_status"], "SKIPPED")
        st = art["module_stats"][0]
        self.assertEqual(st["status"], "SKIPPED")
        self.assertTrue(any("enabled is false" in r for r in st["reasons"]))

    # L. Mixed-language partial coverage → REVIEW, not complete PASS.
    def test_L_mixed_partial_coverage(self):
        p = self.flex("p2c1l", java=False,
                      frontend={"framework": "vue", "language": "typescript"})
        self._fe(p)
        p.put("ui/src/App.vue", VUE_FILE)
        p.put("ui/src/app.ts", TS_FILE)
        p.put("ui/src/stray.js", JS_FILE)  # javascript not enabled for this module
        rc, out, _, art = p.run()
        self.assertFalse(art["summary"]["coverage_complete"])
        self.assertGreaterEqual(art["summary"]["skipped_files"], 1)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertEqual(p.gate(out, rc), "REVIEW")

    # stdout <= gate limit; ALL findings preserved in the artifact.
    def test_stdout_budget_and_artifact_findings(self):
        p = self.flex("p2c1big", java=True)
        for i in range(20):
            p.java("biz", "com.x.biz.service.impl", f"Multi{i}ServiceImpl",
                   multisvc(f"Multi{i}ServiceImpl"))
        p.add_module("biz", "biz")
        rc, out, _, art = p.run()
        self.assertLessEqual(len(out), 5000)
        parsed = json.loads(out)  # complete valid JSON within the gate window
        self.assertEqual(parsed["checker"], "health")
        self.assertEqual(len(art["findings"]), 20)
        self.assertGreaterEqual(len(art["findings"]), len(parsed.get("findings", [])))
        self.assertEqual(p.gate(out, rc), "REVIEW")


class P2C1RegistryTests(unittest.TestCase):
    """Task §4/§5: registry, custom adapter, framework independence (in-process)."""

    def test_builtin_registry_metadata(self):
        for aid in ("java", "vue", "typescript", "javascript", "spring"):
            self.assertIn(aid, hc.REGISTRY)
        for aid in ("java", "vue", "typescript", "javascript"):
            md = hc.REGISTRY[aid].metadata()
            self.assertEqual(md["analyzer_type"], "language")
            for key in ("analyzer_id", "supported_languages", "supported_extensions",
                        "supported_profiles", "capabilities"):
                self.assertIn(key, md)
        self.assertEqual(hc.REGISTRY["spring"].metadata()["analyzer_type"], "framework")

    def test_extension_map_complete(self):
        m = hc.extension_language_map()
        for ext in (".java", ".vue", ".ts", ".tsx", ".mts", ".cts",
                    ".js", ".jsx", ".mjs", ".cjs"):
            self.assertIn(ext, m)
        self.assertEqual(m[".js"], "javascript")
        self.assertEqual(m[".jsx"], "javascript")
        self.assertEqual(m[".tsx"], "typescript")

    def test_custom_adapter_registration_and_dispatch(self):
        class CustomAdapter(hc.FrameworkAdapter):
            analyzer_id = "custom-test"
            supported_languages = {"java"}
            supported_profiles = {"java-spring"}
            capabilities = {"custom_marker": True}

            def augment(self, content, signals, filepath):
                signals["custom_marker"] = True

        hc.register_analyzer(CustomAdapter())
        try:
            adapters = hc.framework_adapters_for(["java-spring"], "java")
            self.assertIn("custom-test", [a.analyzer_id for a in adapters])
            with tempfile.TemporaryDirectory() as td:
                f = Path(td) / "X.java"
                f.write_text("public class X { public void m(){return;} }")
                sig = hc.analyze_java_file(str(f), td, adapters)
            self.assertIn("custom-test", sig["framework_adapters_applied"])
            self.assertTrue(sig.get("custom_marker"))
        finally:
            hc.REGISTRY.pop("custom-test", None)

    def test_language_analysis_without_framework_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "Svc.java"
            f.write_text("import org.springframework.beans.factory.annotation.Autowired;\n"
                         "public class Svc { @Autowired private Object dep; "
                         "public void m(){return;} }")
            sig = hc.analyze_java_file(str(f), td, framework_adapters=[])
        # Language-level analysis still runs; Spring signals neutral, none applied.
        self.assertGreater(sig["loc"], 0)
        self.assertGreaterEqual(sig["methods"], 1)
        self.assertEqual(sig["framework_adapters_applied"], [])
        self.assertEqual(sig["autowired_deps"], 0)
        self.assertIn(sig["tier"], ("INFO", "REVIEW", "BLOCK"))
        # With the Spring adapter active the same file yields the framework signal.
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "Svc.java"
            f.write_text("import org.springframework.beans.factory.annotation.Autowired;\n"
                         "public class Svc { @Autowired private Object dep; "
                         "public void m(){return;} }")
            sig2 = hc.analyze_java_file(str(f), td, [hc.SpringFrameworkAdapter()])
        self.assertEqual(sig2["autowired_deps"], 1)
        self.assertIn("spring", sig2["framework_adapters_applied"])

    def test_yaml_cannot_inject_python_analyzer(self):
        # unknown_fields_policy=reject: a YAML-named plugin path is rejected, proving
        # there is no dynamic-execution dispatch path (task §4).
        p = FlexProject("p2c1evil", java=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(p.tmp, ignore_errors=True))
        p.java("biz", "com.x.biz", "Biz", simple_service("Biz"))
        p.add_module("biz", "biz")
        cfg = flex_config("p2c1evil", java=True, modules="".join(p.modules))
        cfg = cfg.replace("technology:\n", "technology:\n  analyzer_plugin: \"/tmp/evil.py\"\n")
        path = p.put(".aegis/aegis-project.yaml", cfg)
        r = subprocess.run([sys.executable, str(SCRIPT), "scan", "--json", "--config", str(path)],
                           capture_output=True, text=True)
        rep = json.loads(r.stdout)
        self.assertEqual(rep["execution_status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main(verbosity=2)