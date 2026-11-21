# AEGIS Planning Governance Contract

## Mission
AEGIS governs AI-assisted software engineering, preserves architectural integrity and prevents codebase degradation.

## Proposal contract
Every non-trivial AEGIS proposal or project engineering plan must state:
1. Problem — concrete problem to solve.
2. Evidence — source, failure, metric or user observation supporting it.
3. Outcome — observable result expected.
4. Scope — what is included.
5. Non-goals — what is explicitly excluded.
6. Options — reuse/configure/extend/build and why the smallest option is selected.
7. Dependencies and risks — compatibility, migration, permissions and unknowns.
8. Deliverables — maximum three primary deliverables per iteration.
9. Acceptance — exact checks and evidence proving completion.
10. Stop condition — what means the work is finished.

## Scope controls
- One primary problem per iteration.
- Maximum three primary deliverables.
- No new tool without demonstrated need and compatibility verification.
- No new file when an existing authoritative document can be extended cleanly.
- No duplicate policy or parallel source of truth.
- Do not expand scope because an adjacent improvement is interesting; record it in backlog.
- Do not advance until acceptance criteria pass or a blocker is explicitly accepted.
- Unexecuted tests, uninstalled integrations and unverified gates are not complete.
- Stop when acceptance is met; optional improvements become backlog.

## Decision principles
Evidence before planning; problem before technology; reuse before implementation; simplification before expansion;
verification before completion; measurable value before version upgrades.

## Iteration report
Report what changed, why, what was verified, what remains incomplete and whether complexity increased or decreased.
