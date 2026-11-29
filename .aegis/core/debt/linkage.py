"""Linkage integrity for debt items (WP-E, fail-closed).

A debt item may link finding ids, git commits, files, tests and ADR ids.
Every link is verified against reality; an unverifiable link is NEVER a
silent pass (EQ-08 / EQ-14):

  * files / tests  — project-relative path normalized with the FROZEN
    ``core.finding.identity.normalize_rel_path`` (containment, ``..`` escape
    and symlink-escape rejection reused, not reimplemented), then existence
    on disk. A resolved debt tolerates a missing linked file/test: deletion
    can BE the fix; reintroduction scanning covers reappearance elsewhere.
  * adrs           — the id must resolve to an ADR document in the project's
    ADR directory or the framework ADR directory (prefix match on filename).
  * findings       — must be well-formed canonical finding ids. The ``afid1:``
    prefix is REUSED from the frozen identity module (single owner, EQ-05);
    the digest algorithm itself is never touched here. Cross-checker finding
    existence reconciliation belongs to the lifecycle engine (P2-E.2/E.3),
    not to this registry checker (ADR-0008, deferred).
  * commits        — hex sha format; when the project is a git repository the
    commit is verified with a READ-ONLY ``git cat-file -e`` probe. Without a
    repository (or git binary) the link is UNVERIFIABLE -> UNKNOWN finding,
    never PASS.

Problem shape matches lifecycle.py; ``severity`` may also be "unknown".
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from core.finding import identity as _identity

# Reuse the frozen identity prefix — never re-hardcode the afid1 algorithm.
_AFID_RE = re.compile(r"^" + re.escape(_identity._ID_PREFIX) + r"[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_ADR_ID_RE = re.compile(r"^ADR-\d{4}$")


def _problem(code: str, severity: str, detail: str, debt_id: str) -> dict:
    return {"code": code, "severity": severity, "detail": detail,
            "debt_id": debt_id, "exception_id": None}


def _broken(detail: str, debt_id: str) -> dict:
    return _problem("DEBT_LINK_BROKEN", "blocking", detail, debt_id)


def _check_path_link(rel: str, kind: str, project_root: Path,
                     debt_id: str, resolved: bool) -> Optional[dict]:
    norm = _identity.normalize_rel_path(rel, str(project_root))
    if norm is None:
        return _broken(f"links.{kind}: {rel!r} is not a contained "
                       f"project-relative path", debt_id)
    if not (project_root / norm).exists():
        if resolved:
            return None  # deletion-as-fix is legitimate for resolved debt
        return _broken(f"links.{kind}: {norm} does not exist in the project",
                       debt_id)
    return None


def _check_adr(adr_id: str, adr_dirs: List[Path], debt_id: str) -> Optional[dict]:
    if not _ADR_ID_RE.match(adr_id):
        return _broken(f"links.adrs: {adr_id!r} is not an ADR id "
                       f"(expected ADR-NNNN)", debt_id)
    for d in adr_dirs:
        if d.is_dir() and any(p.name.startswith(adr_id) for p in d.iterdir()
                              if p.is_file()):
            return None
    return _broken(f"links.adrs: {adr_id} has no ADR document in "
                   f"{', '.join(str(d) for d in adr_dirs) or '(no ADR dirs)'}",
                   debt_id)


def _git_commit_exists(project_root: Path, sha: str) -> Optional[bool]:
    """True/False when verifiable; None when the environment cannot verify.

    Read-only probe only (cat-file -e); never fetches, writes or runs builds.
    """
    if not (project_root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_root), "cat-file", "-e",
             sha.lower() + "^{commit}"],
            capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.returncode == 0


def check_linkage(item: dict, project_root: Path, adr_dirs: List[Path],
                  ) -> Tuple[List[dict], int]:
    """Verify every link of one debt item.

    Returns (problems, scanned_link_count). Problems carry severity
    "blocking" (broken) or "unknown" (unverifiable commit).
    """
    problems: List[dict] = []
    did = item["id"]
    links = item.get("links") or {}
    resolved = item.get("status") == "resolved"
    for rel in links.get("files", []):
        p = _check_path_link(rel, "files", project_root, did, resolved)
        if p:
            problems.append(p)
    for rel in links.get("tests", []):
        # test refs may be path::symbol — verify the file part only
        path_part = rel.split("::", 1)[0]
        p = _check_path_link(path_part, "tests", project_root, did, resolved)
        if p:
            problems.append(p)
    for adr_id in links.get("adrs", []):
        p = _check_adr(adr_id, adr_dirs, did)
        if p:
            problems.append(p)
    for fid in links.get("findings", []):
        if not _AFID_RE.match(fid):
            problems.append(_broken(
                f"links.findings: {fid!r} is not a well-formed canonical "
                f"finding id ({_identity._ID_PREFIX}<64 hex>)", did))
    for sha in links.get("commits", []):
        if not _COMMIT_RE.match(sha):
            problems.append(_broken(
                f"links.commits: {sha!r} is not a git commit sha "
                f"(7-40 hex chars)", did))
            continue
        exists = _git_commit_exists(project_root, sha)
        if exists is None:
            problems.append(_problem(
                "DEBT_LINK_UNKNOWN", "unknown",
                f"links.commits: {sha} cannot be verified — project is not a "
                f"git repository (or git is unavailable); unverifiable is "
                f"not PASS", did))
        elif not exists:
            problems.append(_broken(
                f"links.commits: {sha} does not exist in the project "
                f"git history", did))
    return problems, sum(len(v) for v in links.values())


def check_exception_debt_link(exc: dict, debt_ids: set) -> Optional[dict]:
    """An exception's debt_id must reference a real registry item."""
    did = exc.get("debt_id")
    if did and did not in debt_ids:
        return {"code": "DEBT_LINK_BROKEN", "severity": "blocking",
                "detail": f"exception references unknown debt_id '{did}'",
                "debt_id": did, "exception_id": exc.get("id")}
    return None