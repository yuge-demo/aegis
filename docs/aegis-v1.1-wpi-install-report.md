# AEGIS v1.1 WP-I — Install / Upgrade / Engineering-Delivery Report

- task_id: aegis-v11-wpi-install
- agent: hermes (subagent)
- date: 2026-11-29
- branch: feature/aegis-v1.1-workflow-readiness
- risk_tier: MEDIUM (additive-only; no hard triggers)
- Task Context: docs/aegis-v1.1-wpi-task-context.md
- ADR: .aegis/governance/adr/ADR-0011-install-upgrade.md
- Trace: .aegis/traces/2026-11-29-aegis-v11-wpi-install-hermes.yaml

## files_created (all additive; zero tracked-file modifications)

- .aegis/scripts/aegis-install.py — thin CLI: init / validate / doctor / version-lock / upgrade / rollback
- .aegis/core/install/__init__.py — leaf package public surface
- .aegis/core/install/scaffold.py — init plan/apply, skip-if-exists, validate-before-write
- .aegis/core/install/doctor.py — guarded OK/MISSING probes, never raises
- .aegis/core/install/lock.py — JSON version lock (works without PyYAML)
- .aegis/core/install/upgrade.py — dry-run/apply/backup/rollback + MIGRATIONS registry + fault seam
- .aegis/templates/aegis-project.template.yaml — config skeleton ({{PROJECT_ID}}/{{PROJECT_NAME}})
- .aegis/templates/AGENTS.template.md — governance entry doc
- .aegis/templates/hooks/pre-commit — POSIX hook delegating to scripts/aegis.py gate
- .aegis/templates/ci/aegis-ci.yaml — GitHub Actions workflow (fail-closed)
- .aegis/tests/test_install.py — 35 tests, real subprocess + real temp projects
- .aegis/governance/adr/ADR-0011-install-upgrade.md
- docs/install.md, docs/upgrade-rollback.md
- docs/aegis-v1.1-wpi-task-context.md (pre-implementation), this report

## own_tests

`cd .aegis && python3 -m unittest tests.test_install -v`
→ **Ran 35 tests in 3.325s — OK** (0 failures, 0 errors, 0 skipped).

Mandated scenarios covered: init creates skeleton; init never overwrites
existing AGENTS.md/config/hooks/CI/lock (byte-exact sentinels); validate
catches bad config (REQUIRED_FIELD_MISSING / UNKNOWN_FIELD / SECRET_IN_CONFIG /
CONFIG_NOT_FOUND / YAML_PARSE_ERROR); doctor reports missing tools (PATH
sandbox, git shim) and never crashes; version-lock write/read roundtrip +
corrupt-lock handling; upgrade dry-run writes nothing; --apply backs up
(sha256 manifest) then migrates; failed upgrade rolls back byte-exact at both
fault points (config-only and config+stale-lock); manual rollback latest /
explicit backup; idempotent init; up-to-date never rewritten; explicit user
values preserved by migration.

## canonical

`cd /Users/lianyu_1/GHXXB/aegis/.aegis && python3 -m unittest discover -s tests -t .`
→ **Ran 1135 tests in 75.983s — OK (skipped=6)** (latest run; an earlier run
this session showed 995 — the shared branch gains parallel-WP tests between
runs; WP-I contributes 35 and both runs were fully green).
Includes the 35 new WP-I tests plus parallel-WP tests already on the shared
branch. `git diff` on tracked files: EMPTY — no frozen contract touched.

Ad-hoc verification (focused, not suite green): temp scripts
`hermes-verify-wpi-install.py` (16/16 PASS) and `hermes-verify-wpi-final.py`
(6/6 PASS) under the OS tempfile dir, both cleaned up after run — real CLI
against real temp projects: init protection (byte-exact user assets), validate
good/bad, doctor missing-tool PATH sandbox, lock roundtrip, dry-run zero
writes, apply backup sha256 + migration, fault-injection auto-rollback
byte-exact, manual rollback.

Canonical-suite caveat (parallel WP, NOT WP-I): the shared branch is being
actively edited by the security WP session. Latest full canonical run:
Ran 1260 tests — FAILED (failures=1, skipped=6); the SOLE failure is
tests.test_security_check.test_gitleaks_present_integration (their module;
an earlier run caught a transient SyntaxError in the same file mid-rewrite,
mtime seconds old). Suite excluding ONLY that actively-edited module:
**Ran 1218 tests in 133.822s — OK (skipped=6)** (17 modules, includes WP-I's
35). Earlier full canonical runs this session were fully green (995, then
1135) before that module landed/broke. WP-I introduced no failures.

Additional real-execution evidence:
- CLI smoke: doctor/init/validate/version-lock/upgrade dry-run/apply/rollback
  all exercised against a real temp project (exit codes as designed).
- Hook smoke: installed `.aegis/hooks/pre-commit` executed in a real `git init`
  temp project; resolved AEGIS_HOME from the lock, ran the real engine gate,
  propagated exit 2 (asset FAIL on empty skeleton = correct fail-closed engine
  semantics, not an install defect).

## capabilities (WP-I sub-items implemented)

1. init --target: scaffolds .aegis/aegis-project.yaml (template, loader-validated
   before write), governance/registries/, assessments/architecture/, hooks, CI,
   AGENTS.md, version lock; absolute skip-if-exists protection; opt-in --git-hook.
2. validate --config: reuses core.loader/core.validator; structured issues; exit 0/1.
3. doctor: python/pyyaml/git/schema/templates required + gitleaks/maven/node
   optional; OK/MISSING per item; never crashes; exit 1 iff required missing.
4. version-lock: read (default) / --write; JSON aegis-version-lock/1 reusing
   core.baseline.model.AEGIS_VERSION; records aegis_home.
5. upgrade --target: dry-run default; --apply with sha256-manifested backup,
   validate-before-commit, auto-rollback on any failure; additive M-001
   migration (absent defaults only); rollback subcommand (latest or --backup).
6. templates/: config + AGENTS + pre-commit hook + CI yaml; copied without
   overwrite; hook/CI delegate to the existing engine CLI (no new gate semantics).

## not_implemented (+why)

- Engine registration of install: intentionally NOT done — install is an
  adoption entry, not a scheduled checker (task directive + ADR-0011).
- Cross-schema-version migrations (schema_version > 1): out of scope — the
  frozen schema is version 1 with unknown_fields_policy: reject; the MIGRATIONS
  registry is the reviewed extension point when a schema bump lands.
- Backup auto-pruning / retention policy: deliberately kept — every historical
  state stays restorable; retention is a future policy decision, not install logic.
- Non-GitHub CI providers: only the GitHub Actions template ships (task scope);
  the hook is POSIX and provider-neutral.

## notes

- Two initial test failures were test-fixture issues (macOS /var→/private/var
  symlink resolution; stale-lock/dir fixtures), fixed in tests; no product
  defect remained. One real product improvement came out of smoke testing:
  upgrade now rewrites a config ONLY when a migration changed data (formatting
  normalization alone never touches user files).
- Pre-existing untracked .aegis/.aegis/ (other session) left untouched.
- No git commit/push performed (parent commits).