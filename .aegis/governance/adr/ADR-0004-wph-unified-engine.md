# ADR-0004 — WP-H Unified Governance Engine

- **Status**: Accepted
- **Date**: 2026-11-29
- **Batch**: AEGIS v1.1 Batch Build (task_id `aegis-v11-wph-unified-engine`)
- **Supersedes**: none (additive; reuses gate-check classification authority)

## Context

Before WP-H, AEGIS shipped seven independent checker scripts plus a
`gate-check.py` orchestrator with three fixed modes (pre-commit/ci/test). The
master execution prompt (§WP-H) requires a *unified governance system*, not a
shell wrapper around scripts: explicit module boundaries, registry-driven
scheduling, rule applicability, a unified six-state gate, dynamic risk grading,
a human approval interface, and traceable evidence — with the hard rule that a
failed execution, missing tool, or zero-file scan is never reported as PASS.

## Decision

Add a generic Core engine package `core/engine/` (no stack specifics):

- `result.py` — `GateState` (PASS/REVIEW/FAIL/BLOCKED/UNKNOWN/SKIPPED),
  `CheckerOutcome`, `GovernanceResult`, and worst-first `aggregate_gate`.
  BLOCKED dominates because an untrustworthy required check invalidates the
  whole; all-skipped yields SKIPPED, never a false PASS.
- `registry.py` — declarative `CheckerSpec`/`CheckerRegistry`; applicability is a
  technology gate evaluated against the resolved config, not agent preference.
  Adding a domain checker is a registry entry + script, not an orchestrator branch.
- `scheduler.py` — real subprocess scheduling. Classification is **reused** from
  `gate-check.classify_gate` (EQ-05 single authority); the legacy `BLOCK` token is
  normalized to `FAIL`. Required+missing tool → BLOCKED; crash/timeout → BLOCKED;
  scan checker exit 0 with zero files → BLOCKED (ZERO_SCAN).
- `risk.py` — reuses `policies/risk-tiering.yaml`; the highest applicable hard
  trigger wins and the executing agent can never downgrade below it (WP-G).
- `approval.py` — HIGH/CRITICAL require a complete human approval record; an AI
  principal cannot approve its own high-risk exception (WP-G).
- `evidence.py` / `run.py` — evidence bundle + Development Trace; the orchestrator
  ties config → applicability → schedule → gate → risk → approval → evidence.

A thin CLI `scripts/aegis.py` (`run`/`gate`/`status`) adapts the engine; exit
codes mirror the gate contract (0 pass/review/skip, 2 fail, 3 blocked/unknown,
4 approval unsatisfied, 1 config error).

## Consequences

- Domain checkers (WP-B/C/D/E/F) plug into the registry without touching shared
  schema/models/loader, keeping domains isolated and the Core generic.
- The frozen Finding/Baseline/Gate contracts are preserved; the engine consumes
  existing checker artifacts rather than redefining them.
- `gate-check.py` remains the classification authority and the existing
  pre-commit/ci/test entry points are unchanged (no Hook/CI contract break).

## Verification

- `tests/test_engine.py`: 28 tests (gate aggregation, registry applicability,
  risk no-downgrade against the real policy, approval AI-self-forbidden,
  fail-closed scheduler via real subprocesses, evidence/trace).
- Canonical `python3 -m unittest discover -s tests -t .`: 862 OK (skipped=6),
  zero regression over the 834 pre-WP-H baseline.
- End-to-end CLI smoke on a temporary single-module fixture: real arch-check
  PASS, mapper SKIPPED (mybatis disabled), evidence bundle written.