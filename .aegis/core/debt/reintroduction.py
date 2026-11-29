"""Reintroduction detection for resolved debt (WP-E).

A debt marked ``resolved`` whose linked code pattern reappears in the current
tree is flagged REINTRODUCED — history must not silently disappear. Detection
is pattern-based (declared regexes), because a fixed-in-place file legitimately
still exists after resolution; mere file existence is NOT reintroduction.

Migration / refactoring safety (the critical WP-E requirement):
  * a pattern scoped to a file that no longer exists falls back to the FULL
    scan scope — moving or renaming the file cannot hide the reappearance;
  * an unscoped pattern is matched against linked files when they exist,
    otherwise against the full scan scope;
  * the scan scope comes from the project's declared module source/test roots
    when present, else the whole project tree minus build/VCS/governance dirs.

The checker never mutates the registry: a detected reintroduction is a
finding for the lifecycle owner to record (status -> reintroduced), preserving
the resolved history instead of overwriting it.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

# Directories never scanned: VCS, governance data (the registry itself must
# not self-match), build output, dependency trees, caches.
SKIP_DIRS = {".git", ".aegis", ".hg", ".svn", "node_modules", "target",
             "build", "dist", "out", "__pycache__", ".venv", "venv",
             ".idea", ".gradle", ".pytest_cache", ".mypy_cache"}

MAX_FILE_BYTES = 2 * 1024 * 1024  # bounded reads; larger files are skipped


def scan_scope(project_root: Path, modules=()) -> List[Path]:
    """Deterministic list of candidate source files (sorted, deduplicated).

    Declared module source_roots + test_roots limit the scope when present;
    otherwise the whole project tree is walked with SKIP_DIRS pruned.
    """
    roots: List[Path] = []
    for m in modules or ():
        for root in tuple(getattr(m, "source_roots", ()) or ()) + \
                tuple(getattr(m, "test_roots", ()) or ()):
            rp = Path(root)
            if rp.is_dir():
                roots.append(rp)
    if not roots:
        roots = [project_root]
    seen: set = set()
    out: List[Path] = []
    for root in roots:
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            if set(p.relative_to(root).parts) & SKIP_DIRS:
                continue
            rp = p.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            out.append(p)
    return out


def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None  # binary / unreadable files are not pattern-scannable


def detect_reintroduction(item: dict, files: List[Path], project_root: Path,
                          ) -> List[dict]:
    """Return DEBT_REINTRODUCTION_DETECTED problems for one RESOLVED debt.

    ``files`` is the pre-computed scan scope. Each declared pattern is matched
    against its scope; a match yields one blocking problem per matching file
    (first match line recorded as display-only evidence).
    """
    if item.get("status") != "resolved":
        return []
    patterns = item.get("patterns") or []
    if not patterns:
        return []
    did = item["id"]
    linked = [project_root / rel for rel in (item.get("links") or {}).get("files", [])]
    linked_existing = [p for p in linked if p.is_file()]
    text_cache: Dict[Path, Optional[str]] = {}

    def text_of(p: Path) -> Optional[str]:
        if p not in text_cache:
            text_cache[p] = _read_text(p)
        return text_cache[p]

    problems: List[dict] = []
    for spec in patterns:
        regex = re.compile(spec["pattern"])
        scope_file = spec.get("file")
        if scope_file:
            target = project_root / scope_file
            candidates = [target] if target.is_file() else list(files)
            # missing scoped file -> full-scope fallback (migration safety)
        elif linked_existing:
            candidates = linked_existing
        else:
            candidates = list(files)
        for p in candidates:
            text = text_of(p)
            if text is None:
                continue
            m = regex.search(text)
            if m is None:
                continue
            line = text.count("\n", 0, m.start()) + 1
            try:
                rel = p.resolve().relative_to(project_root.resolve()).as_posix()
            except ValueError:
                rel = str(p)
            problems.append({
                "code": "DEBT_REINTRODUCTION_DETECTED",
                "severity": "blocking",
                "detail": (f"resolved debt's pattern {spec['pattern']!r} "
                           f"reappeared at {rel}:{line} — the issue is back; "
                           f"record status 'reintroduced' (keep the resolved "
                           f"history)"),
                "debt_id": did,
                "exception_id": None,
                "file": rel,
                "line": line,
            })
    return problems