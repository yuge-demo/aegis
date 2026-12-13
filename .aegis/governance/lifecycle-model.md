# AEGIS Development Lifecycle Model

Version: 0.2.0-draft | Applies to: non-trivial changes | Lightweight path: low-risk changes

## Stage 1 — Intake

Input: User request or issue.
Activities:
- Clarify requirements and acceptance conditions.
- Capture explicit non-goals.
- Classify risk using project's risk policy (risk-tiering.yaml).
Output: Acceptance criteria document; risk classification (low/medium/high).
Stop: Material ambiguity that affects correctness — surface to user, do not guess.
Applicable rules: EQ-01, EQ-06, RISK-TIER.

## Stage 2 — Discovery

Input: Accepted intake.
Activities:
- Inspect existing implementation, callers, tests, data ownership, public contracts.
- Identify reusable capabilities before creating new ones.
- For target files: inspect responsibilities and change reasons.
- For deletion/relocation: run reverse-dependency check (grep for file path references).
Output: Existing-implementation analysis; affected-scope list.
Stop: Missing critical context that would make design unsound.
Applicable rules: EQ-02, EQ-03, EQ-05, EQ-06, ARCH-001/002/003.

## Stage 3 — Design

Input: Completed discovery.
Activities:
- State module/layer placement and justify.
- Explain reuse vs. new implementation.
- Identify new dependencies and affected consumers.
- Assess compatibility, security, and transaction impact as relevant.
- For material architecture decisions: create or update an ADR.
Output: Design proposal (proportional to risk); ADR if material.
Stop: Unresolved business decision or irreversible action — wait for user input.
Applicable rules: EQ-03, EQ-04, EQ-05, EQ-06, EQ-10, EQ-11.

## Stage 4 — Implementation

Input: Approved design.
Activities:
- Implement the smallest complete design.
- Keep business rules with their authoritative owner.
- Avoid pass-through wrappers and speculative abstractions.
- Classify every error-handling path into Tier 1/2/3 per EQ-08.
- Preserve unrelated changes.
Output: Code diff; new/updated tests.
Stop: Scope creep beyond approved design.
Applicable rules: EQ-02, EQ-04, EQ-05, EQ-06, EQ-08.

## Stage 5 — In-Progress Review

Input: Expanding implementation.
Activities:
- Reassess cohesion, coupling, complexity, error/state handling.
- Recheck responsibility placement under EQ-02 when a behavior change touches an existing complexity hotspot, crosses a length review threshold, or changes the agreed behavior owner.
- Extract only cohesive responsibilities with clear ownership and tests.
- Do not mechanically split files to satisfy LOC thresholds.
Output: Updated complexity signals; extraction plan (if needed).
Stop: None (continuous review).
Applicable rules: EQ-02, EQ-04, EQ-07, EQ-08.

## Stage 6 — Verification

Input: Completed implementation.
Activities:
- Run focused tests first, then broader checks according to risk.
- Verify test discovery counts — not just process exit status.
- Include negative tests for security, transaction, and failure semantics where relevant.
- Record exact commands, test counts, outcomes, and limitations.
Output: Test execution evidence (commands, counts, outcomes).
Stop: Zero relevant tests discovered when tests were expected; critical security test failure.
Applicable rules: EQ-09, EQ-11, EQ-14.

## Stage 7 — Review

Input: Passed verification.
Activities:
- Review the complete diff: added/deleted files, configuration, migrations.
- Compare relevant quality signals before and after.
- Perform documentation impact review.
- Record exceptions (EQ-15) and technical debt (EQ-16).
- Report PASS/FAIL/SKIP/BLOCKED/UNKNOWN accurately.
Output: Final diff review; exception/debt registry updates.
Stop: Unapproved MUST violation without exception; new critical/high violation without remediation.
Applicable rules: EQ-12, EQ-14, EQ-15, EQ-16.

## Stage 8 — Delivery

Input: Passed review.
Activities:
- Merge/deploy per project process.
- Record release evidence.
- Archive CI report and verification evidence.
Output: Release evidence.
Stop: Deployment gate failure (CI not green; migration test not run for schema changes).
Applicable rules: EQ-14.

## Lightweight Path (Low Risk)

For low-risk changes (typographical fixes, isolated test additions, configuration values, documentation):
- Stages 2 and 3 may be combined into a single "inspect and decide" step.
- Stage 5 (in-progress review) may be skipped if the change stayed within the inspected scope.
- Stages 7 and 8 may be combined if the diff is trivially reviewable (<50 lines, single file).
- The full lifecycle is available but not mandatory for low-risk changes.

## Gate Enforcement Mapping

| Gate | Agent Semantic | Automated Check | Human Approval | Evidence Recording |
|---|---|---|---|---|
| Intake | Risk classification | — | Material ambiguity | Acceptance criteria |
| Discovery | Module boundary check | Dependency graph scan (if tooled) | — | Affected-scope list |
| Design | EQ rules applied to proposal | — | Irreversible decision; ADR sign-off | Design proposal |
| Implementation | Continuous EQ monitoring | Pre-commit hooks | — | Diff + test results |
| In-Progress | EQ-07 signal evaluation | LOC/CCN signals (advisory) | — | Complexity report |
| Verification | Test adequacy assessment | CI full-suite + surefire-real | — | Test evidence |
| Review | EQ-12/14/15/16 applied | CI report (all stages) | Exception approval (critical rules) | Exception/debt registry |
| Delivery | Release readiness | CI green + migration test | Production deployment (per project) | Release evidence |