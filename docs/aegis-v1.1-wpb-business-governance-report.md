# AEGIS v1.1 WP-B — Business-Rule Governance: Delivery Report

- task_id: AEGIS-V11-WPB
- agent: Hermes subagent (WP-B)
- date: 2026-11-29
- branch: feature/aegis-v1.1-workflow-readiness
- risk_tier: MEDIUM (additive, opt-in, no frozen file touched; see docs/aegis-v1.1-wpb-task-context.md)
- status: COMPLETE — implemented, tested, verified; no commit/push performed (parent commits)

## Outcome

WP-B is a real, machine-checkable domain checker, not a documentation-only rule
store. Business invariants live in an opt-in YAML registry
(`<project_root>/.aegis/governance/registries/business.yaml`), are evaluated by
`scripts/business-check.py` through pure helpers in `core/business/`, and emit
the shared checker artifact
`.aegis/assessments/business/business-scan.json` with the exact contract
statuses/exit codes. The frozen unified engine consumes it unchanged
(verified with the real `core.engine.scheduler.run_checker` + frozen
`gate-check.py` classifier).

## Files created (all additive; zero tracked-file diff)

| File | LOC | Role |
|---|---|---|
| .aegis/core/business/__init__.py | 53 | public API re-exports |
| .aegis/core/business/registry.py | 396 | registry schema + fail-closed YAML parser |
| .aegis/core/business/findings.py | 54 | finding factory, severity constants |
| .aegis/core/business/ownership.py | 53 | unique-ownership check (EQ-05) |
| .aegis/core/business/state_machine.py | 150 | model constraints + illegal-transition detection |
| .aegis/core/business/linkage.py | 132 | executable-evidence linkage validation |
| .aegis/core/business/impact.py | 87 | change-impact intersection stub |
| .aegis/core/business/evaluate.py | 261 | orchestration, status/exit precedence |
| .aegis/scripts/business-check.py | 234 | CLI + artifact I/O per shared contract |
| .aegis/tests/test_business_check.py | 625 | 48 tests, real subprocess + artifact read-back |
| .aegis/governance/registries/business.yaml | — | example/template registry (4 invariants, 4 kinds) |
| .aegis/governance/adr/ADR-0005-business-invariants.md | — | decision record |
| docs/aegis-v1.1-wpb-task-context.md | — | Gate-1 task context |
| docs/aegis-v1.1-wpb-business-governance-report.md | — | this report + development trace |

## Capabilities implemented

1. **Business Invariant Registry schema** — unique id, owning module(s),
   description, kind ∈ {state_machine, permission, transaction_boundary,
   ownership, cross_module_flow, general}, code_paths / test_paths / contracts
   links, severity (blocking default | advisory), state_machine model,
   observed_transitions. Strict fail-closed parser: unknown keys, duplicate
   ids, bad kinds/severities, absolute/escaping paths, state_machine kind
   without model → BLOCKED (no partial evaluation).
2. **State-machine constraint validation** — declared-model checks
   (transitions reference declared states; initial/terminal declared; no
   transition out of a terminal state) plus illegal-transition detection from
   two machine-checkable channels: registry `observed_transitions` and
   language-agnostic `AEGIS-TRANSITION:` / `AEGIS-TRANSITION(BIZ-ID):` comment
   markers discovered in linked code paths (file+line located).
3. **Unique ownership (EQ-05)** — invariant owned by >1 module = BLOCKING
   `DUPLICATE_OWNERSHIP`; owner not declared in cfg.modules = UNKNOWN
   (fail-closed, never silently PASS).
4. **Linkage validation** — an invariant with no executable test/verification
   path = blocking `MISSING_TEST_EVIDENCE` (at the invariant's severity);
   doc-extension evidence does not count (advisory `DOC_ONLY_EVIDENCE` +
   blocking missing-evidence); declared evidence path absent on disk =
   blocking `EVIDENCE_PATH_MISSING`; unprobeable path (OSError) = UNKNOWN.
5. **Change-impact stub** — `--changed-files <file>` lists invariants whose
   code_paths intersect the changed-file list using path-boundary containment
   in both directions (never string prefix). Informational only; never
   changes the exit code.

Contract behaviors: registry absent → SKIPPED exit 0 (opt-in, never blocks
non-adopters); malformed → BLOCKED exit 4; blocking findings → exit 2 (gate
FAIL); advisory-only → exit 0 + COMPLETED_WITH_FINDINGS (engine REVIEW);
clean → COMPLETED exit 0; any uncertainty → UNKNOWN exit 3, which dominates
even alongside confirmed violations (nothing dropped). `--json` prints the
artifact JSON verbatim.

## Registration (for parent wiring; frozen default_registry() untouched)

```yaml
checker_id: business
script: business-check.py
args: [scan, --config, "{config}"]
required: false
requires_technology: null
scan_checker: false
artifact_relpath: .aegis/assessments/business/business-scan.json
```

Verified live against the real scheduler with these EXACT args (the literal
`{config}` token is harmless: the scheduler appends its own `--config` after
spec.args and argparse is last-wins): clean→PASS/0, duplicate-ownership→FAIL/2,
absent→SKIPPED/0 (reason NOT_ADOPTED).

## Verification evidence (executed, real counts)

| Check | Command | Result |
|---|---|---|
| Own suite | `python3 -m unittest tests.test_business_check -v` (cwd .aegis) | Ran 48 tests in 2.500s — OK (re-verified) |
| Canonical suite | `cd /Users/lianyu_1/GHXXB/aegis/.aegis && python3 -m unittest discover -s tests -t .` | Ran 1260 tests in 140.470s — OK (skipped=6) (final re-verified run) |
| Ad-hoc verification | tempfile script `hermes-verify-ek1kl3gh.py` (OS temp dir), 13 end-to-end scenario checks incl. artifact-shape assertions + prescribed-args engine consumption; script and fixture dirs cleaned up afterwards | exit 0 — all scenarios passed (ad-hoc, distinct from suite green) |
| Pre-change baseline | same canonical command, before WP-B files | Ran 862 tests in 43.214s — OK (skipped=6) |
| Prescribed registration | run_checker with exact contract args, 3 fixtures | PASS/0, FAIL/2, SKIPPED/0 — verified |
| Frozen-file integrity | `git diff --stat` (tracked files) | empty — no tracked file modified |
| EQ-11 security grep | `grep -rn "eval(\|exec(\|os.system\|subprocess\|shell=True" core/business/ scripts/business-check.py` | no matches (checker never executes project code) |
| Example registry validity | test_shipped_example_registry_is_valid | parses clean, 4 invariants |

Canonical delta 862→1260 (+398) = 48 WP-B tests + 350 tests added by parallel
sessions (WP-A arch-role, WP-G debt/exception, WP-I install, security-check,
and further in-flight packages) whose untracked files appeared during this
work. Intermediate canonical runs: 995 OK, 1135 OK (skipped=6). One 1260-test
run showed a single transient failure in the parallel session's
tests/test_security_check.py::test_gitleaks_present_integration (untracked,
not WP-B); it passed in isolation and the immediately following full canonical
run was 1260 OK (skipped=6). WP-B introduced no failure in any run.

Test coverage includes every mandated scenario: invariant violation
(illegal observed transition), illegal state transition via code marker,
duplicate ownership, missing test evidence (fail-closed), registry
absent=SKIPPED, malformed registry=BLOCKED, clean=PASS — plus UNKNOWN
precedence, doc-only evidence, terminal-state violations, undeclared states,
explicit --registry (missing/alternate), --json equality, empty registry,
invalid config, impact boundary traps, and 6 engine-consumption cases.

## Not implemented (deferred, with reasons)

- **AST-level transition extraction from arbitrary source languages** — a
  generic checker cannot parse every stack; the machine-checkable channels are
  registry observations + language-agnostic comment markers. Per-stack
  extractors are future work (ADR-0005).
- **Call-graph / contract-consumer impact propagation** — task scope is a
  path-intersection stub; deeper propagation recorded as backlog in ADR-0005.
- **Auto-registration in core/engine/registry.py** — frozen; parent wires the
  CheckerSpec above (compatibility proven).
- **Baseline diff integration for business findings** — baseline-check.py is
  frozen; finding ids are stable (`<invariant_id>:<CODE>`) so integration is
  possible later without schema changes.

## Development Trace (per workflows/development-trace.md)

```yaml
trace_id: "2026-11-29-AEGIS-V11-WPB-hermes"
task_id: "AEGIS-V11-WPB"
agent: "hermes-subagent-wpb"
risk_tier: "medium"
applied_rules:
  - rule_id: "EQ-05"
    effect: "single authority for ownership rule in core/business/ownership.py; duplicate-owner detection is the checker's core finding"
  - rule_id: "EQ-02"
    effect: "CLI script is I/O-only; all governance logic in pure core/business helpers; no pass-through wrappers"
  - rule_id: "EQ-04"
    effect: "each helper module names one real capability (registry/ownership/state_machine/linkage/impact/evaluate)"
  - rule_id: "EQ-08"
    effect: "every error path classified: malformed input=BLOCKED(4), uncertainty=UNKNOWN(3), confirmed violation=blocking(2), advisory=REVIEW(0); OSError on evidence probe -> UNKNOWN, never swallowed"
  - rule_id: "EQ-09"
    effect: "48 real-subprocess tests asserting exit codes + artifact read-back; no mocks on the execution path"
  - rule_id: "EQ-11"
    effect: "checker never executes project code/config; commands are argv data; grep verified no eval/exec/os.system/shell=True"
  - rule_id: "EQ-14"
    effect: "no PASS claim without executed evidence; both suites run standalone via project python3"
checked_passed:
  - "EQ-01 requirement clarity (contract restated verbatim by user)"
  - "EQ-07 complexity (largest new module 396 LOC, under 800 threshold)"
  - "EQ-10 no persisted schema change (new registry file format only, opt-in)"
  - "ARCH-002/003 no new cross-module dependency on frozen engine internals (one-way consumption of public scheduler API in tests only)"
n_a_with_reason:
  EQ-06: "no deletions/moves/renames — additive only"
  EQ-15: "no waivers/exceptions taken"
  EQ-16: "no material debt introduced; deferred items are scope boundaries recorded in ADR-0005, not shortcuts"
design_decisions:
  - "opt-in registry file separate from frozen governance.checker_settings (which rejects unknown fields)"
  - "fail-closed precedence BLOCKED(4) > UNKNOWN(3) > blocking(2) > advisory/clean(0); unknown never dropped"
  - "duplicate ownership is a well-formed governance violation (blocking finding), not a parse error"
  - "illegal transitions detected via registry observations + AEGIS-TRANSITION comment markers (generic, no project-code execution)"
  - "doc-extension test paths never count as executable evidence; existing test directory does"
  - "impact uses path-boundary containment both directions; informational, never affects exit code"
  - "explicit --registry pointing at a missing file = BLOCKED (explicit intent), default absent = SKIPPED"
changed_files:
  - ".aegis/core/business/{__init__,registry,findings,ownership,state_machine,linkage,impact,evaluate}.py (NEW, 1186 LOC)"
  - ".aegis/scripts/business-check.py (NEW, 234 LOC)"
  - ".aegis/tests/test_business_check.py (NEW, 625 LOC, 48 tests)"
  - ".aegis/governance/registries/business.yaml (NEW, example)"
  - ".aegis/governance/adr/ADR-0005-business-invariants.md (NEW)"
  - "docs/aegis-v1.1-wpb-task-context.md (NEW)"
  - "docs/aegis-v1.1-wpb-business-governance-report.md (NEW)"
verification_evidence:
  - check: "own suite"
    command: "python3 -m unittest tests.test_business_check -v"
    result: "Ran 48 tests in 2.500s — OK (re-verified)"
  - check: "canonical suite"
    command: "cd /Users/lianyu_1/GHXXB/aegis/.aegis && python3 -m unittest discover -s tests -t ."
    result: "Ran 1260 tests in 140.470s — OK (skipped=6) (final re-verified run)"
  - check: "ad-hoc end-to-end verification"
    command: "tempfile hermes-verify-ek1kl3gh.py, 13 scenario checks, cleaned up"
    result: "exit 0 — all scenarios passed (ad-hoc, distinct from suite green)"
  - check: "prescribed registration via real scheduler"
    result: "clean PASS/0; blocking FAIL/2; absent SKIPPED/0 NOT_ADOPTED"
  - check: "frozen integrity"
    command: "git diff --stat"
    result: "empty (no tracked file modified)"
exceptions: []
final_status: "COMPLETE"
```

## Post-change documentation review

- ADR-0005 created (new decision; ADR-0001..0004 untouched).
- Example registry documents the full schema and adoption path in comments.
- Task context (Gate 1) and this report + trace (Gate 3) under docs/.
- Frozen governance/registry.yaml, policies/, standards/, workflows/ unchanged;
  WP-B rule drivers cited in ADR-0005 (EQ-01/02/04/05/08/09/10/11/15,
  UER-03/05/08/09/11/15).
- No authoritative record contradicted; parallel-session registries
  (architecture/debt/exceptions/quality/security) coexist in
  governance/registries/ without overlap.
