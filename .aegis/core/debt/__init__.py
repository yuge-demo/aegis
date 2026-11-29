"""AEGIS historical-issue & technical-debt governance helpers (WP-E).

Additive domain package for scripts/debt-check.py. It operationalizes EQ-16
(debt lifecycle) and EQ-15 (bounded exceptions) as machine-checkable rules
over an opt-in project registry (governance/registries/debt.yaml).

Cohesion map (EQ-02):
  registry.py        — structure: safe parse + field/enum/date/id validation
  lifecycle.py       — semantics: transition graph, evidence, review/expiry
  linkage.py         — reality: finding/commit/file/test/ADR link verification
  reintroduction.py  — history: resolved-debt pattern reappearance detection

Frozen-contract reuse (EQ-05, never reimplemented here):
  core.loader._AegisSafeLoader          — safe YAML + duplicate-key rejection
  core.finding.identity.normalize_rel_path — path containment/normalization
  core.finding.identity._ID_PREFIX      — canonical afid1 prefix for format
  core.finding.identity.build_logical_key / finding_id_from_logical_key
                                        — finding ids for debt findings
"""

from .registry import (
    DEBT_STATUSES,
    EXCEPTION_STATUSES,
    LINK_KINDS,
    PRIORITIES,
    REGISTRY_VERSION,
    load_debt_registry,
)
from .lifecycle import (
    REVIEW_OWED,
    TRANSITIONS,
    check_debt_lifecycle,
    check_exception_lifecycle,
    valid_transition,
)
from .linkage import check_exception_debt_link, check_linkage
from .reintroduction import detect_reintroduction, scan_scope

__all__ = [
    "DEBT_STATUSES", "EXCEPTION_STATUSES", "LINK_KINDS", "PRIORITIES",
    "REGISTRY_VERSION", "load_debt_registry",
    "REVIEW_OWED", "TRANSITIONS", "check_debt_lifecycle",
    "check_exception_lifecycle", "valid_transition",
    "check_exception_debt_link", "check_linkage",
    "detect_reintroduction", "scan_scope",
]