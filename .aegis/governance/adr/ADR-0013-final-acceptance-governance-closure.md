# ADR-0013 — Final Acceptance Governance Closure (R1–R5)

- Status: Accepted
- Date: 2026-11-29
- Deciders: Hermes Senior Engineer (implementation); ChatGPT (independent acceptance, pending)
- Supersedes/extends: ADR-0004 (WP-H unified engine), ADR-0010 (behavior exceptions)

## Context

ChatGPT independent review of the v1.1.0 first Batch Build found five core
governance gaps. The executing agent could self-downgrade risk to bypass
approval; the engine could reuse a stale artifact to fake a PASS; an adopted
domain with a missing checker was silently SKIPPED; registry parsing was
inconsistent (some paths bare `yaml.safe_load`); and local Hook/CI templates
were conflated with GitHub server-side enforcement.

## Decision

Close the five gaps with minimal, frozen-contract-preserving fixes (R1–R5),
each an independent commit, without expanding product scope or redesign.

### R1 — Risk identification + human approval closed loop
- `identify_change_risk()` derives hard triggers from real change evidence
  (git files, diff content, module boundaries, DDL/DML, contracts, security
  config, production/irreversible markers). The result is a FLOOR; the agent
  may propose but never lower the effective tier.
- Risk policy is fail-closed (`load_risk_policy`): missing/corrupt/duplicate-key/
  recursive-alias/unknown-tier/empty-hard_triggers → `RiskPolicyError` → BLOCKED.
  An empty policy can never yield a trustworthy LOW.
- Uncertain scope (no files AND no diff) upgrades to a safer HIGH floor.
- `ApprovalRecord` binds project/task/tier/scope; HIGH/CRITICAL require a valid
  HUMAN approval; AI self-approval rejected; expiry/scope mismatch rejected.
  CLI `--approval/--task-id/--scope/--changed-files/--diff-file/--no-auto-risk`.

### R2 — Unified-engine evidence trustworthiness
- Each run gets a unique `run_id`; the previous artifact is quarantined
  (preserved, never deleted) before the checker runs.
- `finalize_artifact` stamps run/project/checker identity + timing + content
  digest (reusing `core/finding/normalizer._artifact_digest`, EQ-05) additively
  and writes atomically; stamping is in-place so `--json` stdout == artifact.
- Scheduler verifies freshness/identity/integrity/execution_status/scan-count.
  Untrustworthy evidence never PASS: required→BLOCKED, optional→UNKNOWN.
- All 11 checkers routed through the unified contract; write failure is BLOCKED
  (removed the security-check WARNING-then-success path). Evidence bundle and
  trace carry `run_id` + `trace_id`.

### R3 — Adoption vs missing-component distinction
- Adoption is a PROJECT governance decision (`governance.adopted_domains` or
  registry-file presence), separate from intrinsic `required`.
- Adopted + missing checker/registry/crash/corrupt → BLOCKED; unadopted →
  SKIPPED (never false PASS); unknown checker → BLOCKED.
- `default_registry` core-four frozen; domains stay `required=False`;
  `full_registry` unified scheduling preserved.

### R4 — Unified safe registry parsing
- All governance registries (architecture roles+policy, business, contract
  registry+specs, quality, debt, security, exceptions, risk-tiering, advisory)
  parse through the single core-loader `safe_load_yaml`/`load_yaml_file`
  authority (EQ-05, no duplicate pre-pass implementations).
- Duplicate-key, recursive-alias, syntax, BOM/encoding, structure/version/
  unknown/type, file-read errors all fail closed (BLOCKED), never empty-config
  PASS. Frozen error codes preserved.

### R5 — Hook / CI / GitHub gates
- Hook feeds the staged change as risk evidence, propagates the engine exit
  code verbatim (PASS allowed; FAIL/BLOCKED/UNKNOWN/approval block), no silent
  bypass; installer never overwrites a user hook.
- CI template runs the unified full-domain entry fail-closed with change
  evidence + `always()` evidence upload + stable required-status-check job name.
- GitHub server-side protection is READ-ONLY reported (rulesets confirmed empty
  via anonymous API; classic branch protection unverified — 401, no gh auth).
  No server settings modified (requires admin authorization).

## Consequences

- Frozen interfaces preserved: Finding identity (afid1), gate classification
  (`gate-check.classify_gate`), `default_registry`, existing Hook/CI contracts.
- Full canonical regression: 1366 OK (skipped=6), exit 0; +99 tests vs the 1267
  baseline, none removed. 17/17 real CLI/hook execution assertions PASS.
- Remaining external dependency: GitHub server-side enforcement awaits admin
  authorization (documented plan in github-protection-report.md).