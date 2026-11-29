# AEGIS v1.1 WP-I — Install / Upgrade / Engineering-Delivery — Task Context

Produced BEFORE implementation per `.aegis/workflows/task-context.md`.

```yaml
task_id: "aegis-v11-wpi-install"
project: "aegis"
agent: "hermes"
task_type: "feature"
risk_tier: "medium"
risk_classification:
  impact: moderate        # new adoption tooling writes into OTHER projects' trees
  likelihood: possible    # overwrite/migration bugs are the classic failure mode
  blast_radius: local     # additive files only; frozen core/schema/tests untouched
  reversibility: easy     # delete new files; upgrade has backup + rollback
  hard_triggers: []       # no auth/DDL/public-contract-break/cross-module change
technology_profile: "python"   # core is Python 3.10 + PyYAML (no stack profile dir)
affected_modules:
  - "core/install (NEW leaf package)"
  - "scripts/aegis-install.py (NEW entry)"
  - "templates/ (NEW)"
applicable_rules:
  must:
    - "EQ-01 Requirement Clarity"        # WP-I card sub-items 1-6 are acceptance
    - "EQ-02 Responsibility and Cohesion" # scaffold/doctor/lock/upgrade split
    - "EQ-05 Business Rules One Owner"   # config validation REUSES core.loader/validator
    - "EQ-06 Deletion Governance"        # no deletions; rollback restores, never erases user data
    - "EQ-08 Error Handling"             # fail-closed upgrade; every error path classified
    - "EQ-09 Test Evidence"              # real subprocess tests, canonical suite green
    - "EQ-10 Compatibility"              # schema_version stays 1; migrations additive-only
    - "EQ-11 Security"                   # safe_load only; no secrets in templates; no config exec
    - "EQ-14 Diff Review"                # Gate 3 task-scoped diff vs ONLY-ADD list
  should:
    - "EQ-04 Abstractions Name Real Capabilities"
    - "EQ-07 Complexity Signal"
    - "EQ-12 Maintainability"
    - "EQ-15/16 Exceptions and Debt Registration"
  arch: []   # ARCH-001/002/003 N/A: no existing module boundary touched
  n_a_with_reason:
    "EQ-03": "no new cross-module dependency into existing core; core/install is a leaf consumed only by the new script"
    "EQ-13": "new feature, not a refactor"
    "ARCH-001/002/003": "additive leaf package + standalone entry; dependency graph of frozen modules unchanged"
required_gates: ["Gate 1", "Gate 2", "Gate 3"]
verification_requirements:
  - "python3 -m unittest tests.test_install -v (real temp targets, real subprocess) all pass"
  - "canonical: cd .aegis && python3 -m unittest discover -s tests -t . — full suite OK, no regression"
  - "init protects pre-existing AGENTS.md/config/hooks/CI byte-for-byte (asserted)"
  - "upgrade dry-run writes nothing; --apply backs up then migrates; injected failure rolls back (asserted bytes)"
exceptions: []
notes: >
  ONLY-ADD deliverables per work package; frozen files (core/models|loader|validator|errors,
  schema/, core/engine/*, existing scripts/tests, registry, ADR-0001..0010, policies/,
  standards/, workflows/, untracked .aegis/.aegis/) are not modified. AEGIS_VERSION reuses
  core/baseline/model.py (single authority). Governance records (this task context + final
  development trace) follow the B3/B4 precedent in docs/ and .aegis/traces/.
```

## Design authorization (Gate 1)

- Placement: `core/install/` leaf package (scaffold, doctor, lock, upgrade) + thin CLI
  `scripts/aegis-install.py`, mirroring the `core/engine` + `scripts/aegis.py` adapter pattern.
- No engine registration: install is an adoption entry, not a scheduled checker.
- Config validation is delegated to `core.loader.load_config` (no reimplementation).
- User-asset protection: every install write is skip-if-exists with a report; every upgrade
  write is preceded by a sha256-manifested backup and followed by validation; any failure
  restores the backup (rollback). Dry-run is the default for upgrade.
- Migrations are additive-only within schema_version 1 (materialize schema-defined defaults:
  `project.root`, `governance.mode`); existing values are never changed or removed.