# AEGIS Maturity Model

Version: 0.2.0-draft | Levels: L1–L4 | Dimensions: 7

## Assessment Dimensions

| Dimension | L1: Initial | L2: Managed | L3: Defined | L4: Optimizing |
|---|---|---|---|---|
| **Rule Completeness** | Some rules adopted ad-hoc | EQ-01~16 adopted; registry exists | Registry maintained; versioned; conflict-free | Registry drives automated enforcement; rules updated from project evidence |
| **Process Execution** | Lifecycle used inconsistently | 8-stage lifecycle used for medium+ risk changes | Lifecycle used for all changes; lightweight path for low risk | Process metrics tracked; bottlenecks identified and removed |
| **Engineering Quality** | Quality checked manually, inconsistently | EQ rules applied during design + review | Quality trend measured per change (EQ-12); debt registered (EQ-16) | Quality gates automated; debt trend declining |
| **Automation Compliance** | No automated checks beyond pre-commit | T0 + T1 active | T0 + T1 + T2 active; T3 per release | All 4 tiers active; T4 agent autonomously routes findings |
| **Architecture Governance** | Module boundaries informal | module-map + dependency-map exist; ARCH-001/2/3 defined | Architecture tests executable; exceptions managed | Fitness functions run per-change; architectural drift auto-detected |
| **Evidence Completeness** | Evidence ad-hoc | EQ-14 applied; test counts recorded | Evidence archived per change; CI reports retained | Evidence trends tracked; gate effectiveness measured |
| **Continuous Improvement** | No systematic improvement | Exceptions and debt registered | Debt registry reviewed per release; rules updated from findings | Feedback loop: project evidence → rule refinement → re-verification |

## Assessment Method

A maturity level is achieved for a dimension when **all** criteria for that level and all lower levels are met with verifiable evidence. A project's overall maturity is the **minimum** level across all 7 dimensions.

### Assessment States

- **NOT_APPLICABLE**: A dimension that genuinely does not apply to the project is excluded from the maturity calculation. The exclusion must be documented with rationale. More than 2 NOT_APPLICABLE dimensions without strong rationale triggers a maturity review.
- **UNKNOWN**: Insufficient evidence to determine a level. UNKNOWN is treated as "not achieved" — a project cannot claim L3 for a dimension with UNKNOWN evidence. The evidence gap is recorded as an assessment finding.
- **Evidence Validity Window**:
  - Automated evidence (CI reports, test logs, architecture fitness outputs): valid for **30 days**.
  - Manual evidence (human review sign-offs, exception approvals): valid for **90 days**.
  - After expiry, the dimension defaults to UNKNOWN until re-verified.
  - A T2 CI run (triggered manually or via automation; the current project uses a
    manual `scripts/ci/run.sh`) resets the validity window **only for dimensions
    the CI actually verifies**: Automation Compliance, Evidence Completeness, and
    the automated portions of Architecture Governance and Engineering Quality.
  - Dimensions relying on agent semantic review or human approval (Rule Completeness, Process Execution, Continuous Improvement) are NOT refreshed by CI. Their evidence is bound to a specific **Git commit SHA and project version**, and must be re-verified when the project version changes or the evidence validity window expires.

### Test-to-Source Ratio Disclaimer

The ratio of test files to source files is a **diagnostic risk signal**, not a measurement of test quality or coverage. A low ratio triggers an EQ-09 review to assess whether critical business invariants have adequate test evidence — it does not, by itself, constitute a rule violation. Projects must not set numeric ratio thresholds as quality gates without verifying that the tests that exist actually cover the important behavior paths.

## Evidence Sources

Evidence is collected from:
- Project CI report history (T1/T2/T3)
- Exceptions registry (exceptions.md)
- Technical debt registry (technical-debt.md)
- Rule registry version history (registry.yaml)
- Architecture fitness function execution logs
- Agent semantic review records (per-change)

## Baseline Assessment Template

For each dimension, record:
- Current level (L1-L4, NOT_APPLICABLE, UNKNOWN)
- Evidence summary (specific CI run IDs, commit SHAs, review dates)
- Gaps to next level
- Last verified date and evidence validity expiry

```
Dimension: [name]
Level: [L1/L2/L3/L4/NA/UNKNOWN]
Evidence: [summary with commit SHA or CI run timestamp]
Gaps to L[N+1]: [specific missing criteria]
Verified at: [date / commit SHA]
Evidence expires: [date]
```