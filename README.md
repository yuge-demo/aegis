# AEGIS

AEGIS (AI Engineering Governance System) checks project changes against engineering
rules, records evidence and reports a gate decision. The agent runtime selects the
model and controls its tools. AEGIS runs locally with Python, PyYAML and Git.

This checkout contains **AEGIS 2.0.0**. The [governance registry](.aegis/governance/registry.yaml)
contains 38 rules across engineering quality, universal engineering practice,
architecture, risk and lifecycle. Each rule identifies its enforcement method.
Agent review, automated checks and human approvals have distinct roles.

## Check a project

Use Python 3.10 or later. From this checkout, set `PROJECT` to the target Git repository.
For an existing installation, start with `validate`. The installer preserves existing files.

```sh
AEGIS_HOME="$PWD/.aegis"
PROJECT=/path/to/project
CONFIG="$PROJECT/.aegis/aegis-project.yaml"

python3 "$AEGIS_HOME/scripts/aegis-install.py" init --target "$PROJECT"
# Set the actual technology flags, modules and source roots in "$CONFIG".
python3 "$AEGIS_HOME/scripts/aegis-install.py" validate --config "$CONFIG"
python3 "$AEGIS_HOME/scripts/aegis.py" status --config "$CONFIG" --json
python3 "$AEGIS_HOME/scripts/aegis.py" run --config "$CONFIG" --json
```

`status` previews the ordered checks and reasons for skipping or blocking them.
It neither launches checkers nor writes reports. `run` and `gate` both execute the
checks. An empty scaffold needs real project settings and source files before a
meaningful scan. The local pre-commit template treats governance results as
advisory. A project's own CI and trusted gate decide what blocks delivery.

Concurrent scans can share a project and `AEGIS_RUNTIME_ROOT`. Each scan reserves
`.aegis/state/runs/<run_id>/` under that root, which defaults to the project.
Read the paths in `evidence.artifacts` relative to the runtime root. The
[concurrent scan guide](docs/install.md#concurrent-scans) covers manifests,
proposals, and choosing distinct filenames for explicit exports.

Formal baseline updates require a signed v2 proposal bound to the current
revision and digest. Concurrent updates from the same parent have one winner.
A conflict leaves the losing approval unspent. For interrupted writes, keep the
original proposal and protected ledger and use `baseline recover`. See the
[upgrade and recovery procedure](.aegis/docs/baseline-lifecycle.md) before switching writers.

See the [installation guide](docs/install.md) for hooks, configuration and CI,
and [upgrade and rollback](docs/upgrade-rollback.md) for existing projects.

## Local governance center

The [governance center guide](.aegis/docs/governance-center.md) includes Python
and mixed-stack configuration, multi-project execution, cache isolation, history
retention and offline dashboards. Keep the serial full scan as the reference
for baseline decisions. The command below runs four checkers concurrently.

```sh
CLI="$AEGIS_HOME/scripts/aegis.py"
python3 "$CLI" --version
python3 "$CLI" run --config "$CONFIG" --jobs 4 --json
python3 "$CLI" history --config "$CONFIG"
python3 "$CLI" dashboard --config "$CONFIG" --out "$PROJECT/.aegis/evidence/overview.html"
```

A completed run writes a development trace in its own directory. History
archival is reversible and leaves all evidence in place. For a local incremental
scan, supply `--mode incremental --cache-dir "$HOME/.cache/aegis-health"` to reuse
unchanged per-file health analysis. Use a private directory outside all projects.
Cross-file checks and gate decisions run anew. PR scans and formal proposals
use fresh analysis.

File coverage counts declared targets. A project can cover every such file and
still have modules with unknown test scope. If `AEGIS_TEST_SCOPE_GAPS` appears,
review each affected module's `test_roots` and the asset report before retrying.
Explicitly incomplete checker coverage blocks both full and incremental baseline
checks, including the first scan before a baseline exists.

With a trusted local workspace file, use `workspace status --workspace FILE`,
`workspace run --workspace FILE --project-jobs 2 --jobs 4` or
`dashboard --workspace FILE --out overview.html`. Each project retains its own
gate, evidence and approval requirements. See [ADR-0017](.aegis/governance/adr/ADR-0017-governance-center.md)
for the trust and execution boundaries.

## How a run works

| Step | Owner | Result |
|---|---|---|
| Resolve configuration and applicability | [Loader](.aegis/core/loader.py) and [planning](.aegis/core/engine/planning.py) | Validated config, technology scope, adoption and required checks |
| Execute checks | [Execution](.aegis/core/engine/execution.py) and [scheduler](.aegis/core/engine/scheduler.py) | Per-checker outcomes tied to one run and project |
| Verify source and compare findings | [Source verification](.aegis/core/engine/source_pipeline.py) and [baseline stage](.aegis/core/engine/baseline_stage.py) | Coverage, evidence integrity and historical comparison |
| Decide and report | [Engine](.aegis/core/engine/run.py), [risk and approval](.aegis/core/engine/decision.py), [evidence](.aegis/core/engine/evidence.py) | Raw and final gates, risk, approval, evidence and trace ID |

The [registry](.aegis/core/engine/registry.py) defines four core checks
(`arch`, `mapper`, `asset`, `health`) and seven opt-in domains
(`arch_role`, `business`, `contract`, `quality`, `debt`, `security`, `behavior`).
Adopt a domain through its registry file or `governance.adopted_domains`.
Declaring a domain without its required registry blocks that check. An unadopted
domain gets a `SKIPPED` outcome with no new artifact.

| CLI exit | Meaning |
|---|---|
| 0 | PASS, REVIEW or SKIPPED. Read the state and skip reasons before claiming coverage. |
| 1 | Invalid configuration or input file |
| 2 | Confirmed FAIL, or command-line syntax error |
| 3 | BLOCKED, UNKNOWN or failure to publish requested evidence |
| 4 | Required human approval was unsatisfied. The final gate is BLOCKED. |

The [execution design](.aegis/governance/adr/ADR-0014-engine-execution.md) and
[scan isolation decision](.aegis/governance/adr/ADR-0015-scan-isolation.md)
explain the changes and compatibility constraints. See the [artifact contract](.aegis/docs/artifact-contract.md)
and [baseline lifecycle](.aegis/docs/baseline-lifecycle.md) for evidence and approval rules.

## CI for this repository

[AEGIS CI](.github/workflows/aegis-ci.yml) runs on pushes to `main` and `feature/**`,
pull requests to `main`, and manual dispatch. It checks Python and workflow
syntax, scans tracked files for secrets, audits both tested PyYAML versions,
and runs the full `unittest` suite across Python 3.10–3.12. Each matrix entry
uploads its test log when available, including on failure.

`AEGIS CI gate` reports the combined result and can be configured as a required
check in GitHub branch protection. Successful pushes to `main` produce a source
archive and SHA-256 checksum. The workflow installs and validates a new project
from the extracted archive before uploading it.

To run the same suite locally, use a matrix Python and its PyYAML version:

```sh
cd .aegis
python -m pip install "PyYAML==6.0.4"
python -m compileall -q core scripts tests
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 python -m unittest discover -s tests -t . -v
```

## Provenance

Extracted from [zichan-0324](https://gitee.com/adees_undefined/zichan-0324) monorepo at commit `ef4070a9` (AEGIS v1.0.0 tag).

See [PROVENANCE.md](PROVENANCE.md) for full extraction history and release audit records.

## License

This is an internal engineering tool. No open-source license is implied — treat as proprietary.
