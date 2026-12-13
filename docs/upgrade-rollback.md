# AEGIS Upgrade & Rollback Guide (WP-I)

`aegis-install.py upgrade` migrates an adopted project's configuration to the
current AEGIS version. Safety contract (ADR-0011): **dry-run by default,
backup before any change, validate before commit, rollback on any failure.**
Existing project files are never destroyed.

## Moving to 2.0.0

Keep the current checkout available. Confirm the new checkout with
`python3 .aegis/scripts/aegis.py --version` before refreshing project locks.
Project configuration stays at schema 1. The installer records the release
version in the lock. The workspace file is optional and separate from the
project config. No new runtime dependency is required.

Run an ordinary serial full scan on a representative checkout first. The new
Python profile entry changes the rule registry digest. Health and architecture
reports use new checker versions. Java imports and injections now resolve
against the longest declared Java or library package prefix. Review any
changed owners, directions and cycles. Libraries still do not count towards
Java source coverage. Older findings can stay non-comparable or lack proof of
resolution after this change. Review `RULESET_DIGEST_CHANGED` and
`CHECKER_VERSION_CHANGED` before accepting a new baseline through the existing
[signed proposal workflow](../.aegis/docs/baseline-lifecycle.md). Missing or
duplicate core file evidence now prevents a successful scan.

When upgrading from 2.0.0-rc1, check the same revision with both full and
incremental scans. An incremental scan without a formal baseline used to
tolerate a checker reporting incomplete coverage. Both modes now block in
that case. Inspect `evidence.coverage.asset.test_scope_gaps` and confirm
the declared test directories against the repository. Keep unresolved gaps
visible until the project has the required tests and configuration. Empty
placeholder directories do not establish test coverage.

For projects using the optional quality registry, keep a copy of
`quality-baseline.json` before upgrading or rolling back. The engine now
compares the quality trend snapshot without rewriting it. The [standalone
quality check](../.aegis/docs/wp-d-quality-check.md) remains its maintenance
entry point. Avoid concurrent standalone writers.

The first new run creates history. Existing scans without development traces
stay on disk. To disable acceleration immediately, omit the cache and use
`--mode full --jobs 1`. To revert the engine, switch to the previous checkout and
restore the project lock and config from the installer backup if they changed.
Keep the publication ledger, receipts, backups and current baseline together.
Complete pending publication recovery before changing writers. Installer rollback
does not undo an approved baseline update.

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
