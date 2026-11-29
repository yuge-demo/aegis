# AGENTS.md — Project Engineering Governance

This project uses AEGIS as its engineering governance standard.
The active Agent Runtime (Hermes, Codex or another agent) owns reasoning, tools,
memory, skills, task routing, subagents and approvals. AEGIS supplies project
engineering rules and evidence requirements.

## Load AEGIS governance rules (required for all non-trivial development tasks)

The AEGIS core lives at the installation recorded in
`.aegis/state/aegis-version.lock` (`aegis_home`), or at `$AEGIS_HOME`.
Before implementing any change beyond formatting/typo/styling:

1. Read `<aegis_home>/governance/registry.yaml` — the unified rule index.
2. Produce a Task Context per `<aegis_home>/workflows/task-context.md`
   (mandatory for MEDIUM+ risk tasks).
3. Classify the task using `<aegis_home>/policies/risk-tiering.yaml`.
4. Select applicable rules per the task-context algorithm; load only the
   definitions of applicable MUST rules when evidence demands it.
5. Read `<aegis_home>/PROJECT.md` and this project's `.aegis/aegis-project.yaml`.
6. If sources conflict, report the conflict; do not silently invent a resolution.

## Project configuration

- `.aegis/aegis-project.yaml` — project facts (modules, build, governance mode).
  Validate it with: `python3 <aegis_home>/scripts/aegis-install.py validate --config .aegis/aegis-project.yaml`
- `.aegis/governance/registries/` — project-specific rule registrations
  (must trace to AEGIS Layer 1/Layer 0 rules).
- `.aegis/assessments/architecture/` — baseline and exceptions artifacts.

## Quality gates

Follow `<aegis_home>/workflows/development-quality-gate.md`:
Gate 1 (design authorization), Gate 2 (implementation review),
Gate 3 (quality authorization). No gate may be claimed PASS without executed
evidence. Install/upgrade of this skeleton never overwrites existing project
files; see `<aegis_home>/docs/install.md` and `docs/upgrade-rollback.md`.