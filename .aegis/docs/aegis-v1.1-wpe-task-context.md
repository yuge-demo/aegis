# AEGIS v1.1 WP-E — Task Context & Development Trace

## Task Context (produced BEFORE implementation, per workflows/task-context.md)

```yaml
task_id: "aegis-v11-wpe-debt-lifecycle"
project: "aegis"
agent: "hermes"
task_type: "feature"
risk_tier: "medium"
risk_classification:
  impact: moderate          # new governance domain checker; advisory until wired
  likelihood: possible
  blast_radius: local       # additive only; frozen core/scripts/tests untouched
  reversibility: easy       # all new files; revert = delete
  hard_triggers: []         # no DDL/auth/destructive/public-contract change
technology_profile: "python-stdlib (checker tooling; no project stack profile applies)"
affected_modules:
  - "core/debt (NEW)"
  - "scripts/debt-check.py (NEW)"
applicable_rules:
  must:
    - "EQ-02 Responsibility and Cohesion — debt domain logic isolated in core/debt"
    - "EQ-05 Business Rules One Owner — reuse frozen core/finding identity (afid1), core.loader safe-YAML machinery; no reimplementation"
    - "EQ-08 Error and State Handling — malformed=BLOCKED, unverifiable=UNKNOWN, never silent PASS"
    - "EQ-09 Evidence-based Testing — real subprocess tests + canonical suite"
    - "EQ-11 Security — safe YAML only, path containment, no secrets, read-only git probes"
    - "EQ-14 Evidence-based Completion — PASS only with executed checks"
    - "EQ-15 Exceptions explicit and bounded — exception expiry + review condition enforced"
  should:
    - "EQ-07 Complexity Signal — keep modules/functions small"
    - "EQ-16 Technical debt lifecycle — the rule this checker operationalizes"
  n_a_with_reason:
    EQ-06: "no deletions/renames; purely additive (allow-list honored)"
    EQ-10: "no persisted schema change to frozen schema/; registry is a new opt-in file"
    ARCH-001/002/003: "no Java module graph involved"
required_gates:
  - "Gate 1: Design Authorization (this context; additive placement; no deletion)"
  - "Gate 2: Implementation Review (error-path classification; cohesion)"
  - "Gate 3: Quality Authorization (diff review; own tests + canonical executed)"
verification_requirements:
  - "python3 -m unittest tests.test_debt_check -v → all pass (real subprocess, tempfile fixtures)"
  - "canonical: cd .aegis && python3 -m unittest discover -s tests -t . → 862 baseline + new tests, 0 failures"
  - "covers: lifecycle transition, reintroduction, expired exception, overdue review, missing linkage fail-closed, absent=SKIPPED, malformed=BLOCKED, clean=PASS"
exceptions: []
notes: >
  FROZEN set honored: core/models|loader|validator|errors, schema/, core/engine/*,
  core/finding/*, all existing scripts/tests, registry.yaml, ADR-0001..0007,
  policies/, standards/, workflows/, untracked .aegis/.aegis/.
  Registration into frozen core/engine/registry.py is NOT performed (frozen);
  the CheckerSpec-shaped registration is reported to the parent instead.
```

## Design decisions (Gate 1)

1. **Opt-in registry** at `<project_root>/.aegis/governance/registries/debt.yaml`
   (or `--registry`). Absent → SKIPPED exit 0. Malformed → BLOCKED exit 4.
2. **Identity reuse**: debt findings get `finding_id` via frozen
   `core.finding.identity.build_logical_key` + `finding_id_from_logical_key`
   (checker_id="debt", rule_id EQ-15/EQ-16). Path normalization reuses
   `normalize_rel_path`. Safe YAML parsing reuses `core.loader._AegisSafeLoader`
   (duplicate-key rejection F-26 for free). Nothing reimplemented.
3. **Lifecycle graph**: open→{accepted,resolved}; accepted→{open,resolved};
   resolved→{reintroduced}; reintroduced→{open,resolved}. History chain must be
   contiguous, start at open, end at current status. resolved requires
   resolution evidence (current field AND history entries). reintroduced
   requires a resolved→reintroduced history proof.
4. **Reintroduction**: resolved debt with declared regex patterns is scanned
   against current files (scoped file → linked files → whole scan scope).
   A scoped file that disappeared (migration/deletion) falls back to the full
   scope, so refactoring cannot hide a reappearance. Match → blocking finding.
5. **History never vanishes**: every registry item (incl. resolved/closed) is
   emitted as an informational record in the artifact; the checker never
   rewrites the registry (read-only).
6. **Exceptions**: expiry + review_condition mandatory; active+expired →
   blocking finding; closed exceptions preserved as records.
7. **Linkage fail-closed**: files/tests must exist (resolved items tolerate
   deletion-as-fix); ADR ids must resolve in project or framework ADR dirs;
   finding ids must be well-formed afid1; commits verified via read-only
   `git cat-file` when a repo exists, otherwise UNKNOWN (never PASS).
8. **Exit mapping (task contract)**: 0=COMPLETED/COMPLETED_WITH_FINDINGS/SKIPPED,
   2=blocking findings, 3=UNKNOWN, 4=BLOCKED. Artifact always written when the
   project root is trusted: `.aegis/assessments/debt/debt-scan.json`.

## Development Trace (verified)

- trace_id: 2026-11-29-aegis-v11-wpe-debt-lifecycle-hermes
- task_id: aegis-v11-wpe-debt-lifecycle
- agent: hermes
- risk_tier: medium
- final_status: COMPLETE (all gates evidenced below; no commit — parent commits)
- applied_rules:
  - EQ-02: debt domain split into 4 cohesive single-owner modules (registry/
    lifecycle/linkage/reintroduction); script is orchestration only.
  - EQ-05: frozen reuse — core.loader._AegisSafeLoader (safe YAML + F-26
    duplicate-key rejection), core.finding.identity.normalize_rel_path,
    _ID_PREFIX, build_logical_key + finding_id_from_logical_key (afid1 ids for
    every emitted finding). No identity reimplementation.
  - EQ-08: error paths classified — malformed registry/config => BLOCKED(4);
    integrity violations => blocking(2); unverifiable commit links =>
    UNKNOWN(3); overdue review => review-severity finding, exit 0. Nothing
    silently ignored; partial registries never scanned.
  - EQ-09/EQ-14: real subprocess tests on tempfile fixtures; canonical suite
    executed; PASS claims backed by runs below.
  - EQ-11: safe loader only, --registry containment inside project root,
    read-only git cat-file probe, no secrets, no network.
  - EQ-15/EQ-16: the rules this checker operationalizes (expiry, review
    condition, resolution evidence, revisit enforcement).
- n_a_with_reason:
  - EQ-06: purely additive; no file deleted/moved/renamed.
  - EQ-10: frozen schema/ untouched; registry is a new opt-in project file.
- design_decisions:
  - Opt-in registry; absent => SKIPPED exit 0 (checker family contract).
  - Ids globally unique across debts AND exceptions (one namespace for
    linkage refs and identity anchors) — enforced after test exposed the gap.
  - Reintroduction is pattern-based, not existence-based; missing scoped file
    falls back to full scan scope so migration/refactor cannot hide a
    reappearance (tested).
  - Checker is READ-ONLY on the registry; every item (incl. resolved/closed)
    emitted as an informational record => history never vanishes from scans.
  - Overdue review is advisory (exit 0): EQ-16 mandates re-evaluation, not
    automatic delivery blocking.
  - Registration into frozen core/engine/registry.py NOT performed; the
    CheckerSpec-shaped registration is reported to the parent integrator.
- changed_files (all NEW, additive allow-list honored):
  - core/debt/__init__.py (+45)
  - core/debt/registry.py (+390)
  - core/debt/lifecycle.py (+132)
  - core/debt/linkage.py (+151)
  - core/debt/reintroduction.py (+137)
  - scripts/debt-check.py (+352)
  - tests/test_debt_check.py (+729, 60 tests)
  - governance/registries/debt.yaml (+101, example)
  - governance/adr/ADR-0008-debt-lifecycle.md (+151)
  - docs/aegis-v1.1-wpe-task-context.md (this file)
- verification_evidence (executed via terminal, project python3 3.10.5):
  - own: `python3 -m unittest tests.test_debt_check -v` → Ran 60 tests, OK
    (0 failures; covers lifecycle transitions, reintroduction incl. migration
    fallback, expired exception, overdue review, missing linkage fail-closed,
    absent=SKIPPED, malformed=BLOCKED, clean=PASS, afid1 identity reuse,
    artifact/CLI contract, example registry clean).
  - canonical: `python3 -m unittest discover -s tests -t .` → Ran 1135 tests,
    OK (skipped=6). Baseline before WP-E was 862; the additional 213 beyond
    this package's 60 were added by concurrent work packages
    (test_quality/arch_role/business/exception/install) during the same
    window — verified by file mtimes; no regression attributable to WP-E.
  - smoke: real subprocess scan of a fixture project with a resolved debt
    whose pattern reappeared → exit 2, DEBT_REINTRODUCTION_DETECTED at
    src/App.java:1, artifact written, afid1 ids emitted.
- exceptions: none registered.
- deferred (tracked in ADR-0008 §Deferred + example DEBT-0001/EXC-0001):
  finding-existence reconciliation (P2-E.2/E.3), engine wiring (frozen
  registry), auto-recording of reintroductions (kept an owner action).