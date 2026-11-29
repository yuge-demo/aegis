"""Git-history analysis for WP-D: change coupling + hotspots (REAL git integration).

Shells out to the mature, ubiquitous `git` tool via argv vectors (no shell
strings, EQ-11) and parses `git log --name-only` output. This module does NOT
reimplement git internals and does NOT fabricate history: every failure to read
history is returned as an explicit error (fail-closed, EQ-08/EQ-14).

Semantics (documented limitations, ADR-0007):
- merge commits are excluded (--no-merges): coupling is measured on ordinary
  change commits, the standard change-coupling unit;
- paths are taken as recorded per commit (rename history is not followed);
- only files under the configured project root are considered (a project root
  nested inside a larger repository is supported via toplevel re-relativization);
- a commit touching more than MAX_FILES_PER_COMMIT files is counted for file
  frequencies but skipped for pair generation (vendor-dump explosion guard).
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

GIT_TIMEOUT_SECONDS = 60
MAX_FILES_PER_COMMIT = 200


@dataclass
class HistoryResult:
    """Outcome of reading git history. ok=False always carries a reason."""

    ok: bool
    error: Optional[str] = None
    toplevel: Optional[Path] = None
    head: Optional[str] = None
    #: (commit hash, tuple of project-root-relative POSIX paths), newest first
    commits: List[Tuple[str, Tuple[str, ...]]] = field(default_factory=list)


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
    )


def collect_history(project_root: Path, max_commits: int) -> HistoryResult:
    """Read up to `max_commits` non-merge commits with their changed paths.

    Fail-closed: git missing, non-git directory, unresolved HEAD (no commits)
    and any git execution failure all return ok=False with a reason.
    """
    if shutil.which("git") is None:
        return HistoryResult(False, "git executable not found on PATH")
    root = Path(project_root).resolve()
    try:
        probe = _run_git(root, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return HistoryResult(False, f"git probe failed: {exc}")
    if probe.returncode != 0:
        return HistoryResult(
            False,
            "project root is not inside a git work tree: "
            + (probe.stderr.strip() or "rev-parse failed"),
        )
    toplevel = Path(probe.stdout.strip()).resolve()
    try:
        head = _run_git(root, "rev-parse", "HEAD")
        log = _run_git(
            toplevel,
            "log",
            "--no-merges",
            f"--max-count={max(1, int(max_commits))}",
            "--name-only",
            "--pretty=format:%x1e%H",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return HistoryResult(False, f"git history read failed: {exc}", toplevel=toplevel)
    if head.returncode != 0:
        return HistoryResult(
            False,
            "git repository has no resolvable HEAD (no commits yet); "
            "change history is not evaluable",
            toplevel=toplevel,
        )
    if log.returncode != 0:
        return HistoryResult(
            False, f"git log failed: {log.stderr.strip()}", toplevel=toplevel
        )

    commits: List[Tuple[str, Tuple[str, ...]]] = []
    for chunk in log.stdout.split("\x1e"):
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        if not lines:
            continue
        commit_hash = lines[0]
        paths = []
        for raw in lines[1:]:
            candidate = (toplevel / raw).resolve()
            try:
                rel = candidate.relative_to(root)
            except ValueError:
                continue  # changed file outside the configured project root
            paths.append(rel.as_posix())
        commits.append((commit_hash, tuple(sorted(set(paths)))))
    return HistoryResult(True, None, toplevel, head.stdout.strip(), commits)


def change_frequencies(commits) -> Dict[str, int]:
    """Per-file change count across the analyzed window."""
    freq: Dict[str, int] = {}
    for _hash, paths in commits:
        for path in paths:
            freq[path] = freq.get(path, 0) + 1
    return freq


def cochange_counts(commits) -> Tuple[Dict[Tuple[str, str], int], int]:
    """Count commits in which each unordered file pair co-changed.

    Returns (pair -> count, oversized_commits_skipped). A commit touching more
    than MAX_FILES_PER_COMMIT files is skipped for pairing (explosion guard)
    but still contributes to change_frequencies.
    """
    pairs: Dict[Tuple[str, str], int] = {}
    oversized = 0
    for _hash, paths in commits:
        unique = sorted(set(paths))
        if len(unique) > MAX_FILES_PER_COMMIT:
            oversized += 1
            continue
        for i in range(len(unique)):
            for j in range(i + 1, len(unique)):
                key = (unique[i], unique[j])
                pairs[key] = pairs.get(key, 0) + 1
    return pairs, oversized


def module_for(relpath: str, modules, project_root: Path) -> Optional[str]:
    """Map a project-relative file path to its owning module_id.

    Longest module_path prefix wins (nested modules). Returns None when the
    file lies outside every declared module — callers must NOT guess (EQ-14).
    """
    parts = Path(relpath).parts
    root = Path(project_root).resolve()
    best: Optional[str] = None
    best_len = -1
    for module in modules:
        try:
            module_rel = Path(module.module_path).resolve().relative_to(root)
        except ValueError:
            continue
        mparts = module_rel.parts
        if len(parts) >= len(mparts) and parts[: len(mparts)] == mparts:
            if len(mparts) > best_len:
                best, best_len = module.module_id, len(mparts)
    return best


def coupling_pairs(commits, modules, project_root: Path,
                   min_cochange_commits: int, min_support: float) -> dict:
    """Classify co-change pairs above threshold into cross/same/unassigned.

    A pair qualifies when it co-changed in >= min_cochange_commits commits AND
    support = cochanges / min(changes_a, changes_b) >= min_support. Only pairs
    whose two files map to two DIFFERENT declared modules are cross-module;
    pairs with an unassigned file are reported separately, never guessed.
    """
    freq = change_frequencies(commits)
    pairs, oversized = cochange_counts(commits)
    cross: List[dict] = []
    same: List[dict] = []
    unassigned: List[dict] = []
    for (file_a, file_b), count in sorted(pairs.items()):
        if count < min_cochange_commits:
            continue
        support = count / min(freq[file_a], freq[file_b])
        if support < min_support:
            continue
        module_a = module_for(file_a, modules, project_root)
        module_b = module_for(file_b, modules, project_root)
        entry = {
            "file_a": file_a,
            "file_b": file_b,
            "module_a": module_a,
            "module_b": module_b,
            "cochange_commits": count,
            "changes_a": freq[file_a],
            "changes_b": freq[file_b],
            "support": round(support, 4),
        }
        if module_a is None or module_b is None:
            unassigned.append(entry)
        elif module_a != module_b:
            cross.append(entry)
        else:
            same.append(entry)
    cross.sort(key=lambda e: (-e["cochange_commits"], e["file_a"], e["file_b"]))
    return {
        "cross_module": cross,
        "same_module": same,
        "unassigned": unassigned,
        "oversized_commits_skipped": oversized,
    }


def hotspots(commits, min_changes: int, top: int) -> Tuple[List[dict], int]:
    """Files changed >= min_changes times, sorted by frequency desc then path.

    Returns (reported_top, total_above_threshold). The total (not the capped
    top list) is the stable metric used for baseline trend comparison.
    """
    freq = change_frequencies(commits)
    hot = [
        {"file": path, "changes": count}
        for path, count in freq.items()
        if count >= min_changes
    ]
    hot.sort(key=lambda h: (-h["changes"], h["file"]))
    return hot[: max(1, int(top))], len(hot)
