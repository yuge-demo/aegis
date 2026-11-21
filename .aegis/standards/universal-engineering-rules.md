# AEGIS Universal Engineering Rules

Status: normative Core standard. Technology-specific implementation details belong in Technology Profiles.
Project-specific boundaries, commands and exceptions belong in the Project Instance.

These rules govern engineering decisions, not formatting preferences. Apply them proportionately to risk and change scope.

## UER-01 — Understand before changing
- Identify the user outcome, acceptance conditions, constraints and out-of-scope behavior.
- Inspect the relevant implementation, tests, callers, contracts, configuration and history before editing.
- Do not assume filenames, comments or old documentation are authoritative when implementation evidence conflicts.
- Record unknowns; do not invent project facts or commands.

## UER-02 — Preserve behavior unless change is intended
- State expected behavior before changing it.
- Preserve public contracts and persisted-data semantics unless the requirement explicitly changes them.
- For bug fixes, add a regression test that fails before the fix where practical.
- Avoid unrelated cleanup in the same change.

## UER-03 — Smallest complete change
- Implement the smallest coherent change that meets acceptance and required quality attributes.
- Avoid speculative abstractions, speculative extensibility, unnecessary layers and broad rewrites.
- Do not optimize code without evidence of a problem or a meaningful quality requirement.
- Keep changes reviewable and separate unrelated concerns.

## UER-04 — Responsibility and cohesion
- Each module/component should own a coherent capability and the rules that change for the same business reason.
- Give each business invariant and persistent write model a clear authoritative owner.
- Do not move code merely to satisfy arbitrary folder or line-count rules.
- Shared/common modules must not become unowned business-logic dumping grounds.

## UER-05 — Dependencies and boundaries
- Dependencies must be explicit, intentional and directed toward stable contracts.
- Cross-module interaction uses declared public interfaces or approved integration contracts.
- Avoid circular dependencies and hidden access to another module's private implementation.
- Before adding a dependency, evaluate coupling, change propagation, security, license, maintenance and operational cost.
- Distinguish build dependencies, static imports, runtime calls and data-access relationships; do not conflate them.

## UER-06 — Duplication and abstraction
Before extracting or merging code, compare:
- business meaning and invariants;
- reasons to change;
- validation and authorization behavior;
- transaction and consistency requirements;
- error semantics;
- data ownership and lifecycle.

Extract shared logic only when it represents one stable concept or policy with a clear owner.
Do not merge code merely because syntax looks similar.
Every abstraction must add a real responsibility: policy, validation, transformation, isolation, stable contract,
lifecycle/resource management, transaction boundary, security, observability or a meaningful test seam.
A pass-through wrapper with no such responsibility is presumptively unnecessary.

## UER-07 — Data integrity and transactions
- Define write ownership and important data invariants.
- Treat schema, uniqueness, nullability, referential integrity and transaction changes as behavioral changes.
- Consider concurrent requests, retries, duplicate delivery, partial failure and race conditions.
- Application-level checks do not automatically replace atomic database constraints.
- Migrations need preconditions, postconditions, compatibility, data-volume/locking assessment and recovery strategy.
- Never run destructive production data operations without explicit authorization.

## UER-08 — API and compatibility
- Treat public APIs, events, messages, persisted formats and external integrations as contracts.
- Validate input at trust boundaries; do not expose internal persistence models by default.
- Assess consumers before changing fields, semantics, error codes, authorization or version behavior.
- Breaking changes require a migration/deprecation strategy and relevant contract tests.
- Use OpenAPI/Pact or equivalents only where justified by the actual architecture.

## UER-09 — Errors, retries and resilience
- Distinguish business outcomes from infrastructure failures.
- Handle errors where useful action can be taken; preserve diagnostic context without leaking secrets.
- Retry only when operation semantics are safe; use idempotency or deduplication for retryable writes.
- Define timeout, cancellation, backoff and partial-failure behavior for remote calls.
- Avoid swallowing exceptions or returning fake success.

## UER-10 — Security and privacy by design
- Enforce authentication, authorization and tenant/data isolation at trusted boundaries.
- Apply least privilege and deny-by-default where appropriate.
- Treat user input, external data, files, callbacks and tool output as untrusted.
- Never log secrets or unnecessary personal data.
- Security-sensitive changes require abuse-case/threat consideration and negative tests.
- Do not weaken security controls to make a test pass.

## UER-11 — Test the behavior and the boundary
- Tests must prove observable behavior and important invariants, not merely execute lines.
- Select unit, component, integration, contract, architecture, migration, concurrency, security and performance tests by risk.
- A regression test should fail for the defect it is intended to prevent.
- Tests must be deterministic, isolated and use synthetic or masked data.
- Coverage is a signal, not proof of correctness.
- Report tests not run, skipped or blocked honestly.

## UER-12 — Operability and observability
- Important operations should expose enough structured logs, metrics, traces and error context to diagnose failures.
- Avoid logging secrets and sensitive payloads.
- Consider health checks, alerting, backup/restore, rollback/forward-fix and operator procedures for production changes.
- Quality requirements should use measurable scenarios rather than adjectives alone.

## UER-13 — Dependencies and supply chain
- Use supported, pinned or reproducibly constrained dependencies according to ecosystem practice.
- Review license, provenance, maintenance, transitive dependency and known vulnerability exposure.
- Generate SBOM when project/release risk warrants it.
- A vulnerability match is not proof of reachability; an unknown match is not proof of safety.
- Do not upgrade dependencies blindly; assess compatibility and test impact.

## UER-14 — Refactoring and technical debt
- Establish behavior and quality baseline before broad refactoring.
- Refactor incrementally, preserve externally observable behavior and keep rollback/recovery practical.
- Inspect reflection, dependency injection, serialization, configuration, database and external references before deleting code.
- Record material debt with evidence, impact, owner, priority and revisit condition.
- Prioritize debt by risk and change cost, not by aesthetic preference.

## UER-15 — Evidence-based completion
- Review the task-scoped diff, including added/deleted/renamed files, configuration, migrations and tests.
- Run applicable checks and report exact results.
- PASS requires an executed successful check. SKIP, BLOCKED and UNKNOWN are not PASS.
- Update only project records affected by verified material changes.
- Do not claim implementation, test, documentation or deployment work that did not occur.

## UER-16 — Continuous architecture health
- Track architecture violations, dependency cycles, change propagation, complexity, duplication, flaky tests and debt trends where meaningful.
- Compare against a dated baseline and defined scope.
- Prefer protecting new/changed code before blocking legacy code.
- Metrics trigger investigation; they do not replace semantic review.
- Stop when acceptance is met; optional improvements go to backlog.

## Universal anti-patterns
Do not:
- create layers that only forward calls;
- create a generic framework for one unproven use case;
- duplicate business rules across modules;
- put business logic in unowned shared utilities;
- bypass module ownership by directly writing another module's tables;
- introduce breaking changes without consumer analysis;
- treat comments or documentation as proof of runtime behavior;
- claim tests pass when they were not run;
- turn every small change into an architecture project;
- preserve a harmful design merely because it is legacy.
