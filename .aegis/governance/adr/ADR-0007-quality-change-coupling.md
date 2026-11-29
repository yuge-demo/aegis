# ADR-0007: WP-D Code-Quality Governance — Change Coupling as the Centerpiece

- Status: accepted (implemented and empirically verified)
- Date: 2026-11-29
- Deciders: AEGIS v1.1 WP-D work package
- Related: EQ-02, EQ-03, EQ-05, EQ-07, EQ-08, EQ-12, EQ-14, UER-06;
  `workflows/code-health-assessment.md`; ADR-0004 (WP-H unified engine)

## Context

AEGIS v1.0 gates architecture (arch-check), data ownership (mapper-check),
assets (asset-check) and file health (health-check). None of them measures how
the codebase actually evolves: which files are dragged along together, which
files churn, whether quality is trending down, where logic is copied, and where
decision density concentrates. WP-D adds a generic, project-agnostic
code-quality governance checker. The task requires change coupling from git
history to be the centerpiece, real and tested — not a mock.

## Decision

### 1. Change coupling is computed from real git history

`core/quality/git_history.py` shells out to the mature, ubiquitous `git` tool
(argv vectors, no shell strings) and parses
`git log --no-merges --max-count=N --name-only --pretty=format:%x1e%H`:

- per-commit changed-path sets yield file change frequencies and unordered
  pair co-change counts;
- a pair is surfaced when `cochange_commits >= min_cochange_commits` AND
  `support = cochanges / min(changes_a, changes_b) >= min_support`;
- a pair is **cross-module** only when its two files map (longest
  `module_path` prefix, from the frozen `ProjectConfig` model) to two DIFFERENT
  declared modules. Cross-module co-change is a potential hidden responsibility
  coupling signal (EQ-02/EQ-03): the declared boundary does not match the
  observed change reason.
- pairs with an unassigned file are counted separately, never guessed;
  same-module pairs are metrics, not findings (co-change inside a module is
  ordinary cohesion);
- merge commits are excluded (standard change-coupling unit); rename history is
  not followed; a commit touching > 200 files is skipped for pairing
  (vendor-dump explosion guard) but still counted for frequencies;
- a project root nested in a larger repository is supported by re-relativizing
  paths against the git toplevel and filtering to the project root.

### 2. Fail-closed evaluation semantics (EQ-08 / EQ-14)

| Condition | Status | Exit |
|---|---|---|
| registry absent (opt-in) | SKIPPED | 0 |
| clean evaluation | COMPLETED | 0 |
| advisory-only findings | COMPLETED_WITH_FINDINGS | 0 |
| >= 1 blocking-severity finding | COMPLETED_WITH_FINDINGS | 2 |
| git missing / non-git / empty history / corrupt baseline | UNKNOWN | 3 |
| invalid config / malformed registry / zero scannable files | BLOCKED | 4 |

UNKNOWN and BLOCKED are never PASS. A corrupt baseline is preserved, not
silently overwritten. Precedence: BLOCKED > UNKNOWN > findings.

### 3. Opt-in registry, observe defaults

The checker evaluates only when the project ships
`<project_root>/.aegis/governance/registries/quality.yaml` (or `--registry`).
The registry is strictly validated (unknown keys, types, ranges, path
containment); malformed => BLOCKED. All shipped severities default to
`advisory`: per `workflows/code-health-assessment.md`, advisory findings must
not become blocking rules before the baseline and false-positive rate are
understood. Projects promote signals to `blocking` explicitly.

### 4. Quality baseline + trend (EQ-12)

`quality-baseline.json` stores a prior metrics snapshot (cross-module coupling
pairs, hotspot count, duplicate block groups, high-complexity function count,
max branch density) plus a settings fingerprint and git HEAD.

- first scan: establish;
- regression (`current > baseline + tolerance*|baseline|`, tolerance default 0):
  flag per metric, KEEP the old baseline until recovery or explicit re-baseline
  (delete the file — no extra CLI surface);
- no regression: update (ratchet forward);
- settings fingerprint changed: advisory note + re-establish (metrics under
  different thresholds are not comparable);
- unreadable/invalid baseline: UNKNOWN, file preserved.

### 5. Bounded, labeled heuristics — not mature-analyzer reimplementations

- **Duplication**: normalized line-window hashing (blank/comment/punctuation
  lines dropped, whitespace collapsed, token floor, cross-file only, maximal
  extension, deterministic subsumption). Explicitly labeled
  "bounded heuristic; not a full clone detector" in every finding. No Type-2/3
  clone classification, no AST.
- **Complexity proxy**: branching-keyword density per function
  (`if/elif/for/while/case/catch/except/when` + `&&`/`||`, counted after masking
  comments and string literals; indent-block extraction for Python,
  brace-matched signatures for C-family, `<script>` section for Vue).
  Explicitly NOT LOC and NOT cyclomatic complexity. Long low-density functions
  are deliberately not flagged. Findings are cohesion review signals and never
  recommend mechanical file splitting to hit a number (EQ-07).

### 6. Mature-tool integration

`git` IS the mature tool integrated for history analysis — real subprocess,
real fixtures, real artifacts. External clone detectors / linters (PMD-CPD,
jscpd, etc.) are NOT shipped as dependencies: the AEGIS core convention is
stdlib + PyYAML, checker behavior must be deterministic across machines, and
no such tool is guaranteed present. The heuristics above are bounded, labeled
and tested; swapping in a mature analyzer later is a registry-level extension,
not a contract change.

## Consequences

- Hidden cross-module change coupling becomes visible with commit-count and
  support evidence, grounded in the frozen config's module topology.
- Projects opt in explicitly; absent registry costs nothing (SKIPPED).
- Observe-first defaults keep the checker safe to pilot; blocking is a
  deliberate project promotion.
- Heuristic signals carry false-positive/negative bounds; they are review
  inputs, not authoritative censuses. Baseline comparison inherits history
  window growth (mitigated by configurable tolerance).
- Registration into the frozen WP-H engine registry is a one-entry addition
  performed by the parent commit (descriptor in the script header); this ADR
  and the checker do not modify any frozen file.

## Alternatives considered

1. **External change-coupling tooling (e.g. code-maat-style analyzers)**:
   rejected as a hard dependency — not stdlib, not guaranteed installed; the
   git-log computation is small, deterministic and fully testable in-repo.
2. **Full clone detection (AST/token suffix trees)**: rejected for WP-D scope —
   reimplementing a mature static analyzer violates the bounded-heuristic
   mandate; the line-window signal is labeled and sufficient for review triage.
3. **LOC-based complexity**: rejected by the task and by EQ-07 practice —
   density per function decouples the signal from file size and avoids
   mechanical-splitting incentives.
4. **Auto-overwriting baseline every run**: rejected — regressions would be
   absorbed after one flag; keeping the baseline on regression preserves the
   governance signal until recovery or explicit re-baseline.

## Verification

`tests/test_quality_check.py` (34 tests) exercises the real CLI as a subprocess
against tempfile projects with real crafted git histories: cross-module pair
detection (+ same-module/threshold/support controls), blocking exit 2, hotspots,
duplication, density proxy (Python + Java), baseline establish/regress/improve/
settings-change/corrupt, registry absent/malformed/explicit, non-git and
empty-history fail-closed UNKNOWN, zero-scan BLOCKED, `--json` artifact parity,
and pure-logic unit checks. Canonical suite:
`cd .aegis && python3 -m unittest discover -s tests -t .`.
