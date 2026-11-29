"""Finding construction for the business checker (WP-B).

Artifact finding shape is the shared domain-checker contract:
``{"id", "severity", "category", "message", "location"}``.

Severity semantics (ADR-0005):
- ``blocking``  — confirmed violation; checker exits 2 (gate FAIL).
- ``advisory``  — confirmed observation worth review; exit 0 with
  COMPLETED_WITH_FINDINGS (engine surfaces REVIEW).
- ``unknown``   — compliance could not be determined; fail-closed, the
  checker exits 3 (UNKNOWN). Unknown findings are never dropped.

Finding ids are stable across runs (invariant id + finding code +
discriminator) so baseline diffing can track them.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

BLOCKING = "blocking"
ADVISORY = "advisory"
UNKNOWN = "unknown"


def make_finding(
    *,
    fid: str,
    severity: str,
    category: str,
    message: str,
    file: Optional[str] = None,
    line: Optional[int] = None,
    invariant_id: Optional[str] = None,
    module: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    location: Dict[str, Any] = {}
    if file is not None:
        location["file"] = file
    if line is not None:
        location["line"] = line
    if invariant_id is not None:
        location["invariant_id"] = invariant_id
    if module is not None:
        location["module"] = module
    if extra:
        location.update(extra)
    return {
        "id": fid,
        "severity": severity,
        "category": category,
        "message": message,
        "location": location,
    }
