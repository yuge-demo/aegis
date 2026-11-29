"""AEGIS unified governance engine (WP-H).

A real, registry-driven execution layer that turns the individual checkers into
one governance system: unified config load, rule applicability, checker
scheduling, unified Finding/Gate/risk/approval/trace/evidence, and history
comparison. It is NOT a shell wrapper around scripts — every stage has an
explicit module boundary, typed input/output and fail-closed error semantics.

Layering (master-exec §6):
  Core      -> this package (generic governance mechanics, no stack specifics)
  Policy    -> governance/registry.yaml + policies/* (rules)
  Adapter   -> governance/profiles/* + scripts/*-check.py (stack specifics)
  Contract  -> <project>/.aegis/aegis-project.yaml + governance/registries/*

Design rules honoured:
  * A failed execution, a missing tool, or a zero-file scan is NEVER reported as
    PASS (master-exec §WP-H). Required checkers that cannot run are BLOCKED.
  * Risk is never self-downgraded by the executing agent (WP-G); the highest
    applicable hard-trigger tier wins (policies/risk-tiering.yaml).
  * HIGH/CRITICAL actions require a human approval record; an AI principal
    cannot approve its own high-risk exception (WP-G).
  * Reuses core.loader / core.models / core.finding — no duplicate authority.
"""

from .result import (
    GateState,
    CheckerOutcome,
    GovernanceResult,
    GATE_PRECEDENCE,
    aggregate_gate,
)
from .registry import (CheckerSpec, CheckerRegistry, default_registry,
                       full_registry, DOMAIN_SPECS, is_adopted)
from .scheduler import schedule_checkers, run_checker
from .risk import RiskTier, assess_risk, load_risk_policy
from .approval import (
    ApprovalRequirement,
    ApprovalRecord,
    approval_required,
    validate_approval,
    AI_PRINCIPAL,
    HUMAN_PRINCIPAL,
)

__all__ = [
    "GateState",
    "CheckerOutcome",
    "GovernanceResult",
    "GATE_PRECEDENCE",
    "aggregate_gate",
    "CheckerSpec",
    "CheckerRegistry",
    "default_registry",
    "full_registry",
    "DOMAIN_SPECS",
    "is_adopted",
    "schedule_checkers",
    "run_checker",
    "RiskTier",
    "assess_risk",
    "load_risk_policy",
    "ApprovalRequirement",
    "ApprovalRecord",
    "approval_required",
    "validate_approval",
    "AI_PRINCIPAL",
    "HUMAN_PRINCIPAL",
]