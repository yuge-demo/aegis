# AEGIS Unified Human/AI Development-Behavior Protocol

Version: 1.1.0-wpg | Status: active | Batch: WP-G (AI and Human Development-Behavior Governance)

This protocol governs the development behavior of **any executing principal —
human or AI agent** — working in an AEGIS-governed project. AEGIS supplies the
engineering rules and evidence requirements; the Agent Runtime (Hermes, Codex,
or a human's tooling) supplies tools, permissions and approvals. The protocol
is unified: the same stages, the same risk tiers, the same evidence rules apply
to humans and AI. Where a rule is AI-specific it is marked explicitly.

Implementation anchors (this document describes what the engine actually does):

| Concern | Authority (reused, never reimplemented) |
|---|---|
| Risk grading | `core/engine/risk.py::assess_risk` + `policies/risk-tiering.yaml` |
| Approval validation | `core/engine/approval.py::validate_approval` |
| Gate classification | `scripts/gate-check.py::classify_gate` (single authority) |
| Scheduling / fail-closed execution | `core/engine/scheduler.py` |
| Exception lifecycle validation | `scripts/exception-check.py` (registry: `.aegis/governance/registries/exceptions.yaml`) |

---

## 1. Risk tiers and autonomy

Risk is classified per `policies/risk-tiering.yaml` using impact, likelihood,
blast radius, reversibility and hard triggers. The **highest applicable tier
wins**; hard triggers force a minimum tier regardless of how small the change
looks.

| Tier | Autonomy | Human approval | Verification | Record |
|---|---|---|---|---|
| **LOW** | Autonomous. Proceed when requirements are clear and the change is reversible. | Not required. | Focused verification of the touched behavior; diff review. | One-line development trace. |
| **MEDIUM** | Autonomous **plus enhanced verification and record**. | Not required. | Relevant tests, impact analysis, compatibility review where applicable, post-change documentation review. | Task Context before code; concise plan; full development trace. |
| **HIGH** | Preparation autonomous; **human approval before key operations** (irreversible or external side effects, authorization boundaries, material decisions). | Required before key operations; complete approval record; AI can never supply it. | Structured plan, architecture + security/data-impact review, alternatives and reversibility, targeted regression + negative tests, residual-risk report. | Task Context, ADR for material decisions, trace, approval record. |
| **CRITICAL** | Preparation only. **Explicit human approval before execution** of production-data changes, sensitive-permission changes, or irreversible actions. | Explicit, recorded, human; checkpoints may require re-approval. | Structured plan with checkpoints, threat/data-integrity review, recovery/compensation plan, independent verification, post-action evidence and audit. | Everything for HIGH plus authorization evidence and post-action audit. |

Hard triggers (from `policies/risk-tiering.yaml`):

* **CRITICAL floor:** `destructive_production_data_change`,
  `irreversible_production_action`, `disabling_security_control`,
  `broad_live_privilege_change`, `irreversible_external_side_effect`.
* **HIGH floor:** `authentication_or_authorization_semantics`,
  `data_integrity_or_transaction_invariant`, `public_contract_breaking_change`,
  `cross_module_boundary_change`, `major_runtime_or_dependency_upgrade`,
  `sensitive_data_processing_change`.

### 1.1 Non-negotiable rules

1. **No risk downgrade by the executing agent.** The agent may *propose* a
   tier, but `assess_risk` treats the proposal as a floor: any applicable hard
   trigger forces the effective tier up, and uncertainty raises the effective
   tier to at least HIGH. Re-labeling a task LOW to skip verification or
   approval is a protocol violation, not a classification.
2. **No bypass via config, hooks or gates.** Editing project configuration,
   git hooks, gate thresholds, checker registration, the risk policy, or any
   frozen governance artifact in order to make a failing check pass is itself
   a governed change. Disabling a security control is the CRITICAL hard
   trigger `disabling_security_control` and requires explicit human approval;
   it may never be done autonomously to unblock delivery. A check that is
   BLOCKED, UNKNOWN, skipped-for-failure, or that scanned zero files is
   **never** reported as PASS.
3. **AI may not approve its own HIGH/CRITICAL work.** `validate_approval`
   rejects an AI approver principal for HIGH/CRITICAL
   (`AI_CANNOT_APPROVE_HIGH_RISK`) and rejects approver == applicant when the
   acting principal is AI (`AI_SELF_APPROVAL_FORBIDDEN`). A bare
   `approved: true` is never sufficient: the record must carry applicant,
   owner, scope, reason, risk, compensation, approver and review_condition.
   For human principals the same independence is the expected norm: the
   approver should not be the applicant.
4. **Exceptions are registered, time-boxed and reviewed.** An unregistered
   deviation from a MUST rule is a violation, not an exception. Expired
   exceptions must not be relied upon (see §4).
5. **Evidence or it did not happen.** PASS claims require executed, successful
   checks (EQ-09/EQ-14). SKIP, BLOCKED and UNKNOWN are not PASS.

---

## 2. The ten stages

### Stage 1 — Requirements
* Clarify acceptance criteria before implementation; resolve ambiguity with
  the requester when it changes what must be built.
* Classify risk using `risk-tiering.yaml`; list applicable hard triggers.
* LOW/MEDIUM: proceed autonomously once clear. HIGH/CRITICAL: identify the
  operations that will need human approval **now**, not at execution time.
* Evidence: Task Context (mandatory MEDIUM+, recommended LOW).

### Stage 2 — Planning
* LOW: lightweight/inline plan. MEDIUM: concise written plan.
* HIGH: structured plan with alternatives, reversibility and approval points.
* CRITICAL: structured plan with execution checkpoints and a
  recovery/compensation plan.
* Follow planning governance: do not expand scope because adjacent work is
  interesting; record it as backlog. Stop when acceptance criteria are met.

### Stage 3 — Architecture
* Inspect module-map, dependency-map and relevant ADRs before material
  boundary changes.
* LOW: N/A unless a boundary is touched. MEDIUM: impact analysis when
  boundaries are touched. HIGH: architecture review; ADR for material
  decisions. CRITICAL: additionally threat and data-integrity review.
* `cross_module_boundary_change` forces at least HIGH — a "small"
  cross-module edit is never LOW.

### Stage 4 — Coding
* All tiers may write code autonomously; follow `.aegis/standards/`, the
  selected technology profile and architecture rules.
* HIGH/CRITICAL: preparation (code, tests, fixtures) proceeds autonomously,
  but pause before irreversible or external operations until the required
  human approval is recorded.
* Never edit frozen governance artifacts to make an implementation pass.
  In-progress review triggers (EQ-07 size thresholds, new cross-module
  dependencies, new abstractions, error-path changes) apply at every tier.

### Stage 5 — Change-check
* Run the applicable checkers through the gate; review the task-scoped diff.
* LOW: focused checks + diff review. MEDIUM: enhanced verification and
  post-change documentation review. HIGH: full applicable gate plus
  security/data-impact review. CRITICAL: independent verification of the
  change-check results.
* Gate outcomes are fail-closed: BLOCKED dominates aggregation; a required
  checker that cannot run is BLOCKED, never PASS. Respond to findings by
  fixing the change or registering a proper exception (§4) — never by
  weakening the check.

### Stage 6 — Testing
* LOW: focused tests of the touched behavior. MEDIUM: relevant regression
  plus negative paths. HIGH: targeted regression, negative and security
  tests, residual-risk statement. CRITICAL: independent verification and
  post-action evidence.
* Report real counts from executed runs. A suite that was not run is not
  evidence; a failed run is never described as passing.

### Stage 7 — Git commit
* Review the task-scoped diff, added/deleted files, manifests and migrations
  before committing; keep commits scoped to the task.
* LOW/MEDIUM: commit autonomously per project convention. HIGH: commit after
  the key operations are approved. CRITICAL: explicit human approval for the
  committing/release step where it is irreversible or external.
* Never commit secrets; never rewrite governance history (traces, baselines,
  findings) to hide a result.

### Stage 8 — Exception request
* Any deviation from a MUST rule requires a registered exception **before**
  the deviation is relied upon.
* The exception record carries all 8 lifecycle fields: `applicant`, `owner`,
  `scope`, `reason`, `risk`, `compensation`, `approval_record`,
  `review_condition`. Optional: `expires_at`, `review_date`, `hard_triggers`,
  `uncertain`.
* The declared `risk` is a floor: `hard_triggers` force the effective tier up
  via `assess_risk`; `uncertain: true` raises it to at least HIGH. The
  executing agent cannot downgrade an exception's risk to dodge approval.
* HIGH/CRITICAL exceptions require a complete **human** approval record
  (`validate_approval`); AI approval or AI self-approval is blocking.
* LOW/MEDIUM exceptions are autonomous but still fully registered — the
  record is the accountability trail, not a formality.
* See §4 for the lifecycle and the checker contract.

### Stage 9 — Delivery
* Gate 3 (Quality Authorization): diff review, executed test evidence,
  security scan, debt/exception registration, development trace.
* HIGH/CRITICAL: residual-risk report and human sign-off before delivery;
  CRITICAL additionally requires post-action evidence for irreversible steps.
* Report honest status: what changed, what is verified, what is unresolved.
  Unresolved BLOCKED/UNKNOWN items are delivered as unresolved, never as PASS.

### Stage 10 — Knowledge maintenance
* After verified changes, update only the authoritative records actually
  affected (docs, ADRs, module/dependency maps, skills).
* Record material technical debt (EQ-16) and register exceptions (EQ-15).
* LOW: one-line trace. MEDIUM+: full development trace (task_id, agent,
  risk_tier, applied_rules, design_decisions, changed_files,
  verification_evidence, exceptions, final_status).
* Do not update knowledge records to describe unverified or failed work as
  complete; lessons learned go into skills/references with their evidence.

---

## 3. Approval record contract (engine semantics)

`core/engine/approval.py` is the single approval authority:

* Approval is **required** exactly when the effective tier is HIGH or CRITICAL
  (`approval_required`). LOW/MEDIUM satisfy the gate without a record.
* A record must carry all of: `applicant`, `owner`, `scope`, `reason`, `risk`,
  `compensation`, `approver`, `review_condition`. Any empty field yields
  `APPROVAL_FIELD_MISSING:<field>`; a missing record yields `APPROVAL_MISSING`.
* `approver_principal: AI` on a HIGH/CRITICAL requirement yields
  `AI_CANNOT_APPROVE_HIGH_RISK` — AI can never approve high-risk work.
* Acting principal AI with `approver == applicant` yields
  `AI_SELF_APPROVAL_FORBIDDEN` — regardless of the claimed principal.
* The exception checker (`exception-check.py`) constructs the record from the
  registry entry and delegates to `validate_approval`; it does not implement a
  second approval logic.

## 4. Exception lifecycle

```
request -> record (8 fields) -> approval (HUMAN for HIGH/CRITICAL)
        -> registration (registries/exceptions.yaml)
        -> monitoring (review_condition, review_date)
        -> expiry (expires_at) -> renew / re-approve OR close
        -> closure (remove entry; debt paid or rule satisfied)
```

* **Opt-in:** a project adopts exception governance by placing
  `.aegis/governance/registries/exceptions.yaml` under its project root and
  registering the `behavior` checker. No registry => SKIPPED (never PASS).
* **Validation:** `python3 scripts/exception-check.py scan --config
  <aegis-project.yaml> [--registry PATH] [--json]`.

| Condition | execution_status | Exit | Engine gate state |
|---|---|---|---|
| Registry absent | SKIPPED | 0 | SKIPPED (not adopted) |
| Registry malformed / config invalid | BLOCKED | 4 | BLOCKED |
| Risk authority unavailable / internal failure | UNKNOWN | 3 | UNKNOWN |
| All exceptions valid | COMPLETED | 0 | PASS |
| Missing field / expired date (warnings) | COMPLETED_WITH_FINDINGS | 0 | REVIEW |
| AI approval of HIGH/CRITICAL, unverifiable risk/approval claims | FAILED | 2 | FAIL |

* **WARNING findings** (missing lifecycle field, past `expires_at` /
  `review_date`) require review; an expired exception must be re-reviewed or
  renewed before anyone relies on it again.
* **BLOCKING findings** mean the exception cannot be honored: AI approval of
  HIGH/CRITICAL, AI self-approval, invalid risk tier, unknown hard-trigger
  key, invalid uncertainty flag, unparseable expiry date, missing/invalid
  approver principal on HIGH/CRITICAL, or an incomplete HIGH/CRITICAL approval
  record. Fail-closed: an unverifiable claim never authorizes an exception.
* Artifact: `.aegis/assessments/behavior/exception-scan.json`
  (`execution_status`, `summary`, `findings[]`, `reasons`, `errors`).

## 5. What this protocol does NOT do

* It does not grant tool permissions — that belongs to the Agent Runtime.
* It does not replace human judgment on material decisions; it makes the
  decision points explicit and records their outcomes.
* It does not allow the executing agent (human or AI) to grade its own way
  out of a hard trigger, approve its own high-risk exception, or edit the
  governance wiring to silence a check.
