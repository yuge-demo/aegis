"""Unified governance orchestrator (WP-H §1/§2/§6/§7/§8/§13).

One entry point that loads project config, evaluates rule applicability,
schedules checkers (full or incremental), aggregates a unified gate, grades
risk, checks approval, and emits evidence + trace. This is the real execution
path behind `aegis run` — not a shell wrapper.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..loader import load_config_or_raise
from ..errors import ConfigValidationError
from .approval import (ApprovalRecord, ApprovalRequirement, approval_required,
                       validate_approval, AI_PRINCIPAL)
from .evidence import build_evidence, make_trace_id
from .registry import CheckerRegistry, default_registry, full_registry
from .result import GovernanceResult, aggregate_gate
from .risk import assess_risk
from .scheduler import schedule_checkers


def run_governance(config_path: Path, mode: str = "full",
                   only: Optional[List[str]] = None,
                   registry: Optional[CheckerRegistry] = None,
                   proposed_tier: str = "LOW",
                   triggered_hard_triggers: Optional[List[str]] = None,
                   acting_principal: str = AI_PRINCIPAL,
                   approval: Optional[ApprovalRecord] = None,
                   timeout: int = 120) -> GovernanceResult:
    config = load_config_or_raise(config_path)
    project_root = Path(config.project_root)
    scripts_dir = Path(__file__).resolve().parent.parent.parent / "scripts"
    reg = registry or full_registry()

    technology = {
        k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                        else getattr(v, "enabled", False))}
        for k, v in config.technology.items()
    }
    outcomes = schedule_checkers(reg, scripts_dir, project_root, technology,
                                 mode="ci", timeout=timeout, only=only)
    overall = aggregate_gate(outcomes)

    risk = assess_risk(proposed_tier, triggered_hard_triggers or [])
    tier = risk["effective_tier"]
    requirement = ApprovalRequirement(tier=tier, action=f"governance:{mode}")
    appr = validate_approval(approval, requirement, acting_principal)

    issues = list(risk["forced_by"] and [f"RISK_FORCED:{t}" for t in risk["forced_by"]] or [])
    if requirement.required and not appr["satisfied"]:
        issues.extend(appr["issues"])

    evidence = build_evidence(config.project_id, mode, config_path,
                              outcomes, overall, tier)
    trace_id = make_trace_id(config.project_id, mode, evidence["config_digest"])

    return GovernanceResult(
        project_id=config.project_id, mode=mode, overall=overall,
        outcomes=tuple(outcomes), risk_tier=tier,
        approval_required=requirement.required,
        approval_satisfied=appr["satisfied"] if requirement.required else True,
        evidence=evidence, trace_id=trace_id, issues=tuple(issues))