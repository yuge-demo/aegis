"""WP-D duplication signal — a BOUNDED HEURISTIC, not a full clone detector.

Normalized line-window hashing (the idea behind mature tools such as PMD-CPD,
deliberately reduced to a small, deterministic, stdlib-only heuristic):

- lines are stripped, whitespace-collapsed; blank, comment-only and
  punctuation-only lines are dropped;
- every window of `min_block_lines` consecutive normalized lines with at least
  `min_block_tokens` tokens is hashed;
- a hash occurring in >= 2 DISTINCT files is a duplicate-block signal; the
  first occurrence pair is extended to its maximal matching length;
- windows subsumed by an already-reported region pair are suppressed.

Known bounds (labeled in every finding, ADR-0007): no token-level clone
classification (Type-2/3), no rename/identifier normalization, no AST. This is
a review signal for EQ-05/UER-06, not an authoritative clone census.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Dict, List, Tuple

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*|\d+|[^\sA-Za-z0-9_]")
_PUNCT_ONLY_RE = re.compile(r"^[\s{}()\[\];,.<>]+$")
_COMMENT_PREFIXES = ("//", "#", "*", "/*", "*/")

HEURISTIC_LABEL = "normalized-line-window (bounded heuristic; not a full clone detector)"


def normalize_lines(text: str) -> List[Tuple[int, str, int]]:
    """Return (original_line_number, normalized_text, token_count) per kept line."""
    kept: List[Tuple[int, str, int]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(_COMMENT_PREFIXES):
            continue
        if _PUNCT_ONLY_RE.match(stripped):
            continue
        normalized = re.sub(r"\s+", " ", stripped)
        kept.append((lineno, normalized, len(_TOKEN_RE.findall(normalized))))
    return kept


def find_duplicate_blocks(
    files: List[Tuple[str, Path]],
    min_block_lines: int = 6,
    min_block_tokens: int = 30,
    max_files: int = 2000,
    max_file_bytes: int = 1_000_000,
    max_groups: int = 200,
) -> Tuple[List[dict], dict]:
    """Detect cross-file duplicate blocks. Returns (groups, stats).

    files: (project-relative POSIX path, absolute Path) pairs.
    group: locations (file + original line range), block_lines, heuristic label.
    """
    index: Dict[str, List[Tuple[str, int]]] = {}
    norms: Dict[str, List[Tuple[int, str, int]]] = {}
    stats = {"files_scanned": 0, "files_skipped": 0, "total_groups": 0}

    for rel, path in sorted(files, key=lambda item: item[0])[:max_files]:
        try:
            if path.stat().st_size > max_file_bytes:
                stats["files_skipped"] += 1
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError, UnicodeDecodeError):
            stats["files_skipped"] += 1
            continue
        normalized = normalize_lines(text)
        norms[rel] = normalized
        stats["files_scanned"] += 1
        if len(normalized) < min_block_lines:
            continue
        for start in range(len(normalized) - min_block_lines + 1):
            window = normalized[start:start + min_block_lines]
            if sum(item[2] for item in window) < min_block_tokens:
                continue
            digest = hashlib.sha1(
                "\n".join(item[1] for item in window).encode("utf-8")
            ).hexdigest()
            index.setdefault(digest, []).append((rel, start))

    groups: List[dict] = []
    reported: List[Tuple[str, str, int, int, int]] = []
    # Deterministic candidate order (earliest start first) so maximal blocks
    # are reported before shifted sub-windows, independent of hash ordering.
    candidates: List[Tuple[str, int, str, int]] = []
    for _digest, occurrences in index.items():
        if len(occurrences) < 2:
            continue
        # Collapse overlapping windows within the same file (keep earliest).
        kept: List[Tuple[str, int]] = []
        for rel, start in occurrences:
            if kept and kept[-1][0] == rel and start < kept[-1][1] + min_block_lines:
                continue
            kept.append((rel, start))
        if len(kept) < 2 or len({rel for rel, _ in kept}) < 2:
            continue  # cross-file signal only (same-file repeats: not a finding)
        (rel_a, start_a), (rel_b, start_b) = kept[0], kept[1]
        candidates.append((rel_a, start_a, rel_b, start_b))
    for rel_a, start_a, rel_b, start_b in sorted(candidates):
        if any(
            rel_a == ra and rel_b == rb
            and start_a >= ia and start_b >= ib
            and start_a + min_block_lines <= ia + length
            and start_b + min_block_lines <= ib + length
            for ra, rb, ia, ib, length in reported
        ):
            continue  # subsumed by an already-reported maximal block
        lines_a, lines_b = norms[rel_a], norms[rel_b]
        length = min_block_lines
        while (
            start_a + length < len(lines_a)
            and start_b + length < len(lines_b)
            and lines_a[start_a + length][1] == lines_b[start_b + length][1]
        ):
            length += 1
        groups.append({
            "locations": [
                {"file": rel_a,
                 "start_line": lines_a[start_a][0],
                 "end_line": lines_a[start_a + length - 1][0]},
                {"file": rel_b,
                 "start_line": lines_b[start_b][0],
                 "end_line": lines_b[start_b + length - 1][0]},
            ],
            "block_lines": length,
            "heuristic": HEURISTIC_LABEL,
        })
        reported.append((rel_a, rel_b, start_a, start_b, length))

    groups.sort(key=lambda g: (-g["block_lines"],
                               g["locations"][0]["file"],
                               g["locations"][0]["start_line"]))
    stats["total_groups"] = len(groups)
    return groups[:max_groups], stats
