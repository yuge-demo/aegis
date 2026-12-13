# AEGIS Engineering Quality Standard

Version: 0.2.0-draft  |  Normative status: pilot standard (promoted from v0.1.0 pilot pack)
Applies to: all new and modified production code, with proportional depth based on risk.
Source: AEGIS Engineering Quality Governance v0.1.0 pilot, amended per v0.2 design specification.

This standard is technology-neutral. Java/Spring and Vue/TypeScript implementation
details are provided in Technology Profiles (governance/profiles/).

## EQ-01 — Requirement and behavior clarity (MUST)

Before implementation, identify the user outcome, acceptance conditions, business
invariants, compatibility constraints, and explicit non-goals. Unknowns that affect
correctness must be surfaced rather than guessed.

## EQ-02 — Responsibility and cohesion (MUST)

Every module, class, function, component, and service must have a comprehensible
primary responsibility. Related data and behavior should remain together when they
change for the same reason. Split responsibilities when independent change reasons,
policies, or lifecycle boundaries are present — not merely because a file is long.

**New responsibilities in long files or functions.** For a production behavior
change that touches a file or function already above, or expected to cross, the
applicable EQ-07 length review threshold, identify the affected unit's existing
responsibility and the owner of the proposed behavior before implementation.
Record the ownership decision in the existing design evidence. If the threshold
is crossed during implementation, review the decision before adding further
behavior and verify it against the final diff.

- Fixes and extensions within the same responsibility may stay with the current
  owner. State the shared change reason and verify the affected behavior.
- A responsibility with an independent change reason, policy, or lifecycle
  must have a cohesive owner outside the long unit. Prefer an existing owner.
  The original entry point may delegate through the existing contract. If a
  separation cannot safely fit the change, use the bounded EQ-15 exception process.
- Scope this check to changed production behavior. Use length to trigger review
  and use responsibility boundaries to decide whether to extract code. Verify
  ownership from the changed behavior and its consumers.

## EQ-03 — Dependency direction and boundaries (MUST)

Dependencies must be explicit and intentional. Avoid cycles, hidden shared state,
access to another module's private implementation, and upward or sideways dependencies
that violate the project's architecture. Cross-module calls must use the project's
approved public contracts.

## EQ-04 — Abstraction must earn its place (MUST)

An abstraction must provide a real capability such as policy centralization, lifecycle
management, isolation, stable contract, meaningful reuse, transaction boundary, or
test seam. Avoid pass-through wrappers, speculative frameworks, premature generalization,
and abstractions with unclear ownership.

## EQ-05 — Business rules have one authoritative owner (MUST)

Do not duplicate business invariants, validation, authorization, status transitions,
or data ownership rules across layers or modules. Reuse the authoritative capability
or explicitly establish a new owner.

## EQ-06 — Change scope and blast radius (MUST)

Prefer the smallest complete change. Identify affected callers, consumers, data, APIs,
configuration, external integrations, **and engineering assets (DDL scripts, SQL migration
files, test fixtures, deployment configuration, seed data).**

For **deletion or relocation** of any file in the repository, a reverse-dependency check
(grep for file path references) is required. The check must cover: source code, test code,
Mapper XML, configuration, CI scripts, and documentation.

For **mass deletion** (>20 files or >1000 lines of effective deletion — **excluding**
generated files, formatting-only changes, blank-line-only changes, comment-only changes,
and build-output cleanups), a full-suite regression test baseline is required before
the change can be accepted. The >20 files / >1000 lines threshold counts only substantive
source file deletions. It excludes: files matching `**/target/**`, `**/node_modules/**`,
`**/dist/**`, `**/*.generated.*`, `**/*.min.*`; changes that are exclusively whitespace
reformatting; files deleted as part of a documented dependency upgrade; and build output
cleanups.

Do not mix unrelated cleanup into a feature unless required to preserve correctness.

_Amended in v0.2: added engineering assets to affected scope, deletion governance with
reverse-dependency check, mass-deletion regression baseline requirement with statistical
scope exclusions. Real-case evidence: 2ffb3762 deleted 4 SQL files → 11 tests broke,
no detection for 11 days (S01-S03 pilot)._ 

## EQ-07 — Complexity is a signal, not a numeric law (SHOULD)

Assess complexity using multiple signals: function complexity, nesting, branching,
number of responsibilities, dependencies, shared mutable state, duplication, and
change propagation. File/function length can trigger review but cannot alone mandate
a split.

Initial pilot review signals (not hard limits):
- file > 500 LOC: inspect responsibility and change reasons;
- file > 800 LOC: explain why it remains cohesive or propose a safe extraction;
- function > 50 LOC: inspect branching and responsibility;
- function > 100 LOC: explain why it remains understandable or propose extraction;
- nesting > 4 levels: inspect control flow.

Exclude generated code, migrations, fixtures, snapshots, and data files from naive
LOC thresholds.

## EQ-08 — Error and state handling (MUST)

Errors must not be silently swallowed or converted into false success. State transitions,
retries, idempotency, transaction boundaries, and partial failures must be explicit.
Preserve diagnostic context without exposing secrets.

**Error handling tiers** — Every error path is classified into one of three tiers:

- **Tier 1 — Dangerous degradation**: The fallback value or recovery action could produce
  corrupt data, violate a business invariant, or bypass a security check. MUST log at
  ERROR level, MUST NOT silently continue — either re-throw, roll back the transaction,
  or halt with a diagnostic message.

- **Tier 2 — Safe degradation**: The fallback value is demonstrably safe (e.g., sequence
  number restarting at 1, with a unique constraint downstream catching true duplicates),
  but the degradation is invisible to operators. MUST log at WARN level with at minimum:
  the exception type, the fallback action taken, and enough context to identify the
  affected operation.

- **Tier 3 — Normal default**: The fallback is part of the documented design contract (e.g.,
  a parse-or-null utility whose callers explicitly handle null; a default value documented
  in the API spec). MAY log at DEBUG level. No mandatory logging requirement beyond the
  existing diagnostic context principle.

"Silent recovery" is defined as: any Tier 2 catch block that continues execution without
re-throwing and without logging — this is a violation.

Tier classification is determined during implementation or review based on code evidence,
not by assertion. The classification and reasoning must be stated.

_Amended in v0.2: replaced blanket "every fallback must log" with three-tier classification,
distinguishing dangerous degradation from safe fallback from normal defaults. Real-case
evidence: 7 ID generator catch blocks in zichan-0324 — all Tier 2 (safe), all missing
WARN logs._ 

## EQ-09 — Testability and behavioral evidence (MUST)

Tests must verify observable behavior and important invariants. Select test depth based
on risk. A successful command is not sufficient if zero relevant tests were discovered.
Report executed test counts, failures, skips, and blocked prerequisites.

## EQ-10 — Compatibility and evolution (MUST)

Treat public APIs, persisted data, events, configuration, external integrations, **and
engineering assets (DDL scripts, view definitions, stored procedures, seed data scripts,
and test fixtures that are referenced by other repository artifacts)** as contracts.

A contract is any artifact whose removal or incompatible change would break another
artifact in the repository, in the test suite, or in the deployment pipeline —
regardless of whether it is a runtime dependency.

Assess consumers and migration/deprecation needs before breaking changes. The contract
list for a project must be maintainable: projects may register affected assets in a
contracts-registry.yaml or rely on automated reverse-dependency scanning.

_Amended in v0.2: added engineering assets as contract types. Real-case evidence:
4 DDL files deleted from zichan-0324 — the database table still exists, but the
authoritative source in version control was lost._ 

## EQ-11 — Security and trust boundaries (MUST)

Validate untrusted input at boundaries, enforce authorization and data isolation, use
least privilege, and avoid logging secrets or unnecessary sensitive data. Security-sensitive
changes require negative tests.

## EQ-12 — Maintainability and local quality trend (SHOULD)

For modified code, compare relevant quality signals before and after: responsibilities,
complexity, duplication, coupling, testability, and affected surface. Reasonable
complexity growth is allowed when justified by business value.

## EQ-13 — Refactoring preserves behavior (MUST)

Establish a baseline before refactoring. Make incremental changes, preserve externally
observable behavior, and verify with regression tests. Do not perform broad rewrites
without evidence and an explicit plan.

## EQ-14 — Evidence-based completion (MUST)

Review the final diff. Report exact checks and outcomes. PASS requires execution
evidence; SKIP, BLOCKED, and UNKNOWN are not PASS. Do not claim a rule was enforced
by automation unless the relevant tool or gate actually ran.

## EQ-15 — Exceptions are explicit and bounded (MUST)

When a rule cannot reasonably be met, record the affected scope, rationale, risk,
compensating control, owner, and revisit condition. An exception for existing code
does not authorize new violations.

Exceptions to rules with severity: critical (safety, data integrity, or security
boundary) MUST follow an escalated process:
- Registration requires explicit human approval (not agent-only recording).
- Review interval must not exceed 90 days.
- EXPIRED critical exceptions escalate to delivery-blocking status.
- The compensating control must be independently verifiable.

## EQ-16 — Technical debt lifecycle management (SHOULD)

_NEW in v0.2. Derived from Full Codebase Audit finding: 19 tracked issues across
P0-P3 with no lifecycle management mechanism._ 

**Purpose**: Technical debt that is identified but not tracked becomes invisible debt
that accumulates silently. This rule requires that material technical debt be registered,
prioritized, and given a revisit condition.

**Requirement**:
- When a quality issue is identified that cannot be addressed in the current change,
  it **SHOULD** be recorded in the project's technical debt registry. The registry
  format **MUST** include: unique identifier, affected scope, rationale for deferral,
  compensating control (if any), owner, and a revisit condition (date or trigger event).
  Recording is a SHOULD (recommended practice); the format requirements for entries
  that are recorded are MUST (to ensure machine-readability and reviewability).
- The debt registry should be periodically reviewed (at minimum: per release cycle,
  or when the affected module is next modified).
- Debt items that reach their revisit date without action **MUST** be re-evaluated:
  either schedule remediation, update the revisit condition, or explicitly accept the risk.
- This rule does **NOT** require fixing all debt — it requires that known debt is
  *visible* and has an *owner*.

**Relationship to EQ-15**: EQ-15 covers exceptions to normative rules. EQ-16 covers
technical debt that does not violate a specific rule but degrades long-term quality.

## Decision rule

A change is acceptable when:
1. acceptance conditions are met;
2. no MUST rule is violated without an approved exception;
3. SHOULD deviations have a reason proportionate to the benefit;
4. required tests and checks have evidence;
5. residual risks and documentation impacts are reported.

Do not block delivery for cosmetic preferences or speculative future-proofing. Do not
use file length alone to mandate refactoring.

---

_Version history: v0.1.0-draft (pilot) → v0.2.0-draft (promoted with amendments).
EQ-06, EQ-08, EQ-10 amended; EQ-16 added. All 15 original rules preserved.
Total: 13 MUST + 3 SHOULD = 16 rules._