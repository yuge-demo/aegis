"""Unified governance orchestrator (WP-H §1/§2/§6/§7/§8/§13, hardened by R1).

One entry point that loads project config, evaluates rule applicability,
schedules checkers (full or incremental), aggregates a unified gate, grades
risk (automatically from change evidence), checks a bound approval, and emits
evidence + trace. This is the real execution path behind `aegis run`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..loader import load_config_or_raise
from ..errors import ConfigValidationError
from .approval import (ApprovalRecord, ApprovalRequirement, approval_required,
                       validate_approval, AI_PRINCIPAL)
from .evidence import build_evidence, make_trace_id
from .artifact import new_run_id
from .registry import CheckerRegistry, default_registry, full_registry
from .result import GovernanceResult, GateState, aggregate_gate
from .risk import (assess_risk, identify_change_risk, load_risk_policy,
                   RiskPolicyError, RiskTier)
from .scheduler import schedule_checkers


def run_governance(config_path: Path, mode: str = "full",
                   only: Optional[List[str]] = None,
                   registry: Optional[CheckerRegistry] = None,
                   proposed_tier: str = "LOW",
                   triggered_hard_triggers: Optional[List[str]] = None,
                   acting_principal: str = AI_PRINCIPAL,
                   approval: Optional[ApprovalRecord] = None,
                   timeout: int = 120,
                   changed_files: Optional[List[str]] = None,
                   diff_text: str = "",
                   task_id: str = "",
                   scope: str = "",
                   auto_risk: bool = True) -> GovernanceResult:
    config = load_config_or_raise(config_path)
    project_root = Path(config.project_root)
    scripts_dir = Path(__file__).resolve().parent.parent.parent / "scripts"
    reg = registry or full_registry()
    run_id = new_run_id()

    technology = {
        k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                        else getattr(v, "enabled", False))}
        for k, v in config.technology.items()
    }
    outcomes = schedule_checkers(reg, scripts_dir, project_root, technology,
                                 mode="ci", timeout=timeout, only=only,
                                 run_id=run_id, project_id=config.project_id,
                                 adopted_domains=list(config.governance.adopted_domains))
    overall = aggregate_gate(outcomes)

    issues: List[str] = []
    policy_blocked = False
    try:
        policy = load_risk_policy()
        manual = list(triggered_hard_triggers or [])
        uncertain = False
        if auto_risk:
            ident = identify_change_risk(changed_files, diff_text, config.modules)
            # Auto-derived triggers are a floor; manual triggers may add, never
            # remove. The executing agent cannot lower the resulting tier.
            triggers = sorted(set(manual) | set(ident["triggers"]))
            uncertain = ident["uncertain"]
            issues.extend(f"RISK_EVIDENCE:{e}" for e in ident["evidence"])
        else:
            triggers = manual
        risk = assess_risk(proposed_tier, triggers, policy, uncertain=uncertain)
        tier = risk["effective_tier"]
        issues.extend(f"RISK_FORCED:{t}" for t in risk["forced_by"])
    except RiskPolicyError as exc:
        # Fail-closed: an untrustworthy policy / illegal proposal cannot yield a
        # trustworthy LOW. Block the run and default to the safer HIGH tier.
        policy_blocked = True
        tier = RiskTier.HIGH
        overall = GateState.BLOCKED
        issues.append(f"RISK_POLICY_BLOCKED:{exc.code}")

    requirement = ApprovalRequirement(
        tier=tier, action=f"governance:{mode}", scope=scope,
        project_id=config.project_id, task_id=task_id, bind=True)
    appr = validate_approval(approval, requirement, acting_principal)
    if requirement.required and not appr["satisfied"]:
        issues.extend(appr["issues"])

    evidence = build_evidence(config.project_id, mode, config_path,
                              outcomes, overall, tier, run_id=run_id)
    trace_id = make_trace_id(config.project_id, mode, evidence["config_digest"])
    evidence["trace_id"] = trace_id

    return GovernanceResult(
        project_id=config.project_id, mode=mode, overall=overall,
        outcomes=tuple(outcomes), risk_tier=tier,
        approval_required=requirement.required,
        approval_satisfied=appr["satisfied"] if requirement.required else True,
        evidence=evidence, trace_id=trace_id, issues=tuple(issues), run_id=run_id)
