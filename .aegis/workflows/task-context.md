# AEGIS Development Task Context

Version: 0.2.0-draft | Phase 1: Universal Agent Governance Entry

## Purpose

Every development task begins with a Task Context. This is NOT a design document — it is the agent's statement of which rules apply, what risk tier the task falls into, and what verification will look like.

The Task Context is produced AFTER loading `.aegis/governance/registry.yaml` and classifying the task, but BEFORE writing implementation code.

## When to Produce

| Trigger | Risk | Required? | Form |
|---------|------|-----------|------|
| Typo / formatting / isolated style / doc-only | LOW | Optional — may skip | None or one-line note |
| Single-file feature / local refactor | LOW | Lightweight — inline | Short paragraph in chat |
| Multi-file change / new feature / API change | MEDIUM | Required | Full task context below |
| Cross-module / DDL / auth / data integrity | HIGH | Required | Full task context + ADR if material |
| Destructive / production / security | CRITICAL | Required + user auth | Full task context + authorization |

## Task Context Schema

```yaml
task_id: "unique-short-slug"          # e.g. "s02-contract-name-snap"
project: "zichan-0324"               # project slug
agent: "hermes"                       # hermes | codex | other
task_type: "feature"                  # feature | bugfix | refactor | investigation
risk_tier: "medium"                   # low | medium | high | critical
risk_classification:                  # per risk-tiering.yaml dimensions
  impact: moderate
  likelihood: possible
  blast_radius: local
  reversibility: easy
  hard_triggers: []                   # any matching hard_trigger values
technology_profile: "java-spring"     # from governance/profiles/
affected_modules:                     # module names from module-map.md
  - "purchase"
  - "contract"
applicable_rules:                     # auto-selected from registry by lifecycle stage
  must:                               # MUST-level rules for this task
    - "EQ-02 Responsibility and Cohesion"
    - "EQ-05 Business Rules One Owner"
  should:                             # SHOULD-level rules
    - "EQ-07 Complexity Signal"
  arch:                               # ARCH rules if cross-module
    - "ARCH-002 Cross-Module Public Interface Only"
  n_a_with_reason:                    # rules checked and found N/A
    "EQ-06": "no file deletions in scope"
    "ARCH-003": "no cross-module writes in scope"
required_gates:                       # from development-quality-gate.md
  - "Gate 1: Design Authorization"
  - "Gate 2: Implementation Review"
  - "Gate 3: Quality Authorization"
verification_requirements:
  - "Purchase module 96 tests must remain 0 failures"
  - "npm run test must pass"
  - "DDL idempotency script must be verified"
exceptions: []                        # pre-registered exceptions (EQ-15)
notes: ""                             # any context the agent needs
```

## Rule Selection Algorithm

Agents MUST NOT load all 35 rule definitions. Instead:

1. **Load registry.yaml** to get the rule index (rule_id, severity, lifecycle_stages, enforcement).
2. **Classify the task's lifecycle stage** (intake, discovery, design, implementation, verification, review).
3. **Filter rules** by lifecycle_stages containing the current stage.
4. **Promote MUST rules** with severity=critical or severity=high to applicable_rules.must.
5. **Include SHOULD rules** in applicable_rules.should.
6. **Mark N/A rules** explicitly with reason (do not silently skip).
7. **Load definition_ref only for applicable MUST rules** when the rule's evidence_requirement demands it.

## Example: Scenario 02 (contractName snapshot)

```yaml
task_id: "s02-contract-name-snap"
project: "zichan-0324"
agent: "hermes"
task_type: "feature"
risk_tier: "medium"
risk_classification:
  impact: low
  likelihood: unlikely
  blast_radius: local
  reversibility: easy
  hard_triggers: []  # nullable ADD COLUMN does not trigger data_integrity
technology_profile: "java-spring"
affected_modules: ["purchase"]
applicable_rules:
  must:
    - "EQ-01 Requirement Clarity"
    - "EQ-02 Responsibility and Cohesion"
    - "EQ-05 Business Rules One Owner"
    - "EQ-08 Error Handling"
    - "EQ-10 Compatibility"
  should:
    - "EQ-07 Complexity Signal"
    - "EQ-12 Maintainability"
  arch: []  # no cross-module dependency → ARCH-001/002/003 all N/A
  n_a_with_reason:
    "EQ-03": "no new cross-module dependency"
    "EQ-04": "no new abstraction"
    "EQ-06": "no file deletions"
    "EQ-11": "no security-sensitive change"
    "EQ-13": "not a refactor"
    "ARCH-001": "no new module dependency"
required_gates: ["Gate 1", "Gate 2", "Gate 3"]
verification_requirements:
  - "Purchase module 96 tests 0 failures 0 errors"
  - "npm run test pass"
  - "DDL 4-state verification"
exceptions: []
```

## Hermes/Codex Consistency

Both agents use the SAME:
- **registry.yaml** — identical rule index
- **risk-tiering.yaml** — identical classification dimensions
- **lifecycle-model.md** — identical stage → rule mapping
- **technology profiles** — identical ecosystem rules
- **Task Context schema** — identical format

Differences that are ACCEPTABLE:
- Different natural language in design proposals (same architecture conclusions)
- Different ordering of verification steps (same test coverage)
- Different code style within project conventions (same semantics)

Differences that indicate a GOVERNANCE GAP:
- Different risk tier for the same task → risk classification needs clarification
- Different applicable rules → rule selection algorithm needs tightening
- Different gate requirements → lifecycle model needs stage-boundary precision