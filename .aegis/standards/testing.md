# Testing and Verification Standards

Test portfolio:
- Unit: isolated business rules.
- Component: module behavior and boundary contracts.
- Integration: persistence, messaging and external adapters.
- Contract: producer/consumer compatibility.
- End-to-end: critical user journeys.
- Architecture: dependency and boundary invariants.
- Non-functional: performance, resilience, accessibility and security as relevant.

Prefer deterministic tests. Test failure paths and boundaries. Avoid brittle private-implementation assertions and excessive mocking.
Track flaky tests. Run targeted checks first, broaden according to impact/risk.
Record exact commands, environment, exit code, summary and omissions.
Coverage is diagnostic, not a goal by itself; thresholds should follow project risk and baseline.


# Test Engineering Strategy

## 1. Purpose

Tests are executable evidence for behavior, contracts, architecture and operational quality.
Choose test scope by risk and change impact, not by a fixed percentage alone.

## 2. Test portfolio

| Test type | Primary purpose | Typical scope |
|---|---|---|
| Unit | Business rules and edge cases | Pure logic / isolated class |
| Component | Module behavior | One module and its boundary |
| Integration | Real infrastructure interaction | DB, queue, filesystem, external adapter |
| Contract | Consumer/provider compatibility | API/event contract |
| Architecture | Structural invariants | Dependencies, layers, cycles, ownership |
| End-to-end | Critical user journeys | Deployed or realistic application |
| Migration | Schema/data transition correctness | Old/new schema and representative data |
| Concurrency | Race conditions and idempotency | Concurrent writers/retries |
| Performance | Latency/throughput/resource targets | Representative load |
| Security | Security control behavior | Authentication, authorization, validation, abuse cases |
| Resilience | Failure/recovery behavior | Timeouts, retries, partial outages |

## 3. Test design requirements

Tests should:
- Assert observable behavior and important invariants.
- Fail when the behavior under test is broken.
- Cover boundaries, invalid input and failure paths.
- Be deterministic and isolated.
- Avoid unnecessary mocking of the behavior they claim to verify.
- Use synthetic or masked data.
- Keep test setup simpler than the production behavior being tested.

## 4. Risk-based selection

Low risk: focused unit/component tests and diff review.
Medium risk: relevant unit + integration/contract tests and regression checks.
High risk: add migration, concurrency, security, performance or recovery tests according to impact.

## 5. Coverage and mutation

Coverage is a diagnostic signal, not proof of correctness. Establish a baseline before setting thresholds.
Prioritize coverage of critical business invariants and changed code.
Consider mutation testing for high-value business rules when the project can maintain the additional runtime and test effort.

## 6. Flaky tests

Track flaky tests separately. Do not repeatedly rerun until green and report success without disclosing instability.
A flaky test is a reliability defect in the verification system.

## 7. Evidence

Record command, environment, exit code, duration, test scope, failures, retries and exclusions.
A test not executed is not passing. A skipped test is not a pass.
