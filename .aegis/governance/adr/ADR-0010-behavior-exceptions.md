# ADR-0010 — WP-G Behavior Exceptions and Unified Human/AI Protocol

- **Status**: Accepted
- **Date**: 2026-11-29
- **Batch**: AEGIS v1.1 Batch Build (task_id `aegis-v11-wpg-behavior-exceptions`)
- **Supersedes**: none (additive; reuses engine risk/approval authorities)

## Context

WP-H shipped the unified engine with dynamic risk grading
(`core/engine/risk.py::assess_risk`, driven by `policies/risk-tiering.yaml`)
and a human approval interface (`core/engine/approval.py::validate_approval`:
AI cannot approve HIGH/CRITICAL, AI self-approval forbidden). What was missing
is the *behavior* layer around those engines: a validated exception lifecycle
(so deviations from MUST rules are registered, time-boxed, reviewed and
human-approved when high-risk) and one unified protocol document stating the
autonomy rules for humans and AI across the ten development stages.

## Decision

1. **New domain checker `scripts/exception-check.py`** (checker_id `behavior`),
   following the established domain-checker contract: CLI `scan --config PATH
   [--registry PATH] [--json]`, project root exclusively from
   `core.loader.load_config_or_raise`, generic (no technology gate), fail-closed.
   Registration descriptor: `required=false`, `requires_technology=null`,
   `scan_checker=false`, artifact
   `.aegis/assessments/behavior/exception-scan.json`. Adding it is a registry
   entry + script, never an orchestrator branch (ADR-0004 pattern).
2. **Opt-in registry** at `<root>/.aegis/governance/registries/exceptions.yaml`.
   Absent -> SKIPPED exit 0 (never PASS). Malformed (YAML error, duplicate
   keys, recursive aliases, wrong shape, duplicate/missing ids, unknown keys)
   -> BLOCKED exit 4, evaluation not performed. Safe-YAML pre-passes are
   **reused** from `core.loader` (same pattern as `core/baseline/io.py`), not
   reimplemented (EQ-05).
3. **Reuse, do not duplicate, the engine.** Risk grading delegates to
   `assess_risk`: the declared `risk` is a floor; optional `hard_triggers`
   force the effective tier up; `uncertain: true` bumps to >= HIGH — the
   executing agent cannot downgrade. HIGH/CRITICAL approval delegates to
   `validate_approval` (AI approver and AI self-approval are blocking). The
   checker adds only lifecycle validation: 8-field completeness
   (applicant, owner, scope, reason, risk, compensation, approval_record,
   review_condition), expiry (`expires_at`/`review_date`), and structure.
4. **Severity split.** Missing field / expired date = WARNING finding ->
   COMPLETED_WITH_FINDINGS exit 0 (engine REVIEW). AI approval of
   HIGH/CRITICAL and unverifiable claims (invalid risk tier, unknown hard
   trigger, invalid uncertainty flag, unparseable expiry, missing/invalid
   approver principal on HIGH/CRITICAL, incomplete high-risk approval record)
   = BLOCKING finding -> FAILED exit 2 (engine FAIL). Missing `risk` defaults
   approval gating to HIGH (fail-closed). Risk authority unavailable or
   internal evaluation failure -> UNKNOWN exit 3.
5. **Unified protocol document** `governance/behavior-protocol.md`: ten stages
   (requirements, planning, architecture, coding, change-check, testing,
   git-commit, exception-request, delivery, knowledge-maintenance) with the
   LOW/MEDIUM/HIGH/CRITICAL autonomy matrix, and the hard rules: no risk
   downgrade by the executing agent; no bypass via config/hook/gate edits
   (disabling a security control is itself a CRITICAL hard trigger); AI never
   approves its own HIGH/CRITICAL work; BLOCKED/UNKNOWN/zero-scan never PASS.
   The document describes the implemented engine semantics, not aspirations.
6. **No `core/behavior/` helper package and no schema change.** The checker is
   self-contained; risk/approval already live in the engine, so a helper layer
   would be a pass-through wrapper (EQ-04). `checker_settings.behavior` is not
   introduced because the schema is frozen (`unknown_fields_policy: reject`);
   adoption is expressed by registry presence + `required:false` registration.

## Consequences

- Projects opt in by copying the example registry
  (`governance/registries/exceptions.yaml`, shipped fully valid) and
  registering the checker; nothing changes for non-adopting projects (SKIPPED).
- Expired exceptions surface as REVIEW findings; the protocol forbids relying
  on them until re-reviewed/renewed. Blocking findings make the exception
  unusable (FAIL), which is the fail-closed choice for unverifiable claims.
- Frozen consumers are untouched: gate-check classification, engine modules,
  schema, existing checkers and tests. The scheduler's existing
  execution_status handling (SKIPPED/REVIEW/BLOCKED/UNKNOWN) maps the new
  artifact without modification; FAILED passes through as FAIL via exit code 2.

## Verification

- Own suite: `python3 -m unittest tests.test_exception_check -v` ->
  **Ran 50 tests, OK** (real subprocesses, real artifacts; covers valid
  LOW/MEDIUM/HIGH/CRITICAL, missing fields, expiry boundaries, AI approval and
  self-approval blocking, hard-trigger floor, uncertainty bump, malformed /
  duplicate-key / unknown-key BLOCKED, absent SKIPPED, config failure,
  `--registry` override, `--json` == artifact, and real
  `core.engine.scheduler.run_checker` integration: SKIPPED/REVIEW/FAIL/BLOCKED).
- Canonical regression: `cd .aegis && python3 -m unittest discover -s tests -t .`
  -> **Ran 1260 tests, OK (skipped=6)** — zero failures (1210 pre-existing + 50
  new; baseline grows as sibling work packages land on the shared branch).
  One ad-hoc run caught a single transient failure while a sibling session was
  mid-write (count grew 1135->1260 between runs); two subsequent full canonical
  runs were green and the failure did not reproduce. WP-G's own 50 tests and
  all CLI behavior checks passed in every run.
- CLI smoke on a temp fixture: absent registry SKIPPED/0; shipped example
  registry COMPLETED/0 (2 exceptions, 0 findings); appended AI-approved HIGH
  exception FAILED/2 with `AI_CANNOT_APPROVE_HIGH_RISK`; on-disk artifact
  identical to `--json` stdout.
- Ad-hoc verification (hermes-verify-t2lfbqkn.py, temp script, cleaned up):
  re-ran own suite (50 OK), canonical (1260 OK, skipped=6) and CLI behavior
  checks (absent SKIPPED/0, example COMPLETED/0, artifact==stdout, AI-HIGH
  FAILED/2, malformed BLOCKED/4) -> ADHOC_VERIFY_WPG=PASS, exit 0. An earlier
  ad-hoc run (hermes-verify-4dr3bw7m.py) caught one transient canonical failure
  during a sibling session's mid-write; it did not reproduce in two subsequent
  full runs.
