# ADR-0005: Business Invariant Registry and domain checker (WP-B)

- Status: Accepted
- Date: 2026-11-29
- Work package: AEGIS-V11-WPB (Business-Rule Governance)
- Rule drivers: EQ-01, EQ-02, EQ-04, EQ-05, EQ-08, EQ-09, EQ-10, EQ-11,
  EQ-15, UER-03, UER-05, UER-08, UER-09, UER-11, UER-15

## Context

AEGIS v1.1's unified engine (ADR-0004) made domain checkers pluggable, but
business rules themselves were still prose in workflows and standards:
nothing machine-checked that an invariant has one owner, that a state
machine forbids a transition, or that an important rule is backed by
executable evidence. EQ-05 ("Business Rules Have One Authoritative Owner")
had no automated enforcement for business invariants, and a rule written
only in a document can silently rot (EQ-14: evidence-based completion).

Constraints inherited from the frozen platform:

- The engine consumes checkers through `CheckerSpec` + `run_checker`
  (exit code + artifact `execution_status`/`summary`); `gate-check.py`'s
  classifier has no business-specific branch.
- `governance.checker_settings` rejects unknown fields
  (`schema/aegis-project.schema.yaml`, `unknown_fields_policy: reject`),
  so business configuration cannot live there.
- The checker must be generic (no business-project hardcoding), stdlib +
  PyYAML only, and must never execute project content (EQ-11).

## Decision

1. **Opt-in registry as machine-checkable data.** Business invariants are
   declared in `<project_root>/.aegis/governance/registries/business.yaml`
   (`schema_version: 1`), parsed by `core/business/registry.py` with
   `yaml.safe_load`. Each invariant has a unique `id`, owning `module`,
   `description`, `kind` (state_machine | permission | transaction_boundary
   | ownership | cross_module_flow | general), `severity`
   (blocking | advisory, default blocking), `code_paths`, `test_paths`,
   `contracts`, and — for state machines — a declared model (states,
   initial, terminal, allowed transitions) plus optional recorded
   `observed_transitions`. Absent registry → SKIPPED exit 0 (not adopted;
   never blocks). Malformed registry → BLOCKED exit 4; a structurally
   ambiguous registry is never partially evaluated (fail-closed). Unknown
   keys are rejected so a misspelled field cannot silently drop evidence.
   An explicit `--registry` path that does not exist is BLOCKED (explicit
   intent, missing input).

2. **Structural errors vs semantic violations.** Parse-level problems
   (bad YAML/shapes, duplicate invariant ids, invalid kinds/severities,
   missing required fields, absolute/escaping paths, state_machine kind
   without a model) are registry errors → BLOCKED. Well-formed registries
   that declare governance violations produce findings:
   - `DUPLICATE_OWNERSHIP` (blocking, always): `module` listing >1 owner
     violates EQ-05 unique ownership.
   - `UNKNOWN_MODULE` (unknown): owner not declared in the project config
     — ownership cannot be verified.
   - `STATE_NOT_DECLARED` / `TERMINAL_TRANSITION` (invariant severity):
     declared-model constraint violations.
   - `ILLEGAL_TRANSITION` (invariant severity): an observed transition
     outside the allowed set. Observations come from registry
     `observed_transitions` and from language-agnostic
     `AEGIS-TRANSITION: FROM -> TO` comment markers (optionally scoped
     `AEGIS-TRANSITION(<id>)`) scanned in files under the invariant's
     `code_paths`. Markers naming unknown invariants or non-state-machine
     invariants are UNKNOWN findings, never dropped.
   - `MISSING_TEST_EVIDENCE` (invariant severity): no executable
     test/verification evidence linked. Documentation files do not count
     as executable evidence (`DOC_ONLY_EVIDENCE`, advisory); an existing
     test directory does. A pure-doc invariant can never silently PASS.
   - `EVIDENCE_PATH_MISSING` (invariant severity): a declared path is
     certainly absent — a broken link, not an uncertainty.
   - `UNKNOWN_LINKAGE` / `UNREADABLE_FILE` (unknown): I/O or decoding
     uncertainty — fail-closed.
   - `NO_CODE_LINKAGE` (advisory): no code anchor for impact analysis.

3. **Exit-code precedence (fail-closed).** BLOCKED(4) > UNKNOWN(3) >
   blocking findings(2) > advisory-only/clean(0). Any unknown finding
   dominates the exit even when confirmed violations coexist: an
   evaluation that could not determine everything is UNKNOWN, never PASS.
   Advisory-only results exit 0 with `COMPLETED_WITH_FINDINGS`, which the
   engine surfaces as REVIEW. Artifact status/summary follow the shared
   domain-checker contract exactly; the artifact is written for every
   status (including SKIPPED/BLOCKED) so the engine can adjust gate state.

4. **Change-impact stub.** `--changed-files <file>` (one path per line,
   e.g. `git diff --name-only`) adds an `impact` artifact section listing
   invariants whose `code_paths` intersect the changed files by
   path-boundary containment (never string prefix). Impact is
   informational review routing and never changes the exit code.

5. **Separation of concerns.** `core/business/` holds pure governance
   logic (registry/ownership/state_machine/linkage/impact/evaluate/
   findings); `scripts/business-check.py` is CLI + I/O only and reuses
   `core.loader` as the single config authority (EQ-05). No frozen file
   was modified; the engine registration entry is delivered to the
   integrator (core/engine is frozen within this work package):

   ```python
   CheckerSpec(
       checker_id="business", script="business-check.py",
       args=("scan", "--config", "{config}"),
       required=False, requires_technology=None, scan_checker=False,
       artifact_relpath=".aegis/assessments/business/business-scan.json",
   )
   ```

   `scan_checker=False` because an adopted-but-empty registry is a
   legitimate COMPLETED result, not a zero-scan failure; adoption is
   governed by registry presence, not file counts.

## Alternatives considered

- **Business config in `governance.checker_settings`** — rejected: the
  frozen schema rejects unknown checker keys; a separate opt-in registry
  keeps domains isolated (ADR-0004 §3) and avoids schema changes.
- **Duplicate invariant ids as a finding** — rejected: ambiguous ids make
  every downstream reference (findings, impact, baselines) unreliable;
  fail-closed BLOCKED is the honest result.
- **Language-specific transition extraction (AST/annotation parsing)** —
  rejected for v1.1: it hardcodes stacks and violates genericity. The
  comment-marker convention is language-agnostic and opt-in; deeper
  per-stack analyzers can register later without contract changes.
- **Missing evidence path as UNKNOWN** — rejected: absence is a certain,
  verified negative (blocking broken link); UNKNOWN is reserved for
  genuine uncertainty (I/O errors, undecodable files, unknown owners).

## Consequences

- Business invariants become machine-checkable data with executable
  evidence links; EQ-05 gains automated enforcement for invariants.
- Non-adopting projects see zero behavior change (SKIPPED, exit 0).
- Kind-specific deep semantics for permission / transaction_boundary /
  ownership / cross_module_flow (e.g. annotation analysis, transaction
  boundary tracing) are NOT implemented in WP-B: those kinds receive
  ownership + linkage validation today, and their kind-specific analyzers
  are registered as deferred work (EQ-15/16), not silently skipped.
  Contract-id cross-resolution against a contract registry is likewise
  deferred to the contract work package; ids are recorded and
  format-checked now.
- The marker convention requires teams to annotate transitions; unmarked
  code yields no observations (the declared model is still validated).
  This is an explicit evidence boundary, documented in the registry
  template, not a silent gap.

## Verification

- `tests/test_business_check.py`: real-subprocess invocation + artifact
  read-back covering invariant violation, illegal state transition
  (registry observation and code marker), duplicate ownership, missing
  test evidence (fail-closed), doc-only evidence, absent registry =
  SKIPPED, malformed registry = BLOCKED (multiple shapes), clean =
  COMPLETED/PASS, UNKNOWN precedence, advisory-only = REVIEW path,
  `--json`/`--registry`/`--changed-files` contracts, example-registry
  parse validity, and unified-engine consumption via the real
  `core.engine.scheduler.run_checker` + frozen `gate-check.py` classifier.
- Canonical suite (`python3 -m unittest discover -s tests -t .`) must
  remain green with zero regressions (baseline before change: 862 tests
  OK, skipped=6).
