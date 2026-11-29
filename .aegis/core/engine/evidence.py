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
from typing import Any, Dict, List, Optional

from .result import CheckerOutcome, GovernanceResult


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
        "changed_files": [],
        "verification_evidence": {
            "trace_id": result.trace_id,
            "checkers": [o.to_dict() for o in result.outcomes],
            "config_digest": result.evidence.get("config_digest"),
        },
        "exceptions": list(result.issues),
        "final_status": result.overall,
    }


def write_evidence(evidence: Dict[str, Any], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    return out_path