# Engineering Metrics and Architecture Health

## 1. Principles

- Measure trends against a dated baseline.
- Prefer a small set of actionable indicators.
- Do not use one composite score to hide critical failures.
- Avoid universal thresholds without project evidence.
- Track new-code regression separately from legacy debt.
- Metrics trigger investigation; they do not replace engineering judgment.

## 2. Recommended indicators

| Indicator | What it reveals | Suggested evidence |
|---|---|---|
| Architecture violations | Forbidden dependencies and boundary breaks | ArchUnit / dependency checks |
| Dependency cycles | Structural entanglement | Static graph / architecture tests |
| Change coupling | How many modules change together | Git history and change sets |
| Cognitive complexity | Comprehension burden | Static analysis |
| Duplication | Repeated implementation patterns | CPD / analyzer plus semantic review |
| Defect escape | Problems found after release | Issue/incident records |
| Flaky test rate | Reliability of test suite | CI history |
| Test coverage on changed code | Untested changed behavior | Coverage report |
| API breaking changes | Consumer compatibility risk | OpenAPI diff / contract tests |
| Migration failure/recovery | Data change safety | Deployment records |
| Security findings age | Unresolved exposure duration | SCA/SAST/DAST/VIM findings |
| Technical debt age | Long-lived structural problems | Dated debt register |

## 3. Change coupling

Use repository history to identify modules that frequently change together.
Treat correlation as a signal, not proof of bad architecture: some capabilities legitimately span modules.
Investigate rising coupling when it increases change cost, regression risk or coordination.

## 4. Complexity and duplication

Use static metrics to identify candidates. Review semantics before refactoring.
Do not mechanically extract similar code when business invariants or reasons to change differ.

## 5. Baseline and trend

A baseline report should state:
- Repository revision and date.
- Scope and excluded paths.
- Tool names and versions.
- Configuration and rule profile.
- Known false positives.
- Metric definitions.
- Threshold rationale.
- Trend comparison period.

## 6. New-code policy

First prevent material regression in new/touched code. Then reduce legacy debt in planned increments.
Do not make an entire legacy repository fail because of pre-existing findings unless a critical risk requires it.
