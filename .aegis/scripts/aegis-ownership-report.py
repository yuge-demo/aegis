#!/usr/bin/env python3
"""WP-07 — Read-only ownership report for nested .aegis directories.

A checker/CI run whose working directory is itself ``.aegis/`` writes a NESTED
``.aegis/.aegis/`` (runtime exhaust). This tool reports what such a nested tree
contains and who likely owns it, so a human can decide whether to authorize
cleanup. It is STRICTLY READ-ONLY: it never writes, moves, or deletes anything,
and it never recurses into deletion. Exit code is always 0 (a report, not a gate).

Usage:
    python3 .aegis/scripts/aegis-ownership-report.py [PROJECT_ROOT] [--json]

Classification heuristics (evidence-based, no guesses presented as facts):
  * scaffold      — contains aegis-project.yaml (a deliberate init target)
  * authoritative — contains governance/ baselines / findings / ADR records
  * runtime-exhaust — only assessments/ and/or state/ output, no config
Tracking is read from `git ls-files`; untracked nested output is almost always
accidental runtime exhaust from another session, NOT a committed asset.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def _git_tracked(root: Path, rel: str) -> bool:
    try:
        p = subprocess.run(["git", "-C", str(root), "ls-files", "--", rel],
                           capture_output=True, text=True, timeout=30)
        return p.returncode == 0 and bool(p.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return False


def _classify(files: list) -> str:
    rels = [f["relpath"] for f in files]
    if any(r.endswith("aegis-project.yaml") for r in rels):
        return "scaffold"
    if any(r.startswith(("governance/", "baselines/", "findings/"))
           or "/adr/" in r or r.endswith(("baseline.yaml", "baseline.yml"))
           for r in rels):
        return "authoritative"
    if any(r.startswith(("assessments/", "state/")) for r in rels):
        return "runtime-exhaust"
    return "unknown"


def report_nested(root: Path) -> dict:
    root = root.resolve()
    aegis = root / ".aegis"
    nested = []
    if aegis.is_dir():
        import os
        for dp, dn, _fns in os.walk(aegis):
            for d in list(dn):
                if d == ".aegis":
                    nested.append(Path(dp) / d)
                    dn.remove(d)   # report the nested .aegis as a unit; do not descend
    entries = []
    for nd in sorted(set(nested)):
        files = []
        for dp, _dn, fns in _walk(nd):
            for fn in sorted(fns):
                fp = dp / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                files.append({
                    "relpath": str(fp.relative_to(nd)).replace("\\", "/"),
                    "bytes": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc)
                             .strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
        rel_to_root = str(nd.relative_to(root)).replace("\\", "/")
        cls = _classify(files)
        tracked = _git_tracked(root, rel_to_root)
        if cls == "runtime-exhaust" and not tracked:
            recommendation = ("LEAVE_UNTOUCHED_PENDING_AUTHORIZATION: untracked runtime "
                              "exhaust from another session; do not delete without explicit "
                              "owner authorization (task §1).")
        elif tracked:
            recommendation = "TRACKED_ASSET: do not modify/delete; governed content."
        else:
            recommendation = "NEEDS_OWNER_CONFIRMATION: classification ambiguous."
        entries.append({
            "path": rel_to_root,
            "git_tracked": tracked,
            "file_count": len(files),
            "total_bytes": sum(f["bytes"] for f in files),
            "classification": cls,
            "has_project_config": any(f["relpath"].endswith("aegis-project.yaml") for f in files),
            "files": files,
            "recommendation": recommendation,
        })
    return {"project_root": str(root), "read_only": True,
            "nested_aegis_count": len(entries), "nested": entries}


def _walk(top: Path):
    import os
    for dp, dn, fns in os.walk(top):
        yield Path(dp), dn, fns


def main(argv) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    root = Path(args[0]) if args else Path.cwd()
    rep = report_nested(root)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0   # a report is never a gate


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
