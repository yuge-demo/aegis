# AEGIS v1.1 WP-G — Completion Report: Behavior Exceptions + Unified Protocol

Task: `aegis-v11-wpg-behavior-exceptions` | Branch: `feature/aegis-v1.1-workflow-readiness` | Date: 2026-11-29

## Outcome

WP-G delivered as an additive work package: an opt-in exception-lifecycle
checker (`behavior` / `exception-check.py`), a shipped example registry, the
unified human/AI behavior protocol, ADR-0010, and 50 real-subprocess tests.
Engine risk/approval authorities are reused, not duplicated. No frozen file
was modified.

## Development Trace

```yaml
trace_id: "2026-11-29-aegis-v11-wpg-behavior-exceptions-hermes-subagent"
task_id: "aegis-v11-wpg-behavior-exceptions"
agent: "hermes-subagent"
risk_tier: "medium"
applied_rules:
  - rule_id: "EQ-05"
    effect: "risk grading delegates to core.engine.risk.assess_risk; approval to
      core.engine.approval.validate_approval; safe-YAML pre-passes reused from
      core.loader (baseline/io.py pattern); gate classification stays in gate-check"
  - rule_id: "EQ-08"
    effect: "every failure path classified: config invalid/registry malformed ->
      BLOCKED(4); risk authority missing/internal error -> UNKNOWN(3); blocking
      findings -> FAILED(2); all recorded in artifact reasons/errors, never PASS"
  - rule_id: "EQ-14"
    effect: "absent registry = SKIPPED (never PASS); zero evidence never PASS;
      unverifiable risk/approval claims are BLOCKING (fail-closed)"
  - rule_id: "EQ-02"
    effect: "one checker owns exception lifecycle validation; no orchestrator
      branch, no second approval/risk logic"
  - rule_id: "EQ-04"
    effect: "declined a core/behavior helper layer — would be a pass-through
      wrapper over the existing engine"
  - rule_id: "EQ-09"
    effect: "50 executed tests + canonical 995-test regression + CLI smoke;
      real counts reported"
  - rule_id: "EQ-11"
    effect: "SafeLoader-only parsing with duplicate-key/recursive-alias pre-passes;
      registry data never executed; unknown keys rejected (typo protection)"
checked_passed:
  - "EQ-01 requirement clarity (task contract fixes CLI/exit/artifact semantics)"
  - "EQ-07 complexity (checker ~560 LOC, single responsibility, < 800 threshold)"
  - "EQ-15/16 exception/debt registration (this package is the tooling for it)"
n_a_with_reason:
  "EQ-06": "no deletions; additive-only"
  "EQ-10": "no persisted schema change; schema frozen"
  "ARCH-002/003": "no cross-module business dependency; Core engine imports only"
design_decisions:
  - "declared risk is a floor; hard_triggers/uncertain reuse assess_risk (no downgrade)"
  - "WARNING (missing field/expired) vs BLOCKING (AI high-risk approval, unverifiable claims)"
  - "missing risk defaults approval gating to HIGH (fail-closed)"
  - "structural corruption = BLOCKED before any content evaluation"
  - "no checker_settings.behavior knob (schema frozen); adoption = registry presence"
changed_files:
  - ".aegis/scripts/exception-check.py (NEW)"
  - ".aegis/tests/test_exception_check.py (NEW, 50 tests)"
  - ".aegis/governance/registries/exceptions.yaml (NEW, valid example)"
  - ".aegis/governance/behavior-protocol.md (NEW)"
  - ".aegis/governance/adr/ADR-0010-behavior-exceptions.md (NEW)"
  - "docs/aegis-v1.1-wpg-task-context.md (NEW)"
  - "docs/aegis-v1.1-wpg-report.md (NEW, this file)"
verification_evidence:
  - check: "own suite"
    command: "cd .aegis && python3 -m unittest tests.test_exception_check -v"
    result: "Ran 50 tests, OK"
  - check: "canonical regression"
    command: "cd .aegis && python3 -m unittest discover -s tests -t ."
    result: "Ran 1260 tests, OK (skipped=6) — 1210 pre-existing + 50 new, zero failures"
  - check: "CLI smoke (temp fixture, real subprocess)"
    result: "absent SKIPPED/0; example registry COMPLETED/0 (2 exceptions);
      AI-approved HIGH FAILED/2 (AI_CANNOT_APPROVE_HIGH_RISK); artifact == --json stdout"
  - check: "ad-hoc verification script (hermes-verify-t2lfbqkn.py, cleaned up)"
    result: "own suite 50 OK; canonical 1260 OK (skipped=6); absent SKIPPED/0,
      example COMPLETED/0, artifact==stdout, AI-HIGH FAILED/2, malformed BLOCKED/4
      -> ADHOC_VERIFY_WPG=PASS, exit 0 (one earlier ad-hoc run caught a transient
      canonical failure during a sibling session's mid-write; not reproducible)"
exceptions: []
final_status: "complete"
```

## Registration descriptor (for parent wiring)

```yaml
checker_id: behavior
script: exception-check.py
args: ["scan", "--config", "{config}"]
required: false
requires_technology: null
scan_checker: false
artifact_relpath: ".aegis/assessments/behavior/exception-scan.json"
```

Scheduler mapping verified by integration tests: SKIPPED (absent) / REVIEW
(warnings) / FAIL (blocking, exit 2) / BLOCKED (malformed, exit 4).

## Notes / unresolved

- The pre-existing canonical baseline moved from 862 (ADR-0004) to 1210 due to
  other work packages landing on the shared branch; all pass alongside the
  50 new tests (1260 total, OK, skipped=6; re-verified by the ad-hoc script).
  One transient canonical failure observed mid-run while a sibling session was
  writing tests did not reproduce in two subsequent full runs.
- No technical debt introduced; no exceptions registered.
- Not implemented (by design): `core/behavior/` helpers (pass-through wrapper,
  EQ-04); `checker_settings.behavior` config knob (schema frozen); exception
  auto-renewal/closure workflows (protocol defines them; tooling validates
  state, humans/agents perform lifecycle actions).
