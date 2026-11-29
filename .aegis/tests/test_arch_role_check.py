"""AEGIS v1.1 WP-A — Architecture Role Checker (arch-role-check.py) tests.

Real subprocess runs against tempfile fixture projects (no mocks, no real
project tree, no database). Mirrors test_arch_check.py / test_mapper_check.py:
hyphenated scripts loaded via importlib, frozen core loader used unchanged,
assertions on REAL exit codes and the written architecture-scan.json artifact.

Coverage (task acceptance scenarios):
- custom role accepted (custom policy via registry role_policy override)
- legal role dependency = PASS (all candidate generic roles)
- illegal role dependency = blocking violation (ARCH-002, exit 2)
- cycle detected (ARCH-001 DFS reused from arch-check, exit 2)
- responsibility missing = advisory (exit 0, COMPLETED_WITH_FINDINGS)
- drift detected vs prior snapshot (advisory ARCH-DRIFT)
- registry absent = SKIPPED (exit 0, artifact still written)
- malformed registry/policy/snapshot = BLOCKED (exit 4)
- clean = PASS (COMPLETED, exit 0, zero findings)
Plus: fail-closed UNKNOWN (role gaps never PASS), public-interface exposure
advisories, ARCH-003 ownership reuse, ADR linkage, --json contract, cwd
independence, finding schema, core helper unit checks.
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

AEGIS_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = AEGIS_ROOT / "scripts" / "arch-role-check.py"
sys.path.insert(0, str(AEGIS_ROOT))

from core.architecture import (  # noqa: E402
    VERDICT_ILLEGAL, VERDICT_LEGAL, VERDICT_UNKNOWN,
    compare_snapshot, edge_verdict, load_role_policy, normalize_adr_id,
)

DEFAULT_REGISTRY = ".aegis/governance/registries/architecture.yaml"
DEFAULT_SNAPSHOT = ".aegis/assessments/architecture/architecture-snapshot.yaml"
ARTIFACT = ".aegis/assessments/architecture/architecture-scan.json"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "arch_role_check_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


role_check = _load_script()


# ---- fixture builders --------------------------------------------------------

CONFIG_TMPL = """schema_version: 1
project:
  project_id: {pid}
  project_name: "WP-A role fixture {pid}"
  root: ".."
technology:
  java:
    enabled: true
    build_tool: maven
modules:
{modules}
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  exceptions_path: .aegis/assessments/architecture/exceptions.yaml
  applicable_profiles: [java-spring]
"""


def module_yaml(mid, deps=(), public=(), tables=()):
    return "\n".join([
        f"  - module_id: {mid}",
        f"    module_path: {mid}",
        "    kind: java",
        '    source_roots: ["src/main/java"]',
        f"    package_prefix: com.example.{mid}",
        "    allowed_dependencies: [" + ", ".join(deps) + "]",
        "    public_services: [" + ", ".join(public) + "]",
        "    owned_tables: [" + ", ".join(tables) + "]",
    ])


def build_project(pid, mods, registry=None):
    """mods: {module_id: {deps?, public?, tables?}} -> fixture project root."""
    tmp = Path(tempfile.mkdtemp(prefix=f"aegis-wpa-{pid}-"))
    root = tmp / pid
    aegis = root / ".aegis"
    aegis.mkdir(parents=True)
    modules_text = "\n".join(
        module_yaml(mid, spec.get("deps", ()), spec.get("public", ()),
                    spec.get("tables", ()))
        for mid, spec in mods.items())
    (aegis / "aegis-project.yaml").write_text(
        CONFIG_TMPL.format(pid=pid, modules=modules_text), encoding="utf-8")
    for mid in mods:
        (root / mid / "src" / "main" / "java").mkdir(parents=True)
    if registry is not None:
        put(root, DEFAULT_REGISTRY, registry)
    return root


def put(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def registry_yaml(entries, role_policy=None, snapshot=None, adr=None):
    lines = ["version: 1"]
    if role_policy:
        lines.append(f"role_policy: {role_policy}")
    if snapshot:
        lines.append(f"snapshot: {snapshot}")
    if adr:
        lines.append("adr: [" + ", ".join(adr) + "]")
    if not entries:
        lines.append("modules: {}")
        return "\n".join(lines) + "\n"
    lines.append("modules:")
    for mid, entry in entries.items():
        lines.append(f"  {mid}:")
        lines.append(f"    role: {entry['role']}")
        if "responsibilities" in entry:
            resp = entry["responsibilities"]
            if resp:
                lines.append("    responsibilities:")
                for r in resp:
                    lines.append(f'      - "{r}"')
            else:
                lines.append("    responsibilities: []")
        if "public_interfaces" in entry:
            lines.append("    public_interfaces: ["
                         + ", ".join(entry["public_interfaces"]) + "]")
        if "adr" in entry:
            lines.append("    adr: [" + ", ".join(entry["adr"]) + "]")
    return "\n".join(lines) + "\n"


def policy_yaml(edges, roles=None, policy_id="fixture.custom_policy"):
    lines = ["version: 1", f"policy_id: {policy_id}"]
    if roles:
        lines.append("roles: [" + ", ".join(roles) + "]")
    if edges:
        lines.append("allowed_edges:")
        for src, tgt in edges:
            lines.append(f"  - {{from: {src}, to: {tgt}}}")
    else:
        lines.append("allowed_edges: []")
    return "\n".join(lines) + "\n"


def snapshot_yaml(entries):
    lines = ["version: 1", 'captured_at: "2026-11-01"']
    if not entries:
        lines.append("modules: {}")
        return "\n".join(lines) + "\n"
    lines.append("modules:")
    for mid, entry in entries.items():
        lines.append(f"  {mid}:")
        if entry.get("role"):
            lines.append(f"    role: {entry['role']}")
        lines.append("    allowed_dependencies: ["
                     + ", ".join(entry.get("deps", ())) + "]")
    return "\n".join(lines) + "\n"


def run_scan(root, *extra, cwd=None):
    cmd = [sys.executable, str(SCRIPT), "scan",
           "--config", str(root / ".aegis" / "aegis-project.yaml"), *extra]
    return subprocess.run(cmd, capture_output=True, text=True,
                          cwd=str(cwd) if cwd else str(root), timeout=120)


def read_artifact(root):
    return json.loads((root / ARTIFACT).read_text(encoding="utf-8"))


def findings_of(art, prefix):
    return [f for f in art["findings"] if f["id"].startswith(prefix)]


# Standard clean topology: every declared edge legal under the shipped policy.
CLEAN_MODS = {
    "web": {"deps": ["app", "shared"]},
    "app": {"deps": ["domain", "shared"]},
    "domain": {"deps": [], "tables": ["orders"]},
    "infra": {"deps": ["domain", "shared"]},
    "shared": {"deps": []},
}
CLEAN_ROLES = {"web": "Entry", "app": "Application", "domain": "Domain",
               "infra": "Infrastructure", "shared": "Shared"}


def clean_entries(**overrides):
    entries = {
        mid: {"role": role, "responsibilities": [f"{mid} owns its slice"]}
        for mid, role in CLEAN_ROLES.items()
    }
    for mid, patch in overrides.items():
        entries[mid].update(patch)
    return entries


def clean_project(pid, **overrides):
    return build_project(pid, CLEAN_MODS,
                         registry=registry_yaml(clean_entries(**overrides)))


# ---- clean / legal / custom roles --------------------------------------------

class TestCleanAndLegal(unittest.TestCase):

    def test_clean_pass(self):
        root = clean_project("wpa-clean")
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertEqual(art["summary"]["unknown_count"], 0)
        # config + registry + shipped policy
        self.assertEqual(art["summary"]["scanned_files"], 3)
        self.assertEqual(art["roles"], CLEAN_ROLES)
        self.assertEqual(art["cycles"], [])
        self.assertTrue(all(e["verdict"] == "legal"
                            for e in art["declared_edges"]))
        self.assertEqual(art["findings"], [])

    def test_all_candidate_roles_legal_edges(self):
        mods = dict(CLEAN_MODS)
        mods["integration"] = {"deps": ["app", "shared"]}
        entries = clean_entries()
        entries["integration"] = {"role": "Integration",
                                  "responsibilities": ["external adapters"]}
        root = build_project("wpa-allroles", mods,
                             registry=registry_yaml(entries))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_custom_role_accepted(self):
        mods = {"gateway": {"deps": ["analytics"]}, "analytics": {"deps": []}}
        entries = {
            "gateway": {"role": "Gateway",
                        "responsibilities": ["route external requests"]},
            "analytics": {"role": "Analytics",
                          "responsibilities": ["reporting projections"]},
        }
        root = build_project(
            "wpa-custom", mods,
            registry=registry_yaml(entries,
                                   role_policy=".aegis/governance/custom-policy.yaml"))
        put(root, ".aegis/governance/custom-policy.yaml",
            policy_yaml([("Gateway", "Analytics")],
                        roles=["Gateway", "Analytics"]))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["roles"],
                         {"gateway": "Gateway", "analytics": "Analytics"})
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_custom_role_illegal_edge_still_blocking(self):
        mods = {"gateway": {"deps": ["analytics"]}, "analytics": {"deps": []}}
        entries = {
            "gateway": {"role": "Gateway", "responsibilities": ["r"]},
            "analytics": {"role": "Analytics", "responsibilities": ["r"]},
        }
        root = build_project(
            "wpa-custom-bad", mods,
            registry=registry_yaml(entries,
                                   role_policy=".aegis/governance/custom-policy.yaml"))
        # custom policy permits only the reverse direction
        put(root, ".aegis/governance/custom-policy.yaml",
            policy_yaml([("Analytics", "Gateway")]))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = findings_of(art, "ARCH-002:role-direction:gateway->analytics")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")

    def test_json_flag_prints_artifact(self):
        root = clean_project("wpa-json")
        proc = run_scan(root, "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        printed = json.loads(proc.stdout)
        self.assertEqual(printed, read_artifact(root))

    def test_finding_schema_and_relative_locations(self):
        root = clean_project("wpa-schema",
                             app={"responsibilities": []})
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(set(art["summary"]),
                         {"scanned_files", "findings_count", "unknown_count"})
        self.assertTrue(art["findings"])
        for f in art["findings"]:
            self.assertEqual(set(f),
                             {"id", "severity", "category", "message", "location"})
            self.assertIn(f["severity"], ("blocking", "advisory", "unknown"))
            self.assertFalse(f["location"].startswith("/"),
                             f"location must be project-relative: {f}")
            self.assertTrue(f["id"] and f["message"] and f["category"])

    def test_scan_from_different_cwd(self):
        root = clean_project("wpa-cwd")
        other = Path(tempfile.mkdtemp(prefix="aegis-wpa-elsewhere-"))
        proc = run_scan(root, cwd=other)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["project_root"], str(root))
        self.assertFalse((other / ARTIFACT).exists())

    def test_registry_override_path(self):
        root = build_project("wpa-override", CLEAN_MODS)
        put(root, ".aegis/custom-roles.yaml", registry_yaml(clean_entries()))
        proc = run_scan(root, "--registry", str(root / ".aegis/custom-roles.yaml"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["registry_file"], ".aegis/custom-roles.yaml")

    def test_data_ownership_reused_arch003(self):
        root = clean_project("wpa-ownership")
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["data_ownership"]["rule"], "ARCH-003")
        self.assertEqual(art["data_ownership"]["tables"], {"orders": "domain"})
        self.assertEqual(art["data_ownership"]["conflicts"], [])
        self.assertEqual(findings_of(art, "ARCH-003"), [])


# ---- blocking violations ------------------------------------------------------

class TestBlockingViolations(unittest.TestCase):

    def test_illegal_role_dependency_blocking(self):
        mods = dict(CLEAN_MODS)
        mods["domain"] = {"deps": ["infra"]}   # Domain -> Infrastructure: illegal
        mods["infra"] = {"deps": []}           # no cycle: isolate direction
        root = build_project("wpa-illegal", mods,
                             registry=registry_yaml(clean_entries()))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = findings_of(art, "ARCH-002:role-direction:domain->infra")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")
        self.assertIn("Domain -> Infrastructure", hits[0]["message"])
        self.assertEqual(art["cycles"], [])
        edge = [e for e in art["declared_edges"]
                if e["source"] == "domain" and e["target"] == "infra"][0]
        self.assertEqual(edge["verdict"], "illegal")

    def test_cycle_detected_custom_roles_isolated(self):
        mods = {"a": {"deps": ["b"]}, "b": {"deps": ["a"]}}
        entries = {"a": {"role": "Alpha", "responsibilities": ["r"]},
                   "b": {"role": "Beta", "responsibilities": ["r"]}}
        root = build_project(
            "wpa-cycle", mods,
            registry=registry_yaml(entries,
                                   role_policy=".aegis/governance/custom-policy.yaml"))
        # both directions legal -> the ONLY blocking finding is the cycle
        put(root, ".aegis/governance/custom-policy.yaml",
            policy_yaml([("Alpha", "Beta"), ("Beta", "Alpha")]))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(len(art["cycles"]), 1)
        cyc = art["cycles"][0]
        self.assertEqual(cyc[0], cyc[-1])
        self.assertEqual(set(cyc), {"a", "b"})
        hits = findings_of(art, "ARCH-001:cycle:")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "blocking")
        self.assertEqual(findings_of(art, "ARCH-002"), [])

    def test_cycle_with_shipped_roles(self):
        mods = dict(CLEAN_MODS)
        mods["domain"] = {"deps": ["app"]}     # app->domain->app cycle
        root = build_project("wpa-cycle2", mods,
                             registry=registry_yaml(clean_entries()))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertTrue(findings_of(art, "ARCH-001:cycle:"))
        # Domain -> Application is also role-illegal; both rules fire
        self.assertTrue(findings_of(art, "ARCH-002:role-direction:domain->app"))

    def test_blocking_dominates_unknown(self):
        mods = dict(CLEAN_MODS)
        mods["domain"] = {"deps": ["infra"]}
        mods["infra"] = {"deps": []}
        entries = clean_entries()
        del entries["shared"]                  # unregistered -> UNKNOWN edges
        root = build_project("wpa-mixed", mods, registry=registry_yaml(entries))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertGreater(art["summary"]["unknown_count"], 0)
        self.assertTrue(findings_of(art, "ARCH-002:role-direction:"))


# ---- advisory findings ---------------------------------------------------------

class TestAdvisoryFindings(unittest.TestCase):

    def test_responsibility_missing_advisory(self):
        entries = clean_entries()
        del entries["app"]["responsibilities"]
        root = build_project("wpa-resp", CLEAN_MODS,
                             registry=registry_yaml(entries))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = findings_of(art, "EQ-02:responsibility-missing:app")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "advisory")
        self.assertEqual(art["summary"]["unknown_count"], 0)

    def test_responsibilities_empty_list_advisory(self):
        root = clean_project("wpa-resp-empty", app={"responsibilities": []})
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertTrue(findings_of(art, "EQ-02:responsibility-missing:app"))

    def test_internal_impl_type_exposed_advisory(self):
        mods = dict(CLEAN_MODS)
        mods["app"] = {"deps": ["domain", "shared"],
                       "public": ["com.example.app.OrderServiceImpl"]}
        root = build_project("wpa-impl", mods,
                             registry=registry_yaml(clean_entries()))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = findings_of(art, "ARCH-002:internal-type-exposed:app:OrderServiceImpl")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "advisory")

    def test_mapper_declared_public_interface_advisory(self):
        root = clean_project(
            "wpa-mapperpub",
            app={"public_interfaces": ["com.example.app.OrderMapper"]})
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertTrue(findings_of(
            art, "ARCH-002:internal-type-exposed:app:OrderMapper"))

    def test_undeclared_public_exposure_advisory(self):
        mods = dict(CLEAN_MODS)
        mods["app"] = {"deps": ["domain", "shared"],
                       "public": ["com.example.app.IOtherService"]}
        root = build_project(
            "wpa-undeclared", mods,
            registry=registry_yaml(clean_entries(
                app={"public_interfaces": ["com.example.app.IOrderService"]})))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        hits = findings_of(
            art, "ARCH-002:undeclared-public-exposure:app:IOtherService")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "advisory")

    def test_declared_public_matching_no_finding(self):
        mods = dict(CLEAN_MODS)
        mods["app"] = {"deps": ["domain", "shared"],
                       "public": ["com.example.app.IOrderService"]}
        root = build_project(
            "wpa-declared-ok", mods,
            registry=registry_yaml(clean_entries(
                app={"public_interfaces": ["IOrderService"]})))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")

    def test_role_undeclared_advisory_and_unknown_edges(self):
        entries = clean_entries()
        del entries["shared"]
        root = build_project("wpa-unreg", CLEAN_MODS,
                             registry=registry_yaml(entries))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        advisory = findings_of(art, "EQ-02:role-undeclared:shared")
        self.assertEqual(len(advisory), 1)
        self.assertEqual(advisory[0]["severity"], "advisory")
        unknown = findings_of(art, "ARCH-002:role-unknown:")
        self.assertTrue(unknown)
        self.assertTrue(all(f["severity"] == "unknown" for f in unknown))
        self.assertEqual(art["summary"]["unknown_count"], len(unknown))


# ---- fail-closed UNKNOWN --------------------------------------------------------

class TestUnknownFailClosed(unittest.TestCase):

    def test_role_not_in_policy_unknown(self):
        entries = clean_entries()
        entries["domain"]["role"] = "Mystery"   # absent from shipped policy
        root = build_project("wpa-gap", CLEAN_MODS,
                             registry=registry_yaml(entries))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        hits = findings_of(art, "ARCH-002:role-not-in-policy:app->domain")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "unknown")
        self.assertNotEqual(art["execution_status"], "COMPLETED")

    def test_unregistered_target_unknown(self):
        mods = {"a": {"deps": ["b"]}, "b": {"deps": []}}
        entries = {"a": {"role": "Entry", "responsibilities": ["r"]}}
        root = build_project("wpa-unreg-tgt", mods,
                             registry=registry_yaml(entries))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertTrue(findings_of(art, "ARCH-002:role-unknown:a->b"))
        self.assertTrue(findings_of(art, "EQ-02:role-undeclared:b"))


# ---- drift -----------------------------------------------------------------------

class TestDrift(unittest.TestCase):

    def test_drift_dependencies_detected(self):
        root = clean_project("wpa-drift-deps")
        snap = {mid: {"role": CLEAN_ROLES[mid],
                      "deps": list(CLEAN_MODS[mid].get("deps", ()))}
                for mid in CLEAN_MODS}
        snap["app"]["deps"] = ["domain"]        # shared edge added since snapshot
        put(root, DEFAULT_SNAPSHOT, snapshot_yaml(snap))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertTrue(art["drift"]["evaluated"])
        hits = findings_of(art, "ARCH-DRIFT:dependencies:app")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "advisory")
        self.assertIn("shared", hits[0]["message"])

    def test_drift_role_detected(self):
        root = clean_project("wpa-drift-role")
        snap = {mid: {"role": CLEAN_ROLES[mid],
                      "deps": list(CLEAN_MODS[mid].get("deps", ()))}
                for mid in CLEAN_MODS}
        snap["app"]["role"] = "Domain"
        put(root, DEFAULT_SNAPSHOT, snapshot_yaml(snap))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        hits = findings_of(art, "ARCH-DRIFT:role:app")
        self.assertEqual(len(hits), 1)
        self.assertIn("Domain", hits[0]["message"])
        self.assertIn("Application", hits[0]["message"])

    def test_drift_module_added_and_removed(self):
        root = clean_project("wpa-drift-mods")
        snap = {mid: {"role": CLEAN_ROLES[mid],
                      "deps": list(CLEAN_MODS[mid].get("deps", ()))}
                for mid in CLEAN_MODS if mid != "shared"}
        snap["legacy"] = {"role": "Domain", "deps": []}
        put(root, DEFAULT_SNAPSHOT, snapshot_yaml(snap))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertTrue(findings_of(art, "ARCH-DRIFT:module-added:shared"))
        self.assertTrue(findings_of(art, "ARCH-DRIFT:module-removed:legacy"))

    def test_no_snapshot_no_drift(self):
        root = clean_project("wpa-nodrift")
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertFalse(art["drift"]["evaluated"])
        self.assertIsNone(art["drift"]["snapshot"])
        self.assertEqual(findings_of(art, "ARCH-DRIFT"), [])

    def test_identical_snapshot_no_drift(self):
        root = clean_project("wpa-samesnap")
        snap = {mid: {"role": CLEAN_ROLES[mid],
                      "deps": list(CLEAN_MODS[mid].get("deps", ()))}
                for mid in CLEAN_MODS}
        put(root, DEFAULT_SNAPSHOT, snapshot_yaml(snap))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertTrue(art["drift"]["evaluated"])
        self.assertEqual(art["summary"]["scanned_files"], 4)
        self.assertEqual(findings_of(art, "ARCH-DRIFT"), [])

    def test_explicit_snapshot_missing_blocked(self):
        root = build_project(
            "wpa-snapmissing", CLEAN_MODS,
            registry=registry_yaml(clean_entries(),
                                   snapshot=".aegis/assessments/architecture/nope.yaml"))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertEqual(art["reasons"][0]["code"], "SNAPSHOT_MISSING")

    def test_malformed_snapshot_blocked(self):
        root = clean_project("wpa-snapbad")
        put(root, DEFAULT_SNAPSHOT, "version: 1\nmodules: [1, 2]\n")
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertEqual(art["reasons"][0]["code"], "SNAPSHOT_STRUCTURE")

    def test_drift_without_adr_advisory(self):
        root = clean_project("wpa-drift-noadr")
        snap = {mid: {"role": CLEAN_ROLES[mid],
                      "deps": list(CLEAN_MODS[mid].get("deps", ()))}
                for mid in CLEAN_MODS}
        snap["app"]["deps"] = ["domain"]
        put(root, DEFAULT_SNAPSHOT, snapshot_yaml(snap))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertTrue(findings_of(art, "ADR-LINK:drift-without-adr:app"))

    def test_drift_with_adr_no_link_finding(self):
        root = clean_project("wpa-drift-adr", app={"adr": ["ADR-0012"]})
        snap = {mid: {"role": CLEAN_ROLES[mid],
                      "deps": list(CLEAN_MODS[mid].get("deps", ()))}
                for mid in CLEAN_MODS}
        snap["app"]["deps"] = ["domain"]
        put(root, DEFAULT_SNAPSHOT, snapshot_yaml(snap))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertTrue(findings_of(art, "ARCH-DRIFT:dependencies:app"))
        self.assertEqual(findings_of(art, "ADR-LINK:drift-without-adr:app"), [])


# ---- ADR linkage -------------------------------------------------------------------

class TestAdrLinkage(unittest.TestCase):

    def test_adr_resolved_in_project(self):
        root = clean_project("wpa-adr-project", app={"adr": ["ADR-0099"]})
        put(root, ".aegis/governance/adr/ADR-0099-fixture-decision.md",
            "# ADR-0099\n")
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        links = [l for l in art["adr_links"] if l["adr_id"] == "ADR-0099"]
        self.assertEqual(len(links), 1)
        self.assertTrue(links[0]["resolved"])
        self.assertEqual(links[0]["source"], "project")

    def test_adr_resolved_via_aegis_fallback(self):
        root = clean_project("wpa-adr-aegis", app={"adr": ["ADR-0012"]})
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED")
        links = [l for l in art["adr_links"] if l["adr_id"] == "ADR-0012"]
        self.assertEqual(len(links), 1)
        self.assertTrue(links[0]["resolved"])
        self.assertEqual(links[0]["source"], "aegis")

    def test_adr_missing_advisory(self):
        root = build_project("wpa-adr-missing", CLEAN_MODS,
                             registry=registry_yaml(clean_entries(),
                                                    adr=["ADR-9999"]))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = findings_of(art, "ADR-LINK:missing:registry:ADR-9999")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "advisory")

    def test_adr_invalid_token_advisory(self):
        root = build_project("wpa-adr-invalid", CLEAN_MODS,
                             registry=registry_yaml(clean_entries(),
                                                    adr=["DECISION-1"]))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertTrue(findings_of(art, "ADR-LINK:invalid-id:registry:DECISION-1"))


# ---- SKIPPED / BLOCKED ----------------------------------------------------------------

class TestSkippedBlocked(unittest.TestCase):

    def test_registry_absent_skipped(self):
        root = build_project("wpa-skip", CLEAN_MODS)
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertEqual(art["summary"]["scanned_files"], 1)
        self.assertEqual(art["findings"], [])

    def test_registry_override_absent_skipped(self):
        root = build_project("wpa-skip-override", CLEAN_MODS)
        proc = run_scan(root, "--registry", str(root / ".aegis" / "nope.yaml"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "SKIPPED")

    def test_malformed_registry_yaml_blocked(self):
        root = build_project("wpa-badyaml", CLEAN_MODS,
                             registry="version: 1\nmodules: [unclosed\n")
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertEqual(art["reasons"][0]["code"], "REGISTRY_YAML_PARSE_ERROR")

    def test_registry_bad_shapes_blocked(self):
        cases = {
            "missing-version": "modules: {}\n",
            "wrong-version": "version: 2\nmodules: {}\n",
            "modules-list": "version: 1\nmodules: []\n",
            "entry-not-mapping": "version: 1\nmodules:\n  app: Domain\n",
            "missing-role": ("version: 1\nmodules:\n  app:\n"
                             "    responsibilities: [\"r\"]\n"),
            "empty-role": "version: 1\nmodules:\n  app:\n    role: \"\"\n",
            "unknown-top-field": "version: 1\nmodules: {}\nextra: 1\n",
            "unknown-entry-field": ("version: 1\nmodules:\n  app:\n"
                                    "    role: Domain\n    layer: core\n"),
            "resp-not-list": ("version: 1\nmodules:\n  app:\n"
                              "    role: Domain\n    responsibilities: oops\n"),
            "blank-resp": ("version: 1\nmodules:\n  app:\n"
                           "    role: Domain\n    responsibilities: [\"  \"]\n"),
            "unknown-module-id": ("version: 1\nmodules:\n  ghost:\n"
                                  "    role: Domain\n"),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                root = build_project(f"wpa-shape-{name}", CLEAN_MODS,
                                     registry=text)
                proc = run_scan(root)
                self.assertEqual(proc.returncode, 4,
                                 proc.stdout + proc.stderr)
                art = read_artifact(root)
                self.assertEqual(art["execution_status"], "BLOCKED")
                self.assertTrue(art["reasons"])
                if name == "unknown-module-id":
                    self.assertEqual(art["reasons"][0]["code"],
                                     "REGISTRY_UNKNOWN_MODULE")

    def test_policy_missing_blocked(self):
        root = build_project(
            "wpa-polmissing", CLEAN_MODS,
            registry=registry_yaml(clean_entries(),
                                   role_policy=".aegis/governance/absent.yaml"))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        art = read_artifact(root)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertEqual(art["reasons"][0]["code"], "ROLE_POLICY_MISSING")

    def test_policy_malformed_blocked(self):
        cases = {
            "no-edges": "version: 1\npolicy_id: x\n",
            "edge-missing-to": ("version: 1\nallowed_edges:\n"
                                "  - {from: Entry}\n"),
            "bad-version": "version: 9\nallowed_edges: []\n",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                root = build_project(
                    f"wpa-polbad-{name}", CLEAN_MODS,
                    registry=registry_yaml(
                        clean_entries(),
                        role_policy=".aegis/governance/custom-policy.yaml"))
                put(root, ".aegis/governance/custom-policy.yaml", text)
                proc = run_scan(root)
                self.assertEqual(proc.returncode, 4,
                                 proc.stdout + proc.stderr)
                art = read_artifact(root)
                self.assertEqual(art["execution_status"], "BLOCKED")
                self.assertTrue(art["reasons"][0]["code"].startswith("POLICY_"))

    def test_config_missing_blocked_no_artifact(self):
        root = build_project("wpa-noconfig", CLEAN_MODS)
        proc = run_scan(root, "--config", str(root / ".aegis" / "absent.yaml"),
                        "--json")
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["execution_status"], "BLOCKED")
        self.assertTrue(report["reasons"])
        self.assertFalse((root / ARTIFACT).exists())

    def test_invalid_config_blocked(self):
        # frozen validator rejects unknown dependency targets before we run
        mods = {"a": {"deps": ["ghost"]}, "b": {"deps": []}}
        root = build_project("wpa-badconfig", mods,
                             registry=registry_yaml({}))
        proc = run_scan(root)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertFalse((root / ARTIFACT).exists())


# ---- core helper unit checks -------------------------------------------------------

class TestCoreHelpers(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.policy = load_role_policy(AEGIS_ROOT / "governance" / "role-policy.yaml")

    def test_edge_verdict_matrix(self):
        p = self.policy
        self.assertEqual(edge_verdict(p, "Entry", "Application"), VERDICT_LEGAL)
        self.assertEqual(edge_verdict(p, "Infrastructure", "Domain"), VERDICT_LEGAL)
        self.assertEqual(edge_verdict(p, "Domain", "Infrastructure"), VERDICT_ILLEGAL)
        self.assertEqual(edge_verdict(p, "Application", "Entry"), VERDICT_ILLEGAL)
        self.assertEqual(edge_verdict(p, "Domain", "Shared"), VERDICT_ILLEGAL)
        self.assertEqual(edge_verdict(p, "Mystery", "Domain"), VERDICT_UNKNOWN)
        self.assertEqual(edge_verdict(p, "Entry", "Mystery"), VERDICT_UNKNOWN)

    def test_compare_snapshot_records(self):
        from core.architecture import SnapshotEntry
        snapshot = {
            "app": SnapshotEntry(role="Domain", allowed_dependencies=frozenset({"domain"})),
            "legacy": SnapshotEntry(role="Shared", allowed_dependencies=frozenset()),
        }
        current = {
            "app": ("Application", frozenset({"domain", "shared"})),
            "web": ("Entry", frozenset({"app"})),
        }
        records = compare_snapshot(snapshot, current)
        kinds = {(r.module_id, r.kind) for r in records}
        self.assertEqual(kinds, {
            ("app", "role"), ("app", "dependencies"),
            ("legacy", "module-removed"), ("web", "module-added"),
        })
        dep = [r for r in records if r.module_id == "app"
               and r.kind == "dependencies"][0]
        self.assertEqual(dep.added_dependencies, ("shared",))
        self.assertEqual(dep.removed_dependencies, ())

    def test_normalize_adr_id(self):
        self.assertEqual(normalize_adr_id("ADR-0012"), "ADR-0012")
        self.assertEqual(normalize_adr_id("ADR-0012-module-role-model.md"),
                         "ADR-0012")
        self.assertIsNone(normalize_adr_id("DECISION-1"))
        self.assertIsNone(normalize_adr_id(""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
