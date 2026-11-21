# Engineering Governance Baseline Workflow

## Goal

Turn universal AEGIS standards into a verified project-specific engineering baseline.

## Phase 1 — Discover
- Read root runtime instructions and current AEGIS project records.
- Identify languages, runtimes, frameworks, build systems and package managers.
- Inspect source roots, modules, dependency manifests, tests, CI, database migrations and API definitions.
- Record exact repository revision and inspection scope.

## Phase 2 — Map
- Identify business modules and responsibilities from source and confirmed requirements.
- Map declared/static dependencies separately from runtime calls.
- Identify persistent entities and authoritative write owners.
- Identify public APIs, events and persisted interchange contracts.
- Record legacy exceptions and uncertainty.

## Phase 3 — Select profile
- Select the smallest relevant Technology Profile.
- Verify compatibility of each proposed tool with actual runtime/build versions.
- Avoid overlapping analyzers.
- Discover actual commands; never copy template commands into the project contract.

## Phase 4 — Baseline
- Run selected tools in observe mode.
- Capture findings, false positives, exclusions and execution status.
- Establish quality metrics and architecture fitness-function baseline.
- Do not block legacy code before baseline review.

## Phase 5 — Define project contracts
- Populate project-contract.yaml with verified commands.
- Populate module and dependency maps.
- Define measurable quality scenarios.
- Define rule scope, owner, mode and exception process.

## Phase 6 — Pilot enforcement
- Start with one or two high-value deterministic rules.
- Prefer new/changed code scope.
- Verify both pass and fail fixtures.
- Promote observe → warn → block_new only when evidence supports it.

## Phase 7 — Review
- Produce a dated engineering baseline assessment.
- List what was tested, skipped, blocked and unknown.
- Identify the next highest-value improvement.
