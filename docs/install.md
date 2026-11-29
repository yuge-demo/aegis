# AEGIS Install Guide (WP-I)

`scripts/aegis-install.py` is the adoption entry that lets any project install
AEGIS governance. It is a thin CLI over `core/install/`; it is NOT a scheduled
governance checker (see ADR-0011). All commands accept `--json` for structured
output. Exit codes: `0` success, `1` controlled failure (never a traceback).

## Prerequisites

- Python ≥ 3.10 with PyYAML (`python3 -c "import yaml"`).
- git on PATH.
- Optional tools (reported by `doctor`, never required): gitleaks, maven, node.
- The AEGIS core checkout (this repository's `.aegis/`). Its absolute path is
  recorded in each project's version lock as `aegis_home`.

Run `python3 <aegis>/.aegis/scripts/aegis-install.py doctor` first: it reports
OK/MISSING per item and exits 1 only when a REQUIRED item is missing.

## init — scaffold a project

```sh
python3 <aegis>/.aegis/scripts/aegis-install.py init \
    --target /path/to/project [--project-id my-proj] [--project-name "My Proj"] \
    [--git-hook]
```

Creates inside the target (missing pieces only):

| Path | Content |
|---|---|
| `.aegis/aegis-project.yaml` | config skeleton from `templates/aegis-project.template.yaml`, validated by the real `core.loader` BEFORE writing |
| `.aegis/governance/registries/` | registry directory (empty) |
| `.aegis/assessments/architecture/` | assessments directory (empty) |
| `.aegis/hooks/pre-commit` | executable hook template (delegates to the engine CLI) |
| `.aegis/ci/aegis-ci.yaml` | CI workflow template |
| `.aegis/state/aegis-version.lock` | JSON version lock (`aegis_version`, `aegis_home`, `installed_at`) |
| `AGENTS.md` (project root) | governance entry document template |
| `.git/hooks/pre-commit` | ONLY with `--git-hook` and ONLY if absent (delegate wrapper) |

**Protection rule (absolute):** an existing file is NEVER overwritten —
config, AGENTS.md, hooks, CI workflow and lock are reported `SKIPPED_EXISTS`
and left byte-exact. `init` is idempotent: a second run creates nothing.
`--project-id` defaults to the slugified target directory name and must match
`^[a-z0-9][a-z0-9_-]{0,63}$`.

After init, edit `.aegis/aegis-project.yaml` to describe the real project
(modules, source roots, build commands, technology profiles). NEVER put
secrets in it — the validator rejects credential-like fields.

## validate — check a config

```sh
python3 .../aegis-install.py validate --config /path/to/project/.aegis/aegis-project.yaml \
    [--check-environment]
```

Reuses `core.loader` / `core.validator` (no second validation implementation).
Reports structured issues `[CATEGORY/CODE] field: message`; exit 0 when valid,
1 otherwise. `--check-environment` additionally probes on-disk existence of
the project root, module paths and profiles.

## doctor — environment diagnosis

```sh
python3 .../aegis-install.py doctor [--json]
```

Items: python (≥3.10), pyyaml, git, aegis-schema, aegis-templates (required);
gitleaks, maven, node (optional). Each item is OK or MISSING with a detail
line; the command never crashes. Exit 0 iff all required items are OK.

## version-lock — record the adopting AEGIS installation

```sh
python3 .../aegis-install.py version-lock --target /path/to/project [--write]
```

Default reads `.aegis/state/aegis-version.lock` (exit 1 if missing/corrupt);
`--write` writes/refreshes it with the current `AEGIS_VERSION` and `aegis_home`.
The lock is JSON so it can be read even without PyYAML.

## Wiring hooks and CI

- Local hook: copy/keep `.aegis/hooks/pre-commit` executable; with `--git-hook`
  init wires `.git/hooks/pre-commit` to delegate to it. The hook resolves the
  AEGIS core via `AEGIS_HOME` or the lock's `aegis_home` and runs
  `scripts/aegis.py gate --mode incremental`, propagating its exit code.
- CI: adapt `.aegis/ci/aegis-ci.yaml` (GitHub Actions). Set the repository
  variable `AEGIS_HOME` to the AEGIS core path (or check out AEGIS as a sibling
  and point the env there). The job fails closed on any non-zero gate exit.

## Next steps

- Upgrade/migrate an adopted project: see `docs/upgrade-rollback.md`.
- Governance rules and gates: `.aegis/governance/registry.yaml`,
  `.aegis/workflows/`, and the engine CLI `scripts/aegis.py`.