# ADR-0008 — Historical-Issue & Technical-Debt Governance (WP-E)

- **Status:** accepted
- **Date:** 2026-11-29
- **Deciders:** AEGIS core (WP-E work package, agent: hermes)
- **Rules operationalized:** EQ-16 (technical debt lifecycle), EQ-15
  (explicit, bounded exceptions), EQ-08 (error/state handling), EQ-14
  (evidence-based completion)

## Context

EQ-16 requires every deferred issue to carry a unique id, scope, rationale,
compensating control, owner and revisit condition, and requires re-evaluation
when the revisit date is reached. EQ-15 requires exceptions to be explicit,
bounded and never silently honored past expiry. Before WP-E these rules had
no machine-checkable carrier: debt lived in prose (`technical-debt.md`) and
nothing prevented three failure modes:

1. **Vanishing history** — a refactor, file migration or baseline update
   silently drops a historical issue; "resolved" claims carry no evidence.
2. **Silent reintroduction** — a fixed problem reappears in the code and no
   scan notices, because the debt record was closed and forgotten.
3. **Zombie exceptions** — expired exceptions keep being honored because no
   checker reads their expiry.

The Finding identity model (`core/finding`, afid1) is FROZEN: debt findings
must reuse it, never reimplement it.

## Decision

Add an **opt-in, read-only domain checker** `scripts/debt-check.py` plus a
cohesive helper package `core/debt/` over a project registry at
`<project_root>/.aegis/governance/registries/debt.yaml` (or `--registry`).

### Registry contract

- Debt item: unique `id`, `title`, `priority` (low|medium|high|critical),
  `owner`, `created`, `fix_condition`, `review_date`, `status`
  (open|accepted|resolved|reintroduced); optional `links`
  {findings, commits, files, tests, adrs}, `patterns` (regex, optionally
  file-scoped), `history` [{status, date, evidence}], `resolution_evidence`,
  `notes`.
- Exception item: unique `id`, `reason`, `created`, `expires`,
  `review_condition`; optional `status` (active|closed, default active),
  `debt_id`, `rule_id`, `notes`.
- Parsing reuses the frozen `core.loader._AegisSafeLoader` (safe constructors,
  duplicate-key rejection F-26). Unknown keys, bad enums, bad dates, duplicate
  ids and invalid regexes are explicit errors. Ids are unique across BOTH
  debts and exceptions (one namespace for linkage refs and identity anchors).
  **Any structural error ⇒ BLOCKED (exit 4); a partially valid registry is
  never scanned.**

### Lifecycle (single owner: `core/debt/lifecycle.py`)

Transition graph: `open → {accepted, resolved}`, `accepted → {open, resolved}`,
`resolved → {reintroduced}`, `reintroduced → {open, resolved}`.

- History, when present, must start at `open`, follow legal edges and end at
  the current status.
- `resolved` requires non-empty resolution evidence (current field and every
  resolved history entry). Unverifiable resolution ⇒ blocking finding.
- `reintroduced` requires history proving `resolved → reintroduced`; the
  state cannot be asserted without its past.
- Non-resolved debt past `review_date` ⇒ `DEBT_REVIEW_OVERDUE` (review
  severity, exit 0 — re-evaluation is owed, not an automatic block).
- Active exception past `expires` ⇒ `EXCEPTION_EXPIRED` (blocking). Closed
  exceptions are preserved as records, never re-honored.

### Reintroduction (single owner: `core/debt/reintroduction.py`)

Resolved debt with declared regex patterns is matched against the current
tree. Scope precedence: file-scoped pattern → its file; unscoped → linked
files when present; else the full scan scope (declared module source/test
roots, or the project tree minus VCS/build/governance dirs).

**Migration safety:** a scoped file that disappeared falls back to the full
scan scope — moving, renaming or deleting the file cannot hide a
reappearance. Mere file existence is NOT reintroduction (a fixed-in-place
file legitimately still exists); only pattern reappearance is.

A detection is a **blocking finding**, not a registry mutation: the lifecycle
owner records `status: reintroduced` by APPENDING history, keeping the
resolved past intact.

### Linkage integrity (single owner: `core/debt/linkage.py`)

- files/tests: normalized with the frozen
  `core.finding.identity.normalize_rel_path` (containment + escape rejection
  reused), then existence-checked. Resolved debt tolerates missing linked
  files/tests — deletion can BE the fix; reintroduction scanning covers
  reappearance elsewhere.
- adrs: id must resolve to an ADR document in the project or framework ADR
  directory.
- findings: must be well-formed canonical ids; the `afid1:` prefix is reused
  from the frozen identity module. Existence reconciliation against other
  checkers' findings is **deferred** (see below).
- commits: hex-sha format; verified with a READ-ONLY `git cat-file -e` probe
  when the project is a git repository. Without a repo/git the link is
  UNVERIFIABLE ⇒ `DEBT_LINK_UNKNOWN` (exit 3) — never PASS.

### Identity reuse (frozen contract)

Every emitted finding (including informational records) gets its
`finding_id` from the frozen `build_logical_key` +
`finding_id_from_logical_key` with `checker_id="debt"`, `rule_id` EQ-15/EQ-16,
debt/exception id as `target_entity` and a structured semantic anchor. No
line numbers, timestamps or absolute paths enter identity. The afid1
algorithm is never touched.

### History preservation

The checker is READ-ONLY on the registry and emits an informational record
for EVERY item — resolved debts and closed exceptions included — so a scan
artifact always carries the full historical population. Refactoring,
migration and baseline updates cannot make an item vanish from the scan
without deleting it from the registry, which is an explicit, reviewable edit
(EQ-06 applies to that edit, not to the scan).

### Checker contract (domain checker family)

- CLI: `python3 scripts/debt-check.py scan --config PATH [--registry PATH] [--json]`
- Project root from the validated config file, never cwd.
- Artifact: `<project_root>/.aegis/assessments/debt/debt-scan.json` with
  `execution_status`, `summary{scanned_files, findings_count, unknown_count,
  ...}`, `findings[]`.
- Exit codes: 0 = COMPLETED / COMPLETED_WITH_FINDINGS / SKIPPED (registry
  absent); 2 = blocking findings; 3 = UNKNOWN (no blocking); 4 = BLOCKED
  (config invalid, registry malformed, registry path escape).
- `--json` prints the artifact. Fail-closed everywhere; unexecuted or
  unverifiable is never PASS (EQ-14).

## Consequences

- Debt and exceptions become machine-auditable without touching any frozen
  checker, schema, engine or test (purely additive allow-list).
- Registration into the frozen `core/engine/registry.py` is intentionally
  NOT performed by WP-E; the CheckerSpec-shaped registration
  (`checker_id="debt"`, `required=False`, `requires_technology=None`,
  `scan_checker=False`, artifact `.aegis/assessments/debt/debt-scan.json`)
  is handed to the integrator.
- Overdue review is advisory (exit 0) by design: EQ-16 mandates
  re-evaluation, not automatic delivery blocking; blocking severities are
  reserved for integrity violations.

## Deferred (tracked, not forgotten)

1. **Finding-existence reconciliation** for `links.findings` against real
   checker findings — belongs to the P2-E.2/E.3 lifecycle engine; until then
   format validation + exception EXC-0001 is the compensating control.
2. **Engine wiring** of the debt checker (frozen registry) — integrator task.
3. **Auto-recording** of detected reintroductions into the registry — kept a
   human/owner action to preserve append-only history discipline.