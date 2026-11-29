# AEGIS Upgrade & Rollback Guide (WP-I)

`aegis-install.py upgrade` migrates an adopted project's configuration to the
current AEGIS version. Safety contract (ADR-0011): **dry-run by default,
backup before any change, validate before commit, rollback on any failure.**
Existing project files are never destroyed.

## Commands

```sh
# Dry-run (DEFAULT): compute and show the plan; writes NOTHING.
python3 <aegis>/.aegis/scripts/aegis-install.py upgrade --target /path/to/project

# Apply: backup -> migrate -> validate -> commit; auto-rollback on failure.
python3 .../aegis-install.py upgrade --target /path/to/project --apply

# Manual rollback: restore the latest backup (or a specific one).
python3 .../aegis-install.py rollback --target /path/to/project [--backup <dir>]
```

All accept `--json`. Exit codes: `0` plan computed / applied / up-to-date /
restored; `1` missing or invalid config, invalid lock, missing backup, or a
rolled-back upgrade.

## Upgrade statuses

| Status | Meaning |
|---|---|
| `NO_CONFIG` | target has no `.aegis/aegis-project.yaml` (run `init` first) |
| `INVALID_CONFIG` | current config fails `core.loader` validation — fix issues first; nothing is written |
| `UP_TO_DATE` | no migration, lock and skeleton dirs current — nothing is written |
| `CHANGES_PLANNED` | dry-run shows migrations, a unified diff, and lock/dir changes |
| `APPLIED` | changes committed; backup recorded |
| `ROLLED_BACK` | a failure occurred mid-apply; backup restored byte-exact |

## What a migration may do

Migrations live in the additive registry `core/install/upgrade.py::MIGRATIONS`
and operate ONLY within the reviewed `schema_version: 1`:

- **M-001** materializes absent schema defaults: `project.root` (`".."`) and
  `governance.mode` (`"observe"`).

Rules: existing values are never changed or removed; unknown fields are never
introduced (the frozen validator rejects them); a config file is rewritten
ONLY when a migration actually changed data — formatting normalization alone
never touches a user file. When a real migration rewrites YAML, comments and
formatting are normalized by the safe round-trip; the byte-exact original is
preserved in the backup and restorable via `rollback`.

The upgrade also refreshes the version lock when stale/missing and ensures the
skeleton directories (`governance/registries/`, `assessments/architecture/`).

## Backup layout

Before writing anything, `--apply` copies every file it will change into:

```
<project>/.aegis/state/backups/upgrade-<UTC timestamp>/
    aegis-project.yaml      # byte-exact original(s)
    aegis-version.lock      # if it will change
    manifest.json           # {format, created_at, files:[{path,name,sha256}]}
```

The manifest's sha256 digests identify the exact bytes backed up. Backups are
kept (never auto-pruned) so any historical state remains restorable.

## Failure handling and rollback

During `--apply`, after the backup exists:

1. Migrated config is written, then validated with the REAL `core.loader`.
2. The version lock is refreshed.
3. ANY exception (validation failure, I/O error, injected fault) triggers
   automatic restore: every backed-up file is copied back byte-exact and every
   file the upgrade created is removed. The result is `ROLLED_BACK` with the
   error and the backup directory; exit code 1.

Manual `rollback` restores the latest backup by default, or the directory
given via `--backup`. It refuses (exit 1) when no backup exists.

### Fault-injection seam (tests only)

`AEGIS_INSTALL_FAULT=after_config_write|after_lock_write` injects a failure at
the named point so tests can prove rollback restores exact bytes (mirrors
gate-check's test mode). Never set it in real usage.

## Verified behavior

`tests/test_install.py` (35 tests, real subprocess + real temp projects)
covers: dry-run writes nothing; apply backs up (sha256 manifest) then migrates;
up-to-date and fresh-init projects are never rewritten; explicit user values
survive migration; invalid/missing configs block upgrade; both fault points
roll back byte-exact (config and stale lock); manual rollback restores the
latest or an explicit backup.