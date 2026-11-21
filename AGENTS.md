# AGENTS.md — Project Engineering Governance

This project uses AEGIS as its engineering governance standard.
The active Agent Runtime (Hermes, Codex or another agent) owns reasoning, tools, memory, skills, task routing,
subagents and approvals. AEGIS supplies project engineering rules and evidence requirements.

## Load AEGIS governance rules (required for all non-trivial development tasks)

Before implementing any change beyond formatting/typo/styling:

1. Read `.aegis/governance/registry.yaml` — the unified rule index. Every AEGIS rule is registered here with its normative level, enforcement method, and authoritative source.
2. **Produce a Task Context** per `.aegis/workflows/task-context.md`. This is mandatory for MEDIUM+ risk tasks and recommended for LOW. The Task Context is your statement of which rules apply, why, and what verification will prove completion. It is produced BEFORE writing implementation code.
3. Classify the task using `.aegis/policies/risk-tiering.yaml`. Apply all matching hard_triggers.
4. **Select applicable rules** using the algorithm in `.aegis/workflows/task-context.md` (filter by lifecycle stage, promote MUST rules, mark N/A with reason). Do NOT load all 35 rule definitions — load only the `definition_ref` for applicable MUST rules when evidence demands it.
5. For the active technology stack, read `.aegis/governance/profiles/<stack>/profile.yaml`.
6. Read `.aegis/PROJECT.md` and `.aegis/project-contract.yaml` when present.
7. If sources conflict, report the conflict; do not silently invent a resolution.

Lightweight path for low-risk tasks (formatting, typo, isolated UI style, documentation-only): stages may be collapsed per `.aegis/governance/lifecycle-model.md`. Even on the lightweight path, EQ-06 (deletion governance) and EQ-11 (security) always apply.

## Risk-adaptive execution

- Classify the task using `.aegis/policies/risk-tiering.yaml`.
- Follow `.aegis/workflows/change-execution.md` and `.aegis/workflows/development-quality-gate.md`.
- Low/medium work should proceed autonomously when requirements are clear and changes are reversible.
- High-risk preparation may proceed; pause for unresolved material decisions or before irreversible/external actions.
- Critical irreversible actions require explicit authorization before execution.
- Do not turn a small local change into a heavyweight architecture process.

## Engineering constraints

- Follow `.aegis/standards/` for universal engineering principles (EQ-01~16, UER-01~16).
- Follow the selected technology profile (`.aegis/governance/profiles/`) for ecosystem-specific guidance.
- Follow `.aegis/policies/architecture-rules.yaml` for project-specific rules.
- Prefer high cohesion, explicit ownership, stable interfaces and the smallest complete design.
- Avoid speculative abstractions, pass-through wrappers, duplicate business rules and unnecessary cross-module coupling.
- Before material boundary changes, inspect module-map, dependency-map and relevant ADRs.

## In-progress review triggers

Re-evaluate design and rule compliance when any of the following occurs during implementation:

- Adding new business responsibility to a file already exceeding EQ-07 review thresholds (>800 LOC Java, >800 LOC Vue SFC, >100 LOC function).
- Adding a cross-module dependency that changes the dependency graph (ARCH-002/003).
- Introducing a new abstraction (EQ-04: must name the real capability it provides).
- Modifying core business rules, public APIs, or persisted data schemas (EQ-05/08/10).
- Deleting, moving, or renaming any file (EQ-06: reverse-dependency grep required BEFORE deletion).
- Changing error handling, transaction boundaries, or state transition behavior (EQ-08: classify every error path into Tier 1/2/3).
- Encountering a silent catch block without logging (EQ-08: Tier 2 safe fallback MUST log at WARN).
- Finding duplicated business validation logic across layers (EQ-05).

## Quality gates

Three gates control development progression. See `.aegis/workflows/development-quality-gate.md` for full criteria.

1. **Gate 1 — Design Authorization** (before implementation): risk classification, module placement, dependency analysis, EQ-06 deletion check.
2. **Gate 2 — Implementation Review** (during/after implementation): EQ-08 error classification, EQ-02/04/05 cohesion checks, EQ-07 complexity signals.
3. **Gate 3 — Quality Authorization** (before delivery): diff review, test evidence (EQ-09), security scan (EQ-11), debt/exceptions registration (EQ-15/16).

Gates are enforced by agent semantic review, automated checks (CI/Hook), and human approval as specified per rule in `registry.yaml`. No gate may be claimed PASS without executed evidence.

## Development completion

For non-trivial changes, after implementation and relevant verification:

- Inspect task-scoped diff, added/deleted files, manifests, migrations and tests;
- Run `.aegis/workflows/post-change-documentation-review.md`;
- Update only authoritative records affected by verified changes;
- Report review status, impact, updated/unchanged docs, evidence and unresolved issues;
- Record material technical debt in `.aegis/assessments/technical-debt.md` (EQ-16).
- **Produce a Development Trace** per `.aegis/workflows/development-trace.md`. The trace captures task_id, agent, risk_tier, applied_rules, design_decisions, changed_files, verification_evidence, exceptions, and final_status. For LOW tasks, a one-line trace is sufficient. For MEDIUM+, the full trace is mandatory.

## Evidence and enforcement

Use `.aegis/policies/evidence-policy.yaml`.
PASS requires an executed successful check. SKIP, BLOCKED and UNKNOWN are not PASS.
Markdown/YAML do not enforce themselves. A rule is enforced only by a verified tool, hook, CI gate or review process.

## Planning discipline

Follow `.aegis/policies/planning-governance.md` for non-trivial plans.
Do not expand scope because adjacent improvements are interesting. Record them as backlog.
Stop when acceptance criteria are met.