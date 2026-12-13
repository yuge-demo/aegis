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

## Preview the checks

Run the following from the AEGIS checkout after editing the target configuration.

```sh
CONFIG=/path/to/project/.aegis/aegis-project.yaml
python3 .aegis/scripts/aegis.py status --config "$CONFIG" --json
python3 .aegis/scripts/aegis.py run --config "$CONFIG" --json
```

The first command emits `project_id` and an ordered `checkers` list. Each entry has
an `action` of `RUN`, `SKIPPED` or `BLOCKED` and a `reason` where applicable.
`required` describes the built-in checker. `effective_required` includes adoption
by this project. A preview can succeed while listing a blocked check. Use
`run` or `gate` for the actual decision and exit code.

All children use the selected config, even if it has a custom filename. Keep
the config stable during the scan. If resolved settings change, the engine
rejects the run before comparing findings or consuming an approval.
For baseline commands, `--config` can follow either `baseline` or its action.

## Concurrent scans

`run`, `gate` and `baseline propose` can share a checkout and runtime root.
Each invocation reserves `.aegis/state/runs/<run_id>/`. The runtime root
defaults to the project directory. A trusted runner can set `AEGIS_RUNTIME_ROOT`
to a separate writable directory. Keep it separate from the untrusted PR tree.

* Resolve `outcomes[].artifact` and `evidence.artifacts` against the runtime root.
  An applicable check reports its actual file when verification succeeds.
* For a scan with a baseline manifest, pass `evidence.baseline.manifest_path`
  to `load_scan_bundle`. The manifest references files relative to its own
  directory. Archive that directory as a unit, including its hidden `.aegis` folder.
* For a proposal, use the returned `proposal_path` with `--proposal`. Keep the
  same runtime root for review, approval and application of external proposals.
* Explicit `--evidence` or `--out` filenames are shared if you reuse them.
  Give each concurrent export a distinct path, for example by including
  the CI job and attempt identifiers. Direct calls to individual checker scripts
  keep their original paths and need separate runtime roots for parallel use.

Custom checkers must write through `finalize_artifact` or honor the child process's
`AEGIS_RUNTIME_ROOT`. Keep the canonical checker path relative to that directory.
The engine never removes earlier scan directories. The `history` command can
hide or restore completed records. See the [governance center guide](../.aegis/docs/governance-center.md)
for the per-run trace, offline dashboard, Python configuration and multi-project
examples. Keep explicit evidence exports outside `.aegis/state/runs/`.

To export a separate JSON summary for each local invocation, use a unique
destination even when launching jobs from the same shell.

```sh
mkdir -p "$PROJECT/.aegis/evidence"
EXPORT_DIR="$(mktemp -d "$PROJECT/.aegis/evidence/scan.XXXXXXXX")" || exit 1
python3 .aegis/scripts/aegis.py run --config "$CONFIG" --json \
  --evidence "$EXPORT_DIR/result.json"
```

## Publishing a baseline

Use the same project checkout and protected approval ledger for all writers.
Upgrade the writers together. Regenerate and obtain new signatures for v1
proposals. Existing formal baseline files remain readable. Allow the protected
SQLite ledger to create the additive `baseline_publications` table.

A conflict returns `BASELINE_PARENT_CONFLICT` without spending the approval.
Review the current baseline and generate a fresh proposal. If the process
stopped during publication or returned `RECOVERY_REQUIRED`, keep the original
approved proposal, restore access to the same ledger and check the current
formal digest. Use the original configuration and runtime root for recovery.

```sh
python3 .aegis/scripts/aegis.py baseline recover --config "$CONFIG" --proposal "$PROPOSAL"
```

The recovery command rechecks the original credential and target. It cannot
reuse an expired or revoked credential. A receipt proves consumption. Confirm
publication against the formal digest and command result. For the operation
sequence and compatibility notes, see the [baseline lifecycle](../.aegis/docs/baseline-lifecycle.md).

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
  `scripts/aegis.py run --mode incremental`. Its governance result is
  advisory for a local commit and is printed with the original exit code;
  missing setup or unreadable staged evidence still stops the hook. Preserve
  any separate project-specific commit checks when chaining hooks.
- CI: adapt `.aegis/ci/aegis-ci.yaml` (GitHub Actions). Set the repository
  variable `AEGIS_HOME` to the AEGIS core path (or check out AEGIS as a sibling
  and point the env there). The job fails closed on any non-zero gate exit.

## Shared pre-push CI on a workstation

Link the effective Git `pre-push` hook to the shared executable
`<aegis>/.aegis/scripts/aegis-pre-push.py`. Use
`git rev-parse --path-format=absolute --git-path hooks/pre-push` to find the
actual location. A global hooks directory can serve multiple repositories.
Chain the shared hook with any existing pre-push hook when applicable.

The hook reads each pushed revision from Git. It records the project's pinned
AEGIS governance result as advisory, including BLOCKED and unavailable evidence,
then runs every configured `build.commands` entry in order even after a
previous command fails. Project commands determine the build, test, and package
scope; any failed command blocks the push. An invalid configuration, unsafe
working directory, or unverifiable checkout also blocks. A governance warning
does not mean an approval has been granted or a governance gate passed.
Unadopted repositories, ref deletions, and pushes without new commits skip the
local CI check. This local behavior does not change remote protected CI or
the independent approval and production deployment flows.

Each project specifies its own commands and working directories, for example:

```yaml
build:
  commands:
    - id: backend-test
      argv: [mvn, -DskipTests=false, test]
      working_dir: backend
      timeout_seconds: 600
    - id: frontend-build
      argv: [npm, run, build:prod]
      working_dir: frontend
      timeout_seconds: 600
```

Use only commands and directories that exist in the project. A successful
command does not prove tests ran: configure the project's test runner to
execute them and inspect its test counts. Do not rely on untracked local-only
fixtures when validating a committed snapshot.

The hook uses a temporary checkout when the current tree differs from the
pushed commit. It can reuse local Node dependencies when the package and
lock files match. The project supplies its normal build tools and dependencies.
Local reports are written under `.aegis/state/ci/pre-push-*/`. Run the linked
executable with `--plan` from the project root to see the build command IDs
and governance installation it will use. This hook is local CI and runs only
on machines where it is installed; a shared server-side CI requires separate
installation and verification.

## Next steps

- Upgrade/migrate an adopted project: see `docs/upgrade-rollback.md`.
- Governance rules and gates: `.aegis/governance/registry.yaml`,
  `.aegis/workflows/`, and the engine CLI `scripts/aegis.py`.
