# Documentation Governance

## Canonical artifacts
- PROJECT.md: product purpose, users, business scope and major workflows.
- project-contract.yaml: verified project commands and machine-checkable constraints.
- module-map.md: module responsibilities, public interfaces and data ownership.
- dependency-map.md: observed dependency edges, scan method, revision and limitations.
- arc42: architecture views and quality scenarios.
- ADR: rationale and consequences of material decisions.
- dated assessments: architecture, code health, security and technical debt history.

## Update policy
A non-trivial development task requires a documentation impact review before final commit and completion.
The review is mandatory; document edits are conditional. Update only the authoritative artifact affected by
verified change. Do not create ADRs for routine implementation details or regenerate all arc42 sections
after a local change. Preserve historical records.

## Evidence
Use the canonical evidence vocabulary. Mark inferred/assumed/unknown information explicitly.
If source and docs conflict, record the conflict and resolve it using the correct authority; do not silently
rewrite accepted decisions.
