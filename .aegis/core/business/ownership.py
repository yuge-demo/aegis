"""Unique-ownership validation for business invariants (WP-B, EQ-05).

A business invariant has exactly ONE authoritative owning module. The
registry expresses ownership via ``module``; a list of more than one module
is a well-formed registry declaring a governance violation, so it produces
a BLOCKING finding (not a parse error). An owner that is not declared in
the project config cannot be validated -> UNKNOWN finding (fail-closed).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from .findings import BLOCKING, UNKNOWN, make_finding
from .registry import Invariant


def check_ownership(
    inv: Invariant,
    declared_module_ids: Iterable[str],
    registry_relpath: str,
) -> List[Dict[str, Any]]:
    declared = set(declared_module_ids)
    findings: List[Dict[str, Any]] = []
    if len(inv.owners) > 1:
        findings.append(make_finding(
            fid=f"{inv.id}:DUPLICATE_OWNERSHIP",
            severity=BLOCKING,
            category="ownership",
            message=(
                f"invariant '{inv.id}' is owned by {len(inv.owners)} modules "
                f"({', '.join(inv.owners)}); a business invariant must have "
                "exactly one authoritative owner (EQ-05)"
            ),
            file=registry_relpath,
            invariant_id=inv.id,
            extra={"owners": list(inv.owners)},
        ))
    for owner in inv.owners:
        if owner not in declared:
            findings.append(make_finding(
                fid=f"{inv.id}:UNKNOWN_MODULE:{owner}",
                severity=UNKNOWN,
                category="ownership",
                message=(
                    f"invariant '{inv.id}' declares owning module '{owner}' "
                    "which is not declared in the project config; ownership "
                    "cannot be verified (fail-closed)"
                ),
                file=registry_relpath,
                invariant_id=inv.id,
                module=owner,
            ))
    return findings
