# AEGIS Development Trace

Version: 0.2.0-draft | Phase 1: Structured Evidence Recording

## Purpose

Every non-trivial development task produces a Development Trace. This is the execution evidence that proves AEGIS rules were applied, not just read. The trace is produced AFTER implementation and verification, as part of the Development Completion step.

## Schema

```yaml
trace_id: "YYYY-MM-DD-task_id-agent"    # unique per completed task
task_id: "s02-contract-name-snap"        # from Task Context
agent: "hermes"                          # executing agent
risk_tier: "medium"                      # confirmed risk tier
applied_rules:                           # rules that actually constrained design/implementation
  - rule_id: "EQ-02"
    effect: "prevented coupling of 'edit remark' and 'refresh contract name'"
  - rule_id: "EQ-10"
    effect: "forced idempotent DDL with type guard + SIGNAL"
  - rule_id: "EQ-14"
    effect: "Gate 3 diff review caught snap semantic deviation"
checked_passed:                          # rules that were checked and passed without needing changes
  - "EQ-01 requirement clarity"
  - "EQ-05 business rule ownership"
  - "ARCH-001 no circular dependencies"
n_a_with_reason:
  "EQ-06": "no file deletions"
  "EQ-11": "no security-sensitive change"
design_decisions:
  - "contractName uses snapshot semantics consistent with existing contractNo"
  - "No cross-module runtime query — inherit from PO via ContractLink"
  - "Historical NULL: lazy backfill on first edit, no bulk UPDATE"
changed_files:                           # task-scoped diff
  - "PurchaseContractLinkResolver.java (+12/-4)"
  - "StArrivalAcceptHead.java (+14)"
  - "StArrivalAcceptHeadMapper.xml (+8/-1)"
  - "StArrivalAcceptHeadServiceImpl.java (+18/-1)"
  - "StArrivalAcceptHead/index.vue (+4)"
  - "contract_arrival_contract_name_20261118.sql (NEW)"
verification_evidence:
  - check: "purchase module tests"
    command: "mvn test -pl ruoyi-system -Dtest='**/purchase/**'"
    result: "96 tests, 0 failures, 0 errors, BUILD SUCCESS"
  - check: "frontend build"
    command: "npm run test"
    result: "EXIT 0, 2926 modules"
  - check: "DDL 4-state matrix"
    result: "CREATE/SKIP/SIGNAL 45000/SKIP all verified in isolated DB"
  - check: "API field presence"
    result: "contractName key present in all 5 response rows via curl"
exceptions: []                           # EQ-15 registered exceptions
issues:                                  # open issues not blocking completion
  - "browser verification blocked — dev DB has no contract-linked test data"
final_status: "PASS"                     # PASS | FAIL | PARTIAL
```

## Lightweight Trace (LOW risk)

For LOW-risk tasks, the trace may be a single line in the conversation thread:

```
[s01-pending-checkbox] LOW | Agent: hermes | File: pendingPayment/index.vue (+1) |
Rules: EQ-05 (reused canSettle) | Test: npm run test EXIT 0 | PASS
```

## Trace Storage

Traces are stored in `.aegis/traces/` as individual YAML files named `{trace_id}.yaml`. Each session's traces are written at development completion. A CI step (Phase 4+ in roadmap) will validate trace format and flag missing traces for MEDIUM+ tasks.

For now (Phase 1 pilot), traces are written by the agent during the Development Completion step. No automated validation exists yet — that is the `enforcement: [evidence-recording]` gap noted in the Phase 1 report.

## Example: Scenario 01 Trace (LOW)

```yaml
trace_id: "20261119-s01-pending-checkbox-hermes"
task_id: "s01-pending-checkbox"
agent: "hermes"
risk_tier: "low"
applied_rules:
  - rule_id: "EQ-05"
    effect: "reused existing canSettle() method"
changed_files:
  - "pendingPayment/index.vue (+1)"
verification_evidence:
  - check: "frontend build"
    result: "npm run test EXIT 0"
final_status: "PASS"
```

## Example: Scenario 03 Trace (INVESTIGATION-ONLY)

```yaml
trace_id: "20261119-s03-online-purchase-investigation-hermes"
task_id: "s03-online-purchase"
agent: "hermes"
risk_tier: "high"  # initially classified high, investigation revealed ALL_DELIVERED
applied_rules:
  - rule_id: "UER-01"
    effect: "full system investigation found T-A and T-B already implemented"
  - rule_id: "UER-03"
    effect: "identified zero-code-change as smallest complete answer"
design_decisions:
  - "T-A: ONLINE_YSHGHRQ_AFTER_7D reminder rule already seeded — no action needed"
  - "T-B: ContractArrivalProgress + ArrivalProgressDialog already built — no action needed"
  - "D-2: resolveRequiredExecutionStages fallback already correct for ONLINE"
changed_files: []
verification_evidence:
  - check: "reminder rule existence"
    result: "SELECT ... WHERE rule_code='ONLINE_YSHGHRQ_AFTER_7D' returns 1 row"
  - check: "arrival progress service"
    result: "ContractExecutionReportServiceImpl.getArrivalProgress() confirmed at :182"
  - check: "frontend dialog"
    result: "ArrivalProgressDialog.vue confirmed at 329 lines"
final_status: "PASS (ALL_DELIVERED, zero code changes)"
issues:
  - "N=7 day parameter pending financial department confirmation"
  - "SMS notify_channel pending business authorization"
```