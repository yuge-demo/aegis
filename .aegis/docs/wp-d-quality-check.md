# WP-D Code-Quality Governance — Task Context & Development Trace

Task context produced BEFORE implementation per `workflows/task-context.md`.
Trace section completed AFTER verification per `workflows/development-trace.md`.

## Task Context

```yaml
task_id: "v11-wpd-quality-check"
project: "aegis"
agent: "hermes-subagent"
task_type: "feature"
risk_tier: "medium"
risk_classification:
  impact: moderate          # new governance checker; additive only
  likelihood: possible
  blast_radius: local       # new files only; zero frozen-file edits
  reversibility: easy       # delete added files to revert
  hard_triggers: []         # no DDL/auth/data-integrity/public-API change
technology_profile: "python-stdlib"   # checker is stdlib + PyYAML (project convention)
affected_modules:
  - "core/quality (NEW)"
  - "scripts/quality-check.py (NEW)"
applicable_rules:
  must:
    - "EQ-02 Responsibility and Cohesion (one helper module per signal)"
    - "EQ-04 Abstraction Must Earn Its Place (no speculative knobs)"
    - "EQ-05 Business Rules One Owner (reuse core.loader; no second config parser)"
    - "EQ-08 Error and State Handling (every failure path -> BLOCKED/UNKNOWN, never silent)"
    - "EQ-09 Testability (real subprocess + real git fixtures, executed counts)"
    - "EQ-10 Compatibility (frozen contracts untouched; additive registration only)"
    - "EQ-11 Security (no shell interpolation; git argv vectors; registry safe_load only)"
    - "EQ-14 Evidence-Based Completion (SKIP/BLOCKED/UNKNOWN are not PASS)"
    - "UER-03 Smallest Complete Change"
  should:
    - "EQ-07 Complexity Is a Signal (density proxy; never mechanical splitting)"
    - "EQ-12 Maintainability Trend (baseline + regression comparison)"
    - "UER-06 Duplication and Abstraction (bounded labeled heuristic)"
  arch: []                  # no business-module boundary change
  n_a_with_reason:
    "EQ-06": "no deletions/moves/renames of existing files; additive only"
    "ARCH-001/002/003": "no business module dependency or data-ownership change"
    "EQ-13": "no refactoring of existing behavior"
required_gates:
  - "Gate 1: Design Authorization (this context; placement core/quality + scripts)"
  - "Gate 2: Implementation Review (error-path classification; cohesion)"
  - "Gate 3: Quality Authorization (own tests + canonical suite executed; diff review)"
verification_requirements:
  - "python3 -m unittest tests.test_quality_check -v -> 0 failures (real counts reported)"
  - "canonical: cd .aegis && python3 -m unittest discover -s tests -t . -> 0 failures"
  - "exit-code matrix exercised: 0 clean/advisory/SKIPPED, 2 blocking, 3 UNKNOWN, 4 BLOCKED"
  - "non-git project never PASS (fail-closed UNKNOWN)"
exceptions: []
notes: >
  Registry is opt-in per project at <project>/.aegis/governance/registries/quality.yaml.
  All shipped defaults are advisory (observe posture per workflows/code-health-assessment.md:
  do not turn advisory findings into blocking rules before baseline/false-positive understanding).
  Blocking exit 2 is exercised via explicit project-configured severity in tests.
  Registration into the frozen engine registry is the parent's commit; this WP reports
  the registration descriptor only.
```

## Design decisions

1. **Change coupling is the centerpiece and is real git logic**: `git log --no-merges
   --name-only --max-count=N` parsed via a `\x1e` record sentinel; pair co-change counts,
   support ratio, longest-prefix module mapping from the frozen config model. No mature
   external tool substitutes for this; git itself is the mature tool integrated.
2. **Fail-closed everywhere**: non-git / git missing / empty history / corrupt baseline ->
   UNKNOWN (exit 3); malformed registry / invalid config / zero source files -> BLOCKED
   (exit 4). Neither is ever PASS.
3. **Bounded labeled heuristics** for duplication (normalized line-window hashing) and
   complexity (branching-keyword density per function). Both explicitly labeled heuristic;
   no full static-analyzer reimplementation; no mechanical file-splitting recommendations.
4. **Quality trend snapshots**. In 2.0, the engine, workspace and dual-root scans
   compare against the project snapshot without modifying it. Their reports use
   `would_establish`, `would_update` or `would_reestablish` for a pending change.
   A standalone `quality-check.py scan` with no injected roots or run ID still
   establishes or updates the snapshot and re-establishes it after a settings
   change. Run that maintenance operation serially after review. A regression
   keeps the old snapshot and an unreadable snapshot still yields UNKNOWN.
   This snapshot is independent of signed formal baselines.
5. **Observe defaults**: every shipped severity defaults to `advisory`; projects opt into
   `blocking` explicitly (code-health-assessment workflow discipline).

## Development Trace

```yaml
task_id: v11-wpd-quality-check
agent: hermes-subagent
risk_tier: medium
applied_rules: [EQ-02, EQ-04, EQ-05, EQ-06, EQ-07, EQ-08, EQ-09, EQ-11, EQ-12, EQ-14, EQ-15, EQ-16]
design_decisions:
  - Change coupling computed from real `git log --no-merges --name-only` via argv
    subprocess (git is the integrated mature tool); cross-module pairs require
    threshold + support + distinct declared modules (longest-prefix mapping).
  - Opt-in registry at .aegis/governance/registries/quality.yaml; strict
    validation; absent=SKIPPED(0), malformed=BLOCKED(4); all shipped severities
    advisory (observe posture).
  - Fail-closed: non-git / empty history / corrupt baseline => UNKNOWN(3),
    never PASS; zero scannable files / invalid config => BLOCKED(4);
    blocking finding => exit 2; advisory-only => exit 0.
  - Baseline ratchet: establish / keep-on-regression / update-on-improvement /
    re-establish on settings-fingerprint change; corrupt baseline preserved.
  - Duplication = bounded labeled line-window heuristic (cross-file only,
    deterministic subsumption); complexity = branching-keyword density per
    function after comment/string masking, never LOC-only, never mechanical
    splitting advice.
changed_files:  # all additive; git diff --stat empty (no tracked file touched)
  - .aegis/core/quality/__init__.py
  - .aegis/core/quality/git_history.py
  - .aegis/core/quality/duplication.py
  - .aegis/core/quality/complexity.py
  - .aegis/core/quality/baseline.py
  - .aegis/core/quality/registry.py
  - .aegis/scripts/quality-check.py
  - .aegis/tests/test_quality_check.py
  - .aegis/governance/registries/quality.yaml
  - .aegis/governance/adr/ADR-0007-quality-change-coupling.md
  - .aegis/docs/wp-d-quality-check.md
verification_evidence:
  own_tests: "python3 -m unittest tests.test_quality_check -v -> Ran 34 tests, OK"
  canonical: "python3 -m unittest discover -s tests -t . -> Ran 1135 tests, OK (skipped=6)"
  live_smoke: "advisory findings exit 0; blocking severity exit 2; registry absent
    SKIPPED exit 0; non-git UNKNOWN exit 3 (never PASS)"
  frozen_surface: "git diff --stat empty; only untracked additions in allowed paths"
exceptions:
  - "Pyright reportMissingImports on core.quality imports in quality-check.py:
     runtime sys.path bootstrap identical to frozen mapper-check.py pattern;
     verified working via real subprocess runs. No rule exception."
final_status: completed
```

