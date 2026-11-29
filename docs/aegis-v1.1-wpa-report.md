# WP-A — Architecture and Module Governance (arch-role-check) — Report

task_id: aegis-v11-wpa-arch-role · date: 2026-11-29 · agent: hermes (subagent; parent commits)
risk_tier: MEDIUM (additive, reversible; no frozen file modified)

## Outcome

`scripts/arch-role-check.py` implements the WP-A domain checker contract exactly:
`scan --config PATH [--registry PATH] [--json]`; opt-in role registry at
`<project_root>/.aegis/governance/registries/architecture.yaml`; artifact
`<project_root>/.aegis/assessments/architecture/architecture-scan.json`;
exit 0 = COMPLETED / COMPLETED_WITH_FINDINGS / SKIPPED, 2 = blocking,
3 = UNKNOWN (fail-closed), 4 = BLOCKED. Roles live ONLY in the separate
registry — the frozen Module model and project schema are untouched.

## Files created (all additive; zero tracked-file modifications)

- `.aegis/core/architecture/__init__.py`, `.aegis/core/architecture/roles.py`
  — pure parsing/validation/evaluation helpers (registry, role policy,
  snapshot loaders; `edge_verdict`, `compare_snapshot`, ADR resolution).
  Malformed input raises `ArchitectureInputError(code, detail)` → BLOCKED.
- `.aegis/scripts/arch-role-check.py` — CLI checker; reuses frozen
  `arch-check.py` helpers via importlib: `detect_cycles` (ARCH-001),
  `is_mapper_type` / `_public_service_match` (ARCH-002 semantics),
  `build_table_owner` (ARCH-003). No rule reimplementation.
- `.aegis/governance/role-policy.yaml` — generic whitelist policy
  (Application, Domain, Infrastructure, Integration, Shared, Entry; 8 legal
  edges). Unknown role ⇒ UNKNOWN verdict, never PASS.
- `.aegis/governance/registries/architecture.yaml` — opt-in example template
  (`modules: {}`, `adr: [ADR-0012]`); projects copy/customize it.
- `.aegis/governance/adr/ADR-0012-module-role-model.md` — accepted ADR.
- `.aegis/tests/test_arch_role_check.py` — 46 real-subprocess tests.
- `docs/aegis-v1.1-wpa-task-context.md` — pre-implementation Task Context.
- `docs/aegis-v1.1-wpa-report.md` — this report + development trace.

## Capabilities (WP-A sub-items)

1. Generic role model: registry maps module_id → role + responsibilities +
   public_interfaces (+ per-module adr). Custom roles first-class via
   registry `role_policy` override — no architecture is forced.
2. Generic role dependency policy: whitelist of legal role→role edges;
   projects may ship their own policy file.
3. Responsibility validation: missing/empty responsibilities ⇒ advisory
   `EQ-02:responsibility-missing:<module>`; unregistered module ⇒ advisory
   `EQ-02:role-undeclared:<module>` + UNKNOWN edges (fail-closed).
4. Direction check: declared `allowed_dependencies` edges evaluated against
   the policy; illegal edge ⇒ blocking `ARCH-002:role-direction:<a>-><b>`;
   role absent from policy ⇒ `ARCH-002:role-not-in-policy` (UNKNOWN);
   unregistered endpoint ⇒ `ARCH-002:role-unknown` (UNKNOWN).
5. Cycle detection: DFS via reused `arch.detect_cycles` ⇒ blocking
   `ARCH-001:cycle:<path>`.
6. Public-interface governance: Mapper/Impl types exposed publicly ⇒
   advisory `ARCH-002:internal-type-exposed`; cfg public_services not covered
   by declared public_interfaces ⇒ advisory
   `ARCH-002:undeclared-public-exposure` (matching reuses arch-check helper).
7. Data ownership: reused `arch.build_table_owner` (ARCH-003); ownership map
   + conflicts reported in artifact; no reimplementation.
8. Drift: optional prior snapshot (default
   `.aegis/assessments/architecture/architecture-snapshot.yaml`, overridable
   via registry `snapshot`); role/dependency/module-set changes ⇒ advisory
   `ARCH-DRIFT:*`; explicit-but-missing or malformed snapshot ⇒ BLOCKED.
9. ADR linkage: registry/module `adr` tokens validated (`ADR-NNNN`),
   resolved against project then AEGIS governance/adr; missing ⇒ advisory
   `ADR-LINK:missing`; drift without any ADR reference ⇒ advisory
   `ADR-LINK:drift-without-adr`.

## Verification evidence (executed, real counts)

- Own suite: `python3 -m unittest tests.test_arch_role_check -v` →
  **Ran 46 tests — OK** (exit 0). Covers all 9 required scenarios plus
  fail-closed UNKNOWN, advisory paths, --json equality with artifact,
  cwd independence, finding schema, BLOCKED shapes, core helper units.
- Canonical: `cd .aegis && python3 -m unittest discover -s tests -t .` →
  **Ran 1260 tests in 123.447s — OK (skipped=6)** (exit 0), reproduced on
  two consecutive full runs.
- Frozen-set proof: `git diff --stat` empty; `git status` shows only
  untracked additions (mine + parallel sessions' work packages).
- Note: one earlier canonical run showed 5 failures in
  `tests/test_debt_check.py` / `tests/test_quality_check.py` — files owned
  by parallel sessions and being edited at that moment (mtimes 12:46–12:49).
  Attribution checks: suite excluding my module passed (1089 OK); my module
  paired with each failing module passed; subsequent full runs green. Not
  caused by WP-A; no frozen or foreign file was modified to "fix" them.

## Not implemented (with reasons)

- Engine/CLI registration of `arch_role` (scripts/aegis.py, core/engine/*,
  governance/registry.yaml are FROZEN). Registration block is reported for
  the parent to wire; checker is fully standalone per contract.
- Baseline/exception acceptance for role findings: the baseline mechanism
  belongs to frozen arch-check/gate-check; role findings are new ids and are
  reported without baseline suppression (observe-mode governance).
- Source-level import scanning: WP-A evaluates the DECLARED dependency graph
  (cfg.modules.allowed_dependencies); source-level enforcement stays with
  arch-check (ARCH-001/002/003 source scans) — no duplication.

## Development trace (per workflows/development-trace.md)

```yaml
task_id: aegis-v11-wpa-arch-role
agent: hermes-subagent (parent commits)
date: "2026-11-29"
risk_tier: MEDIUM
applied_rules:
  - EQ-02  # cohesion: role model isolated in core/architecture
  - EQ-04  # helpers named for real capabilities (no pass-through wrappers)
  - EQ-05  # no duplicated business rules: ARCH-001/002/003 helpers reused
  - EQ-06  # no deletions/moves/renames
  - EQ-08  # every input error classified: malformed->BLOCKED, uncertain->UNKNOWN
  - EQ-09  # 46 executed real-subprocess tests; canonical green
  - EQ-11  # no secrets; path handling project-relative in artifacts
  - EQ-15  # exceptions: none claimed
  - EQ-16  # debt: engine registration deferred (frozen files) — recorded above
  - ARCH-001  # reused detect_cycles
  - ARCH-002  # reused public-service matching; role-direction findings
  - ARCH-003  # reused build_table_owner
design_decisions:
  - roles in separate opt-in registry; frozen Module/schema untouched (ADR-0012)
  - whitelist role policy; unknown role => UNKNOWN fail-closed, never PASS
  - custom roles via registry role_policy override (project-root-relative)
  - drift vs optional snapshot; explicit-missing/malformed snapshot => BLOCKED
  - importlib reuse of hyphenated arch-check.py (no reimplementation)
changed_files:
  - .aegis/core/architecture/__init__.py (new)
  - .aegis/core/architecture/roles.py (new)
  - .aegis/scripts/arch-role-check.py (new)
  - .aegis/tests/test_arch_role_check.py (new)
  - .aegis/governance/role-policy.yaml (new)
  - .aegis/governance/registries/architecture.yaml (new)
  - .aegis/governance/adr/ADR-0012-module-role-model.md (new)
  - docs/aegis-v1.1-wpa-task-context.md (new)
  - docs/aegis-v1.1-wpa-report.md (new)
verification_evidence:
  own_suite: "python3 -m unittest tests.test_arch_role_check -v -> Ran 46 tests, OK, exit 0"
  canonical: "python3 -m unittest discover -s tests -t . -> Ran 1260 tests in 123.447s, OK (skipped=6), exit 0 (2 consecutive runs)"
  frozen_check: "git diff --stat empty; only untracked additions"
exceptions: []
final_status: DONE
```
