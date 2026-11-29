"""State-machine constraint validation (WP-B task item 2).

Two layers:

1. Declared-model constraints — every allowed transition must reference
   declared states; ``initial``/``terminal`` must be declared states; no
   allowed transition may leave a declared terminal state.

2. Observed-transition validation — observations come from two
   machine-checkable sources:
   a. ``observed_transitions`` recorded in the registry (with a source
      label, e.g. a service method or log reference);
   b. ``AEGIS-TRANSITION:`` markers found in files under the invariant's
      ``code_paths``. The marker convention is language-agnostic (it lives
      in comments):

          AEGIS-TRANSITION: DRAFT -> SUBMITTED
          AEGIS-TRANSITION(BIZ-ORDER-001): SUBMITTED -> APPROVED

      A scoped marker names the invariant it belongs to; an unscoped
      marker applies to the state-machine invariant(s) whose code_paths
      contain the file.

Any observed transition outside the declared allowed set is an ILLEGAL
transition (blocking by default, or the invariant's severity). Observations
naming undeclared states are illegal by definition of the declared model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .findings import make_finding
from .registry import Invariant

MARKER_RE = re.compile(
    r"AEGIS-TRANSITION(?:\(([A-Za-z0-9][A-Za-z0-9._-]*)\))?"
    r"\s*:\s*([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*->\s*([A-Za-z0-9_][A-Za-z0-9_.-]*)"
)


@dataclass(frozen=True)
class Marker:
    scope: Optional[str]
    from_state: str
    to_state: str
    line: int


@dataclass(frozen=True)
class Observation:
    from_state: str
    to_state: str
    source: str
    file: Optional[str] = None
    line: Optional[int] = None


def extract_transition_markers(text: str) -> List[Marker]:
    """Pure text extraction of AEGIS-TRANSITION markers (1-based lines)."""
    markers: List[Marker] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for m in MARKER_RE.finditer(line):
            markers.append(Marker(m.group(1), m.group(2), m.group(3), lineno))
    return markers


def check_state_machine(
    inv: Invariant,
    observations: Sequence[Observation],
    registry_relpath: str,
) -> List[Dict[str, Any]]:
    """Validate the declared model and the observations for one invariant."""
    sm = inv.state_machine
    findings: List[Dict[str, Any]] = []
    if sm is None:  # parse guarantees a model for kind == state_machine
        return findings
    states = set(sm.states)
    terminal = set(sm.terminal)

    undeclared_seen = set()

    def _undeclared(state: str, context: str, fid_suffix: str) -> None:
        if state in states or state in undeclared_seen:
            return
        undeclared_seen.add(state)
        findings.append(make_finding(
            fid=f"{inv.id}:STATE_NOT_DECLARED:{fid_suffix}",
            severity=inv.severity,
            category="state_machine",
            message=(
                f"invariant '{inv.id}': {context} references state '{state}' "
                "which is not in the declared states list"
            ),
            file=registry_relpath,
            invariant_id=inv.id,
            module=inv.module,
        ))

    for t in sm.transitions:
        _undeclared(t.from_state, f"transition {t.from_state}->{t.to_state}", t.from_state)
        _undeclared(t.to_state, f"transition {t.from_state}->{t.to_state}", t.to_state)
        if t.from_state in terminal:
            findings.append(make_finding(
                fid=f"{inv.id}:TERMINAL_TRANSITION:{t.from_state}->{t.to_state}",
                severity=inv.severity,
                category="state_machine",
                message=(
                    f"invariant '{inv.id}': allowed transition "
                    f"{t.from_state}->{t.to_state} leaves terminal state "
                    f"'{t.from_state}'; terminal states have no outgoing transitions"
                ),
                file=registry_relpath,
                invariant_id=inv.id,
                module=inv.module,
            ))
    if sm.initial is not None:
        _undeclared(sm.initial, "initial state", f"initial:{sm.initial}")
    for s in sm.terminal:
        _undeclared(s, "terminal state", f"terminal:{s}")

    allowed: Tuple[Tuple[str, str], ...] = tuple(
        (t.from_state, t.to_state) for t in sm.transitions
    )
    allowed_set = set(allowed)
    for obs in observations:
        pair = (obs.from_state, obs.to_state)
        if pair in allowed_set:
            continue
        note = ""
        unknown_states = [s for s in pair if s not in states]
        if unknown_states:
            note = f" (undeclared state(s): {', '.join(sorted(set(unknown_states)))})"
        findings.append(make_finding(
            fid=(f"{inv.id}:ILLEGAL_TRANSITION:{obs.from_state}->{obs.to_state}"
                 f":{obs.source}"),
            severity=inv.severity,
            category="state_machine",
            message=(
                f"invariant '{inv.id}': observed transition "
                f"{obs.from_state}->{obs.to_state} is not in the declared "
                f"allowed transitions{note}; source: {obs.source}"
            ),
            file=obs.file or registry_relpath,
            line=obs.line,
            invariant_id=inv.id,
            module=inv.module,
        ))
    return findings
