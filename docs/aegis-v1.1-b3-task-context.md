# B3 Task Context — Asset Checker Scope, Reference Resolution & Coverage Integrity

```yaml
task_id: "aegis-v11-b3-asset-integrity"
project: "aegis"
agent: "hermes"
task_type: "bugfix"
risk_tier: "medium"
risk_classification:
  impact: moderate
  likelihood: possible
  blast_radius: module          # asset-check.py + additive schema; consumers unchanged
  reversibility: easy           # git revert; additive optional fields default []
  hard_triggers: []             # additive backward-compatible schema; no auth/data/public-contract break
technology_profile: "python"    # AEGIS Core is Python (stdlib + PyYAML)
affected_modules:
  - "scripts/asset-check.py"
  - "schema/aegis-project.schema.yaml"
applicable_rules:
  must:
    - "EQ-01 Requirement Clarity"        # B3 card is the explicit acceptance source
    - "EQ-02 Responsibility and Cohesion"
    - "EQ-05 Business Rules One Owner"   # coverage truth owned by asset-check; freshness guard untouched
    - "EQ-08 Error Handling"             # UNKNOWN never disguised as PASS/MISSING
    - "EQ-09 Test Evidence"              # reproduce before fix; fixtures A-N; canonical green
    - "EQ-10 Compatibility"              # additive schema; frozen gate/baseline/lifecycle contracts
    - "EQ-11 Security"                   # path-boundary exclusion; no symlink/escape regression
  should:
    - "EQ-07 Complexity Signal"
    - "EQ-12 Maintainability"
  arch: []                               # no cross-module dependency change
  n_a_with_reason:
    "EQ-03": "no new cross-module dependency"
    "EQ-04": "no new abstraction beyond a literal classifier helper"
    "EQ-06": "no file deletions"
    "ARCH-001/002/003": "no module boundary change"
required_gates: ["Gate 1", "Gate 2", "Gate 3"]
verification_requirements:
  - "Reproduce real defects before fix (output backup scanned; .sql/FQCN false MISSING; library coverage False)"
  - "All existing asset tests preserved; canonical python3 -m unittest discover -s tests -t . green"
  - "Fixtures A-N added (real large-file fixture for performance, not mock)"
  - "Ad-hoc OS-temp hermes-verify- real asset-check.py subprocess, cleaned"
  - "Real A/B read-only scan budget-server/zichan marked DERIVED-B3 if available"
  - "afid1 / Finding Lifecycle / gate-check.py / Mapper / Architecture / Health unchanged"
exceptions: []
notes: >
  Schema extension recorded by ADR-0002 (additive, schema_version stays 1).
  exclude_paths/asset_roots live under governance.checker_settings.asset and flow
  through generic loader/validator; no model/loader/validator code change.
  Coverage: kind=library + no test_roots => NOT_APPLICABLE (explicit capability);
  non-library + no test_roots => UNKNOWN (never assumed complete); declared-but-missing
  test_root => INCOMPLETE (preserves test_12 non-PASS guard). Top-level coverage_complete
  mirrors summary for freshness consistency; the lifecycle safety guard is NOT relaxed.
```

## Design decisions (Gate 1)

- B3-A: default generated/backup/release exclusion by exact path-boundary name
  match; explicit `asset_roots`/declared module roots override default exclusion;
  `exclude_paths` always applies; exclusions + scan stats recorded.
- B3-B: literal classifier separates extension constants, Java FQCNs, resource
  paths and uncertain literals; case-sensitive extension gate; uncertain => UNKNOWN
  (retained, never fabricated MISSING); real missing paths still Finding.
- B3-C: per-module COMPLETE/INCOMPLETE/NOT_APPLICABLE/UNKNOWN; NOT_APPLICABLE does
  not block; global coverage_complete excludes only INCOMPLETE/UNKNOWN.
- B3-D: scan_stats with real large-file fixture proving backup SQL is not read.