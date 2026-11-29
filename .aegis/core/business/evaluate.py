"""Evaluation orchestration for the business checker (WP-B).

Turns a parsed BusinessRegistry + project facts into the shared
domain-checker report (artifact JSON). Filesystem access is limited to
existence probes and reading linked code files for transition markers —
nothing is ever executed (EQ-11).

Status / exit precedence (ADR-0005, fail-closed):

    BLOCKED (4)  structural registry/config failure — nothing evaluated
    UNKNOWN (3)  any unknown finding — compliance not fully determined
    blocking (2) any blocking finding — confirmed violation
    0            advisory-only (COMPLETED_WITH_FINDINGS) or clean (COMPLETED)

Uncertain findings are never dropped to reduce noise; they dominate the
exit code even when confirmed violations also exist.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from .findings import ADVISORY, BLOCKING, UNKNOWN, make_finding
from .impact import impacted_invariants
from .linkage import check_linkage
from .ownership import check_ownership
from .registry import BusinessRegistry, Invariant
from .state_machine import Observation, check_state_machine, extract_transition_markers

VERSION = "1.1.0-wpb"

STATUS_COMPLETED = "COMPLETED"
STATUS_WITH_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_SKIPPED = "SKIPPED"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"


def _base_report(project_root: Path, registry_relpath: Optional[str]) -> Dict[str, Any]:
    return {
        "version": VERSION,
        "checker": "business-check",
        "execution_status": STATUS_COMPLETED,
        "reasons": [],
        "project_root": str(project_root),
        "registry_path": registry_relpath,
        "summary": {
            "scanned_files": 0,
            "findings_count": 0,
            "unknown_count": 0,
            "blocking_count": 0,
            "advisory_count": 0,
            "invariant_count": 0,
        },
        "findings": [],
        "impact": {"changed_files": [], "impacted_invariants": [], "impact_count": 0},
        "exit_code": 0,
    }


def blocked_report(
    project_root: Path,
    registry_relpath: Optional[str],
    reasons: Sequence[str],
) -> Dict[str, Any]:
    report = _base_report(project_root, registry_relpath)
    report["execution_status"] = STATUS_BLOCKED
    report["reasons"] = list(reasons)
    report["summary"]["scanned_files"] = 1 if registry_relpath else 0
    report["exit_code"] = 4
    return report


def skipped_report(project_root: Path, reason: str) -> Dict[str, Any]:
    report = _base_report(project_root, None)
    report["execution_status"] = STATUS_SKIPPED
    report["reasons"] = [reason]
    report["exit_code"] = 0
    return report


def _files_under(path: Path) -> List[Path]:
    if path.is_file():
        return [path]
    if path.is_dir():
        return sorted(p for p in path.rglob("*") if p.is_file())
    return []


def evaluate_registry(
    registry: BusinessRegistry,
    project_root: Path,
    declared_module_ids: Sequence[str],
    registry_relpath: str,
    changed_files: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Evaluate a parsed registry; returns the full artifact report dict."""
    if not registry.ok:
        return blocked_report(
            project_root, registry_relpath,
            [f"{e.code}: {e.message} ({e.location})" for e in registry.errors],
        )

    report = _base_report(project_root, registry_relpath)
    findings: List[Dict[str, Any]] = []
    inspected: Set[Path] = set()
    by_id: Dict[str, Invariant] = {inv.id: inv for inv in registry.invariants}

    # Per-invariant ownership + linkage checks (all kinds).
    for inv in registry.invariants:
        findings.extend(check_ownership(inv, declared_module_ids, registry_relpath))
        linkage_findings, probed = check_linkage(inv, project_root, registry_relpath)
        findings.extend(linkage_findings)
        inspected.update(probed)

    # State-machine observations: registry-recorded + code markers.
    sm_invariants = [
        inv for inv in registry.invariants
        if inv.kind == "state_machine" and inv.state_machine is not None
    ]
    observations: Dict[str, List[Observation]] = {inv.id: [] for inv in sm_invariants}
    for inv in sm_invariants:
        for t in inv.observed_transitions:
            observations[inv.id].append(Observation(
                t.from_state, t.to_state, t.source or "registry",
                file=registry_relpath,
            ))

    # Map each linked code file to the state-machine invariants owning it.
    file_owners: Dict[Path, List[Invariant]] = {}
    for inv in sm_invariants:
        for rel in inv.code_paths:
            target = project_root / rel
            try:
                files = _files_under(target)
            except OSError as exc:
                findings.append(make_finding(
                    fid=f"{inv.id}:UNKNOWN_LINKAGE:{rel}",
                    severity=UNKNOWN,
                    category="linkage",
                    message=(
                        f"invariant '{inv.id}': code path '{rel}' could not be "
                        f"walked ({exc}); transition evidence cannot be verified "
                        "(fail-closed)"
                    ),
                    file=registry_relpath,
                    invariant_id=inv.id,
                    module=inv.module,
                ))
                continue
            for f in files:
                file_owners.setdefault(f.resolve(), []).append(inv)

    for f in sorted(file_owners):
        owners = file_owners[f]
        rel = f.relative_to(project_root.resolve()).as_posix() \
            if f.is_relative_to(project_root.resolve()) else str(f)
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            for inv in owners:
                findings.append(make_finding(
                    fid=f"{inv.id}:UNREADABLE_FILE:{rel}",
                    severity=UNKNOWN,
                    category="state_machine",
                    message=(
                        f"invariant '{inv.id}': linked code file '{rel}' could "
                        f"not be read ({exc}); transition evidence cannot be "
                        "verified (fail-closed)"
                    ),
                    file=rel,
                    invariant_id=inv.id,
                    module=inv.module,
                ))
            inspected.add(f)
            continue
        inspected.add(f)
        for marker in extract_transition_markers(text):
            if marker.scope is None:
                targets = owners
            elif marker.scope in by_id:
                scoped = by_id[marker.scope]
                if scoped.kind != "state_machine":
                    findings.append(make_finding(
                        fid=(f"MARKER_KIND_MISMATCH:{marker.scope}:{rel}"
                             f"#L{marker.line}"),
                        severity=UNKNOWN,
                        category="state_machine",
                        message=(
                            f"transition marker at {rel}:{marker.line} scopes "
                            f"invariant '{marker.scope}' which is not a "
                            "state_machine invariant; evidence cannot be "
                            "attributed (fail-closed)"
                        ),
                        file=rel,
                        line=marker.line,
                        invariant_id=marker.scope,
                    ))
                    continue
                targets = [scoped] if scoped.id in observations else []
            else:
                findings.append(make_finding(
                    fid=(f"MARKER_UNKNOWN_INVARIANT:{marker.scope}:{rel}"
                         f"#L{marker.line}"),
                    severity=UNKNOWN,
                    category="state_machine",
                    message=(
                        f"transition marker at {rel}:{marker.line} references "
                        f"unknown invariant id '{marker.scope}'; evidence "
                        "cannot be attributed (fail-closed)"
                    ),
                    file=rel,
                    line=marker.line,
                ))
                continue
            for inv in targets:
                observations[inv.id].append(Observation(
                    marker.from_state, marker.to_state,
                    f"{rel}#L{marker.line}", file=rel, line=marker.line,
                ))

    for inv in sm_invariants:
        findings.extend(check_state_machine(
            inv, observations[inv.id], registry_relpath,
        ))

    # Stable dedupe by finding id (identical id == identical evidence).
    unique: Dict[str, Dict[str, Any]] = {}
    for finding in findings:
        unique.setdefault(finding["id"], finding)
    ordered = [unique[fid] for fid in sorted(unique)]

    blocking = sum(1 for f in ordered if f["severity"] == BLOCKING)
    advisory = sum(1 for f in ordered if f["severity"] == ADVISORY)
    unknown = sum(1 for f in ordered if f["severity"] == UNKNOWN)

    report["findings"] = ordered
    report["summary"].update({
        "scanned_files": 1 + len(inspected),  # registry file + inspected files
        "findings_count": len(ordered),
        "unknown_count": unknown,
        "blocking_count": blocking,
        "advisory_count": advisory,
        "invariant_count": len(registry.invariants),
    })
    report["impact"] = impacted_invariants(
        registry.invariants, changed_files or [], project_root,
    )
    if unknown:
        report["execution_status"] = STATUS_UNKNOWN
        report["reasons"] = [
            f"{unknown} finding(s) could not be determined; fail-closed UNKNOWN"
        ]
        report["exit_code"] = 3
    elif ordered:
        report["execution_status"] = STATUS_WITH_FINDINGS
        report["exit_code"] = 2 if blocking else 0
    else:
        report["execution_status"] = STATUS_COMPLETED
        report["exit_code"] = 0
    return report
