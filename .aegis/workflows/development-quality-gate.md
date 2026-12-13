# Development Quality Gates

Version: 0.2.0-draft
Status: pilot
Enforcement: agent semantic review + automated checks (where wired) + human approval (for critical exceptions)

Three gates control every non-trivial development task. Low-risk changes (formatting, typo, isolated styling) use the lightweight path in `.aegis/governance/lifecycle-model.md` and may skip Gate 1 formal recording.

---

## Gate 1 — Design Authorization

**When**: Before writing implementation code.
**Trigger**: Any task beyond formatting/typo/isolated-styling.
**Risk tier**: LOW may skip formal recording; MEDIUM+ must complete all checks.

### Checks

| # | Check | Rule | Evidence |
|---|---|---|---|
| 1.1 | Acceptance criteria captured and non-goals explicit | EQ-01 | Written acceptance conditions |
| 1.2 | Risk tier classified | RISK-TIER | Risk classification statement |
| 1.3 | Existing reusable capabilities identified | UER-06 | Named capabilities or explicit "no reuse applicable" |
| 1.4 | Justify module placement and dependency direction. When an EQ-07 length threshold applies, decide whether the current owner can retain the behavior | EQ-02, EQ-03, ARCH-002/003 | Module/dependency statement and, when triggered, the current responsibility and proposed behavior owner |
| 1.5 | If deleting/relocating any file: reverse-dependency grep executed | EQ-06 | grep output or "no deletions in scope" |
| 1.6 | If modifying DDL/views/fixtures: consumer impact assessed | EQ-10 | Consumer list or "no engineering asset changes" |
| 1.7 | Business rule ownership clear (reuse vs new) | EQ-05 | Ownership statement |
| 1.8 | Error handling tiers classified (Tier 1/2/3 for known paths) | EQ-08 | Tier classification per error path |

### Stop conditions

- Unresolved material ambiguity that would make the design unsound.
- Deletion planned without reverse-dependency evidence.
- Cross-module dependency introduced without architecture justification.
- Critical rule (severity: critical) violation without explicit human approval.

### Pass condition

All applicable checks have evidence. Non-applicable checks are explicitly marked N/A with reason.

---

## Gate 2 — Implementation Review

**When**: During implementation (continuous) and after implementation (final).
**Trigger**: Any new code, modified code, or deleted code that is not purely formatting.

### Checks

| # | Check | Rule | Evidence |
|---|---|---|---|
| 2.1 | Every error-handling path classified into Tier 1/2/3; Tier 2 silent recovery absent | EQ-08 | Code review of catch blocks |
| 2.2 | No duplicate business validation/authorization/status transition across layers | EQ-05 | Code review |
| 2.3 | New abstractions name the real capability they provide | EQ-04 | Capability statement per abstraction |
| 2.4 | File/function complexity signals assessed; >800 LOC / >100 LOC functions have cohesion explanation | EQ-07 | Cohesion rationale or extraction plan |
| 2.5 | Verify responsibility placement against the design. An independent responsibility added to a long file or function requires a bounded exception under EQ-15 | EQ-02, EQ-15 | Task-scoped diff and any applicable exception record |

### In-progress triggers

Re-evaluate Gate 2 when any of these occur (from AGENTS.md "In-progress review triggers"):
- Changing behavior in a file or function already above an applicable EQ-07 length review threshold, crossing that threshold during implementation, or changing the agreed behavior owner
- Introducing a cross-module dependency
- Introducing a new abstraction
- Modifying core business rules, public APIs, or schemas
- Deleting or renaming files
- Changing error handling, transactions, or state transitions
- Writing a catch block without logging (silent recovery)

### Pass condition

All applicable checks have evidence. Silent Tier 2 recovery (catch without WARN log) is a FAIL condition.

---

## Gate 3 — Quality Authorization

**When**: After implementation and verification, before delivery.
**Trigger**: All non-trivial changes.

### Checks

| # | Check | Rule | Evidence |
|---|---|---|---|
| 3.1 | Task-scoped diff reviewed (added/deleted/modified files, manifests, migrations) | EQ-14 | Diff summary |
| 3.2 | Tests executed with real counts (tests run, failures, errors, skipped) | EQ-09 | Test execution output |
| 3.3 | Security-sensitive changes have negative/abuse-case tests; secret scan clean | EQ-11 | Test results + gitleaks report |
| 3.4 | Engineering assets (DDL, SQL, views, fixtures) not broken; consumer impact assessed | EQ-10 | Consumer assessment |
| 3.5 | All MUST rule violations have registered exceptions with scope, rationale, risk, compensating control, owner, review_date | EQ-15 | Exception entries |
| 3.6 | Material technical debt recorded with unique ID, scope, rationale, owner, revisit condition | EQ-16 | Debt registry entries |
| 3.7 | Quality trend assessed (before/after responsibilities, complexity, coupling, testability) | EQ-12 | Before/after comparison |
| 3.8 | Documentation impact reviewed; only affected records updated | EQ-14 | Documentation update summary |

### Stop conditions

- Unapproved MUST violation (severity: high or critical) without exception.
- Test evidence missing when tests were expected (EQ-09: zero tests ≠ PASS).
- Security scan failing with real (non-allowlisted) findings.
- Engineering asset breakage without documented compensating control.

### Pass condition

All applicable checks have evidence. PASS requires executed successful checks (EQ-14). SKIP, BLOCKED, and UNKNOWN are not PASS.

---

## Gate Enforcement Methods

| Gate | Agent Semantic Review | Automated Check | Human Approval |
|---|---|---|---|
| Gate 1 | All checks | — | Critical rule violations, irreversible decisions |
| Gate 2 | All checks | EQ-07 signals (Checkstyle/ESLint, if wired) | — |
| Gate 3 | Diff review, EQ-12/15/16 | EQ-09 (Surefire truthiness), EQ-11 (Gitleaks) | Exception approval (EQ-15 critical exceptions) |

Agent semantic review is the primary enforcement method for all gates. Automated checks (CI, hooks, lint) supplement where wired. Human approval is required only for critical exceptions and irreversible decisions. Do not claim a gate is automated unless the relevant tool or hook is installed and tested.

---

## Lightweight Path (Low Risk)

For low-risk changes (typographical fixes, isolated test additions, configuration values, documentation-only):
- Gate 1: Checks 1.1, 1.2, and 1.5 (if deleting). For behavior changes that trigger EQ-07 length review, also record the EQ-02 ownership decision under check 1.4.
- Gate 2: Run the relevant checks when in-progress triggers fire. Run check 2.5 when Gate 1 recorded an EQ-02 ownership decision for length review.
- Gate 3: Checks 3.1, 3.2 only.
- The lightweight path must still satisfy EQ-06 (deletion governance) and EQ-11 (security) regardless of risk tier.