"""Debt & exception lifecycle semantics (WP-E, EQ-16 / EQ-15).

Single owner of the status-transition graph and the time-based lifecycle
rules. Pure functions: (item, today) -> list of problem dicts. No I/O, no
clock reads (the caller supplies ``today``), no registry mutation — history
is preserved verbatim (the checker is read-only on the registry).

Problem dict shape:
    {"code": str, "severity": "blocking"|"review", "detail": str,
     "debt_id": str|None, "exception_id": str|None}

Transition graph (ADR-0008):
    open         -> accepted, resolved
    accepted     -> open, resolved
    resolved     -> reintroduced
    reintroduced -> open, resolved

Rules:
  * history (when present) must start at ``open``, follow legal edges, and end
    at the item's current status;
  * ``resolved`` requires non-empty resolution evidence — both on the current
    item and on every resolved history entry (a resolution without evidence is
    an unverifiable claim, fail-closed);
  * ``reintroduced`` requires history proving a resolved -> reintroduced
    transition (the state cannot be asserted without its past);
  * a non-resolved debt past its review_date is an overdue-review finding
    (EQ-16: revisit date reached without action MUST be re-evaluated);
  * an active exception past its expiry is a blocking finding (EQ-15:
    exceptions are bounded; expired is never silently honored).
"""

from __future__ import annotations

import datetime as _dt
from typing import List, Optional

TRANSITIONS = {
    "open": ("accepted", "resolved"),
    "accepted": ("open", "resolved"),
    "resolved": ("reintroduced",),
    "reintroduced": ("open", "resolved"),
}

# Statuses that still owe a review (resolved debt is closed; its history stays
# visible but no future review is owed).
REVIEW_OWED = ("open", "accepted", "reintroduced")


def valid_transition(before: str, after: str) -> bool:
    """True iff before -> after is a legal lifecycle edge (no self-edges)."""
    return after in TRANSITIONS.get(before, ())


def _problem(code: str, severity: str, detail: str, *,
             debt_id: Optional[str] = None,
             exception_id: Optional[str] = None) -> dict:
    return {"code": code, "severity": severity, "detail": detail,
            "debt_id": debt_id, "exception_id": exception_id}


def check_debt_lifecycle(item: dict, today: _dt.date) -> List[dict]:
    """Validate one normalized debt item's lifecycle. ``today`` is explicit."""
    problems: List[dict] = []
    did = item.get("id")
    status = item.get("status")
    history = item.get("history") or []

    if history:
        if history[0]["status"] != "open":
            problems.append(_problem(
                "DEBT_INVALID_TRANSITION", "blocking",
                f"history must start at 'open', starts at "
                f"'{history[0]['status']}'", debt_id=did))
        for prev, cur in zip(history, history[1:]):
            if not valid_transition(prev["status"], cur["status"]):
                problems.append(_problem(
                    "DEBT_INVALID_TRANSITION", "blocking",
                    f"illegal status transition '{prev['status']}' -> "
                    f"'{cur['status']}' on {cur['date']}", debt_id=did))
        if history[-1]["status"] != status:
            problems.append(_problem(
                "DEBT_INVALID_TRANSITION", "blocking",
                f"history ends at '{history[-1]['status']}' but current "
                f"status is '{status}'", debt_id=did))
        for entry in history:
            if entry["status"] == "resolved" and not entry.get("evidence"):
                problems.append(_problem(
                    "DEBT_MISSING_RESOLUTION_EVIDENCE", "blocking",
                    f"resolved history entry on {entry['date']} carries no "
                    f"resolution evidence", debt_id=did))
        if status == "reintroduced" and not any(
                prev["status"] == "resolved" and cur["status"] == "reintroduced"
                for prev, cur in zip(history, history[1:])):
            problems.append(_problem(
                "DEBT_INVALID_TRANSITION", "blocking",
                "status 'reintroduced' requires history proving a "
                "resolved -> reintroduced transition", debt_id=did))
    elif status == "reintroduced":
        problems.append(_problem(
            "DEBT_INVALID_TRANSITION", "blocking",
            "status 'reintroduced' without history: the resolved past cannot "
            "be verified (history must not silently disappear)", debt_id=did))

    if status == "resolved" and not item.get("resolution_evidence"):
        problems.append(_problem(
            "DEBT_MISSING_RESOLUTION_EVIDENCE", "blocking",
            "resolved debt must reference resolution evidence "
            "(resolution_evidence is empty)", debt_id=did))

    review = item.get("review_date")
    if status in REVIEW_OWED and review:
        if _dt.date.fromisoformat(review) < today:
            problems.append(_problem(
                "DEBT_REVIEW_OVERDUE", "review",
                f"review_date {review} has passed (today {today.isoformat()}) "
                f"with status '{status}': re-evaluate, reschedule, or "
                f"explicitly accept the risk (EQ-16)", debt_id=did))
    return problems


def check_exception_lifecycle(exc: dict, today: _dt.date) -> List[dict]:
    """Validate one normalized exception's bounded lifecycle (EQ-15)."""
    problems: List[dict] = []
    eid = exc.get("id")
    if exc.get("status") == "active" and exc.get("expires"):
        if _dt.date.fromisoformat(exc["expires"]) < today:
            problems.append(_problem(
                "EXCEPTION_EXPIRED", "blocking",
                f"exception expired on {exc['expires']} "
                f"(today {today.isoformat()}); an expired exception is never "
                f"silently honored — renew with a new review condition or "
                f"close it", exception_id=eid))
    return problems