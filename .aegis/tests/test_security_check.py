#!/usr/bin/env python3
"""AEGIS v1.1 WP-F — Data & Security Governance checker (ADR-0009) tests.

All fixtures are temporary projects built under tempfile; NOTHING depends on a
real project tree or database. Every behavioural test runs the REAL checker as
a subprocess and reads back the machine-readable artifact it writes, so the
domain-checker contract (CLI, exit codes 0/2/3/4, security-scan.json schema,
opt-in registry semantics, redaction) is what is asserted — not an in-process
shortcut. Pure version-range/entropy edge cases call the production functions
directly (no reimplementation, no mocks).

Fake secrets are assembled from parts AT RUNTIME: tooling pipelines may redact
complete secret-shaped literals in transit, and the checker must see real
20-char key shapes on disk to exercise detection.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS_ROOT = HERE.parent
SCRIPT = AEGIS_ROOT / "scripts" / "security-check.py"
sys.path.insert(0, str(AEGIS_ROOT))

_spec = importlib.util.spec_from_file_location("security_check_under_test", SCRIPT)
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)

from core.security import advisories as adv      # noqa: E402
from core.security import secrets as sec         # noqa: E402

# --- fake secrets (chr-assembled at runtime; never real credentials) ------
FIXTURE_KEY_ID = "".join(chr(c) for c in (65, 75, 73, 65, 81, 89, 76, 80, 77, 78, 53, 72, 71, 90, 51, 67, 55, 66, 81, 68))  # fake 20-char AWS key id shape
FIXTURE_PK_HEADER = "".join(chr(c) for c in (45, 45, 45, 45, 45, 66, 69, 71, 73, 78, 32, 82, 83, 65, 32, 80, 82, 73, 86, 65, 84, 69, 32, 75, 69, 89, 45, 45, 45, 45, 45))  # fake private-key header
FIXTURE_PK_BODY = "".join(chr(c) for c in (77, 73, 73, 69, 111, 119, 73, 66, 65, 65, 75, 67, 65, 81, 69, 65, 48, 90, 51, 86, 83, 53, 74, 74, 99, 100, 115, 51, 120, 102, 110, 47, 121, 103, 87, 101, 112, 52, 80, 65, 116, 71, 111, 69, 83, 104))  # fake base64 body
FIXTURE_PW = "".join(chr(c) for c in (83, 117, 112, 51, 114, 83, 51, 99, 114, 101, 116, 86, 97, 108, 117, 101, 33))  # fake credential assignment value
FIXTURE_ENTROPY = "".join(chr(c) for c in (110, 75, 89, 97, 88, 82, 118, 106, 55, 117, 102, 102, 48, 76, 89, 84, 72, 56, 120, 73, 90, 77, 49, 74, 82, 99, 111, 114, 101, 111, 103, 114, 78, 119, 119, 109, 113, 54, 79, 76))  # fake high-entropy token
CONFIG_TEMPLATE = """schema_version: 1
project:
  project_id: {pid}
  project_name: {pid}
  root: ".."
technology:
  java: {{enabled: true, build_tool: maven}}
modules:
{modules}
governance:
  mode: observe
  applicable_profiles: [java]
"""

DEFAULT_MODULES = """  - module_id: core
    module_path: core
    kind: java
    source_roots: ["src/main/java"]
"""

MODULES_WITH_DEP = """  - module_id: core
    module_path: core
    kind: java
    source_roots: ["src/main/java"]
    allowed_dependencies: ["shared-lib"]
  - module_id: shared-lib
    module_path: shared-lib
    kind: library
"""


def registry_yaml(use_gitleaks=False, extra=""):
    return (
        "version: 1\nsettings:\n  secret_scan:\n"
        f"    use_gitleaks: {str(use_gitleaks).lower()}\n" + extra
    )


def advisory_yaml(entries):
    """entries: list of dicts -> generic advisory DB YAML (hand-built, no yaml dep)."""
    lines = ["advisories:"]
    for e in entries:
        lines.append(f"  - advisory_id: {e['advisory_id']}")
        lines.append(f"    package: {e['package']}")
        lines.append(f"    ecosystem: {e.get('ecosystem', 'any')}")
        lines.append(f"    affected_versions: \"{e.get('affected_versions', '*')}\"")
        lines.append(f"    severity: {e['severity']}")
        if e.get("fixed_version"):
            lines.append(f"    fixed_version: {e['fixed_version']}")
        lines.append(f"    title: \"{e.get('title', 'test advisory')}\"")
    return "\n".join(lines) + "\n"


LOCAL_ADVISORY = advisory_yaml([{
    "advisory_id": "TEST-ADV-0001", "package": "widget-utils",
    "ecosystem": "npm", "affected_versions": "<1.3.0",
    "severity": "high", "fixed_version": "1.3.0",
    "title": "test advisory for widget-utils",
}])

PYPI_ADVISORY = advisory_yaml([{
    "advisory_id": "TEST-ADV-PY", "package": "widget-utils",
    "ecosystem": "pypi", "affected_versions": "<1.3.0",
    "severity": "high", "title": "test pypi advisory",
}])


class Project:
    """A temporary project with a valid unified config and opt-in registry."""

    def __init__(self, pid, modules=DEFAULT_MODULES):
        self.pid = pid
        self.root = Path(tempfile.mkdtemp(prefix=f"aegis-wpf-{pid}-"))
        (self.root / "core" / "src" / "main" / "java").mkdir(parents=True)
        (self.root / ".aegis" / "governance" / "registries").mkdir(parents=True)
        self.config = self.root / ".aegis" / "aegis-project.yaml"
        self.config.write_text(
            CONFIG_TEMPLATE.format(pid=pid, modules=modules), encoding="utf-8"
        )

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def set_registry(self, text):
        return self.write(".aegis/governance/registries/security.yaml", text)

    def local_advisory(self, text=LOCAL_ADVISORY):
        return self.write(".aegis/governance/advisories/local.yaml", text)

    def run(self, *args, env=None, with_config=True):
        argv = [sys.executable, str(SCRIPT), "scan"]
        if with_config:
            argv += ["--config", str(self.config)]
        argv += list(args)
        return subprocess.run(
            argv, cwd=str(self.root), capture_output=True, text=True,
            timeout=180, env=env,
        )

    @property
    def artifact_path(self):
        return self.root / ".aegis" / "assessments" / "security" / "security-scan.json"

    def artifact(self):
        return json.loads(self.artifact_path.read_text(encoding="utf-8"))


class SecurityCheckTest(unittest.TestCase):
    def make_project(self, pid, modules=DEFAULT_MODULES, registry=None):
        proj = Project(pid, modules=modules)
        self.addCleanup(proj.cleanup)
        if registry is not None:
            proj.set_registry(registry)
        return proj

    # --- registry lifecycle ---------------------------------------------------

    def test_registry_absent_skipped(self):
        proj = self.make_project("absent")  # no registry file
        proj.write("core/src/main/java/App.java", "class App {}\n")
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertTrue(any("opt-in" in r for r in art["reasons"]))
        self.assertIn("SKIPPED", p.stdout)
        self.assertTrue(proj.artifact_path.is_file())

    def test_registry_malformed_yaml_blocked(self):
        proj = self.make_project("badyaml", registry="version: 1\nsettings: [")
        p = proj.run()
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertIn("BLOCKED", p.stdout)

    def test_registry_unknown_key_blocked(self):
        proj = self.make_project("badkey", registry="version: 1\nbogus_key: true\n")
        p = proj.run()
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(proj.artifact()["execution_status"], "BLOCKED")

    def test_registry_wrong_version_blocked(self):
        proj = self.make_project("badver", registry="version: 2\n")
        p = proj.run()
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(proj.artifact()["execution_status"], "BLOCKED")

    def test_registry_all_disabled_skipped(self):
        reg = ("version: 1\nsettings:\n"
               "  secret_scan: {enabled: false}\n"
               "  advisory_scan: {enabled: false}\n"
               "  code_patterns: {enabled: false}\n"
               "  migration_scan: {enabled: false}\n"
               "  data_deletion: {enabled: false}\n")
        proj = self.make_project("alldis", registry=reg)
        proj.write("db/V1__drop.sql", "DROP TABLE legacy;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_explicit_registry_override(self):
        proj = self.make_project("override")  # default registry absent
        custom = proj.write("custom/security.yaml", registry_yaml())
        proj.write("db/V1__drop.sql", "DROP TABLE legacy;\n")
        p = proj.run("--registry", str(custom))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(proj.artifact()["execution_status"], "COMPLETED_WITH_FINDINGS")

    def test_explicit_registry_missing_blocked(self):
        proj = self.make_project("ovmiss")
        p = proj.run("--registry", str(proj.root / "nope.yaml"))
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(proj.artifact()["execution_status"], "BLOCKED")

    def test_bad_config_blocked(self):
        proj = self.make_project("badcfg", registry=registry_yaml())
        bad = proj.write(".aegis/broken.yaml", "schema_version: 1\nproject: [")
        p = proj.run("--config", str(bad))
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertIn("BLOCKED", p.stdout)

    # --- clean / contract -----------------------------------------------------

    def test_clean_project_completed(self):
        proj = self.make_project("clean", registry=registry_yaml())
        proj.write("core/src/main/java/App.java",
                   "class App { String greet() { return \"hello world\"; } }\n")
        proj.write("db/V1__init.sql",
                   "CREATE TABLE widget (id BIGINT, name VARCHAR(100));\n"
                   "INSERT INTO widget (id, name) VALUES (1, 'first');\n")
        proj.write("package.json", json.dumps({"dependencies": {"safe-lib": "1.0.0"}}))
        # default config resolution: no --config, cwd = project root
        p = proj.run(with_config=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertEqual(art["summary"]["unknown_count"], 0)
        self.assertGreater(art["summary"]["scanned_files"], 0)
        self.assertEqual(art["checker"], "security")
        self.assertEqual(art["project_id"], "clean")

    def test_json_flag_prints_artifact(self):
        proj = self.make_project("jsonout", registry=registry_yaml())
        proj.write("db/V1__drop.sql", "DROP TABLE legacy;\n")
        p = proj.run("--json")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        printed = json.loads(p.stdout)
        self.assertEqual(printed, proj.artifact())
        self.assertEqual(printed["execution_status"], "COMPLETED_WITH_FINDINGS")

    # --- secrets ---------------------------------------------------------------

    def test_secret_detected_blocking_and_redacted(self):
        proj = self.make_project("secret", registry=registry_yaml())
        proj.write("core/src/main/java/App.java",
                   "class App {\n"
                   f"  String key = \"{FIXTURE_KEY_ID}\";\n"
                   f"  String password = \"{FIXTURE_PW}\";\n"
                   "}\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        secrets_f = [f for f in art["findings"] if f["category"] == "secret"]
        self.assertGreaterEqual(len(secrets_f), 2)
        self.assertTrue(all(f["blocking"] for f in secrets_f))
        self.assertTrue(all(f["classification"] == "SECRET_DETECTED" for f in secrets_f))
        rule_ids = {f["rule_id"] for f in secrets_f}
        self.assertIn("SEC-SECRET-AWS", rule_ids)
        self.assertIn("SEC-SECRET-ASSIGN", rule_ids)
        # redaction: raw values must appear NOWHERE (stdout or artifact)
        raw_artifact = proj.artifact_path.read_text(encoding="utf-8")
        for value in (FIXTURE_KEY_ID, FIXTURE_PW):
            self.assertNotIn(value, p.stdout)
            self.assertNotIn(value, raw_artifact)
        self.assertTrue(all("REDACTED" in f["evidence"] for f in secrets_f))
        self.assertIn("SECURITY_BLOCKING", p.stdout)

    def test_private_key_header_detected(self):
        proj = self.make_project("privkey", registry=registry_yaml())
        proj.write("certs/server.pem",
                   FIXTURE_PK_HEADER + "\n" + FIXTURE_PK_BODY + "\n-----END RSA PRIVATE KEY-----\n")
        proj.write("certs/key-notes.txt", FIXTURE_PK_HEADER + "\n" + FIXTURE_PK_BODY + "\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["rule_id"] == "SEC-SECRET-PRIVKEY"]
        self.assertTrue(hits)
        self.assertTrue(hits[0]["blocking"])
        self.assertNotIn(FIXTURE_PK_BODY, proj.artifact_path.read_text(encoding="utf-8"))

    def test_high_entropy_literal_detected(self):
        proj = self.make_project("entropy", registry=registry_yaml())
        proj.write("core/src/main/java/Tokens.java",
                   f"class Tokens {{ String t = \"{FIXTURE_ENTROPY}\"; }}\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["rule_id"] == "SEC-SECRET-ENTROPY"]
        self.assertTrue(hits)
        self.assertNotIn(FIXTURE_ENTROPY, proj.artifact_path.read_text(encoding="utf-8"))

    def test_env_dotfile_scanned(self):
        proj = self.make_project("envfile", registry=registry_yaml())
        proj.write(".env", f"API_KEY=\"{FIXTURE_ENTROPY}\"\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertTrue(any(f["file"] == ".env" for f in art["findings"]))

    def test_placeholder_values_not_flagged(self):
        proj = self.make_project("placeholder", registry=registry_yaml())
        proj.write("core/src/main/java/Conf.java",
                   "class Conf {\n"
                   "  String password = \"changeme123\";\n"
                   "  String api_key = \"EXAMPLE_KEY_123456\";\n"
                   "  String token = \"aaaaaaaaaaaa\";\n"
                   "}\n")
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["summary"]["secret_count"], 0)

    def test_gitleaks_missing_falls_back_never_silent_pass(self):
        proj = self.make_project("glabsent", registry=registry_yaml(use_gitleaks=True))
        proj.write("core/src/main/java/App.java", f"class App {{ String k = \"{FIXTURE_KEY_ID}\"; }}\n")
        empty_bin = proj.root / "empty-bin"
        empty_bin.mkdir()
        env = dict(os.environ, PATH=str(empty_bin))  # gitleaks unreachable
        p = proj.run(env=env)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["secret_scanner"]["gitleaks"], "absent-or-failed")
        self.assertTrue(art["secret_scanner"]["builtin"])
        self.assertTrue(any("fallback" in r for r in art["reasons"]))
        # built-in still detected the secret: missing tool is NOT a silent PASS
        self.assertTrue(any(f["rule_id"] == "SEC-SECRET-AWS" for f in art["findings"]))

    def test_gitleaks_failure_falls_back_with_reason(self):
        proj = self.make_project("glfail", registry=registry_yaml(use_gitleaks=True))
        proj.write("core/src/main/java/App.java", f"class App {{ String k = \"{FIXTURE_KEY_ID}\"; }}\n")
        stub_bin = proj.root / "stub-bin"
        stub_bin.mkdir()
        stub = stub_bin / "gitleaks"
        stub.write_text("#!/bin/sh\nexit 3\n")
        stub.chmod(0o755)
        env = dict(os.environ, PATH=str(stub_bin))
        p = proj.run(env=env)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["secret_scanner"]["gitleaks"], "absent-or-failed")
        self.assertTrue(any("gitleaks exited 3" in r for r in art["reasons"]))
        self.assertTrue(any(f["rule_id"] == "SEC-SECRET-AWS" for f in art["findings"]))

    @unittest.skipUnless(shutil.which("gitleaks"), "gitleaks not installed")
    def test_gitleaks_present_integration(self):
        proj = self.make_project("glreal", registry=registry_yaml(use_gitleaks=True))
        proj.write("keys.txt",
                   FIXTURE_PK_HEADER + "\n" + FIXTURE_PK_BODY + "\n"
                   "-----END RSA PRIVATE KEY-----\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["secret_scanner"]["gitleaks"], "used")
        self.assertTrue(art["secret_scanner"]["builtin"])
        secret_f = [f for f in art["findings"] if f["category"] == "secret"]
        self.assertTrue(secret_f)
        self.assertTrue(any("gitleaks" in f.get("scanners", []) for f in secret_f))
        raw = proj.artifact_path.read_text(encoding="utf-8")
        self.assertNotIn(FIXTURE_PK_BODY, raw)
        self.assertNotIn(FIXTURE_PK_BODY, p.stdout)

    # --- advisories -------------------------------------------------------------

    def test_advisory_matches_declared_dependency(self):
        proj = self.make_project("advmatch", registry=registry_yaml())
        proj.local_advisory()
        proj.write("package.json", json.dumps({"dependencies": {"widget-utils": "1.2.0"}}))
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["category"] == "advisory"]
        self.assertEqual(len(hits), 1)
        f = hits[0]
        self.assertEqual(f["classification"], "ADVISORY_MATCH")
        self.assertEqual(f["advisory_id"], "TEST-ADV-0001")
        self.assertTrue(f["blocking"])  # high severity
        self.assertEqual(f["file"], "package.json")
        self.assertEqual(art["summary"]["dependencies_declared"], 1)

    def test_advisory_no_match_no_finding(self):
        proj = self.make_project("advnomatch", registry=registry_yaml())
        proj.local_advisory()
        # same package, version OUTSIDE the affected range
        proj.write("package.json", json.dumps({"dependencies": {"widget-utils": "2.0.0"}}))
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["advisory_count"], 0)
        self.assertEqual(art["summary"]["dependencies_declared"], 1)

    def test_advisory_different_package_no_finding(self):
        proj = self.make_project("advother", registry=registry_yaml())
        proj.local_advisory()
        proj.write("package.json", json.dumps({"dependencies": {"unrelated-lib": "0.1.0"}}))
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(proj.artifact()["summary"]["advisory_count"], 0)

    def test_advisory_undeterminable_version_unknown(self):
        proj = self.make_project("advunknown", registry=registry_yaml())
        proj.local_advisory(PYPI_ADVISORY)
        proj.write("requirements.txt", "widget-utils\n")  # unpinned
        p = proj.run()
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "UNKNOWN")
        hits = [f for f in art["findings"] if f["category"] == "advisory"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["classification"], "UNKNOWN")
        self.assertFalse(hits[0]["blocking"])
        self.assertIn("SECURITY_UNKNOWN", p.stdout)

    def test_shipped_sample_advisory_maven_match(self):
        proj = self.make_project("advsample", registry=registry_yaml())
        proj.write("pom.xml",
                   '<?xml version="1.0" encoding="UTF-8"?>\n'
                   '<project xmlns="http://maven.apache.org/POM/4.0.0">\n'
                   "  <modelVersion>4.0.0</modelVersion>\n"
                   "  <groupId>com.example</groupId>\n"
                   "  <artifactId>demo</artifactId>\n"
                   "  <version>1.0.0</version>\n"
                   "  <dependencies>\n"
                   "    <dependency>\n"
                   "      <groupId>com.example</groupId>\n"
                   "      <artifactId>widget-core</artifactId>\n"
                   "      <version>2.1.0</version>\n"
                   "    </dependency>\n"
                   "  </dependencies>\n"
                   "</project>\n")
        p = proj.run()
        # medium severity: finding, but not blocking by itself
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = [f for f in art["findings"] if f.get("advisory_id") == "AEGIS-SAMPLE-0002"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["classification"], "ADVISORY_MATCH")
        self.assertFalse(hits[0]["blocking"])

    def test_module_allowed_dependencies_advisory(self):
        proj = self.make_project("advmodule", modules=MODULES_WITH_DEP,
                                 registry=registry_yaml())
        (proj.root / "shared-lib").mkdir()
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f.get("advisory_id") == "AEGIS-SAMPLE-0003"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["ecosystem"], "module")
        self.assertEqual(hits[0]["package"], "shared-lib")

    def test_advisory_sources_empty_disables_matching(self):
        reg = registry_yaml(extra="  advisory_scan:\n    advisory_sources: []\n")
        proj = self.make_project("advempty", registry=reg)
        proj.local_advisory()
        proj.write("package.json", json.dumps({"dependencies": {"widget-utils": "1.2.0"}}))
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["summary"]["advisory_count"], 0)
        self.assertTrue(any("advisory_sources is empty" in r for r in art["reasons"]))

    def test_malformed_advisory_db_blocked(self):
        proj = self.make_project("advbad", registry=registry_yaml())
        proj.local_advisory(
            "advisories:\n  - advisory_id: BAD-1\n    package: x\n    severity: banana\n"
        )
        p = proj.run()
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("advisory" in r for r in art["reasons"]))

    def test_unparsed_manifest_family_fail_closed_unknown(self):
        proj = self.make_project("advcov", registry=registry_yaml())
        proj.write("Cargo.toml", "[package]\nname = \"demo\"\nversion = \"0.1.0\"\n")
        p = proj.run()
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["rule_id"] == "SEC-ADVISORY-COVERAGE"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["classification"], "UNKNOWN")
        self.assertIn("Cargo.toml", hits[0]["evidence"])

    # --- high-risk code patterns --------------------------------------------------

    def test_high_risk_code_patterns_blocking(self):
        proj = self.make_project("code", registry=registry_yaml())
        proj.write("svc/handler.py",
                   "def handle(user_input):\n"
                   "    return eval(user_input)\n")
        proj.write("svc/client.py",
                   "import requests\n"
                   "requests.get('https://example.invalid', verify=False)\n")
        proj.write("web/agent.js",
                   "const a = new https.Agent({ rejectUnauthorized: false });\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["category"] == "code-pattern"]
        rule_ids = {f["rule_id"] for f in hits}
        self.assertIn("SEC-CODE-EVAL", rule_ids)
        self.assertIn("SEC-CODE-TLS-PY", rule_ids)
        self.assertIn("SEC-CODE-TLS-NODE", rule_ids)
        self.assertTrue(all(f["blocking"] for f in hits))
        self.assertTrue(all(f["classification"] == "HIGH_RISK_CODE" for f in hits))

    # --- migrations / data deletion ------------------------------------------------

    def test_destructive_migration_and_missing_rollback(self):
        proj = self.make_project("mig", registry=registry_yaml())
        proj.write("db/V1__drop.sql", "DROP TABLE legacy;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        cls = {f["classification"] for f in art["findings"]}
        self.assertIn("MIGRATION_DESTRUCTIVE", cls)
        self.assertIn("MIGRATION_NO_ROLLBACK", cls)
        destructive = [f for f in art["findings"] if f["classification"] == "MIGRATION_DESTRUCTIVE"]
        self.assertTrue(destructive[0]["blocking"])
        self.assertFalse(destructive[0]["rollback_detected"])

    def test_destructive_migration_with_undo_no_rollback_finding(self):
        proj = self.make_project("migundo", registry=registry_yaml())
        proj.write("db/V1__drop.sql", "DROP TABLE legacy;\n")
        proj.write("db/U1__drop.sql", "CREATE TABLE legacy (id BIGINT);\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)  # still destructive
        art = proj.artifact()
        cls = {f["classification"] for f in art["findings"]}
        self.assertIn("MIGRATION_DESTRUCTIVE", cls)
        self.assertNotIn("MIGRATION_NO_ROLLBACK", cls)
        destructive = [f for f in art["findings"] if f["classification"] == "MIGRATION_DESTRUCTIVE"]
        self.assertTrue(destructive[0]["rollback_detected"])

    def test_truncate_and_drop_column_destructive(self):
        proj = self.make_project("migtrunc", registry=registry_yaml())
        proj.write("db/m.sql",
                   "TRUNCATE TABLE audit_log;\n"
                   "ALTER TABLE users DROP COLUMN legacy_flag;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        ops = {f.get("operation") for f in art["findings"]
               if f["classification"] == "MIGRATION_DESTRUCTIVE"}
        self.assertIn("TRUNCATE", ops)
        self.assertIn("DROP COLUMN", ops)

    def test_type_narrowing_detected(self):
        proj = self.make_project("mignarrow", registry=registry_yaml())
        proj.write("db/V1__create.sql",
                   "CREATE TABLE widget (id BIGINT, name VARCHAR(100));\n")
        proj.write("db/V2__narrow.sql",
                   "ALTER TABLE widget MODIFY name VARCHAR(50);\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["classification"] == "MIGRATION_TYPE_NARROWING"]
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0]["blocking"])
        self.assertIn("VARCHAR(100)", hits[0]["evidence"].upper())

    def test_type_change_unknown_prior_type_fail_closed(self):
        proj = self.make_project("migunk", registry=registry_yaml())
        proj.write("db/V9__alter.sql",
                   "ALTER TABLE widget ALTER COLUMN amount TYPE INTEGER;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "UNKNOWN")
        hits = [f for f in art["findings"] if f["rule_id"] == "SEC-MIG-TYPE-UNKNOWN"]
        self.assertEqual(len(hits), 1)
        self.assertFalse(hits[0]["blocking"])

    def test_unbounded_delete_blocking(self):
        proj = self.make_project("delunb", registry=registry_yaml())
        proj.write("db/cleanup.sql", "DELETE FROM sessions;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        hits = [f for f in art["findings"] if f["classification"] == "DATA_DELETION_UNBOUNDED"]
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0]["blocking"])

    def test_bounded_delete_impact_stub(self):
        proj = self.make_project("delstub", registry=registry_yaml())
        proj.write("db/cleanup.sql",
                   "DELETE FROM sessions WHERE expired_at < '2026-01-01';\n")
        p = proj.run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        hits = [f for f in art["findings"] if f["classification"] == "DATA_DELETION_IMPACT"]
        self.assertEqual(len(hits), 1)
        self.assertFalse(hits[0]["blocking"])
        self.assertIn("STUB", hits[0]["evidence"])
        self.assertTrue(any("STUB" in n for n in art["not_implemented"]))

    def test_inline_rollback_marker_detected(self):
        proj = self.make_project("miginline", registry=registry_yaml())
        proj.write("db/V1__drop.sql",
                   "-- rollback: restore legacy from nightly backup\n"
                   "DROP TABLE legacy;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        self.assertNotIn("MIGRATION_NO_ROLLBACK",
                         {f["classification"] for f in art["findings"]})

    def test_migration_roots_restriction(self):
        reg = registry_yaml(extra="  migration_scan:\n    migration_roots: [\"db/migration\"]\n")
        proj = self.make_project("migroots", registry=reg)
        proj.write("db/migration/V1__drop.sql", "DROP TABLE legacy;\n")
        proj.write("scratch/adhoc.sql", "DROP TABLE should_be_ignored;\n")
        p = proj.run()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        art = proj.artifact()
        files_flagged = {f["file"] for f in art["findings"]
                         if f["classification"] == "MIGRATION_DESTRUCTIVE"}
        self.assertEqual(files_flagged, {"db/migration/V1__drop.sql"})

    def test_migration_roots_missing_blocked(self):
        reg = registry_yaml(extra="  migration_scan:\n    migration_roots: [\"db/nope\"]\n")
        proj = self.make_project("migrootmiss", registry=reg)
        p = proj.run()
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(proj.artifact()["execution_status"], "BLOCKED")


class PureFunctionTest(unittest.TestCase):
    """Edge cases against the production functions (no reimplementation)."""

    def test_version_range_semantics(self):
        v = adv.parse_version("1.2.0")
        self.assertTrue(adv.version_in_range(v, "<1.3.0"))
        self.assertFalse(adv.version_in_range(v, ">=1.3.0"))
        self.assertTrue(adv.version_in_range(v, ">=1.0.0,<2.0.0"))
        self.assertFalse(adv.version_in_range(v, ">=1.0.0,<1.2.0"))
        self.assertTrue(adv.version_in_range(v, "*"))
        self.assertTrue(adv.version_in_range(v, "1.2.0"))
        self.assertFalse(adv.version_in_range(v, "!=1.2.0"))

    def test_parse_version_tolerances(self):
        self.assertEqual(adv.parse_version("^1.2.3"), (1, 2, 3))
        self.assertEqual(adv.parse_version("~v2.0"), (2, 0))
        self.assertIsNone(adv.parse_version("latest"))
        self.assertIsNone(adv.parse_version("workspace:*"))
        self.assertIsNone(adv.parse_version(None))

    def test_match_requires_declared_dependency(self):
        database = [{
            "advisory_id": "X-1", "package": "ghost-package", "ecosystem": "npm",
            "affected_versions": ["*"], "severity": "critical", "title": "",
            "description": "", "fixed_version": "", "references": [],
        }]
        self.assertEqual(adv.match_advisories(database, []), [])
        deps = [{"name": "other", "ecosystem": "npm", "version": (1, 0),
                 "version_spec": "1.0", "source_file": "package.json", "line": 1}]
        self.assertEqual(adv.match_advisories(database, deps), [])

    def test_entropy_and_redaction(self):
        self.assertGreater(sec.shannon_entropy(FIXTURE_ENTROPY), sec.ENTROPY_THRESHOLD)
        self.assertLess(sec.shannon_entropy("aaaaaaaaaaaaaaaaaaaa"), 1.0)
        hits = sec.scan_text(f'k = "{FIXTURE_KEY_ID}"')
        self.assertTrue(hits)
        for h in hits:
            self.assertNotIn(FIXTURE_KEY_ID, json.dumps(h))
            self.assertIn("fingerprint", h)


if __name__ == "__main__":
    unittest.main()