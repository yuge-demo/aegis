# ADR-0011 — Install / Upgrade / Engineering-Delivery (WP-I)

- Status: Accepted
- Date: 2026-11-29
- Task: aegis-v11-wpi-install (MEDIUM risk; additive-only work package)
- Task Context: docs/aegis-v1.1-wpi-task-context.md

## Context

AEGIS v1.1 must be adoptable by OTHER projects, not only self-hosted. Adoption
needs: a scaffold entry (`init`), config validation reuse (`validate`),
environment diagnosis (`doctor`), a version lock, and a safe upgrade path with
dry-run, backup and rollback. The classic failure mode of installers is
destroying user assets (AGENTS.md, hooks, project config). WP-I adds this
capability WITHOUT touching any frozen Core contract (schema, loader,
validator, models, engine, checkers, gate classification).

## Decision

1. **Separate adoption entry, not a checker.** New leaf package
   `core/install/` (scaffold / doctor / lock / upgrade — one capability per
   module, EQ-02) consumed only by the thin CLI `scripts/aegis-install.py`.
   It never imports `core.engine` and is never registered in
   `default_registry()`: install is an adoption entry, not a scheduled
   governance check (ADR-0004 domain separation).

2. **User-asset protection is absolute.** `init` never overwrites an existing
   file — config, AGENTS.md, hooks, CI workflow or version lock are reported
   `SKIPPED_EXISTS` and left byte-exact. Directories are ensured with
   `exist_ok` (a directory is not a user asset). Wiring `.git/hooks/pre-commit`
   is opt-in (`--git-hook`) and itself skip-if-exists. `upgrade` only ever
   rewrites files it backed up first.

3. **Validation is reused, never reimplemented (EQ-05).** `validate` delegates
   to `core.loader.load_config`; `init` validates the rendered template config
   through the real loader BEFORE writing it; `upgrade` validates the migrated
   config BEFORE committing and blocks on any issue. Structural truth stays in
   `schema/aegis-project.schema.yaml`.

4. **One version authority.** The lock stores
   `core.baseline.model.AEGIS_VERSION` — no second version constant. The lock
   is JSON (`.aegis/state/aegis-version.lock`, format `aegis-version-lock/1`)
   so reading it works even when PyYAML is absent — precisely when `doctor` is
   needed. It records `aegis_home` so hooks/CI can locate the AEGIS core.

5. **Upgrade is dry-run by default and reversible.** `compute_upgrade` is
   read-only. `--apply` backs up every file it will change (byte-exact copies +
   sha256 manifest under `.aegis/state/backups/upgrade-<UTC>/`), validates the
   migrated config, then writes; ANY failure restores the backup and removes
   files it created. Migrations are additive-only within `schema_version: 1`
   (registry `MIGRATIONS`; M-001 materializes absent schema defaults
   `project.root` / `governance.mode`); existing values are never changed or
   removed, and a config is rewritten ONLY when a migration changed data —
   formatting normalization alone never touches a user file. A fault-injection
   seam (`AEGIS_INSTALL_FAULT=after_config_write|after_lock_write`, mirroring
   gate-check's test mode) proves rollback restores exact bytes.

6. **Templates are data, not code.** `templates/` ships the config skeleton,
   AGENTS.md entry, a POSIX pre-commit hook and a GitHub Actions CI workflow.
   The hook/CI delegate to the existing engine CLI (`scripts/aegis.py gate`)
   and propagate its exit codes — no new gate semantics are introduced.
   Config content is never executed; commands stay argv vectors.

## Consequences

- Frozen Core is untouched: `git diff` on tracked files is empty; all WP-I
  files are additive. Canonical suite stays green with the new tests included.
- When a real migration rewrites YAML, comments/formatting are normalized by
  the safe round-trip; the byte-exact original is preserved in the backup and
  restorable via `rollback`. This trade-off is documented in
  docs/upgrade-rollback.md.
- The migration registry is the extension point for future schema versions;
  unknown fields remain rejected by the frozen validator, so migrations must
  stay within the reviewed schema.
- `doctor` reports OK/MISSING per item and never raises; missing REQUIRED
  items yield exit 1 (fail-closed reporting, EQ-08 — an unexecuted probe is
  never reported OK).