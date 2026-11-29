"""AEGIS v1.1 WP-I — install / upgrade / engineering-delivery tests.

Real execution only: every CLI behavior is exercised through a REAL subprocess
of scripts/aegis-install.py against REAL temporary target projects (tempfile
fixtures, no mocks, no business repo). Config validity assertions reuse the
production core.loader. Covers the mandated scenarios:

  init creates skeleton / init protects existing user assets (byte-exact)
  validate catches bad config (structured issues)
  doctor reports missing tools (OK/MISSING, never crashes)
  version-lock write/read roundtrip
  upgrade dry-run writes nothing / --apply backs up then migrates
  failed upgrade rolls back (fault injection, byte-exact restore)
  manual rollback restores the latest or an explicit backup

Run:
    cd .aegis && python3 -m unittest tests.test_install -v
    cd .aegis && python3 -m unittest discover -s tests -t .
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.loader import load_config  # noqa: E402
from core.baseline.model import AEGIS_VERSION  # noqa: E402
from core.install import slugify  # noqa: E402

SCRIPT = AEGIS / "scripts" / "aegis-install.py"
CONFIG_REL = ".aegis/aegis-project.yaml"
LOCK_REL = ".aegis/state/aegis-version.lock"
BACKUPS_REL = ".aegis/state/backups"

# Valid schema-1 config that LACKS the schema defaults project.root and
# governance.mode — the legacy shape migration M-001 materializes.
LEGACY_CONFIG = """\
schema_version: 1
project:
  project_id: legacy-proj
  project_name: Legacy Project
modules:
  - module_id: app
    module_path: "."
    kind: library
governance:
  applicable_profiles: []
"""


def run_cli(*args, env=None, cwd=None):
    """Real subprocess of the install CLI (never a mock)."""
    e = os.environ.copy()
    e.pop("AEGIS_INSTALL_FAULT", None)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, env=e,
                          cwd=str(cwd) if cwd else None, timeout=120)


class InstallTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis-wpi-")
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.project = self.tmp / "proj"
        # Neutral cwd: proves no dependence on the AEGIS repo or any cwd.
        self.cwd = self.tmp

    def cli(self, *args, env=None):
        return run_cli(*args, env=env, cwd=self.cwd)

    def cli_json(self, *args, env=None):
        proc = self.cli(*args, "--json", env=env)
        try:
            payload = json.loads(proc.stdout)
        except ValueError:
            self.fail(f"non-JSON output (rc={proc.returncode}): "
                      f"{proc.stdout!r} / {proc.stderr!r}")
        return proc, payload

    def init(self, *extra):
        return self.cli("init", "--target", str(self.project), *extra)

    def write_legacy(self, text=LEGACY_CONFIG):
        cfg = self.project / CONFIG_REL
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(text, encoding="utf-8")
        return cfg

    def snapshot_tree(self):
        return {str(p.relative_to(self.project)): p.read_bytes()
                for p in self.project.rglob("*") if p.is_file()}


class TestInit(InstallTestBase):
    def test_init_creates_valid_skeleton(self):
        proc, report = self.cli_json("init", "--target", str(self.project),
                                     "--project-id", "demo-proj")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cfg = self.project / CONFIG_REL
        self.assertTrue(cfg.is_file())
        self.assertTrue((self.project / ".aegis/governance/registries").is_dir())
        self.assertTrue((self.project / ".aegis/assessments/architecture").is_dir())
        hook = self.project / ".aegis/hooks/pre-commit"
        self.assertTrue(hook.is_file())
        self.assertTrue(os.access(hook, os.X_OK), "hook must be executable")
        self.assertTrue((self.project / ".aegis/ci/aegis-ci.yaml").is_file())
        self.assertTrue((self.project / "AGENTS.md").is_file())
        self.assertTrue((self.project / LOCK_REL).is_file())
        # The scaffolded config must pass the REAL production validator.
        result = load_config(cfg)
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(result.config.project_id, "demo-proj")
        lock = json.loads((self.project / LOCK_REL).read_text(encoding="utf-8"))
        self.assertEqual(lock["aegis_version"], AEGIS_VERSION)
        self.assertEqual(lock["aegis_home"], str(AEGIS))
        self.assertGreaterEqual(report["created"], 5)

    def test_init_never_overwrites_user_assets(self):
        # Pre-existing user assets with sentinel content (byte-exact check).
        sentinels = {
            "AGENTS.md": b"# USER AGENTS DOC - do not touch\n",
            CONFIG_REL: b"schema_version: 1\n# USER CONFIG - do not touch\n",
            ".aegis/hooks/pre-commit": b"#!/bin/sh\n# USER HOOK\nexit 0\n",
            ".aegis/ci/aegis-ci.yaml": b"# USER CI WORKFLOW\n",
            LOCK_REL: b'{"lock_format": "user-lock", "note": "keep me"}\n',
        }
        for rel, content in sentinels.items():
            path = self.project / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        proc, report = self.cli_json("init", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel, content in sentinels.items():
            self.assertEqual((self.project / rel).read_bytes(), content,
                             f"user asset was modified: {rel}")
        actions = {a["path"]: a["action"] for a in report["actions"]}
        for rel in sentinels:
            self.assertEqual(actions[rel], "SKIPPED_EXISTS", rel)
        # Missing skeleton pieces are still created around the user assets.
        self.assertTrue((self.project / ".aegis/governance/registries").is_dir())
        self.assertTrue((self.project / ".aegis/assessments/architecture").is_dir())

    def test_init_idempotent(self):
        self.assertEqual(self.init().returncode, 0)
        before = self.snapshot_tree()
        proc, report = self.cli_json("init", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(report["created"], 0)
        self.assertGreaterEqual(report["skipped"], 5)
        self.assertEqual(self.snapshot_tree(), before)

    def test_init_project_id_defaults_to_slugified_dirname(self):
        target = self.tmp / "My Cool App"
        proc = self.cli("init", "--target", str(target))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = load_config(target / CONFIG_REL)
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(result.config.project_id, "my-cool-app")

    def test_init_rejects_invalid_project_id(self):
        proc = self.cli("init", "--target", str(self.project),
                        "--project-id", "Bad ID!")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("AEGIS_INSTALL_ERROR", proc.stderr)
        self.assertFalse((self.project / CONFIG_REL).exists())

    def test_init_git_hook_opt_in_and_protection(self):
        hooks = self.project / ".git/hooks"
        hooks.mkdir(parents=True)
        proc, report = self.cli_json("init", "--target", str(self.project),
                                     "--git-hook")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        wired = hooks / "pre-commit"
        self.assertTrue(wired.is_file())
        self.assertTrue(os.access(wired, os.X_OK))
        self.assertIn(".aegis/hooks/pre-commit", wired.read_text(encoding="utf-8"))
        # A pre-existing user git hook is never overwritten.
        other = self.tmp / "proj2"
        (other / ".git/hooks").mkdir(parents=True)
        user_hook = other / ".git/hooks/pre-commit"
        user_hook.write_bytes(b"#!/bin/sh\n# USER GIT HOOK\n")
        proc, report = self.cli_json("init", "--target", str(other), "--git-hook")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(user_hook.read_bytes(), b"#!/bin/sh\n# USER GIT HOOK\n")
        actions = {a["path"]: a["action"] for a in report["actions"]}
        self.assertEqual(actions[".git/hooks/pre-commit"], "SKIPPED_EXISTS")

    def test_init_git_hook_without_git_dir_reports_skip(self):
        proc, report = self.cli_json("init", "--target", str(self.project),
                                     "--git-hook")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        actions = {a["path"]: a["action"] for a in report["actions"]}
        self.assertEqual(actions[".git/hooks/pre-commit"], "SKIPPED_NO_GIT")

    def test_init_creates_missing_target_dir(self):
        target = self.tmp / "brand-new"
        proc = self.cli("init", "--target", str(target))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((target / CONFIG_REL).is_file())


class TestValidate(InstallTestBase):
    def test_valid_config_ok(self):
        self.assertEqual(self.init().returncode, 0)
        proc, payload = self.cli_json("validate", "--config",
                                      str(self.project / CONFIG_REL))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["issues"], [])

    def test_bad_config_structured_issues(self):
        cfg = self.write_legacy(
            "schema_version: 1\n"
            "project:\n"
            "  project_id: bad-proj\n"
            "  project_name: Bad\n"
            "bogus_field: 1\n"
            "api_key: hunter2\n")  # modules missing + unknown field + secret
        proc, payload = self.cli_json("validate", "--config", str(cfg))
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(payload["ok"])
        codes = {i["code"] for i in payload["issues"]}
        self.assertIn("REQUIRED_FIELD_MISSING", codes)
        self.assertIn("UNKNOWN_FIELD", codes)
        self.assertIn("SECRET_IN_CONFIG", codes)
        for issue in payload["issues"]:
            self.assertIn(issue["category"], ("STRUCTURE", "PATH", "ENVIRONMENT"))
            self.assertTrue(issue["field"])
            self.assertTrue(issue["message"])

    def test_missing_config_file(self):
        proc, payload = self.cli_json("validate", "--config",
                                      str(self.tmp / "nope.yaml"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("CONFIG_NOT_FOUND", {i["code"] for i in payload["issues"]})

    def test_invalid_yaml_reported_not_crash(self):
        cfg = self.write_legacy("schema_version: 1\n  bad: [unclosed\n")
        proc, payload = self.cli_json("validate", "--config", str(cfg))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("YAML_PARSE_ERROR", {i["code"] for i in payload["issues"]})
        self.assertNotIn("Traceback", proc.stderr)


class TestDoctor(InstallTestBase):
    def test_doctor_reports_items(self):
        proc, payload = self.cli_json("doctor")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(payload["ok"])
        items = {i["item"]: i for i in payload["items"]}
        for name in ("python", "pyyaml", "git", "gitleaks", "maven", "node"):
            self.assertIn(name, items)
            self.assertIn(items[name]["status"], ("OK", "MISSING"))
        for name in ("python", "pyyaml", "git"):
            self.assertTrue(items[name]["required"])
        for name in ("gitleaks", "maven", "node"):
            self.assertFalse(items[name]["required"])

    def test_doctor_reports_missing_tools(self):
        empty_bin = self.tmp / "empty-bin"
        empty_bin.mkdir()
        proc, payload = self.cli_json("doctor", env={"PATH": str(empty_bin)})
        # git is required and now absent -> degraded, exit 1, never a crash.
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(payload["ok"])
        items = {i["item"]: i for i in payload["items"]}
        for name in ("git", "gitleaks", "maven", "node"):
            self.assertEqual(items[name]["status"], "MISSING", name)
        # Interpreter-internal probes stay OK regardless of PATH.
        self.assertEqual(items["python"]["status"], "OK")
        self.assertEqual(items["pyyaml"]["status"], "OK")
        self.assertNotIn("Traceback", proc.stderr)

    def test_doctor_optional_missing_still_ok(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        git_shim = bin_dir / "git"
        git_shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        git_shim.chmod(0o755)
        proc, payload = self.cli_json("doctor", env={"PATH": str(bin_dir)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(payload["ok"])
        items = {i["item"]: i for i in payload["items"]}
        self.assertEqual(items["git"]["status"], "OK")
        for name in ("gitleaks", "maven", "node"):
            self.assertEqual(items[name]["status"], "MISSING", name)

    def test_doctor_never_crashes(self):
        proc = self.cli("doctor", env={"PATH": str(self.tmp)})
        self.assertIn(proc.returncode, (0, 1))
        self.assertNotIn("Traceback", proc.stderr)


class TestVersionLock(InstallTestBase):
    def test_write_read_roundtrip(self):
        proc, written = self.cli_json("version-lock", "--target",
                                      str(self.project), "--write")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(written["aegis_version"], AEGIS_VERSION)
        self.assertEqual(written["aegis_home"], str(AEGIS))
        self.assertTrue((self.project / LOCK_REL).is_file())
        proc, read = self.cli_json("version-lock", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(read, written)

    def test_read_missing_lock_fails(self):
        proc = self.cli("version-lock", "--target", str(self.project))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("MISSING", proc.stderr)

    def test_corrupt_lock_reported_not_crash(self):
        lock = self.project / LOCK_REL
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("{not json", encoding="utf-8")
        proc = self.cli("version-lock", "--target", str(self.project))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("AEGIS_INSTALL_ERROR", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


class TestUpgrade(InstallTestBase):
    def test_dry_run_writes_nothing(self):
        cfg = self.write_legacy()
        before = self.snapshot_tree()
        proc, plan = self.cli_json("upgrade", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(plan["status"], "CHANGES_PLANNED")
        self.assertTrue(plan["config_changed"])
        self.assertEqual(plan["migrations_applied"], ["M-001"])
        self.assertIn("+  root: ..", plan["diff"])
        self.assertIn("+  mode: observe", plan["diff"])
        # Byte-exact: no file changed, no backup, no lock created.
        self.assertEqual(self.snapshot_tree(), before)
        self.assertFalse((self.project / BACKUPS_REL).exists())
        self.assertFalse((self.project / LOCK_REL).exists())
        self.assertEqual(cfg.read_text(encoding="utf-8"), LEGACY_CONFIG)

    def test_apply_backs_up_then_migrates(self):
        cfg = self.write_legacy()
        proc, result = self.cli_json("upgrade", "--target", str(self.project),
                                     "--apply")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(result["status"], "APPLIED")
        # Backup exists and holds the byte-exact original + sha256 manifest.
        bdir = Path(result["backup_dir"])
        self.assertTrue(bdir.is_dir())
        backed_up = bdir / "aegis-project.yaml"
        self.assertEqual(backed_up.read_text(encoding="utf-8"), LEGACY_CONFIG)
        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        import hashlib
        self.assertEqual(manifest["files"][0]["sha256"],
                         hashlib.sha256(backed_up.read_bytes()).hexdigest())
        # Migration materialized the absent defaults; config stays valid.
        import yaml
        data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["root"], "..")
        self.assertEqual(data["governance"]["mode"], "observe")
        self.assertTrue(load_config(cfg).ok)
        # Lock now records the current version.
        lock = json.loads((self.project / LOCK_REL).read_text(encoding="utf-8"))
        self.assertEqual(lock["aegis_version"], AEGIS_VERSION)
        self.assertIn(CONFIG_REL, result["changed"])

    def test_apply_up_to_date_does_not_rewrite(self):
        self.write_legacy()
        self.assertEqual(self.cli("upgrade", "--target", str(self.project),
                                  "--apply").returncode, 0)
        before = self.snapshot_tree()
        proc, result = self.cli_json("upgrade", "--target", str(self.project),
                                     "--apply")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(result["status"], "UP_TO_DATE")
        self.assertEqual(self.snapshot_tree(), before)

    def test_fresh_init_is_up_to_date(self):
        self.assertEqual(self.init().returncode, 0)
        before = self.snapshot_tree()
        proc, plan = self.cli_json("upgrade", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(plan["status"], "UP_TO_DATE")
        self.assertFalse(plan["config_changed"])
        self.assertEqual(self.snapshot_tree(), before)

    def test_migration_preserves_existing_values(self):
        text = LEGACY_CONFIG.replace("  applicable_profiles: []",
                                     "  mode: enforce\n  applicable_profiles: []")
        text = text.replace("  project_name: Legacy Project",
                            "  project_name: Legacy Project\n  root: \".\"")
        cfg = self.write_legacy(text)
        # Lock current and skeleton dirs present -> nothing at all to change.
        self.assertEqual(self.cli("version-lock", "--target", str(self.project),
                                  "--write").returncode, 0)
        (self.project / ".aegis/governance/registries").mkdir(parents=True)
        (self.project / ".aegis/assessments/architecture").mkdir(parents=True)
        proc, result = self.cli_json("upgrade", "--target", str(self.project),
                                     "--apply")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # No default may override an explicit user value; no rewrite at all.
        self.assertEqual(cfg.read_text(encoding="utf-8"), text)
        self.assertEqual(result["status"], "UP_TO_DATE")

    def test_invalid_config_blocks_upgrade(self):
        cfg = self.write_legacy("schema_version: 1\nproject:\n"
                                "  project_id: broken\n  project_name: Broken\n")
        proc, plan = self.cli_json("upgrade", "--target", str(self.project))
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(plan["status"], "INVALID_CONFIG")
        self.assertTrue(plan["issues"])
        proc = self.cli("upgrade", "--target", str(self.project), "--apply")
        self.assertEqual(proc.returncode, 1)
        self.assertFalse((self.project / BACKUPS_REL).exists())
        self.assertEqual(cfg.read_text(encoding="utf-8"),
                         "schema_version: 1\nproject:\n"
                         "  project_id: broken\n  project_name: Broken\n")

    def test_missing_config_blocks_upgrade(self):
        self.project.mkdir()
        proc, plan = self.cli_json("upgrade", "--target", str(self.project))
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(plan["status"], "NO_CONFIG")

    def test_fault_after_config_write_rolls_back(self):
        cfg = self.write_legacy()
        proc, result = self.cli_json(
            "upgrade", "--target", str(self.project), "--apply",
            env={"AEGIS_INSTALL_FAULT": "after_config_write"})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(result["status"], "ROLLED_BACK")
        self.assertIn("injected fault", result["error"])
        # Byte-exact restore; the never-committed lock must not exist.
        self.assertEqual(cfg.read_text(encoding="utf-8"), LEGACY_CONFIG)
        self.assertFalse((self.project / LOCK_REL).exists())
        self.assertTrue(Path(result["backup_dir"]).is_dir())
        self.assertTrue(load_config(cfg).ok)

    def test_fault_after_lock_write_rolls_back_both(self):
        cfg = self.write_legacy()
        # A STALE lock (older version) so the upgrade must rewrite it too.
        lock = self.project / LOCK_REL
        lock.parent.mkdir(parents=True, exist_ok=True)
        stale = {"lock_format": "aegis-version-lock/1", "aegis_version": "1.0.0",
                 "aegis_home": str(AEGIS), "installed_at": "2026-01-01T00:00:00Z"}
        lock.write_text(json.dumps(stale, indent=2) + "\n", encoding="utf-8")
        lock_before = lock.read_bytes()
        proc, result = self.cli_json(
            "upgrade", "--target", str(self.project), "--apply",
            env={"AEGIS_INSTALL_FAULT": "after_lock_write"})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(result["status"], "ROLLED_BACK")
        self.assertEqual(cfg.read_text(encoding="utf-8"), LEGACY_CONFIG)
        self.assertEqual(lock.read_bytes(), lock_before)
        self.assertIn(str(cfg.resolve()), result["restored"])
        self.assertIn(str(lock.resolve()), result["restored"])


class TestRollback(InstallTestBase):
    def test_manual_rollback_restores_bytes(self):
        cfg = self.write_legacy()
        self.assertEqual(self.cli("upgrade", "--target", str(self.project),
                                  "--apply").returncode, 0)
        self.assertNotEqual(cfg.read_text(encoding="utf-8"), LEGACY_CONFIG)
        proc, result = self.cli_json("rollback", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(result["status"], "ROLLED_BACK")
        self.assertEqual(cfg.read_text(encoding="utf-8"), LEGACY_CONFIG)

    def test_rollback_picks_latest_backup(self):
        cfg = self.write_legacy()
        self.assertEqual(self.cli("upgrade", "--target", str(self.project),
                                  "--apply").returncode, 0)
        variant = LEGACY_CONFIG.replace("project_name: Legacy Project",
                                        "project_name: Legacy Project v2")
        cfg.write_text(variant, encoding="utf-8")
        self.assertEqual(self.cli("upgrade", "--target", str(self.project),
                                  "--apply").returncode, 0)
        proc, result = self.cli_json("rollback", "--target", str(self.project))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(cfg.read_text(encoding="utf-8"), variant)

    def test_rollback_explicit_backup_dir(self):
        cfg = self.write_legacy()
        self.assertEqual(self.cli("upgrade", "--target", str(self.project),
                                  "--apply").returncode, 0)
        first = sorted((self.project / BACKUPS_REL).iterdir())[0]
        cfg.write_text(LEGACY_CONFIG.replace("legacy-proj", "legacy-proj-x"),
                       encoding="utf-8")
        self.assertEqual(self.cli("upgrade", "--target", str(self.project),
                                  "--apply").returncode, 0)
        proc, result = self.cli_json("rollback", "--target", str(self.project),
                                     "--backup", str(first))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(cfg.read_text(encoding="utf-8"), LEGACY_CONFIG)

    def test_rollback_without_backup_fails(self):
        self.project.mkdir()
        proc = self.cli("rollback", "--target", str(self.project))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("AEGIS_INSTALL_ERROR", proc.stderr)


class TestTemplates(InstallTestBase):
    def test_templates_present_and_ci_parses(self):
        import yaml
        tpl = AEGIS / "templates"
        self.assertTrue((tpl / "aegis-project.template.yaml").is_file())
        self.assertTrue((tpl / "hooks/pre-commit").is_file())
        self.assertTrue((tpl / "AGENTS.template.md").is_file())
        ci = yaml.safe_load((tpl / "ci/aegis-ci.yaml").read_text(encoding="utf-8"))
        self.assertIn("jobs", ci)
        hook_text = (tpl / "hooks/pre-commit").read_text(encoding="utf-8")
        self.assertTrue(hook_text.startswith("#!/bin/sh"))
        cfg_tpl = (tpl / "aegis-project.template.yaml").read_text(encoding="utf-8")
        self.assertIn("{{PROJECT_ID}}", cfg_tpl)
        self.assertIn("{{PROJECT_NAME}}", cfg_tpl)

    def test_init_copies_templates_without_overwrite(self):
        # Covered byte-exactly in TestInit; here assert the installed CI file
        # is the template content and parses as YAML.
        import yaml
        self.assertEqual(self.init().returncode, 0)
        installed = self.project / ".aegis/ci/aegis-ci.yaml"
        source = AEGIS / "templates/ci/aegis-ci.yaml"
        self.assertEqual(installed.read_bytes(), source.read_bytes())
        self.assertIn("jobs", yaml.safe_load(installed.read_text(encoding="utf-8")))


class TestSlugify(unittest.TestCase):
    """Pure-logic helper exercised in-process (no I/O)."""

    def test_basic_slugs(self):
        self.assertEqual(slugify("Hello World"), "hello-world")
        self.assertEqual(slugify("My Cool App"), "my-cool-app")
        self.assertEqual(slugify("a_b-c"), "a_b-c")
        self.assertEqual(slugify("--x--"), "x")
        self.assertEqual(slugify("UPPER"), "upper")


if __name__ == "__main__":
    unittest.main()