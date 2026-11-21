# Code Health Assessment Workflow

Inspect a defined repository revision and scope.

Review:
- module cohesion and responsibility drift;
- dependency fan-in/fan-out and cycles;
- cross-module private imports;
- data ownership violations;
- duplicate business rules;
- pass-through wrappers and redundant abstractions;
- cognitive complexity and hidden state;
- testability and flaky tests;
- change propagation and technical debt.

Use deterministic tools for imports, dependency graphs, complexity and diff statistics. Use semantic review for business duplication and abstraction quality.
Record scan method, tool versions, exclusions, false positives and evidence.
Save dated results under `.aegis/assessments/code-health/`.
Do not turn advisory findings into blocking rules until baseline and false-positive rate are understood.
