"""Change-impact stub (WP-B task item 5).

Lists invariants whose linked ``code_paths`` intersect a given changed-file
list (e.g. the output of ``git diff --name-only``). Intersection is
path-boundary containment in either direction:

- changed file == code path (file),
- changed file under a code-path directory,
- code-path file under a changed directory entry.

String-prefix matching is NOT used (``src/a.py`` must not match
``src/ab/``). Impact is informational routing for review — it never changes
the checker exit code. Full impact propagation (call graphs, contract
consumers) is deferred; see ADR-0005.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .registry import Invariant


def normalize_relpath(raw: str, project_root: Path) -> Optional[str]:
    """Normalize a changed-file entry to a project-relative POSIX path.

    Absolute paths inside the project root are made relative; absolute
    paths outside the root return None (they can never match a contained
    registry path). Empty/whitespace entries return None.
    """
    raw = raw.strip()
    if not raw:
        return None
    p = Path(raw)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(project_root.resolve())
        except (ValueError, OSError):
            return None
    parts = PurePosixPath(p.as_posix()).parts
    cleaned = [part for part in parts if part not in (".", "")]
    if not cleaned or ".." in cleaned:
        return None
    return "/".join(cleaned)


def path_intersects(a: str, b: str) -> bool:
    """Boundary containment between two normalized relative POSIX paths."""
    pa, pb = PurePosixPath(a).parts, PurePosixPath(b).parts
    shorter, longer = (pa, pb) if len(pa) <= len(pb) else (pb, pa)
    return longer[: len(shorter)] == shorter


def impacted_invariants(
    invariants: Sequence[Invariant],
    changed_files: Iterable[str],
    project_root: Path,
) -> Dict[str, Any]:
    normalized: List[str] = []
    for raw in changed_files:
        rel = normalize_relpath(raw, project_root)
        if rel is not None and rel not in normalized:
            normalized.append(rel)
    impacted: List[Dict[str, Any]] = []
    for inv in invariants:
        matched: List[Dict[str, str]] = []
        for cp in inv.code_paths:
            cp_norm = "/".join(
                part for part in PurePosixPath(cp.replace("\\", "/")).parts
                if part not in (".", "")
            )
            for cf in normalized:
                if path_intersects(cp_norm, cf):
                    matched.append({"code_path": cp_norm, "changed_file": cf})
        if matched:
            impacted.append({
                "id": inv.id,
                "owners": list(inv.owners),
                "kind": inv.kind,
                "matched_paths": matched,
            })
    impacted.sort(key=lambda item: item["id"])
    return {
        "changed_files": normalized,
        "impacted_invariants": impacted,
        "impact_count": len(impacted),
    }
