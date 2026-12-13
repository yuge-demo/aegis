"""Unified evidence & trace assembly (WP-H §11/§12).

Every governance run produces a traceable evidence bundle: run identity, the
config digest, per-checker artifacts and outcomes, and a Development Trace
record compatible with workflows/development-trace.md. Evidence is derived from
real execution outcomes — never hand-authored PASS text.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List

from ..storage import atomic_write_text
from .result import CheckerOutcome, GovernanceResult

if TYPE_CHECKING:
    from ..models import ProjectConfig
    from .baseline_stage import BaselineStageResult
    from .decision import ApprovalDecision, ChangeAssessment
    from .execution import ScanExecution


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_trace_id(project_id: str, mode: str, config_digest: str) -> str:
    seed = f"{project_id}:{mode}:{config_digest}:{time.time_ns()}"
    return "trace-" + _digest(seed)[:16]


def build_evidence(project_id: str, mode: str, config_path: Path,
                   outcomes: List[CheckerOutcome],
                   overall: str, risk_tier: str,
                   run_id: str = "") -> Dict[str, Any]:
    config_text = ""
    if config_path.is_file():
        config_text = config_path.read_text(encoding="utf-8")
    config_digest = _digest(config_text)
    return {
        "schema": "aegis-evidence/1",
        "project_id": project_id,
        "run_id": run_id,
        "mode": mode,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "config_digest": config_digest,
        "overall_gate": overall,
        "risk_tier": risk_tier,
        "checkers": [o.to_dict() for o in outcomes],
        "artifacts": {o.checker_id: o.artifact for o in outcomes if o.artifact},
    }


def build_run_evidence(config: ProjectConfig, mode: str, execution: ScanExecution,
                       baseline: BaselineStageResult,
                       outcomes: List[CheckerOutcome], raw_overall: str, overall: str,
                       policy: list[str], change: ChangeAssessment, approval: ApprovalDecision) -> dict:
    """Serialize the final decision. Only explicitly public change fields leave the engine."""
    evidence = build_evidence(config.project_id, mode, config.config_file, outcomes,
                              overall, change.tier, run_id=execution.run_id)
    evidence["trace_id"] = make_trace_id(config.project_id, mode, evidence["config_digest"])
    for outcome in outcomes:
        if "cache" in outcome.raw:
            evidence["cache"] = outcome.raw["cache"]
    evidence["coverage"] = {o.checker_id: o.raw["coverage"] for o in outcomes if "coverage" in o.raw}
    evidence["baseline"] = baseline.to_evidence()
    evidence["source_gate"] = execution.source_gate.to_evidence()
    evidence["governance"] = {
        "mode": config.governance.mode,
        "observe_non_blocking": bool(config.governance.observe_non_blocking),
        "raw_overall": raw_overall, "final_overall": overall, "policy": list(policy),
    }
    evidence["approval"] = {
        "required": approval.required, "satisfied": approval.satisfied, "issues": list(approval.issues),
    }
    ev, trusted = change.evidence, execution.trusted_pr
    evidence["change_evidence"] = {
        **{key: ev.get(key, "") for key in (
            "base_sha", "head_sha", "pr_number", "repository_id", "repository",
            "workflow_run_id", "run_attempt", "trusted_core_sha")},
        "provenance": ev.get("provenance", trusted.get("provenance", "")),
        "uncertain": bool(ev.get("uncertain", False)),
        "trusted_pr_present": bool(trusted.get("present")),
        "trusted_pr_ok": bool(trusted.get("ok")),
        "trusted_pr_issues": list(trusted.get("issues") or []),
        "change_digest": change.digest, "files": list(ev.get("files") or []),
    }
    return evidence


def build_development_trace(result: GovernanceResult, task_id: str,
                            agent: str = "hermes") -> Dict[str, Any]:
    """A Development Trace record (workflows/development-trace.md)."""
    return {
        "task_id": task_id,
        "agent": agent,
        "project_id": result.project_id,
        "risk_tier": result.risk_tier,
        "mode": result.mode,
        "overall_gate": result.overall,
        "approval_required": result.approval_required,
        "approval_satisfied": result.approval_satisfied,
        "changed_files": list(result.evidence.get("change_evidence", {}).get("files", [])),
        "verification_evidence": {
            "trace_id": result.trace_id,
            "run_id": result.run_id,
            "checkers": [o.to_dict() for o in result.outcomes],
            "config_digest": result.evidence.get("config_digest"),
        },
        "exceptions": list(result.issues),
        "final_status": result.overall,
    }


def write_evidence(evidence: Dict[str, Any], out_path: Path) -> Path:
    atomic_write_text(out_path, json.dumps(evidence, indent=2, ensure_ascii=False))
    return out_path
