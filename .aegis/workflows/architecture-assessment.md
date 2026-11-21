# Architecture Assessment Workflow

Evaluate the actual repository and the stated requirement together.

1. Define requirement, business rules, quality attributes, constraints and acceptance.
2. Inspect system context, external dependencies and trust boundaries.
3. Map modules, entry points, public interfaces, data ownership and dependency edges.
4. Trace which modules must change and which should remain unchanged.
5. Assess cohesion, coupling, cycles, duplicated business rules, wrappers, complexity, testability and operability.
6. Compare minimal change, local boundary adjustment and structural refactor.
7. Recommend the least complex viable option.
8. Define architecture fitness checks and tests.
9. Report conclusion: Fit / Fit with local adjustment / Structural concern / Insufficient evidence.

Every finding includes severity, evidence, consequence, confidence and recommendation.
Separate FACT, INFERENCE, ASSUMPTION and UNKNOWN. Do not claim complete repository coverage if only a subset was inspected.
Save dated report under `.aegis/assessments/architecture/`.
