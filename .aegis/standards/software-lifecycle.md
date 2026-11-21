# Software Development Lifecycle Standard

This lifecycle is risk-adaptive, not a mandatory heavyweight checklist for every change.

1. Discovery/problem framing — users, problem, outcome, constraints, out-of-scope.
2. Requirements/acceptance — clear, testable outcomes and important edge/failure cases.
3. Feasibility/risk — dependencies, affected modules, security/privacy, data, reversibility, verification.
4. Architecture/design — inspect actual code, ownership, boundaries, alternatives and compatibility.
5. Planning/authorization — low risk abbreviated; medium concise; high explicit milestones and approval.
6. Implementation — smallest complete change, reviewable increments, no silent scope expansion.
7. Verification/validation — verify implementation and validate it solves the right problem.
8. Release readiness — acceptance, tests, security, dependencies, config, migration, recovery and notes.
9. Deployment/migration — identifiable artifacts, controlled migration, health checks and recovery.
10. Operations — logs, metrics, traces, alerts, backups, restore and ownership.
11. Maintenance — defects, dependencies, vulnerabilities, drift, debt, reliability and cost.
12. Deprecation/retirement — consumers, migration, data retention/export, credentials and infrastructure.

## Tailoring
- Low: understand → inspect → implement → focused check → diff review → deliver.
- Medium: acceptance → impact analysis → concise plan → implement → relevant tests/review.
- High: feasibility → architecture/security/data review → approval → isolated change → strong verification → release controls.

## Definition of Ready
For medium/high risk: outcome understood, acceptance testable, dependencies/constraints known, affected boundary identified,
material decisions resolved or explicit, risk and authorization clear.

## Definition of Done
Applicable behavior implemented; checks actually run; diff reviewed; critical/high findings resolved or explicitly accepted;
contracts/data compatibility addressed; necessary docs updated; release/recovery notes supplied where relevant;
residual risks reported. Code written or committed alone is not done.


## Required outputs are risk-adaptive
Low-risk tasks need not produce formal plans or ADRs. Medium/high-risk work must make acceptance,
impact, dependencies and verification explicit. Do not turn every task into a heavyweight process.
