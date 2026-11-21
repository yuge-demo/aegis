# API and Contract Governance

## 1. Scope

Applies to HTTP APIs, events, messages, public module interfaces and persisted interchange formats.

## 2. Contract ownership

Every externally consumed contract has:
- An owning module/team.
- A canonical schema/specification where practical.
- Compatibility expectations.
- Validation at the boundary.
- Consumer/provider impact assessment.
- Deprecation and migration policy.

Do not expose persistence entities or ORM models as public API contracts by default.

## 3. HTTP API

Use OpenAPI for machine-readable HTTP API descriptions when the project has an API contract surface.
The project chooses a supported OpenAPI version after checking generator, gateway and client compatibility.

Define consistently:
- Request and response schemas.
- Required/optional fields and nullability.
- Validation constraints.
- Error response envelope and stable error codes.
- Authentication and authorization requirements.
- Pagination, sorting and filtering.
- Idempotency behavior for retryable write operations.
- Versioning and deprecation.
- Rate limits and timeout expectations where relevant.

## 4. Compatibility

Classify changes:
- Backward-compatible additive change.
- Behavior change without schema change.
- Breaking request/response/schema change.
- Security/authorization behavior change.

Before a breaking change:
1. Identify consumers.
2. Define migration path and overlap period.
3. Version or coordinate rollout.
4. Add contract tests.
5. Record the decision when material.

## 5. Contract testing

Use schema validation for broad structural conformance.
Use consumer-driven contract tests (e.g. Pact) when independently deployed consumers/providers need executable interaction guarantees.
Do not introduce Pact into a single deployable monolith without a real consumer/provider compatibility problem.

## 6. Module interfaces

Cross-module calls must use declared public interfaces. Public interfaces should express business capability rather than leak internal table or mapper details.
Changes to public interfaces require consumer search, compatibility analysis and tests.

## 7. Verification

Potential checks:
- OpenAPI lint and schema validation.
- Breaking-change diff against the approved baseline.
- Provider contract verification.
- Consumer contract verification.
- Authorization tests for protected operations.
- Compatibility tests for old clients where required.

The project contract must record actual commands and the specification version used.
