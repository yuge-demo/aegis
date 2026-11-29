# ADR-0012: Module role model — opt-in registry, generic role policy, role checker

- Status: accepted
- Date: 2026-11-29
- Deciders: AEGIS v1.1 WP-A (Architecture and Module Governance)
- Related: ADR-0001 (B2 module topology), ADR-0003 (B4 mapper semantics),
  policies/architecture-rules.yaml (ARCH-001/002/003), governance/registry.yaml

## Context

AEGIS v1.1 needs architecture governance that understands module ROLES
(application/domain/infrastructure/… or project-custom roles), dependency
DIRECTION between roles, responsibility declarations, public-interface
exposure, drift and ADR linkage. The frozen P1 `Module` model and project
schema must NOT be extended, and the frozen arch-check/mapper-check/gate/
baseline consumers must NOT change. Projects also must not be forced into one
reference architecture.

## Decision

1. **Separate opt-in registry.** Module roles live in
   `<project_root>/.aegis/governance/registries/architecture.yaml`
   (or `--registry PATH`), never in `aegis-project.yaml`. Each entry maps a
   configured `module_id` to `role` + `responsibilities` + `public_interfaces`
   + optional `adr` links. Absent registry -> `SKIPPED` (exit 0). Malformed
   registry/policy/snapshot -> `BLOCKED` (exit 4). The shipped
   `governance/registries/architecture.yaml` is an EXAMPLE template with an
   empty active module map (no unverified topology assertions).

2. **Generic roles, custom roles first-class.** `role` is any non-empty string.
   Candidate generic roles: Application, Domain, Infrastructure, Integration,
   Shared (Shared/Platform), Entry (Entry/Interface). The shipped
   `governance/role-policy.yaml` is a WHITELIST of legal role->role edges over
   the DECLARED graph (`cfg.modules[].allowed_dependencies`):
   Entry->Application/Shared; Application->Domain/Shared;
   Infrastructure->Domain/Shared (implements domain ports, never the reverse);
   Integration->Application/Shared; Domain and Shared have no outward edges.
   Projects define custom roles by shipping a custom policy and pointing the
   registry's `role_policy` field at it (project-root-relative).

3. **Edge verdicts are fail-closed.** legal -> no finding; both roles known to
   the policy but edge not whitelisted -> blocking ARCH-002 finding (exit 2);
   a role absent from the policy, or a module without a registry role ->
   UNKNOWN finding (exit 3 when no blocking finding dominates). Uncertainty is
   never dropped and never counts as PASS. A module missing from the registry
   additionally gets an advisory role-undeclared finding.

4. **Rule reuse, no duplication.** `scripts/arch-role-check.py` reuses the
   frozen P2-A arch-check helpers via importlib: `detect_cycles` (ARCH-001 DFS
   over the declared graph), `build_table_owner` (ARCH-003 ownership map),
   `is_mapper_type` / `_public_service_match` (public-interface conventions).
   Real source-import scanning stays arch-check/mapper-check territory; this
   checker adjudicates declarations only. ARCH-003 cross-module SQL access is
   NOT reimplemented here.

5. **Advisory governance findings.** Missing responsibilities (EQ-02),
   internal-looking exposed types (Mapper/Impl naming) or config-exposed types
   absent from registry `public_interfaces` (ARCH-002, advisory), drift vs a
   prior snapshot (ARCH-DRIFT family), and broken/missing ADR links (ADR-LINK
   family) are advisory: exit 0 + `COMPLETED_WITH_FINDINGS`. ARCH-DRIFT and
   ADR-LINK are checker-local finding families (evidence for EQ-14/UER-16
   review), not new governance rules.

6. **Drift.** Optional snapshot at registry `snapshot` path, default
   `.aegis/assessments/architecture/architecture-snapshot.yaml`
   (`version: 1`, `modules: {id: {role, allowed_dependencies}}`). Default
   absent -> drift not evaluated; explicitly declared but missing, or
   malformed -> BLOCKED. The checker compares roles, dependency sets and
   module presence; it never rewrites the snapshot (capture is a separate
   workflow step).

7. **ADR linkage.** Registry/module `adr` tokens are normalized to `ADR-<n>`
   and resolved against the project ADR dir first, then the AEGIS governance
   ADR dir. Missing links are advisory; a module that drifted without any ADR
   reference gets an advisory drift-without-adr finding.

8. **Checker contract.** CLI `scan --config PATH [--registry PATH] [--json]`;
   artifact `<project_root>/.aegis/assessments/architecture/architecture-scan.json`
   written for every run with a loadable config (including SKIPPED/BLOCKED/
   UNKNOWN) with `execution_status`, `summary{scanned_files, findings_count,
   unknown_count}`, `findings[{id, severity, category, message, location}]`.
   `scanned_files` counts successfully loaded input files (config + registry +
   policy + snapshot). Locations are project-root-relative. Exit precedence:
   BLOCKED(4) > blocking(2) > UNKNOWN(3) > advisory(0) > clean(0); SKIPPED(0).
   Config load failure -> BLOCKED(4) without artifact (project root unknown).
   Artifact write failure downgrades to BLOCKED `ARTIFACT_WRITE_FAILED`.
   The frozen config validator already rejects self-dependencies, unknown
   dependency targets and duplicate table owners; corresponding defensive
   branches exist but are unreachable through a valid config.

## Consequences

- Projects opt in per module; partial adoption yields explicit UNKNOWN edges
  (fail-closed) instead of silent PASS, and advisory role-undeclared findings.
- The frozen Module model, project schema, registry.yaml, gate/baseline and
  all existing checkers/tests are untouched; registration of `arch_role`
  (required:false, scan_checker:false) is owned by the engine work package.
- Custom architectures are expressed as data (custom policy + registry), not
  code changes; the shipped policy is guidance, not a mandate.
- Drift detection needs a captured snapshot; snapshot capture tooling is
  backlog (this checker is read-only against it).
