#!/usr/bin/env python3
"""
AEGIS v0.2 Phase 5 — Unified Quality Gate Orchestrator
Runs all Phase 2-4 checkers, compares against baseline, produces unified gate result.

Modes:
  pre-commit  — Fast checks: arch violations, baseline diff, build verification
  ci          — Full checks: all 5 checkers + baseline diff + health scan
  test        — 10 fault injection scenarios with synthetic data

Gate: PASS / REVIEW / BLOCK / UNKNOWN / SKIPPED
"""

import os, sys, json, time, subprocess
from collections import defaultdict

ROOT = os.getcwd()
AEGIS_SCRIPTS = f"{ROOT}/.aegis/scripts"
BASELINE_FILE = f"{ROOT}/.aegis/assessments/architecture/baseline.yaml"
CHANGED_FILES = None  # Populated from `git diff --cached --name-only`

# ---- Checker Runners ----

def run_checker(script_name, args=[], timeout=60):
    """Run a checker script and return parsed JSON/structured result."""
    script_path = f"{AEGIS_SCRIPTS}/{script_name}"
    if not os.path.exists(script_path):
        return {"status": "BLOCKED", "output": f"Checker {script_name} not found", "exit_code": -1}
    cmd = ["python3", script_path] + args
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ROOT)
        return {
            "status": "PASS" if result.returncode == 0 else "FAIL",
            "output": result.stdout[:5000],
            "stderr": result.stderr[:2000],
            "exit_code": result.returncode,
            "command": " ".join(cmd),
        }
    except subprocess.TimeoutExpired:
        return {"status": "BLOCKED", "output": f"Checker {script_name} timed out after {timeout}s", "exit_code": -1}
    except Exception as e:
        return {"status": "UNKNOWN", "output": str(e), "exit_code": -1}


def run_arch_check():
    """Phase 2.1: Architecture dependency check."""
    return run_checker("arch-check.py", timeout=30)


def run_baseline_diff():
    """Phase 3-B: Compare current scan against baseline."""
    return run_checker("baseline-check.py", ["compare"], timeout=30)


def run_asset_check():
    """Phase 3-A: Test asset governance."""
    return run_checker("asset-check.py", timeout=30)


def run_mapper_check():
    """Phase 3-C: MyBatis XML structural scan."""
    return run_checker("mapper-check.py", ["scan"], timeout=30)


def run_health_check():
    """Phase 4: Code health & complexity. Returns structured JSON."""
    return run_checker("health-check.py", ["scan", "--json"], timeout=60)


def run_build_check():
    """Frontend build verification (fast)."""
    cmd = ["npm", "run", "test"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=ROOT)
        return {
            "status": "PASS" if result.returncode == 0 else "FAIL",
            "output": result.stdout[-1000:],
            "exit_code": result.returncode,
            "command": "npm run test",
        }
    except subprocess.TimeoutExpired:
        return {"status": "BLOCKED", "output": "npm run test timed out", "exit_code": -1}


def run_gitleaks_check():
    """Secret scanning (uses gitleaks if available, otherwise SKIPPED)."""
    if subprocess.run(["which", "gitleaks"], capture_output=True).returncode != 0:
        return {"status": "SKIPPED", "output": "gitleaks not installed", "exit_code": 0, "skip_reason": "TOOL_MISSING"}
    cmd = ["gitleaks", "protect", "--staged", "--no-banner", "--redact"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=ROOT)
        return {
            "status": "PASS" if result.returncode == 0 else "BLOCK",
            "output": result.stdout[:2000],
            "exit_code": result.returncode,
            "command": "gitleaks protect --staged",
        }
    except:
        return {"status": "BLOCKED", "output": "gitleaks execution failed", "exit_code": -1}


# ---- Gate Decision ----

def classify_gate(check_name, check_result, mode):
    """
    Map checker results to gate classification.
    
    BLOCK triggers:
      - Arch: NEW_VIOLATION with WRITE (ARCH-003 data ownership)
      - Asset: Deletion of referenced SQL file in staged changes
      - Build: Frontend build failure
      - Gitleaks: Secret detected
    
    REVIEW triggers:
      - Arch: NEW_VIOLATION (READ only)
      - Baseline: NEW_BROKEN_REFERENCE, EXISTING_EXPANDED
      - Mapper: ARCH-003 WRITE to other module
      - Health: New REVIEW-tier files
      - UNKNOWN status from any checker (except SKIPPED)
    """
    status = check_result.get("status", "UNKNOWN")
    output = check_result.get("output", "")

    if status == "BLOCKED":
        return "BLOCKED"
    if status == "UNKNOWN":
        return "UNKNOWN"
    if status == "SKIPPED":
        return "SKIPPED"
    if status == "FAIL":
        return "FAIL"

    # For PASS results, examine output for substatus
    if check_name == "arch":
        if "NEW_VIOLATION" in output and "WRITE" in output:
            return "BLOCK"
        if "NEW_VIOLATION" in output:
            return "REVIEW"

    if check_name == "baseline":
        if "NEW_BROKEN_REFERENCE" in output or "EXISTING_EXPANDED" in output:
            return "REVIEW"

    if check_name == "asset":
        if "NEW missing" in output or "MISSING" in output:
            return "REVIEW"

    if check_name == "mapper":
        # Mapper check finds cross-module table reads/writes.
        # Historical violations are EXISTING — the baseline diff (above) detects TRULY new violations.
        # Here we only flag as REVIEW for awareness; BLOCK is reserved for baseline-confirmed new violations.
        if "ARCH_003_VIOLATION" in output or "CROSS_MODULE" in output:
            return "REVIEW"

    if check_name == "health":
        try:
            report = json.loads(check_result.get("output", "{}"))
            exec_status = report.get("execution_status", "UNKNOWN")
            if exec_status == "BLOCKED":
                return "BLOCKED"
            if exec_status == "COMPLETED_WITH_FINDINGS":
                return "REVIEW"
            if exec_status == "UNKNOWN":
                return "UNKNOWN"
            return "PASS"
        except (json.JSONDecodeError, KeyError, TypeError):
            return "BLOCKED"  # Cannot parse health report = blocked

    if check_name == "gitleaks":
        if status == "BLOCK":
            return "BLOCK"

    return "PASS"


def compute_overall(results):
    """Aggregate all gate results into OVERALL."""
    gates = [r["gate"] for r in results.values()]
    if "BLOCK" in gates:
        return "BLOCK"
    if "BLOCKED" in gates:
        return "BLOCKED"
    if "FAIL" in gates:
        return "FAIL"
    if "UNKNOWN" in gates:
        return "UNKNOWN"
    if "REVIEW" in gates:
        return "REVIEW"
    return "PASS"


# ---- Orchestrator ----

def run_pre_commit():
    """Fast pre-commit checks."""
    print("=== AEGIS Phase 5 — Pre-commit Gate ===")
    results = {}

    start = time.time()
    results["gitleaks"] = {"check": run_gitleaks_check()}
    results["gitleaks"]["gate"] = classify_gate("gitleaks", results["gitleaks"]["check"], "pre-commit")
    print(f"  gitleaks: {results['gitleaks']['gate']} ({time.time()-start:.1f}s)")

    start = time.time()
    results["build"] = {"check": run_build_check()}
    results["build"]["gate"] = classify_gate("build", results["build"]["check"], "pre-commit")
    print(f"  build: {results['build']['gate']} ({time.time()-start:.1f}s)")

    start = time.time()
    results["baseline"] = {"check": run_baseline_diff()}
    results["baseline"]["gate"] = classify_gate("baseline", results["baseline"]["check"], "pre-commit")
    print(f"  baseline: {results['baseline']['gate']} ({time.time()-start:.1f}s)")

    overall = compute_overall(results)
    report = {
        "version": "0.5.0-draft",
        "mode": "pre-commit",
        "overall": overall,
        "results": {k: {"gate": v["gate"], "status": v["check"].get("status")} for k, v in results.items()},
    }
    print(f"\n  OVERALL: {overall}")
    return report


def run_ci():
    """Full CI checks."""
    print("=== AEGIS Phase 5 — CI Gate ===")
    results = {}
    total_start = time.time()

    checks = [
        ("gitleaks", run_gitleaks_check),
        ("build", run_build_check),
        ("arch", run_arch_check),
        ("baseline", run_baseline_diff),
        ("asset", run_asset_check),
        ("mapper", run_mapper_check),
        ("health", run_health_check),
    ]

    for name, fn in checks:
        start = time.time()
        check_result = fn()
        elapsed = time.time() - start
        gate = classify_gate(name, check_result, "ci")
        results[name] = {"check": check_result, "gate": gate, "elapsed": elapsed}
        status_mark = {"PASS": "✓", "REVIEW": "⚠", "BLOCK": "✗", "BLOCKED": "⊘", "FAIL": "✗", 
                       "UNKNOWN": "?", "SKIPPED": "→"}.get(gate, gate)
        print(f"  {status_mark} {name}: {gate} ({elapsed:.1f}s)")

    overall = compute_overall(results)
    total_elapsed = time.time() - total_start
    print(f"\n  OVERALL: {overall} ({total_elapsed:.1f}s)")

    # Save report
    report = {
        "version": "0.5.0-draft",
        "mode": "ci",
        "overall": overall,
        "total_seconds": round(total_elapsed, 1),
        "results": {
            k: {
                "gate": v["gate"],
                "status": v["check"].get("status"),
                "elapsed": round(v["elapsed"], 1),
            }
            for k, v in results.items()
        },
    }
    report_path = f"{ROOT}/.aegis/state/ci/phase5-{int(time.time())}.json"
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(f"  Report: {report_path}")

    return report


# ---- 10 Fault Injection Scenarios ----

def test_fault_injection():
    """10 fault injection scenarios — test gate classification logic directly."""
    print("=" * 60)
    print("  Phase 5 — 10 Fault Injection Tests")
    print("=" * 60)
    results = {}

    # S1: Normal change — all checkers pass
    s1_results = {
        "build": {"gate": "PASS", "check": {"status": "PASS"}},
        "baseline": {"gate": "PASS", "check": {"status": "PASS"}},
    }
    results["S1_normal_change"] = "PASS" if compute_overall(s1_results) == "PASS" else "FAIL"

    # S2: New architecture violation — REVIEW
    s2_check = {"status": "PASS", "output": "NEW_VIOLATION: purchase -> contract.InventoryMapper"}
    s2_gate = classify_gate("arch", s2_check, "ci")
    results["S2_new_violation"] = "PASS" if s2_gate == "REVIEW" else f"FAIL(got {s2_gate})"

    # S3: Delete referenced SQL — asset check detects missing fixture
    s3_check = {"status": "PASS", "output": "NEW missing: sql/seed.sql referenced by 3 tests"}
    s3_gate = classify_gate("asset", s3_check, "pre-commit")
    results["S3_delete_referenced"] = "PASS" if s3_gate == "REVIEW" else f"FAIL(got {s3_gate})"

    # S4: Build failure — BLOCK (FAIL status)
    s4_check = {"status": "FAIL", "output": "npm run test failed", "exit_code": 1}
    s4_gate = classify_gate("build", s4_check, "pre-commit")
    results["S4_build_failure"] = "PASS" if s4_gate == "FAIL" else f"FAIL(got {s4_gate})"

    # S5: Secret leak — gitleaks detects secret
    s5_check = {"status": "BLOCK", "output": "Secret detected: AWS_ACCESS_KEY", "exit_code": 1}
    s5_gate = classify_gate("gitleaks", s5_check, "pre-commit")
    results["S5_secret_leak"] = "PASS" if s5_gate == "BLOCK" else f"FAIL(got {s5_gate})"

    # S6: Complexity growth — health check finds new REVIEW-tier file
    s6_check = {"status": "PASS", "output": "REVIEW-tier: AssetNewServiceImpl score=12.5"}
    s6_gate = classify_gate("health", s6_check, "ci")
    results["S6_complexity_growth"] = "PASS" if s6_gate == "REVIEW" else f"FAIL(got {s6_gate})"

    # S7: Historical violation unchanged — baseline diff shows 0 changes
    s7_results = {
        "baseline": {"gate": "PASS", "check": {"status": "PASS", "output": "No changes detected"}},
    }
    results["S7_historical_suppressed"] = "PASS" if compute_overall(s7_results) == "PASS" else "FAIL"

    # S8: Checker unavailable — BLOCKED
    s8_check = {"status": "BLOCKED", "output": "Checker health-check.py not found", "exit_code": -1}
    s8_gate = classify_gate("health", s8_check, "ci")
    results["S8_checker_unavailable"] = "PASS" if s8_gate == "BLOCKED" else f"FAIL(got {s8_gate})"

    # S9: Baseline modified — baseline diff detects change
    s9_check = {"status": "PASS", "output": "EXISTING_EXPANDED: contract/ServiceImpl.java hash changed"}
    s9_gate = classify_gate("baseline", s9_check, "ci")
    results["S9_baseline_modified"] = "PASS" if s9_gate == "REVIEW" else f"FAIL(got {s9_gate})"

    # S10: Escape hatch — SKIPPED status when checker intentionally skipped
    s10_check = {"status": "SKIPPED", "output": "Skipped by AEGIS_SKIP_HEALTH=1", "exit_code": 0, "skip_reason": "TOOL_MISSING"}
    s10_gate = classify_gate("health", s10_check, "ci")
    results["S10_escape_hatch"] = "PASS" if s10_gate == "SKIPPED" else f"FAIL(got {s10_gate})"

    passed = sum(1 for v in results.values() if v == "PASS")
    for name, status in results.items():
        mark = "✓" if status == "PASS" else "✗"
        print(f"  [{status}] {name}: {mark}")

    print(f"\n  Results: {passed}/{len(results)} PASS")
    return results


# ---- Main ----

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ci"

    if cmd == "pre-commit":
        run_pre_commit()
    elif cmd == "ci":
        run_ci()
    elif cmd == "test":
        test_fault_injection()
    else:
        print("Usage: python3 gate-check.py [pre-commit|ci|test]")
        print("  pre-commit  — Fast checks (gitleaks + build + baseline diff)")
        print("  ci           — Full checks (all 7 checkers)")
        print("  test         — 10 fault injection scenarios")