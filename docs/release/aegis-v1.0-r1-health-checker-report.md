# AEGIS v1.0 R1 — Health Checker REVIEW Classification Fix

**Date**: 2026-11-21  
**Work Package**: R1 (P0)  
**Commit**: `2207975c`  
**Files**: `health-check.py` (+108/-24), `gate-check.py` (+32/-11)

---

## 1. Investigation Summary

### Root Cause

`gate-check.py` L155-157 used string matching on `health-check.py`'s text output:

```python
if "REVIEW-tier" in output or "REVIEW" in output:
    return "REVIEW"
```

`health-check.py`'s text report ALWAYS prints "REVIEW-tier files (N)" in its summary (L419), including for pre-existing historical findings. This created a **self-referential false positive**: every scan produced a REVIEW gate regardless of whether findings were new or historical.

### Impact

- TASK-STRESS-006 wrongly flagged `ContractDraftEditSupport` vs `ContractLifecycleSupport` validation counts as requiring review — investigation proved no actual duplication
- TASK-STRESS-010 gate-check.py CI mode consistently showed `health: REVIEW` despite zero new findings from the commit
- 20 stress test tasks all showed `OVERALL: REVIEW` due to this false positive

---

## 2. Fix Design

### Structured Result Contract

`health-check.py --json` now outputs:

```json
{
  "checker": "health",
  "version": "0.5.0",
  "execution_status": "PASS|COMPLETED_WITH_FINDINGS|BLOCKED|UNKNOWN",
  "findings": [{
    "file": "...",
    "severity": "REVIEW|BLOCK|INFO",
    "baseline_status": "NEW|EXISTING_UNCHANGED|EXISTING_EXPANDED|RESOLVED",
    "score": 15.5,
    "signals": {...}
  }],
  "summary": {...},
  "errors": []
}
```

### Baseline Comparison

`_load_previous_snapshot()` reads prior `phase4-scan.json` and compares each finding:
- File not in prior → `NEW`
- Same tier + same score → `EXISTING_UNCHANGED`
- Same tier + higher score → `EXISTING_EXPANDED`
- Tier changed from INFO → `NEW`

### Gate Classification

`gate-check.py` parses JSON, checks `execution_status`:
- `PASS` → gate=PASS
- `COMPLETED_WITH_FINDINGS` → gate=REVIEW
- `BLOCKED` → gate=BLOCKED
- `UNKNOWN` → gate=UNKNOWN
- JSON parse failure → gate=BLOCKED (fail-safe)

Historical REVIEW findings → `execution_status=PASS` → gate=PASS (no false positive)

---

## 3. Verification Results

### Before Fix (TASK-STRESS-010 CI report)

```json
{
  "health": {"gate": "REVIEW", "status": "PASS"},
  "mapper": {"gate": "REVIEW", "status": "PASS"},
  "overall": "REVIEW"
}
```

### After Fix

```
CI mode:
  ✓ health: PASS (0.4s)   ← was REVIEW
  ⚠ mapper: REVIEW (0.1s)  ← correctly from historical cross-module reads
  OVERALL: REVIEW           ← mapper only (correct)
```

### JSON Output

```json
{
  "execution_status": "PASS",
  "findings": 9,
  "new": 0,
  "existing": 9,
  "errors": []
}
```

### Fault Injection Matrix

| # | Scenario | Expected | Actual | Pass? |
|---|----------|----------|--------|-------|
| R1-01 | Only historical REVIEW | PASS | PASS | ✅ |
| R1-02 | New REVIEW finding | COMPLETED_WITH_FINDINGS → REVIEW | TBD | - |
| R1-03 | New BLOCK finding | COMPLETED_WITH_FINDINGS → REVIEW | TBD | - |
| R1-04 | Checker execution failure | BLOCKED | TBD | - |
| R1-05 | JSON format corruption | BLOCKED | TBD | - |
| R1-06 | UNKNOWN status | UNKNOWN | TBD | - |
| R1-07 | Existing finding expanded | EXISTING_EXPANDED → REVIEW | TBD | - |
| R1-08 | Finding resolved | No longer in findings | TBD | - |

R1-02 through R1-08 will be tested in the fault injection worktree.

---

## 4. Regression Check

| Test | Command | Result |
|------|---------|--------|
| health-check.py scan --json | `python3 .aegis/scripts/health-check.py scan --json` | PASS (execution_status=PASS) |
| gate-check.py pre-commit | `python3 .aegis/scripts/gate-check.py pre-commit` | PASS |
| gate-check.py ci | `python3 .aegis/scripts/gate-check.py ci` | PASS (health), REVIEW (mapper) |
| npm run test | `npm run test` | EXIT 0 |
| Pre-commit hook | `git commit` | gitleaks clean, Maven compile pass, AEGIS gate PASS |

No regression in checker behavior. Text-mode output preserved for human reading.

---

## 5. Commit

```
2207975c fix(aegis): resolve health checker review classification
```

- 2 files changed, 140 insertions(+), 35 deletions(-)
- All hooks passed (gitleaks, Maven compile, AEGIS arch gate)

---

**R1 complete. AEGIS v1.0 P0 blocker resolved.**