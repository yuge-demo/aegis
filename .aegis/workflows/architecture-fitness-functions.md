# Architecture Fitness Functions

## 1. Purpose

Fitness functions are repeatable checks that provide evidence that an architectural property remains true as the system evolves.

## 2. Candidate fitness functions

| ID | Property | Candidate check | Limitations |
|---|---|---|---|
| AFF-001 | No cycles between business modules | ArchUnit slices / dependency graph | Requires verified module package mapping |
| AFF-002 | Layer direction is respected | ArchUnit layered rules | Only as accurate as declared layers |
| AFF-003 | Domain does not depend on infrastructure | ArchUnit package rule | Requires clear package conventions |
| AFF-004 | Cross-module access uses public contracts | ArchUnit / compile-time boundaries | Reflection and dynamic wiring may need extra checks |
| AFF-005 | API compatibility is preserved | OpenAPI breaking-change diff | Does not prove runtime semantics |
| AFF-006 | Database migration is safe | Migration integration test + compatibility review | Requires representative DB and data |
| AFF-007 | Critical business invariant holds | Unit/integration/concurrency test | Invariant must be explicitly defined |
| AFF-008 | New code does not worsen quality baseline | Static analysis on changed code | Tool metrics do not judge business semantics |

## 3. Adoption sequence

1. Confirm module map and package-to-module mapping.
2. Select one deterministic rule with low false-positive risk.
3. Run in observe mode and inspect results.
4. Create positive and negative fixtures.
5. Verify the test passes when compliant and fails when violated.
6. Record tool/version, scope, exclusions and baseline.
7. Promote enforcement for new code.
8. Review exceptions and false positives periodically.

## 4. Required test evidence

For each fitness function record:
- Rule ID and implementation path.
- Test command and tool version.
- Positive fixture result.
- Negative fixture result.
- Baseline violations.
- Known limitations.
- Enforcement mode.
- Owner and last review date.

A test that only passes against the current code but has no negative fixture may be vacuous. Prove that it can detect a deliberate violation in an isolated test fixture.
