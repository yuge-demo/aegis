# Universal Change Execution Workflow

This workflow is risk-adaptive. It integrates AEGIS v0.2 EQ/UER/ARCH rules at every stage.
Follow `.aegis/workflows/development-quality-gate.md` for the three go/no-go gates.

## 1. Intake

- Restate the desired outcome internally; ask only for a missing detail that blocks safe progress.
- Identify acceptance conditions and explicit non-goals.
- Determine risk using `.aegis/policies/risk-tiering.yaml`.
- Identify applicable rules from `.aegis/governance/registry.yaml` (EQ, UER, ARCH).
- **Gate 1 precondition**: risk tier classified, acceptance criteria captured (EQ-01).

## 2. Inspect

- Read the smallest relevant set of source files, tests, manifests, contracts and architecture records.
- Inspect repository status before editing.
- Identify existing implementations and reusable abstractions (UER-06).
- Determine affected modules, data owners, consumers and external dependencies (ARCH-002/003).
- **EQ-06 check**: If the task involves deletion, relocation, or renaming of any file, run reverse-dependency grep BEFORE proceeding. Cover: source code, test code, Mapper XML, CI scripts, configuration, documentation.
- **EQ-10 check**: If the task touches DDL, SQL migration files, view definitions, or test fixtures, assess all consumers before breaking.
- Do not scan or load the entire repository unless scope requires it.

## 3. Decide

- Choose the smallest complete design (UER-03).
- Compare reuse, local modification, boundary adjustment and new abstraction (EQ-04).
- **Verify before coding**:
  - [ ] EQ-06: No deletion without reverse-dependency grep results.
  - [ ] EQ-02/03: Module placement and dependency direction stated and justified.
  - [ ] EQ-05: Business rule ownership clear — reuse authoritative owner or establish new one.
  - [ ] EQ-08: Error paths classified (Tier 1 dangerous / Tier 2 safe-invisible / Tier 3 normal-default).
  - [ ] EQ-10: No breaking change to engineering assets without consumer assessment.
  - [ ] ARCH-002/003: Cross-module access via public interfaces; data ownership respected.
- State trade-offs for medium/high risk.
- Record a material architecture decision in ADR.
- Do not create ADR for routine implementation details.

## 4. Implement

- Keep changes task-scoped and reviewable (EQ-06: smallest complete change).
- Preserve unrelated user changes (UER-02).
- Avoid speculative cleanup and silent scope expansion (UER-03).
- **EQ-08 discipline**: Classify every error-handling path into Tier 1/2/3. Tier 2 safe fallbacks MUST log at WARN with exception type and fallback action.
- **EQ-05 discipline**: Do not duplicate business validation, authorization, or status transitions across layers.
- Add or update tests alongside behavior (EQ-09).
- Keep compatibility and migration needs explicit (EQ-10, UER-08).
- **In-progress review trigger**: See AGENTS.md "In-progress review triggers" for when to re-evaluate.

## 5. Verify

- Run the narrowest meaningful checks first (UER-05).
- Expand checks according to risk and impact.
- For deterministic architecture rules, run the relevant fitness functions (ARCH-001).
- For schema/data changes, verify migration and concurrency invariants (UER-07).
- For security changes, include negative/abuse-case tests (EQ-11).
- **EQ-09 discipline**: Report executed test counts, failures, skips, and blocked prerequisites — not just exit code. Zero discovered tests when tests were expected is FAIL.
- Record command, scope, exit status and limitations.

## 6. Review

- Inspect task-scoped diff, including staged/unstaged/untracked files.
- **Gate 2 check**: EQ-08 error classification complete, EQ-02/04/05 cohesion/abstraction/ownership verified, EQ-07 complexity signals assessed.
- **Gate 3 check**: All MUST rules satisfied or exceptions registered (EQ-15). Security scan clean (EQ-11). Test evidence recorded (EQ-09, EQ-14).
- Review security, data, API, dependency and operational consequences.
- Run post-change documentation impact review.
- Update only affected project knowledge.
- **EQ-16**: Record material technical debt with unique ID, scope, rationale, owner, and revisit condition.

## 7. Authorize and deliver

- Low/medium changes proceed without unnecessary interruption when clear and reversible.
- High-risk work pauses only for unresolved material decisions or authorization boundaries.
- Critical irreversible/external actions require explicit authorization.
- Commit only according to project policy and user/runtime permissions.
- Report code changes, verification evidence, documentation impact and residual risk.

## 8. Stop condition

Stop when acceptance criteria are satisfied, required checks have evidence (EQ-14: PASS requires execution evidence; SKIP/BLOCKED/UNKNOWN are not PASS), documentation impact is reviewed, and residual risks are reported. Put optional improvements in backlog rather than expanding the task.