"""Public governance entry point and baseline-aware gate policy."""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, List, Optional

from ..baseline.model import SCAN_COMPLETE
from ..baseline.proposal import BASELINE_FORMAL
from ..finding.model import CHECKER_IDS
from ..health_cache import private_directory
from ..loader import load_config_or_raise
from ..models import ProjectConfig
from .change_evidence import load_trusted_pr_context
from .approval import AI_PRINCIPAL, ApprovalRecord, ApprovalRequirement
from .baseline_stage import run_baseline_compare
from .decision import ApprovalDecision, assess_change, resolve_approval
from .evidence import build_run_evidence
from .execution import execute_checks
from .history import publish_trace
from .registry import CheckerRegistry, full_registry
from .result import GateState, GovernanceResult, aggregate_gate

_VALID_GOVERNANCE_MODES = ("observe", "review", "enforce")


def apply_baseline_policy(*, raw_overall: str, outcomes: List[Any],
                          bl_stage: Any, governance: Any,
                          source_gate: Any) -> tuple:
    """WP-13 WP-03: baseline-aware final gate.

    Returns ``(final_state, reasons)``. Integrity failures are ALWAYS BLOCKED and
    are never relaxed by mode or by a baseline:
      * Source Gate active but not PASS;
      * the baseline scan is untrusted (bl_stage.block);
      * the raw aggregate is already BLOCKED.

    A non-core (domain) checker that is FAIL/BLOCKED/UNKNOWN is never
    baseline-exempt (security hard rules are not auto-waived by history).

    OBSERVE relaxes ordinary core findings to REVIEW only when the project
    EXPLICITLY opts in (``governance.observe_non_blocking``); absent that, the
    current strict gate is preserved (no silent relaxation).

    ENFORCE (and the legacy ``review`` mode) relaxes historical issues to REVIEW
    only when a TRUSTED formal baseline exists and the scan is COMPLETE and every
    current finding is comparably historical (UNCHANGED/EXISTING). NEW / EXPANDED
    / REOPENED stay FAIL; NOT_COMPARABLE / unresolved identity -> UNKNOWN; no
    trusted formal baseline -> strict FAIL (no historical exemption).
    """
    if (source_gate is not None and getattr(source_gate, "active", False)
            and getattr(source_gate, "state", None) != GateState.PASS):
        return GateState.BLOCKED, ["GATE_SOURCE_GATE_FAILED"]
    if getattr(bl_stage, "block", False):
        return GateState.BLOCKED, ["GATE_BASELINE_UNTRUSTED"]
    if raw_overall == GateState.BLOCKED:
        return GateState.BLOCKED, []
    mode = (getattr(governance, "mode", "observe") or "observe").lower()
    if mode not in _VALID_GOVERNANCE_MODES:
        return GateState.BLOCKED, [f"GATE_MODE_INVALID:{mode}"]

    core = set(CHECKER_IDS)
    if any(o.state in (GateState.FAIL, GateState.BLOCKED, GateState.UNKNOWN)
           for o in outcomes if o.checker_id not in core):
        return raw_overall, ["GATE_DOMAIN_NOT_EXEMPT"]

    if raw_overall not in (GateState.FAIL, GateState.REVIEW):
        return raw_overall, []

    if mode == "observe":
        if not bool(getattr(governance, "observe_non_blocking", False)):
            return raw_overall, ["GATE_OBSERVE_STRICT"]
        return GateState.REVIEW, ["GATE_OBSERVE_NON_BLOCKING"]

    view = getattr(bl_stage, "comparison", None) or {}
    counts = view.get("view_counts") or {}
    formal = getattr(bl_stage, "state", "") == BASELINE_FORMAL
    if not formal or view.get("scan_state") != SCAN_COMPLETE:
        return GateState.FAIL, ["GATE_NO_TRUSTED_BASELINE"]
    if (counts.get("NOT_COMPARABLE", 0) or counts.get("UNKNOWN", 0)
            or view.get("unresolved_scope")):
        return GateState.UNKNOWN, ["GATE_BASELINE_NOT_COMPARABLE"]
    if counts.get("NEW", 0) or counts.get("EXPANDED", 0) or counts.get("REOPENED", 0):
        return GateState.FAIL, ["GATE_NEW_OR_EXPANDED"]
    # Hard rules are never auto-waived by history.
    if any((f.get("severity") or "").upper() == "CRITICAL"
           for f in getattr(bl_stage, "findings", ()) or ()):
        return GateState.FAIL, ["GATE_HARD_RULE_NOT_EXEMPT"]
    return GateState.REVIEW, ["GATE_HISTORICAL_RELAXED"]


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
                   scope: str = "", agent: str = "aegis",
                   jobs: int = 1, cache_dir: Optional[Path] = None,
                   expected_config: Optional[ProjectConfig] = None) -> GovernanceResult:
    """Collect trusted inputs, execute checks, then decide and publish one result."""
    started = time.monotonic()
    config = load_config_or_raise(config_path)
    if expected_config is not None and expected_config != config:
        raise ValueError("workspace config changed after planning")
    if cache_dir is not None:
        if mode != "incremental" or config.source_root is not None or load_trusted_pr_context():
            raise ValueError("cache requires a local incremental scan")
        cache_dir = private_directory(cache_dir, config.project_root)
    execution = execute_checks(
        config, registry or full_registry(),
        Path(__file__).resolve().parents[2] / "scripts", only=only, timeout=timeout,
        jobs=jobs, cache_dir=cache_dir)
    source = execution.source_gate
    outcomes = list(execution.outcomes)
    baseline = run_baseline_compare(
        config, config.project_root, outcomes, execution.run_id, mode=mode, only=only,
        source_gate=source, source_manifest=execution.manifest, source_before=execution.source_before)
    if source.active:
        outcomes.append(source.to_outcome(execution.run_id, config.project_id))
    raw = aggregate_gate(outcomes)
    overall, policy = apply_baseline_policy(raw_overall=raw, outcomes=outcomes,
                                            bl_stage=baseline, governance=config.governance,
                                            source_gate=source)
    change = assess_change(config, execution.trusted_pr, proposed_tier=proposed_tier,
                           manual_triggers=triggered_hard_triggers,
                           changed_files=changed_files, diff_text=diff_text)
    requirement = ApprovalRequirement(tier=change.tier, action=f"governance:{mode}",
                                      scope=scope, project_id=config.project_id,
                                      task_id=task_id, bind=True)
    # Change evidence describes the workspace *after* the checks. Even a valid
    # signature for those bytes cannot authorize a scan over a different input.
    if requirement.required and (not source.pre_post_consistent or
                                 "BASELINE_SOURCE_CHANGED_DURING_SCAN" in baseline.issues):
        decision = ApprovalDecision(True, False, ("APPROVAL_SOURCE_CHANGED_DURING_SCAN",))
    else:
        decision = resolve_approval(config.project_root, requirement, approval, acting_principal, change)
    issues = [*baseline.issues, *policy, *(f"SOURCE_GATE:{i}" for i in source.issues),
              *change.issues, *decision.issues]
    if change.blocked:
        overall = GateState.BLOCKED
        policy.append("GATE_RISK_POLICY_BLOCKED")
    if decision.required and not decision.satisfied:
        overall = GateState.BLOCKED
        policy.append("GATE_APPROVAL_NOT_SATISFIED")

    evidence = build_run_evidence(config, mode, execution, baseline, outcomes,
                                  raw, overall, policy, change, decision)
    result = GovernanceResult(
        project_id=config.project_id, mode=mode, overall=overall, outcomes=tuple(outcomes),
        risk_tier=change.tier, approval_required=decision.required,
        approval_satisfied=decision.satisfied, findings=baseline.findings,
        evidence=evidence, trace_id=evidence["trace_id"], issues=tuple(issues),
        run_id=execution.run_id)
    if execution.outcomes and all(o.run_id == execution.run_id and o.project_id == config.project_id
                                  and o.reason != "RUN_DIRECTORY_UNAVAILABLE" for o in execution.outcomes):
        try:
            evidence["development_trace"] = publish_trace(
                config, result, task_id, agent, int((time.monotonic() - started) * 1000))
        except (OSError, RuntimeError, ValueError) as exc:
            logging.getLogger(__name__).error("Cannot publish trace (%s)", type(exc).__name__)
            evidence["overall_gate"] = evidence["governance"]["final_overall"] = GateState.BLOCKED
            evidence["governance"]["policy"].append("TRACE_WRITE_FAILED")
            return replace(result, overall=GateState.BLOCKED, issues=(*result.issues, "TRACE_WRITE_FAILED"))
    return result
