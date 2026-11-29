# AEGIS v1.1 WP-B Task Context — Business-Rule Governance

- task_id: AEGIS-V11-WPB
- agent: Hermes subagent (focused work-package delivery)
- date: 2026-11-29
- branch: feature/aegis-v1.1-workflow-readiness

## Objective

Deliver a real, tested, generic business-invariant domain checker
(`scripts/business-check.py` + `core/business/`) for the unified engine:
a machine-checkable Business Invariant Registry (YAML), state-machine
constraint validation, unique-ownership enforcement, executable-evidence
linkage validation (fail-closed), and a change-impact stub. Opt-in per
project; absent registry = SKIPPED, never blocks adoption.

## Risk tier

MEDIUM — new capability inside new, isolated modules; additive only; no
frozen file touched; opt-in so non-adopting projects see zero behavior
change. No hard trigger from `policies/risk-tiering.yaml` fires: no
authentication/authorization change to any target system, no persisted
schema change (the frozen `schema/aegis-project.schema.yaml` is untouched;
the business registry is a separate opt-in file), no public-API break, no
deletion/migration, no production action.

## Assumptions / confirmed facts

- Confirmed: unified engine consumes checkers via `CheckerSpec` +
  `run_checker` (exit code + artifact `execution_status` + `summary`);
  `classify_gate` has no business-specific branch (PASS stays PASS,
  non-zero FAIL); artifact status adjusts PASS→SKIPPED/REVIEW and
  FAIL→BLOCKED/UNKNOWN (core/engine/scheduler.py, read-only).
- Confirmed: `governance.checker_settings` rejects unknown fields
  (schema `unknown_fields_policy: reject`), so business config MUST live
  in its own registry file, not in checker_settings.
- Confirmed: baseline suite before change = 862 tests OK (skipped=6),
  python3 3.10.5 + PyYAML 6.0.1 via terminal.
- Assumption: registry paths are project-root-relative POSIX paths;
  absolute paths and `..` escapes are rejected at parse time (mirrors the
  P1 path contract).

## Applicable rules

| rule | level | why | verification |
|---|---|---|---|
| EQ-01 | MUST | acceptance criteria fixed by task card | this context + report |
| EQ-02 | MUST | one concern per new module (registry/ownership/state_machine/linkage/impact/evaluate) | diff review |
| EQ-03 | MUST | core/business depends on stdlib+yaml only; script→core; no reverse/circular deps | import inspection |
| EQ-04 | MUST | every new module names a real capability; no pass-through wrappers | diff review |
| EQ-05 | MUST | unique ownership of business invariants is the feature itself; checker reuses core.loader (single config authority) | tests |
| EQ-06 | MUST | additive only; no deletion/move/rename | git status |
| EQ-07 | SHOULD | keep files/functions small; script stays CLI-only | wc/diff review |
| EQ-08 | MUST | every error path classified: BLOCKED (structural), UNKNOWN (uncertain), blocking/advisory findings; no silent catch | tests + review |
| EQ-09 | MUST | real-subprocess behavioral tests + artifact read-back | unittest evidence |
| EQ-10 | MUST | frozen consumer contracts untouched; artifact matches engine contract exactly | canonical suite + engine integration test |
| EQ-11 | MUST | no eval/exec/shell; yaml.safe_load only; commands never executed; paths contained | code review + tests |
| EQ-13 | MUST | behavior preserved for non-adopters (SKIPPED) | canonical suite |
| EQ-14 | MUST | completion claimed only with executed evidence | report |
| EQ-15/16 | MUST/SHOULD | deferred kind-specific analyzers recorded in ADR-0005, not silently skipped | ADR-0005 |
| ARCH-002/003 | MUST | no new cross-module business dependency; checker is governance tooling | import inspection |
| UER-03/05/08/09/11/15 | MUST | smallest complete additive change; boundary-safe; fail-closed errors; boundary tests; evidence-based completion | tests + suite |
| UER-01/02/04/06/07/10/12/13/14/16 | SHOULD | applied proportionally (understand-first recon done; no duplication of loader/classifier logic) | review |

N/A: EQ-12 (no refactor of existing code), UER-01..02 partially (no
existing behavior modified), architecture-review of module-map (no
boundary change to existing modules; new isolated package).

## Module placement / ownership / dependencies

- `core/business/` — pure governance logic (parse, validate, impact).
  Depends: stdlib + PyYAML (registry parse only). No imports of scripts,
  engine, or other checkers.
- `scripts/business-check.py` — CLI + I/O orchestration only. Depends:
  core.loader, core.errors, core.business.
- No existing file imports the new package (additive); the engine
  registration entry is reported to the parent (core/engine is frozen in
  this work package).

## Compatibility / rollback

Frozen files untouched (verified by git status at delivery). Rollback =
delete the new files; non-adopting projects unaffected regardless.

## Verification plan

1. `python3 -m unittest tests.test_business_check -v` (new suite: real
   subprocess + artifact read-back; required scenarios: invariant
   violation, illegal state transition, duplicate ownership, missing test
   evidence fail-closed, absent=SKIPPED, malformed=BLOCKED, clean=PASS,
   plus UNKNOWN, advisory-only, --json, --registry, impact, engine
   consumption via real scheduler.run_checker).
2. Canonical: `cd .aegis && python3 -m unittest discover -s tests -t .`
   — must be ≥862 tests, zero failures.
3. Example registry parse-validity test against the real shipped file.

## Acceptance criteria

Task-card items (1)–(5) implemented and exercised by executed tests;
shared domain-checker contract matched exactly (CLI, bootstrap, opt-in,
artifact shape, exit codes 0/2/3/4); ADR-0005 written; structured report
with real counts.
