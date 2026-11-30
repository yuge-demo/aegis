"""WP-03 / WP-11 F3 — Checker scan-coverage contract (trusted verification).

A Source Manifest's ``file_count`` is NOT proof a checker scanned those files.
This module defines each source checker's REAL applicable scope (aligned with the
extensions the production checker actually discovers/scans) and verifies, from
TRUSTED code, the coverage evidence a checker reports:

  * ``scanned_paths`` is MANDATORY and must be a legal list (WP-11 F3);
  * ``scanned_count`` must equal the number of reported paths;
  * every path must belong to the Source Manifest AND to the checker's scope;
  * no path traversal (``..``), no absolute path, no undeclared symlink;
  * a non-empty applicable scope cannot be "scanned" with a positive count but no
    paths, nor with zero scan (fail-closed);
  * an EMPTY applicable scope is a legitimate, explicit SKIPPED (not a failure).

Legitimate PARTIAL coverage is preserved: different checkers cover different
subsets, so the uncovered remainder is recorded for visibility (applicable /
scanned / uncovered) but is not a blocking reason.

The five governance checkers (business/contract/debt/arch-role/exception) scan
the trusted governance root, not the PR source_root, and are out of this contract.
Paths are source_root-relative POSIX strings throughout.
"""

from __future__ import annotations

import posixpath
from typing import Any, Dict, List, Optional

# Real applicable scope per source checker, aligned with the extensions each
# production checker actually discovers/scans (see scripts/*-check.py and
# core/security/files.py). Different checkers legitimately cover different files.
CHECKER_SCOPE_SUFFIXES: Dict[str, frozenset] = {
    # arch scans Java sources (+ mapper XML structurally); reports Java paths.
    "arch": frozenset({".java", ".xml"}),
    # mapper scans MyBatis XML (+ Java interface refs); reports XML paths.
    "mapper": frozenset({".xml", ".java"}),
    # asset scans SQL/DDL/data assets AND test code (multi-language test roots).
    "asset": frozenset({".sql", ".ddl", ".json", ".csv", ".yaml", ".yml",
                        ".java", ".js", ".jsx", ".mjs", ".cjs",
                        ".ts", ".tsx", ".mts", ".cts", ".py"}),
    # health analyzes only languages with a registered analyzer.
    "health": frozenset({".java", ".vue", ".ts", ".tsx", ".mts", ".cts",
                         ".js", ".jsx", ".mjs", ".cjs"}),
    # quality change-coupling discovers source by module kind (union of kinds).
    "quality": frozenset({".java", ".vue", ".js", ".jsx", ".ts", ".tsx", ".py",
                          ".go", ".rs", ".c", ".h", ".cpp", ".cc", ".cs",
                          ".rb", ".php", ".kt", ".scala"}),
    # security is a broad secret/code-pattern scanner: source + SQL + manifests.
    "security": frozenset({
        ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
        ".java", ".kt", ".kts", ".scala", ".groovy", ".go", ".rs",
        ".rb", ".php", ".cs", ".c", ".h", ".cpp", ".cc", ".hpp",
        ".m", ".mm", ".swift", ".sh", ".bash", ".zsh", ".ps1",
        ".sql", ".ddl", ".yaml", ".yml", ".json", ".toml", ".ini", ".cfg",
        ".conf", ".properties", ".env", ".xml", ".tf", ".hcl",
        ".vue", ".svelte", ".gradle", ".txt", ".md", ".pem", ".key",
        ".csproj", ".mod", ".config"}),
}

# Manifest basenames with no usable suffix that a checker legitimately scans
# (security dependency manifests). Kept explicit so they are not false-flagged.
CHECKER_SCOPE_BASENAMES: Dict[str, frozenset] = {
    "security": frozenset({"Pipfile", "Gemfile", "go.mod", "packages.config"}),
}


def applicable_paths(checker_id: str, manifest: Dict[str, Any]) -> List[str]:
    """The manifest paths that fall within a checker's real applicable scope."""
    suffixes = CHECKER_SCOPE_SUFFIXES.get(checker_id, frozenset())
    basenames = CHECKER_SCOPE_BASENAMES.get(checker_id, frozenset())
    out = []
    for f in manifest.get("files", []):
        p = f.get("path", "")
        if posixpath.splitext(p)[1].lower() in suffixes or posixpath.basename(p) in basenames:
            out.append(p)
    return sorted(out)


def _in_scope(checker_id: str, p: str) -> bool:
    suffixes = CHECKER_SCOPE_SUFFIXES.get(checker_id, frozenset())
    basenames = CHECKER_SCOPE_BASENAMES.get(checker_id, frozenset())
    return (posixpath.splitext(p)[1].lower() in suffixes
            or posixpath.basename(p) in basenames)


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
    """Trusted verification of a checker's reported scan coverage (WP-11 F3).

    Returns {ok, status, reasons:[{code,detail}], applicable_count,
    scanned_count, covered_count, uncovered_count, uncovered_paths,
    applicable_paths, scanned_paths}. ``status`` is PASS / BLOCKED / SKIPPED
    (SKIPPED only for an empty applicable scope, and is explicit).
    """
    reasons: List[Dict[str, str]] = []

    def add(code: str, detail: str = "") -> None:
        reasons.append({"code": code, "detail": detail})

    art = artifact or {}
    applicable = applicable_paths(checker_id, manifest)
    manifest_paths = {f.get("path", "") for f in manifest.get("files", [])}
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

    # F3: scanned_paths is MANDATORY and must be a legal list.
    paths_valid = isinstance(scanned_paths, list)
    if not paths_valid:
        add("SCAN_PATHS_MISSING" if scanned_paths is None else "SCAN_PATHS_MALFORMED")
        scanned_paths = []

    covered: List[str] = []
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
        if not _in_scope(checker_id, p):
            add("SCAN_PATH_OUT_OF_SCOPE", p)
            continue
        covered.append(p)
    # reported count must agree with the reported path list
    if paths_valid and scanned_count != len(scanned_paths):
        add("SCAN_COUNT_MISMATCH",
            f"count={scanned_count} paths={len(scanned_paths)}")

    # A non-empty applicable scope demands real path evidence + a positive scan.
    if applicable:
        if not paths_valid:
            add("SCAN_PATHS_REQUIRED",
                f"applicable={len(applicable)} but no legal scanned_paths")
        if scanned_count <= 0:
            add("ZERO_SCAN", f"applicable={len(applicable)} scanned={scanned_count}")

    uncovered = sorted(set(applicable) - set(covered))
    if reasons:
        ok, status = False, "BLOCKED"
    elif not applicable:
        ok, status = True, "SKIPPED"   # empty scope: explicit, legitimate skip
    else:
        ok, status = True, "PASS"
    return {
        "ok": ok, "status": status, "reasons": reasons,
        "applicable_count": len(applicable),
        "scanned_count": scanned_count,
        "covered_count": len(covered),
        "uncovered_count": len(uncovered),
        "uncovered_paths": uncovered[:50],
        "applicable_paths": applicable[:50],
        "scanned_paths": covered[:50],
    }
