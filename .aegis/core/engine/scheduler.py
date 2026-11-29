"""Checker scheduling with fail-closed execution semantics (WP-H §4/§5).

Runs each registered checker as a real subprocess, captures structured output,
and maps it to a unified CheckerOutcome. Classification is REUSED from
gate-check.classify_gate (EQ-05 single authority) — the engine normalizes the
legacy BLOCK token to FAIL but never invents a parallel classification scheme.

Fail-closed rules (master-exec §WP-H):
  * required checker script missing        -> BLOCKED (TOOL_MISSING)
  * subprocess crash / timeout             -> BLOCKED (EXECUTION_FAILED)
  * scan checker, exit 0, zero files       -> BLOCKED (ZERO_SCAN)
  * artifact execution_status BLOCKED/UNKNOWN -> that state
  * genuinely not applicable               -> SKIPPED (never a false PASS)
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .registry import CheckerRegistry, CheckerSpec
from .result import CheckerOutcome, GateState

_GATE_CLASSIFY = None


def _classify_fn(scripts_dir: Path):
    """Load gate-check.classify_gate once (reuse, do not reimplement)."""
    global _GATE_CLASSIFY
    if _GATE_CLASSIFY is not None:
        return _GATE_CLASSIFY
    path = scripts_dir / "gate-check.py"
    spec = importlib.util.spec_from_file_location("aegis_gate_check", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load gate-check classifier from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _GATE_CLASSIFY = mod.classify_gate
    return _GATE_CLASSIFY


def _normalize(state: str) -> str:
    # gate-check uses BLOCK for confirmed blocking violations; the unified
    # 6-state model calls that FAIL. Everything else passes through.
    return GateState.FAIL if state == "BLOCK" else state


def _read_artifact(project_root: Path, relpath: Optional[str]) -> Optional[dict]:
    if not relpath:
        return None
    p = project_root / relpath
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _artifact_counts(art: dict) -> Dict[str, Any]:
    summary = art.get("summary") or {}
    findings = art.get("findings") or []
    scanned = summary.get("scanned_files")
    if scanned is None:
        scanned = summary.get("discovered_files")
    if scanned is None:
        scanned = art.get("scanned_files")
    return {
        "findings_count": len(findings) if isinstance(findings, list) else summary.get("total_findings", 0),
        "unknown_count": summary.get("unknown_count", 0),
        "scanned_files": scanned,
        "execution_status": art.get("execution_status") or summary.get("execution_status"),
    }


def run_checker(spec: CheckerSpec, scripts_dir: Path, project_root: Path,
                technology: Dict[str, Any], mode: str = "ci",
                timeout: int = 120) -> CheckerOutcome:
    base = dict(checker_id=spec.checker_id, required=spec.required)

    if not spec.applicable(technology):
        return CheckerOutcome(state=GateState.SKIPPED, applicable=False,
                              reason="NOT_APPLICABLE", **base)

    script_path = scripts_dir / spec.script
    if not script_path.is_file():
        state = GateState.BLOCKED if spec.required else GateState.SKIPPED
        return CheckerOutcome(state=state, reason="TOOL_MISSING",
                              command=spec.script, **base)

    cmd = ["python3", str(script_path), *spec.args,
           "--config", str(project_root / ".aegis" / "aegis-project.yaml")]
    # arch-check / health-check accept --config; some checkers default to cwd.
    # We pass --config uniformly; checkers that ignore it still run on cwd.
    start = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, cwd=str(project_root))
    except subprocess.TimeoutExpired:
        state = GateState.BLOCKED if spec.required else GateState.UNKNOWN
        return CheckerOutcome(state=state, reason="EXECUTION_TIMEOUT",
                              elapsed_ms=int((time.time() - start) * 1000),
                              command=" ".join(cmd), **base)
    except OSError as exc:
        state = GateState.BLOCKED if spec.required else GateState.UNKNOWN
        return CheckerOutcome(state=state, reason=f"EXECUTION_FAILED:{exc}",
                              command=" ".join(cmd), **base)
    elapsed = int((time.time() - start) * 1000)

    classify = _classify_fn(scripts_dir)
    status = "PASS" if proc.returncode == 0 else "FAIL"
    cr = {"status": status, "output": proc.stdout[:5000],
          "stderr": proc.stderr[:2000], "exit_code": proc.returncode}
    state = _normalize(classify(spec.checker_id, cr, mode))

    art = _read_artifact(project_root, spec.artifact_relpath)
    counts: Dict[str, Any] = {}
    reason = None
    if art is not None:
        counts = _artifact_counts(art)
        exec_status = counts.get("execution_status")
        if exec_status == "BLOCKED":
            state, reason = GateState.BLOCKED, "CHECKER_BLOCKED"
        elif exec_status == "UNKNOWN":
            state, reason = GateState.UNKNOWN, "CHECKER_UNKNOWN"
        elif exec_status == "SKIPPED" and state == GateState.PASS:
            state, reason = GateState.SKIPPED, "NOT_ADOPTED"
        elif (exec_status == "COMPLETED_WITH_FINDINGS"
              and state == GateState.PASS):
            # Advisory (non-blocking) findings surface as REVIEW, never a
            # silent PASS — same semantics gate-check uses for health.
            state, reason = GateState.REVIEW, "ADVISORY_FINDINGS"
        # Fail-closed: a scan checker that scanned zero files cannot PASS.
        if (spec.scan_checker and proc.returncode == 0
                and counts.get("scanned_files") == 0
                and state == GateState.PASS):
            state, reason = GateState.BLOCKED, "ZERO_SCAN"

    return CheckerOutcome(
        state=state, exit_code=proc.returncode, elapsed_ms=elapsed,
        findings_count=counts.get("findings_count", 0),
        unknown_count=counts.get("unknown_count", 0),
        scanned_files=counts.get("scanned_files"),
        reason=reason, artifact=spec.artifact_relpath if art else None,
        command=" ".join(cmd), raw={"stdout": proc.stdout[:5000]}, **base)


def schedule_checkers(registry: CheckerRegistry, scripts_dir: Path,
                      project_root: Path, technology: Dict[str, Any],
                      mode: str = "ci", timeout: int = 120,
                      only: Optional[List[str]] = None) -> List[CheckerOutcome]:
    """Run all applicable checkers (or a named subset for incremental runs)."""
    outcomes: List[CheckerOutcome] = []
    for spec in registry.all():
        if only is not None and spec.checker_id not in only:
            continue
        outcomes.append(run_checker(spec, scripts_dir, project_root,
                                    technology, mode, timeout))
    return outcomes