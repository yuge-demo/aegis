"""Unified governance result model and gate aggregation (WP-H).

Six governance states (master-exec §WP-H), distinct from checker exit codes:

    PASS     — applicable checks ran and found nothing requiring attention.
    REVIEW   — non-blocking findings exist; a human/agent should look.
    FAIL     — a blocking violation was confirmed (ownership write, secret,
               build failure, breaking contract, ...).
    BLOCKED  — a REQUIRED check could not execute (tool missing, crash,
               timeout, zero-file scan). The result is not trustworthy.
    UNKNOWN  — a check ran but its outcome is indeterminate.
    SKIPPED  — a check is genuinely not applicable (e.g. MyBatis disabled).

Hard rule: execution failure / missing tool / zero scan is NEVER PASS. A
required checker that cannot run yields BLOCKED, which dominates aggregation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


DEBT_METRICS = ("debts_total", "resolved_count", "overdue_review_count", "reintroduced_status_count",
           "reintroduction_detected_count", "expired_exception_count")
TEST_SCOPE_GAP_STATES = ("UNKNOWN", "INCOMPLETE")


class GateState:
    PASS = "PASS"
    REVIEW = "REVIEW"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"
    SKIPPED = "SKIPPED"

    ALL = (PASS, REVIEW, FAIL, BLOCKED, UNKNOWN, SKIPPED)


# Worst-first precedence. BLOCKED dominates because an untrustworthy required
# check means we cannot assert anything about the whole. SKIPPED is benign only
# when the check is genuinely not applicable; a required check never SKIPS into
# PASS (the scheduler marks required+unavailable as BLOCKED instead).
GATE_PRECEDENCE: Tuple[str, ...] = (
    GateState.BLOCKED,
    GateState.FAIL,
    GateState.UNKNOWN,
    GateState.REVIEW,
    GateState.SKIPPED,
    GateState.PASS,
)


@dataclass(frozen=True)
class CheckerOutcome:
    """One checker's structured execution outcome (typed I/O, explicit errors)."""

    checker_id: str
    state: str                       # one of GateState.ALL
    required: bool = True
    applicable: bool = True
    exit_code: Optional[int] = None
    findings_count: int = 0
    blocking_count: int = 0
    review_count: int = 0
    unknown_count: int = 0
    scanned_files: Optional[int] = None
    elapsed_ms: Optional[int] = None
    reason: Optional[str] = None     # why BLOCKED/UNKNOWN/SKIPPED
    artifact: Optional[str] = None   # artifact relpath, when produced
    command: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)
    # R2 execution identity / evidence trustworthiness
    run_id: Optional[str] = None
    project_id: Optional[str] = None
    execution_status: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    artifact_digest: Optional[str] = None
    # R3: project-declared adoption (separate from intrinsic `required`).
    adopted: Optional[bool] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "checker_id": self.checker_id,
            "state": self.state,
            "required": self.required,
            "applicable": self.applicable,
            "exit_code": self.exit_code,
            "findings_count": self.findings_count,
            "blocking_count": self.blocking_count,
            "review_count": self.review_count,
            "unknown_count": self.unknown_count,
            "scanned_files": self.scanned_files,
            "elapsed_ms": self.elapsed_ms,
            "reason": self.reason,
            "artifact": self.artifact,
            "command": self.command,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "execution_status": self.execution_status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "artifact_digest": self.artifact_digest,
            "adopted": self.adopted,
        }


def aggregate_gate(outcomes: List[CheckerOutcome]) -> str:
    """Aggregate per-checker states into one overall gate (worst-first).

    A non-applicable / optional SKIPPED check does not block PASS. A required
    check that is BLOCKED/UNKNOWN/FAIL dominates. If every applicable check
    SKIPPED (nothing to govern), the overall is SKIPPED, never a false PASS.
    """
    states = [o.state for o in outcomes if o.applicable]
    if not states:
        return GateState.SKIPPED
    for candidate in GATE_PRECEDENCE:
        if candidate in states:
            # SKIPPED only wins when nothing else is present (all skipped).
            return candidate
    return GateState.SKIPPED


@dataclass(frozen=True)
class GovernanceResult:
    """The unified result of one governance run (WP-H §11/§12)."""

    project_id: str
    mode: str                        # full | incremental
    overall: str                     # GateState
    outcomes: Tuple[CheckerOutcome, ...]
    risk_tier: str                   # LOW | MEDIUM | HIGH | CRITICAL
    approval_required: bool = False
    approval_satisfied: bool = False
    findings: Tuple[Dict[str, Any], ...] = ()
    evidence: Dict[str, Any] = field(default_factory=dict)
    trace_id: Optional[str] = None
    issues: Tuple[str, ...] = ()
    run_id: Optional[str] = None

    @property
    def exit_code(self) -> int:
        if self.approval_required and not self.approval_satisfied:
            return 4
        return {
            GateState.PASS: 0, GateState.REVIEW: 0, GateState.SKIPPED: 0,
            GateState.FAIL: 2, GateState.BLOCKED: 3, GateState.UNKNOWN: 3,
        }.get(self.overall, 3)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "project_id": self.project_id,
            "mode": self.mode,
            "overall": self.overall,
            "exit_code": self.exit_code,
            "risk_tier": self.risk_tier,
            "approval_required": self.approval_required,
            "approval_satisfied": self.approval_satisfied,
            "outcomes": [o.to_dict() for o in self.outcomes],
            "findings": list(self.findings),
            "evidence": dict(self.evidence),
            "trace_id": self.trace_id,
            "issues": list(self.issues),
            "run_id": self.run_id,
        }
