"""Dynamic risk grading (WP-G / WP-H §9).

Reuses policies/risk-tiering.yaml as the single authority. The executing agent
may PROPOSE a tier but can never lower it below an applicable hard trigger
(master-exec §WP-G: "不得由执行 Agent 自行降低任务风险等级"). The highest
applicable tier wins; insufficient evidence defaults to the safer tier.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, Optional

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


class RiskTier:
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    ORDER = (LOW, MEDIUM, HIGH, CRITICAL)

    @classmethod
    def rank(cls, tier: str) -> int:
        return cls.ORDER.index(tier) if tier in cls.ORDER else 0

    @classmethod
    def highest(cls, *tiers: str) -> str:
        present = [t for t in tiers if t in cls.ORDER]
        if not present:
            return cls.LOW
        return max(present, key=cls.rank)


_POLICY_PATH = Path(__file__).resolve().parent.parent.parent / "policies" / "risk-tiering.yaml"


def load_risk_policy(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or _POLICY_PATH
    if yaml is None or not p.is_file():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def assess_risk(proposed_tier: str, triggered_hard_triggers: Iterable[str],
                policy: Optional[Dict[str, Any]] = None,
                uncertain: bool = False) -> Dict[str, Any]:
    """Return the effective tier + the triggers that forced it.

    proposed_tier            — the agent's proposal (a floor, never a ceiling).
    triggered_hard_triggers  — keys present in policy.hard_triggers.* that the
                               change actually matches.
    uncertain                — when evidence is insufficient, bump to the safer
                               tier for consequential actions (policy rule).
    """
    policy = policy if policy is not None else load_risk_policy()
    hard = policy.get("hard_triggers", {}) if isinstance(policy, dict) else {}
    forced = []
    for tier_key, triggers in hard.items():
        tier = tier_key.upper()
        if tier not in RiskTier.ORDER:
            continue
        for trig in triggers or []:
            if trig in triggered_hard_triggers:
                forced.append(tier)
    effective = RiskTier.highest(proposed_tier, *forced)
    if uncertain and RiskTier.rank(effective) < RiskTier.rank(RiskTier.HIGH):
        effective = RiskTier.HIGH
    return {
        "proposed_tier": proposed_tier,
        "effective_tier": effective,
        "forced_by": sorted(set(forced)),
        "downgraded": RiskTier.rank(effective) < RiskTier.rank(proposed_tier),
        "uncertain": uncertain,
    }