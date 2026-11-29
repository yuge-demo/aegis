# Task Context — AEGIS v1.1 WP-A: Architecture and Module Governance (arch-role-check)

task_id: aegis-v11-wpa-arch-role
agent: hermes (subagent, parent commits)
date: 2026-11-29
risk_tier: MEDIUM (additive governance capability; no frozen-file changes; fully reversible)

## Requirement

Implement WP-A as a real, tested, project-aware checker WITHOUT modifying the frozen
Module model or project schema. Module roles live in a SEPARATE opt-in registry.

Sub-items: (1) generic module role model (registry: module_id -> role + responsibilities
+ public_interfaces; candidate roles Application/Domain/Infrastructure/Integration/
Shared/Entry, CUSTOM roles allowed); (2) generic role dependency policy
(governance/role-policy.yaml, legal role->role edges); (3) responsibility declaration
validation (missing = advisory); (4) dependency DIRECTION check over
cfg.modules.allowed_dependencies + role policy (reuse ARCH-002); (5) cycle detection
(DFS, reuse ARCH-001); (6) public-interface vs internal-implementation governance
(non-public internal types exposed = advisory); (7) data ownership REUSE (reference
ARCH-003 via arch-check helpers, no reimplementation); (8) drift detection vs prior
snapshot; (9) ADR linkage (decisions reference ADR ids).

## Applicable rules (selected per workflows/task-context.md)

- EQ-01 (MUST): acceptance = 9 named test scenarios + canonical suite green; CLI contract exact.
- EQ-02/EQ-04 (MUST): cohesive split — core/architecture/roles.py owns registry/policy
  parsing+validation+pure evaluation; scripts/arch-role-check.py owns CLI/orchestration/
  artifact; no pass-through wrappers.
- EQ-05 (MUST): reuse ARCH-001/002/003 rule ids; reuse arch-check detect_cycles /
  build_table_owner / is_mapper_type / _public_service_match via importlib (no duplicate
  ownership/cycle logic); frozen gate/baseline consumers untouched.
- EQ-06 (MUST): additive only; no deletions/renames; reverse-dependency grep n/a (new files).
- EQ-08 (MUST): every failure path classified — malformed registry/policy/snapshot ->
  BLOCKED(4); uncertain role/edge -> UNKNOWN(3) finding, never dropped, never PASS;
  artifact write failure -> BLOCKED ARTIFACT_WRITE_FAILED; config load failure -> BLOCKED(4).
- EQ-09 (MUST): real subprocess tests on tempfile fixtures; executed evidence required
  for PASS (own suite + canonical discover).
- EQ-10 (MUST): no change to frozen Module model / project schema / schema_version;
  roles expressed in separate opt-in registry file.
- EQ-11 (MUST): no eval/exec/shell; yaml.safe_load only; argv-style CLI; no network.
- EQ-14 (MUST): Gate 3 diff review — only allowed paths touched.
- ARCH-001/002/003 (reuse ids): cycles / direction+public-interface / data ownership.
- UER-16 / EQ-15: drift + ADR linkage findings are advisory evidence, registered in ADR-0012.

N/A: EQ-03 (no runtime code paths changed), EQ-07 (new files well under thresholds),
EQ-12/13 (no persisted business data), frontend/profile rules (stack-agnostic checker).

## Design decisions (Gate 1)

1. Opt-in registry at project_root/.aegis/governance/registries/architecture.yaml
   (or --registry). Absent -> SKIPPED exit 0 (artifact still written). Malformed ->
   BLOCKED exit 4. Present -> evaluate declared graph.
2. Direction/cycle checks operate on the DECLARED graph (cfg.allowed_dependencies).
   Real source-import edges remain arch-check/mapper-check territory (no duplication).
3. Role policy = whitelist of legal role->role edges. Shipped generic policy at
   AEGIS governance/role-policy.yaml; registry may point to a custom policy
   (role_policy field) so custom roles are first-class. Edge verdict:
   legal / illegal (blocking ARCH-002) / unknown (either role absent from policy ->
   UNKNOWN finding, fail-closed).
4. Module not in registry -> advisory role-undeclared + UNKNOWN for each declared edge
   touching it (uncertainty never silently passes).
5. Config validator already rejects self-deps, unknown dep targets, duplicate table
   owners -> those structural cases cannot reach the checker; defensive branches kept.
6. Drift: optional snapshot (registry `snapshot` field, default
   .aegis/assessments/architecture/architecture-snapshot.yaml). Default absent -> no
   drift evaluation; explicit-but-missing or malformed -> BLOCKED. Drift findings
   advisory; checker never rewrites the snapshot.
7. ADR linkage: registry/module `adr` ids resolved against project ADR dir then AEGIS
   ADR dir; missing -> advisory; drift without any ADR reference -> advisory.
8. Finding schema exactly {id, severity, category, message, location}; severities
   blocking/advisory/unknown; locations project-root-relative. Exit precedence:
   BLOCKED(4) > blocking(2) > UNKNOWN(3) > advisory(0, COMPLETED_WITH_FINDINGS) >
   clean(0, COMPLETED); SKIPPED(0).
9. scanned_files = count of successfully loaded input files (config + registry +
   policy + snapshot); documented, deterministic.

## Verification plan (Gate 3 evidence)

- cd .aegis && python3 -m unittest tests.test_arch_role_check -v  (real subprocess)
- cd .aegis && python3 -m unittest discover -s tests -t .        (canonical, full count)
- scenarios: custom role accepted / legal dep PASS / illegal dep violation / cycle /
  responsibility advisory / drift / registry absent SKIPPED / malformed BLOCKED / clean PASS.

## Out of scope (backlog, not expanded)

- Wiring arch_role into frozen engine/registry/gate (parent owns registration).
- Source-level role inference, snapshot auto-capture tooling, Gradle/Python topology.
