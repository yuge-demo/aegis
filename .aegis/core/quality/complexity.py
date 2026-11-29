"""WP-D complexity proxy — branching-keyword density per function.

Explicitly NOT LOC-based and NOT full cyclomatic complexity (ADR-0007):

    density = branch_points / non_empty_body_lines

branch points are decision keywords (if/elif/for/while/case/catch/except/when)
plus short-circuit operators (&&, ||), counted after stripping comments and
string literals. Function extraction is a bounded per-language heuristic
(indent blocks for Python; brace-matched signature blocks for C-family
languages; <script> section for Vue SFCs).

A high density is a REVIEW signal about cohesion and change reasons
(EQ-02/EQ-07). This module never recommends mechanical file splitting to hit a
number — long, low-density functions are deliberately NOT flagged.
"""

from __future__ import annotations

import re
from typing import List, Optional

_BRANCH_WORD_RE = re.compile(r"\b(?:if|elif|for|while|case|catch|except|when)\b")
_BRANCH_OP_RE = re.compile(r"&&|\|\|")
_CONTROL_WORDS = {
    "if", "for", "while", "switch", "catch", "synchronized", "try",
    "else", "do", "return", "new", "throw", "when",
}
_PY_DEF_RE = re.compile(r"^(\s*)(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(")
_C_SIGNATURE_RE = re.compile(r"\)\s*(?:const\s*)?(?:throws\s+[\w.,\s]+?)?\s*\{|=>\s*\{")
_C_NAME_RE = re.compile(r"([A-Za-z_$][\w$]*)\s*\([^()]*$")
_VUE_SCRIPT_RE = re.compile(r"<script\b[^>]*>([\s\S]*?)</script>", re.IGNORECASE)
_PY_TRIPLE_RE = re.compile(r"('''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\")")

HEURISTIC_LABEL = "branching-keyword density (bounded heuristic; not cyclomatic complexity, not LOC)"


def _mask_strings_comments(text: str, line_comment: str = "//") -> str:
    """Replace comment/string content with spaces, preserving newlines/length.

    Bounded state machine: no escape-aware parsing beyond backslash skips.
    """
    out: List[str] = []
    i, n = 0, len(text)
    state: Optional[str] = None  # None | 'line' | 'block' | quote char
    while i < n:
        char = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state is None:
            if char == "/" and nxt == "/":
                state = "line"
                out.append("  ")
                i += 2
                continue
            if line_comment == "#" and char == "#":
                state = "line"
                out.append(" ")
                i += 1
                continue
            if char == "/" and nxt == "*":
                state = "block"
                out.append("  ")
                i += 2
                continue
            if char in "'\"`":
                state = char
                out.append(" ")
                i += 1
                continue
            out.append(char)
            i += 1
            continue
        if state == "line":
            if char == "\n":
                state = None
                out.append("\n")
            else:
                out.append(" ")
            i += 1
            continue
        if state == "block":
            if char == "*" and nxt == "/":
                state = None
                out.append("  ")
                i += 2
                continue
            out.append("\n" if char == "\n" else " ")
            i += 1
            continue
        # inside a string literal
        if char == "\\":
            out.append("  ")
            i += 2
            continue
        if char == state:
            state = None
        out.append("\n" if char == "\n" else " ")
        i += 1
    return "".join(out)


def branch_points(cleaned_text: str) -> int:
    """Count decision keywords + short-circuit operators in masked text."""
    return len(_BRANCH_WORD_RE.findall(cleaned_text)) + len(
        _BRANCH_OP_RE.findall(cleaned_text)
    )


def _python_functions(lines: List[str]) -> List[dict]:
    functions = []
    for i, line in enumerate(lines):
        match = _PY_DEF_RE.match(line)
        if not match:
            continue
        indent = len(match.group(1).expandtabs(4))
        body: List[str] = []
        for j in range(i + 1, len(lines)):
            candidate = lines[j]
            if not candidate.strip():
                body.append(candidate)
                continue
            lead = candidate[: len(candidate) - len(candidate.lstrip())]
            if len(lead.expandtabs(4)) <= indent:
                break
            body.append(candidate)
        functions.append({"name": match.group(2), "start_line": i + 1, "body": body})
    return functions


def _match_brace(cleaned: str, open_idx: int) -> Optional[int]:
    depth = 0
    for k in range(open_idx, len(cleaned)):
        if cleaned[k] == "{":
            depth += 1
        elif cleaned[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return None


def _c_family_functions(text: str, cleaned: str) -> List[dict]:
    lines = text.splitlines()
    functions = []
    for match in _C_SIGNATURE_RE.finditer(cleaned):
        open_idx = match.end() - 1
        close_idx = _match_brace(cleaned, open_idx)
        if close_idx is None:
            continue
        prefix = cleaned[: match.start()]
        name_match = _C_NAME_RE.search(prefix)
        name = name_match.group(1) if name_match else "(anonymous)"
        if name in _CONTROL_WORDS:
            continue
        open_line = cleaned.count("\n", 0, open_idx) + 1
        close_line = cleaned.count("\n", 0, close_idx) + 1
        body = lines[open_line:close_line - 1]
        functions.append({"name": name, "start_line": open_line, "body": body})
    return functions


def analyze_file(relpath: str, text: str, max_density: float,
                 min_function_lines: int) -> List[dict]:
    """Return per-function density records for one source file.

    Each record: name, start_line, body_lines, branch_points, density, flagged.
    Functions shorter than min_function_lines are skipped (small functions are
    not a complexity concern). Language family is chosen by extension.
    """
    suffix = relpath.rsplit(".", 1)[-1].lower() if "." in relpath else ""
    offset = 0
    if suffix == "vue":
        script = _VUE_SCRIPT_RE.search(text)
        if not script:
            return []
        offset = text.count("\n", 0, script.start(1))
        text = script.group(1)
        suffix = "js"

    if suffix == "py":
        masked = _mask_strings_comments(_PY_TRIPLE_RE.sub(
            lambda m: re.sub(r"[^\n]", " ", m.group(0)), text), line_comment="#")
        functions = _python_functions(text.splitlines())
        masked_lines = masked.splitlines()
        results = []
        for func in functions:
            start = func["start_line"]  # 1-based def line
            body_masked = masked_lines[start:start + len(func["body"])]
            body_clean = [ln for ln in body_masked if ln.strip()]
            count = len(body_clean)
            if count < min_function_lines:
                continue
            points = branch_points("\n".join(body_clean))
            density = points / count
            results.append({
                "name": func["name"],
                "start_line": func["start_line"] + offset,
                "body_lines": count,
                "branch_points": points,
                "density": round(density, 4),
                "flagged": density > max_density,
            })
        return results

    # C-family: java / js / ts / jsx / tsx / vue-script / go / others
    cleaned = _mask_strings_comments(text)
    results = []
    lines = text.splitlines()
    cleaned_lines = cleaned.splitlines()
    for func in _c_family_functions(text, cleaned):
        open_line = func["start_line"]
        body_original = func["body"]
        body_masked = cleaned_lines[open_line:open_line + len(body_original)]
        body_clean = [ln for ln in body_masked if ln.strip()]
        count = len(body_clean)
        if count < min_function_lines:
            continue
        points = branch_points("\n".join(body_clean))
        density = points / count
        results.append({
            "name": func["name"],
            "start_line": open_line + offset,
            "body_lines": count,
            "branch_points": points,
            "density": round(density, 4),
            "flagged": density > max_density,
        })
    return results
