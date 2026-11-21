# AEGIS Engineering Quality Model

Status: Proposed extension to AEGIS V1.5.1. Adopt incrementally after project baseline inspection.

## 1. Purpose

Define a technology-neutral quality model that connects design principles, measurable quality scenarios,
project-specific rules and executable verification. This document does not prescribe one architecture style.

## 2. Quality dimensions

| Dimension | What is evaluated | Evidence examples |
|---|---|---|
| Functional correctness | Business invariants and expected behavior | Tests, acceptance examples, production-safe invariants |
| Maintainability | Comprehensibility and localized change | Review findings, cognitive complexity, change coupling |
| Modularity | Cohesion, coupling, dependency direction and ownership | Dependency graph, architecture tests, module map |
| Reliability | Failure handling, idempotency, recovery and consistency | Failure-path tests, retry tests, recovery drills |
| Performance efficiency | Latency, throughput and resource use | Representative load tests, profiles, query plans |
| Compatibility | API, event, schema and data migration compatibility | OpenAPI diff, contract tests, migration tests |
| Security | Trust boundaries, authorization and vulnerability exposure | Threat model, ASVS mapping, SAST/SCA/DAST results |
| Testability | Ability to verify behavior deterministically | Test seams, setup cost, flaky-test rate |
| Operability | Observability, deployment, rollback and incident response | Logs, metrics, traces, runbooks, recovery tests |
| Portability / adaptability | Ability to change runtime, platform or integration | Deployment evidence, adapter boundaries |

Use ISO/IEC 25010:2023 as a quality-model reference, not as a mandatory checklist. Select quality characteristics relevant to the system.

## 3. Quality scenarios

Every material architecture quality goal should be expressed as a measurable scenario:

- Stimulus: what event or load occurs?
- Environment: under what conditions?
- System response: what should the system do?
- Measure: how will the result be measured?
- Verification: which repeatable test or observation proves it?

Template:

| Field | Value |
|---|---|
| ID | QS-XXX |
| Attribute | Performance / Reliability / Security / Maintainability / Compatibility |
| Stimulus | TBD |
| Environment | TBD |
| Expected response | TBD |
| Measure / threshold | TBD, agreed by project owner |
| Verification method | TBD |
| Owner | TBD |

Do not invent universal thresholds. Derive thresholds from user expectations, baseline measurements, operational constraints and risk.

## 4. Design review principles

Review changes for:
- Correct responsibility and cohesion.
- Necessary and explicit dependencies.
- Stable dependency direction.
- Single authoritative ownership of business invariants.
- Appropriate transaction and consistency boundaries.
- Explicit API and persisted-data compatibility.
- Appropriate failure and retry semantics.
- Security and privacy boundaries.
- Testability and operational diagnosability.
- Avoidance of speculative abstraction and unnecessary indirection.

A design rule is not automatically a hard gate. It becomes a hard gate only when a deterministic test or approved review process enforces it.

## 5. Architecture fitness functions

For each important architecture constraint, define:
- Rule ID and rationale.
- Scope (new code, touched code, or whole repository).
- Deterministic check or human review method.
- Baseline and known exceptions.
- Severity and enforcement mode.
- Owner and review date.
- Expected failure output.

Prefer executable fitness functions for deterministic properties such as dependency direction, cycles, forbidden package access and schema compatibility. Keep semantic judgments such as business-rule duplication and abstraction quality under AI/human review with evidence.

## 6. Change impact

For a non-trivial change, evaluate the impact on:
- Business invariants and acceptance behavior.
- Modules, interfaces and dependency graph.
- Data ownership, transactions and migrations.
- API/event/schema compatibility.
- Security boundaries and permissions.
- Quality scenarios and operational behavior.
- Tests, observability and recovery.

## 7. Quality debt

Track trends, not vanity scores. Compare against a dated baseline and prioritize:
1. Data integrity, security and production safety.
2. Broken module boundaries and high change propagation.
3. Reliability and compatibility failures.
4. High-complexity critical paths.
5. Repeated duplication and unnecessary wrappers.
6. Local readability issues.

Do not impose a single global score that hides critical failures.
