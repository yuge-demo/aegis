# AEGIS v1.1 WP-G — Task Context: AI and Human Development-Behavior Governance

```yaml
task_id: "aegis-v11-wpg-behavior-exceptions"
project: "aegis"
agent: "hermes-subagent"
task_type: "feature"
risk_tier: "medium"
risk_classification:
  impact: moderate          # new opt-in governance checker + protocol doc
  likelihood: possible
  blast_radius: local       # additive only; frozen contracts untouched
  reversibility: easy       # new files only; delete to revert
  hard_triggers: []         # no prod-data/auth/contract-breaking change
technology_profile: "python-tooling (AEGIS Core; no stack profile applies)"
affected_modules:
  - ".aegis/scripts (new exception-check.py)"
  - ".aegis/governance (new registries/exceptions.yaml example, behavior-protocol.md, ADR-0010)"
  - ".aegis/tests (new test_exception_check.py)"
applicable_rules:
  must:
    - "EQ-01 Requirement clarity (task contract fixes CLI/exit/artifact semantics)"
    - "EQ-02 Responsibility and cohesion (one checker owns exception lifecycle validation)"
    - "EQ-05 Business rules one owner (REUSE core/engine/risk.py + approval.py; reuse core.loader safe-YAML pre-passes)"
    - "EQ-08 Error classification (BLOCKED/UNKNOWN/FAILED paths all fail-closed, logged in artifact reasons/errors)"
    - "EQ-09 Verification evidence (real subprocess tests + canonical suite)"
    - "EQ-11 Security (SafeLoader only, no eval/exec, no command execution from registry data)"
    - "EQ-14 Evidence policy (absent registry = SKIPPED, never PASS; zero evidence never PASS)"
    - "EQ-15/16 Exception and debt registration (this package IS the exception lifecycle tooling)"
  should:
    - "EQ-07 Complexity signal (keep checker < 800 LOC; single responsibility)"
  arch: []
  n_a_with_reason:
    "EQ-06": "no deletions; additive-only work package"
    "EQ-10": "no persisted schema change; new artifact schema is additive"
    "ARCH-002/003": "no cross-module business dependency; checker imports Core engine only"
required_gates:
  - "Gate 1: Design Authorization (this context; frozen-contract review)"
  - "Gate 2: Implementation Review (error-path classification, reuse check)"
  - "Gate 3: Quality Authorization (own tests + canonical regression + diff review)"
verification_requirements:
  - "python3 -m unittest tests.test_exception_check -v -> all pass (real subprocess, real artifacts)"
  - "canonical: cd .aegis && python3 -m unittest discover -s tests -t . -> no new failures vs 862 OK (skipped=6) baseline"
  - "CLI smoke: absent registry SKIPPED/0; malformed BLOCKED/4; AI-approved HIGH blocking/2; valid COMPLETED/0"
exceptions: []
notes: >
  Frozen set (models/loader/validator/errors/schema/engine/gate-check/aegis/
  {arch,asset,baseline,health,mapper}-check/existing tests/registry.yaml/
  ADR-0001..0009/risk-tiering.yaml/standards/workflows) is read-only.
  Registration descriptor for parent: checker_id=behavior, required=false,
  requires_technology=null, scan_checker=false,
  artifact=.aegis/assessments/behavior/exception-scan.json.
```

## Design decisions (Gate 1)

1. **Reuse, do not duplicate** — risk grading delegates to `core.engine.risk.assess_risk`
   (proposal is a floor; hard triggers force up; uncertainty bumps to >= HIGH); approval
   delegates to `core.engine.approval.validate_approval` (AI cannot approve HIGH/CRITICAL;
   AI self-approval forbidden). The checker adds only registry-lifecycle validation
   (8-field completeness, expiry dates, structure) around those engines.
2. **Opt-in registry** at `<project_root>/.aegis/governance/registries/exceptions.yaml`
   (or `--registry`). Absent -> SKIPPED exit 0 (never PASS). Malformed -> BLOCKED exit 4.
3. **Severity split per task contract**: missing field / expired date = WARNING finding
   (exit 0, COMPLETED_WITH_FINDINGS -> engine REVIEW); AI self-approval of HIGH/CRITICAL,
   unverifiable risk claims = BLOCKING finding (exit 2, FAILED -> engine FAIL).
   Structural corruption = BLOCKED exit 4 (evaluation not performed).
4. **Fail-closed risk claims**: invalid risk tier, unknown hard-trigger key, invalid
   uncertainty flag, unparseable expiry date, missing/invalid approver principal on
   HIGH/CRITICAL are BLOCKING — an unverifiable claim cannot authorize an exception.
   Missing `risk` defaults the effective tier to HIGH for approval gating.
5. **Safe YAML reuse**: `core.loader._check_recursive_aliases` / `_check_duplicate_keys`
   pre-passes + `yaml.safe_load`, same pattern as `core/baseline/io.py` (EQ-05).
6. No `core/behavior/` helpers needed — the checker is self-contained (~450 LOC) and the
   engine already owns risk/approval; a helper layer would be a pass-through wrapper (EQ-04).
7. No `checker_settings.behavior` knob: schema is frozen (`unknown_fields_policy: reject`),
   so adoption is expressed purely by registry presence + `required:false` registration.
