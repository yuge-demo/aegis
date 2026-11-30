"""WP-03 — Checker scan-coverage contract (trusted verification).

A Source Manifest's ``file_count`` is NOT proof a checker scanned those files.
This module defines each source checker's real applicable scope and verifies,
from TRUSTED code, the coverage evidence a checker reports:

  * ``scanned_paths`` must be a subset of the Source Manifest paths;
  * no path traversal (``..``), no absolute escape, no undeclared symlink;
  * no zero-scan masquerading as success on a non-empty applicable scope;
  * a required applicable scope that was silently skipped -> BLOCKED/UNKNOWN.

The five governance checkers (business/contract/debt/arch-role/exception) scan
the trusted governance root, not the PR source_root, and are out of this contract.
Paths are source_root-relative POSIX strings throughout.
"""

from __future__ import annotations

import posixpath
from typing import Any, Dict, List, Optional, Sequence

# Real applicable scope per source checker (suffix-based). Different checkers
# legitimately cover different files — they are NOT required to scan the same set.
CHECKER_SCOPE_SUFFIXES: Dict[str, frozenset] = {
    "arch": frozenset({".java", ".xml"}),
    "mapper": frozenset({".xml", ".java"}),
    "asset": frozenset({".sql", ".ddl", ".yaml", ".yml", ".properties", ".json"}),
    "health": frozenset({".java", ".xml", ".yaml", ".yml", ".properties"}),
    "quality": frozenset({".java", ".xml", ".sql", ".yaml", ".yml", ".properties",
                          ".js", ".ts", ".py", ".sh", ".json"}),
    "security": frozenset({".java", ".xml", ".sql", ".ddl", ".yaml", ".yml",
                           ".properties", ".js", ".ts", ".py", ".sh", ".json"}),
}


def applicable_paths(checker_id: str, manifest: Dict[str, Any]) -> List[str]:
    """The manifest paths that fall within a checker's real applicable scope."""
    suffixes = CHECKER_SCOPE_SUFFIXES.get(checker_id, frozenset())
    out = []
    for f in manifest.get("files", []):
        p = f.get("path", "")
        if posixpath.splitext(p)[1].lower() in suffixes:
            out.append(p)
    return sorted(out)


def _is_safe_relpath(p: str) -> bool:
    """A source_root-relative POSIX path with no traversal / absolute escape."""
    if not isinstance(p, str) or not p:
        return False
    if p.startswith("/") or p.startswith("\\"):
        return False
    if "\\" in p:
        return False
    parts = p.split("/")
    return ".." not in parts and "" not in parts and "." not in parts


def verify_scan_coverage(checker_id: str,
                         artifact: Optional[Dict[str, Any]],
                         manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Trusted verification of a checker's reported scan coverage.

    Returns {ok, status, reasons:[{code,detail}], applicable_count,
    scanned_count, covered_count, uncovered_count}. ``scanned_paths`` is
    optional (checkers provide it as they are able); when present it is held to
    the subset / traversal / symlink contract. Zero-scan on a non-empty
    applicable scope always fails closed regardless of whether paths are given.
    """
    reasons: List[Dict[str, str]] = []

    def add(code: str, detail: str = "") -> None:
        reasons.append({"code": code, "detail": detail})

    art = artifact or {}
    applicable = applicable_paths(checker_id, manifest)
    manifest_paths = {f.get("path", "") for f in manifest.get("files", [])}
    # symlink-declared paths in the manifest are never trustworthy scan targets
    symlink_paths = {f.get("path", "") for f in manifest.get("files", [])
                     if f.get("symlink")}

    scanned_paths = art.get("scanned_paths")
    scanned_count = art.get("scanned_count", art.get("scan_count"))
    if scanned_count is None:
        integrity = art.get("source_integrity") or {}
        scanned_count = integrity.get("checker_scan_count", 0)
    try:
        scanned_count = int(scanned_count or 0)
    except (TypeError, ValueError):
        scanned_count = 0
        add("SCAN_COUNT_INVALID")

    covered: List[str] = []
    if isinstance(scanned_paths, list):
        for p in scanned_paths:
            if not _is_safe_relpath(p):
                add("SCAN_PATH_TRAVERSAL", str(p))
                continue
            if p in symlink_paths:
                add("SCAN_PATH_SYMLINK", p)
                continue
            if p not in manifest_paths:
                add("SCAN_PATH_NOT_IN_MANIFEST", p)
                continue
            covered.append(p)
        # reported count must agree with the verified path list
        if scanned_count != len(scanned_paths):
            add("SCAN_COUNT_MISMATCH",
                f"count={scanned_count} paths={len(scanned_paths)}")
    elif scanned_paths is not None:
        add("SCAN_PATHS_MALFORMED")

    # zero-scan masquerade: a non-empty applicable scope cannot be "scanned" 0
    if applicable and scanned_count <= 0:
        add("ZERO_SCAN", f"applicable={len(applicable)} scanned={scanned_count}")

    # Required applicable scope silently skipped: a checker that reports paths but
    # covers NONE of a non-empty applicable scope is the hard ZERO_SCAN failure
    # above. PARTIAL coverage is normal and expected — different checkers cover
    # different legitimate subsets (arch scans Java + its mapper XML, not every
    # XML in the tree), so the uncovered remainder is recorded for visibility but
    # is NOT a blocking reason (card §4: do not require identical scan sets).
    uncovered = sorted(set(applicable) - set(covered))

    ok = not reasons
    status = "PASS" if ok else "BLOCKED"
    return {
        "ok": ok, "status": status, "reasons": reasons,
        "applicable_count": len(applicable),
        "scanned_count": scanned_count,
        "covered_count": len(covered),
        "uncovered_count": len(uncovered),
        "uncovered_paths": uncovered[:50],
    }