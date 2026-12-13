"""Checker protocol for the engine and the legacy gate-check command."""
from __future__ import annotations

import json
import logging
from typing import Any, Mapping, Optional

from .result import GateState

_LOG = logging.getLogger(__name__)
_REVIEW_MARKERS = {
    "arch": ("NEW_VIOLATION",),
    "baseline": ("NEW_BROKEN_REFERENCE", "EXISTING_EXPANDED"),
    "asset": ("NEW missing", "MISSING"),
    "mapper": ("ARCH_003_VIOLATION", "CROSS_MODULE"),
}


def classify_gate(check_name: str, check_result: Mapping[str, Any], mode: str) -> str:
    """Public legacy classification contract. BLOCK is normalized by the engine."""
    status = check_result.get("status", "UNKNOWN")
    if status in ("BLOCKED", "UNKNOWN", "SKIPPED", "FAIL", "BLOCK"):
        return status
    if status != "PASS":
        return GateState.UNKNOWN
    output = check_result.get("output", "")
    if check_name == "health":
        try:
            report = json.loads(output)
        except (ValueError, TypeError, RecursionError) as exc:
            _LOG.error("Invalid health report (%s), blocking", type(exc).__name__)
            return GateState.BLOCKED
        if not isinstance(report, dict):
            return GateState.BLOCKED
        execution = report.get("execution_status")
        if execution in ("COMPLETED", "PASS", "COMPLETED_CLEAN"):
            return GateState.PASS
        if execution == "COMPLETED_WITH_FINDINGS":
            return GateState.REVIEW
        # The legacy health adapter treats an in-report SKIP as non-blocking.
        # classify_execution independently checks the actual artifact status.
        if execution == "SKIPPED":
            return GateState.PASS
        if execution == "BLOCKED":
            return GateState.BLOCKED
        return GateState.BLOCKED if execution == "FAILED" else GateState.UNKNOWN
    if check_name == "arch" and "NEW_VIOLATION" in output and "WRITE" in output:
        return "BLOCK"
    if any(marker in output for marker in _REVIEW_MARKERS.get(check_name, ())):
        return GateState.REVIEW
    return GateState.PASS


def classify_execution(checker_id: str, *, mode: str, exit_code: int, stdout: str,
                       execution_status: Optional[str], scanned_files: Optional[int],
                       scan_checker: bool, required: bool, artifact_issues: list[str]
                       ) -> tuple[str, Optional[str]]:
    """Reconcile process, outcome and evidence. Invalid evidence takes precedence."""
    state = classify_gate(checker_id, {"status": "FAIL" if exit_code else "PASS",
                                      "output": stdout, "exit_code": exit_code}, mode)
    if state == "BLOCK":
        state = GateState.FAIL
    if artifact_issues:
        reason = "ARTIFACT_UNTRUSTED:" + ",".join(artifact_issues)
        if required or state == GateState.BLOCKED:
            return GateState.BLOCKED, reason
        return GateState.UNKNOWN, reason
    if execution_status == "BLOCKED":
        return GateState.BLOCKED, "CHECKER_BLOCKED"
    if execution_status == "UNKNOWN":
        return GateState.UNKNOWN, "CHECKER_UNKNOWN"
    if execution_status == "FAILED" and not exit_code:
        return GateState.BLOCKED, "CONTRADICTORY_CHECKER_STATUS"
    if execution_status == "SKIPPED" or state == GateState.SKIPPED:
        if required or scan_checker or exit_code:
            return GateState.BLOCKED, "UNVERIFIED_SKIP"
        return GateState.SKIPPED, "NOT_ADOPTED"
    if scan_checker and not exit_code and state in (GateState.PASS, GateState.REVIEW):
        if type(scanned_files) is not int or scanned_files < 0:
            return GateState.BLOCKED, "SCAN_COUNT_UNVERIFIED"
        if scanned_files == 0:
            return GateState.BLOCKED, "ZERO_SCAN"
    if execution_status == "COMPLETED_WITH_FINDINGS" and state == GateState.PASS:
        return GateState.REVIEW, "ADVISORY_FINDINGS"
    return state, None
