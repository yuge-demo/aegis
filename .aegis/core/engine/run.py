"""Unified governance orchestrator (WP-H §1/§2/§6/§7/§8/§13, hardened by R1).

One entry point that loads project config, evaluates rule applicability,
schedules checkers (full or incremental), aggregates a unified gate, grades
risk (automatically from change evidence), checks a bound approval, and emits
evidence + trace. This is the real execution path behind `aegis run`.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..loader import load_config_or_raise
from ..errors import ConfigValidationError
from .approval import (ApprovalRecord, ApprovalRequirement, approval_required,
                       validate_approval, AI_PRINCIPAL)
from .approval_trust import (load_trust_context, TrustRoot, ApprovalLedger,
                             load_approval_policy, LedgerError)
from .evidence import build_evidence, make_trace_id
from .artifact import new_run_id
from .registry import CheckerRegistry, default_registry, full_registry
from .result import GovernanceResult, GateState, aggregate_gate
from .risk import (assess_risk, identify_change_risk, resolve_change_evidence,
                   change_evidence_digest, load_risk_policy, RiskPolicyError, RiskTier)
from .scheduler import schedule_checkers
from .baseline_stage import run_baseline_compare
from .change_evidence import build_trusted_change_evidence
from .source_pipeline import begin_source_scan, finalize_source_scan
from ..finding.model import CHECKER_IDS
from ..baseline.proposal import BASELINE_FORMAL
from ..baseline.model import SCAN_COMPLETE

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
                   scope: str = "") -> GovernanceResult:
    config = load_config_or_raise(config_path)
    project_root = Path(config.project_root)
    scripts_dir = Path(__file__).resolve().parent.parent.parent / "scripts"
    reg = registry or full_registry()
    run_id = new_run_id()

    # WP-01: Trusted Change Evidence Provider — authoritative PR base..head change
    # set from the trusted runner (None in local single-root mode). Computed once
    # so risk grading, artifact binding and the evidence bundle share one identity.
    trusted_pr = build_trusted_change_evidence(project_root)
    # WP-02: pre-scan Source Manifest + trusted source context. In PR mode the
    # scheduler binds a source_integrity block onto each artifact; in local mode
    # pre_manifest is None and the historical path is untouched.
    pre_manifest = begin_source_scan(config)
    source_context = None
    if pre_manifest is not None:
        source_context = {
            "manifest": pre_manifest,
            "source_root": config.source_root,
            "trusted_core_sha": trusted_pr.get("trusted_core_sha") or "",
            "source_commit_sha": trusted_pr.get("head_sha") or "",
            "pr_number": trusted_pr.get("pr_number") or "",
            "repository_id": trusted_pr.get("repository_id") or "",
            "base_sha": trusted_pr.get("base_sha") or "",
        }

    technology = {
        k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                        else getattr(v, "enabled", False))}
        for k, v in config.technology.items()
    }
    outcomes = schedule_checkers(reg, scripts_dir, project_root, technology,
                                 mode="ci", timeout=timeout, only=only,
                                 run_id=run_id, project_id=config.project_id,
                                 adopted_domains=list(config.governance.adopted_domains),
                                 source_context=source_context)
    # WP-02: Source Gate — post-scan consistency + artifact identity + coverage.
    # Computed before the baseline so a failed Source Gate binds the baseline too.
    source_gate = finalize_source_scan(config, run_id, outcomes, pre_manifest,
                                       trusted_pr=trusted_pr)
    # WP-02 §F / WP-06: real scan -> Artifact verification (scheduler) -> Scan
    # Manifest -> Baseline Compare (bound to the Source Gate) -> Finding
    # aggregation -> Gate. Read-only w.r.t. the formal baseline; fail-closed when
    # scan evidence is untrusted.
    bl_stage = run_baseline_compare(config, project_root, outcomes, run_id,
                                    mode=mode, only=only, source_gate=source_gate,
                                    source_manifest=pre_manifest)
    # Injected as a REQUIRED synthetic outcome so it actually changes the final Gate.
    if source_gate.active:
        outcomes.append(source_gate.to_outcome(run_id, config.project_id))
    raw_overall = aggregate_gate(outcomes)
    overall, gate_reasons = apply_baseline_policy(
        raw_overall=raw_overall, outcomes=outcomes, bl_stage=bl_stage,
        governance=config.governance, source_gate=source_gate)

    issues: List[str] = []
    issues.extend(bl_stage.issues)
    issues.extend(gate_reasons)
    issues.extend(f"SOURCE_GATE:{i}" for i in source_gate.issues)
    policy_blocked = False
    expected_change_digest = ""
    change_ev: Dict[str, Any] = {}
    try:
        policy = load_risk_policy()
        manual = list(triggered_hard_triggers or [])
        # R1-A: automatic risk identification is mandatory and cannot be disabled
        # by the caller. Evidence is grounded in the trusted Git state; supplied
        # changed-files/diff are only a floor unioned with real Git changes, so an
        # empty/forged claim can never hide a HIGH/CRITICAL change. Unverifiable
        # scope (no Git baseline) is uncertain -> safer tier.
        ev = resolve_change_evidence(project_root, changed_files, diff_text,
                                     trusted_pr=trusted_pr)
        change_ev = ev
        expected_change_digest = change_evidence_digest(ev)
        ident = identify_change_risk(ev["files"], ev["diff"], config.modules)
        triggers = sorted(set(manual) | set(ident["triggers"]))
        uncertain = ev["uncertain"] or ident["uncertain"]
        issues.extend(f"RISK_EVIDENCE:{e}" for e in ident["evidence"])
        issues.append(f"RISK_EVIDENCE_PROVENANCE:{ev['provenance']}")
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
    # R1-B TRUST ROOT: the trusted approver public keys and the anti-replay /
    # revocation ledger come from EXTERNAL protected sources (CI secrets / OS
    # key store / approval service) injected via environment — NEVER from the
    # agent-editable project config. The project approval-trust.yaml is at most a
    # public-key declaration, not the authority. Missing/unverifiable trust root
    # or ledger => HIGH/CRITICAL stay BLOCKED (fail-closed).
    # F1: the trust root + ledger reference come from the ATTESTED runner-injected
    # TrustContext, never plain project config or an unattested agent env variable.
    ctx = load_trust_context(project_root=project_root)
    trust_root = TrustRoot(ctx.keys, ctx.provenance, ctx.ok, ctx.revoked)
    ledger = ApprovalLedger(ctx.ledger_path, project_root)
    appr = validate_approval(approval, requirement, acting_principal,
                             trust_root=trust_root, ledger=ledger,
                             expected_change_digest=expected_change_digest,
                             policy=load_approval_policy())
    # R1-B-04: a satisfied high-risk approval is single-use — record consumption
    # in the protected ledger so it cannot be replayed. A write failure fails closed.
    if requirement.required and appr["satisfied"] and ledger.available and approval:
        try:
            ledger.consume(approval.approval_id, approval.nonce, requirement.action,
                           expected_change_digest, approval.approver, time.time())
        except LedgerError:
            appr["satisfied"] = False
            appr["issues"].append("APPROVAL_LEDGER_WRITE_FAILED")
    if requirement.required and not appr["satisfied"]:
        issues.extend(appr["issues"])

    evidence = build_evidence(config.project_id, mode, config_path,
                              outcomes, overall, tier, run_id=run_id)
    trace_id = make_trace_id(config.project_id, mode, evidence["config_digest"])
    evidence["trace_id"] = trace_id
    evidence["baseline"] = bl_stage.to_evidence()
    evidence["source_gate"] = source_gate.to_evidence()
    # WP-13 WP-03: disclose the governance mode and the baseline-aware policy
    # decision so a REVIEW is never mistaken for "everything PASSED".
    evidence["governance"] = {
        "mode": config.governance.mode,
        "observe_non_blocking": bool(config.governance.observe_non_blocking),
        "raw_overall": raw_overall,
        "final_overall": overall,
        "policy": list(gate_reasons),
    }
    # WP-01: bind the trusted change-evidence identity into the evidence bundle so
    # the run proves WHICH trusted change set it graded (base/head SHA, PR, repo).
    evidence["change_evidence"] = {
        "provenance": change_ev.get("provenance", trusted_pr.get("provenance", "")),
        "uncertain": bool(change_ev.get("uncertain", False)),
        "base_sha": change_ev.get("base_sha", ""),
        "head_sha": change_ev.get("head_sha", ""),
        "pr_number": change_ev.get("pr_number", ""),
        "repository_id": change_ev.get("repository_id", ""),
        "repository": change_ev.get("repository", ""),
        "workflow_run_id": change_ev.get("workflow_run_id", ""),
        "run_attempt": change_ev.get("run_attempt", ""),
        "trusted_core_sha": change_ev.get("trusted_core_sha", ""),
        "trusted_pr_present": bool(trusted_pr.get("present")),
        "trusted_pr_ok": bool(trusted_pr.get("ok")),
        "trusted_pr_issues": list(trusted_pr.get("issues") or []),
        "change_digest": expected_change_digest,
        # WP-01/08: the authoritative trusted change set summary (base..head union
        # floor) so the run proves WHICH files it graded, not just the identity.
        "files": list(change_ev.get("files") or []),
    }

    return GovernanceResult(
        project_id=config.project_id, mode=mode, overall=overall,
        outcomes=tuple(outcomes), risk_tier=tier,
        approval_required=requirement.required,
        approval_satisfied=appr["satisfied"] if requirement.required else True,
        findings=bl_stage.findings,
        evidence=evidence, trace_id=trace_id, issues=tuple(issues), run_id=run_id)
