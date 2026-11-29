"""SQL migration / DDL risk analysis + data-deletion impact stub (WP-F).

Generic SQL analysis (no migration-framework targeting):

- destructive operations: DROP TABLE/DATABASE/SCHEMA, ALTER .. DROP COLUMN,
  TRUNCATE                       -> MIGRATION_DESTRUCTIVE (blocking, EQ-06)
- column type changes            -> MIGRATION_TYPE_NARROWING when the new type
  is provably smaller than the type declared in scanned CREATE TABLE DDL;
  UNKNOWN (fail-closed) when the prior type or compatibility is undeterminable
- destructive file without a detectable rollback (sibling ``*.down.sql`` /
  ``U*__`` undo / ``rollback/`` dir / inline ``-- rollback`` marker)
                                 -> MIGRATION_NO_ROLLBACK (review finding)
- DELETE FROM without WHERE      -> DATA_DELETION_UNBOUNDED (blocking)
- DELETE FROM with WHERE         -> DATA_DELETION_IMPACT stub finding: impact
  analysis is NOT implemented; the finding demands manual review (row scope,
  FK cascades, backup). It never claims an impact assessment it cannot make.

Migration order is approximated by sorted relative path (V1/V2, 001/002, ...);
the assumption is documented in ADR-0009. Files are parsed read-only; nothing
is executed against any database.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][\w$.]*)\s*\(", re.I
)
_DROP_RE = re.compile(r"DROP\s+(TABLE|DATABASE|SCHEMA)\s+(?:IF\s+EXISTS\s+)?([\w$.]+)", re.I)
_TRUNCATE_RE = re.compile(r"\bTRUNCATE\s+(?:TABLE\s+)?([\w$.]+)", re.I)
_DELETE_RE = re.compile(r"\bDELETE\s+FROM\s+([\w$.]+)", re.I)
_ALTER_TABLE_RE = re.compile(r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?([A-Za-z_][\w$.]*)", re.I)
_ALTER_DROP_COL_RE = re.compile(
    r"\bDROP\s+(?:COLUMN\s+)?"
    r"(?!CONSTRAINT\b|INDEX\b|KEY\b|PARTITION\b|FOREIGN\b|PRIMARY\b|UNIQUE\b|CHECK\b)"
    r"([A-Za-z_][\w$]*)",
    re.I,
)
_TYPE_PG_RE = re.compile(
    r"ALTER\s+COLUMN\s+(?:IF\s+EXISTS\s+)?([A-Za-z_][\w$]*)\s+(?:SET\s+DATA\s+)?TYPE\s+"
    r"([A-Za-z_]+(?:\s*\([^)]*\))?)",
    re.I,
)
_TYPE_MODIFY_RE = re.compile(
    r"MODIFY\s+(?:COLUMN\s+)?([A-Za-z_][\w$]*)\s+([A-Za-z_]+(?:\s*\([^)]*\))?)", re.I
)
_TYPE_CHANGE_RE = re.compile(
    r"CHANGE\s+(?:COLUMN\s+)?([A-Za-z_][\w$]*)\s+([A-Za-z_][\w$]*)\s+"
    r"([A-Za-z_]+(?:\s*\([^)]*\))?)",
    re.I,
)
_CONSTRAINT_WORDS = frozenset(
    {"PRIMARY", "UNIQUE", "FOREIGN", "KEY", "CONSTRAINT", "CHECK", "INDEX"}
)
# Generic SQL numeric widening lattice (no vendor specifics).
_INT_RANK = {"tinyint": 1, "smallint": 2, "mediumint": 3, "int": 4, "integer": 4, "bigint": 5}


def _strip_comments(text: str) -> str:
    """Blank out ``--`` and ``/* */`` comments outside quotes, keep newlines."""
    out = []
    i, n = 0, len(text)
    quote = None
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "-" and text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
            continue
        if ch == "/" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(c if c == "\n" else " " for c in text[i:j]))
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_statements(text: str) -> List[Tuple[str, int]]:
    """Split on ``;`` outside quotes -> (statement, start_offset)."""
    stmts = []
    buf = []
    start = None
    quote = None
    for i, ch in enumerate(text):
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            if start is None:
                start = i
            buf.append(ch)
            continue
        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append((stmt, start if start is not None else i))
            buf = []
            start = None
            continue
        if ch.isspace():
            if start is not None:
                buf.append(ch)
            continue
        if start is None:
            start = i
        buf.append(ch)
    stmt = "".join(buf).strip()
    if stmt:
        stmts.append((stmt, start if start is not None else 0))
    return stmts


def _parse_type(raw: str) -> Tuple[str, Optional[int]]:
    m = re.match(r"([A-Za-z_]+)\s*(?:\(\s*(\d+))?", raw.strip())
    if not m:
        return raw.strip().lower(), None
    return m.group(1).lower(), int(m.group(2)) if m.group(2) else None


def _create_columns(body: str) -> Dict[str, Tuple[str, Optional[int]]]:
    """Column name -> (base type, size) from a CREATE TABLE body."""
    cols: Dict[str, Tuple[str, Optional[int]]] = {}
    depth = 0
    parts: List[str] = []
    buf: List[str] = []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    for part in parts:
        tokens = part.strip().split(None, 2)
        if len(tokens) < 2:
            continue
        name = tokens[0].strip('`"[]')
        if name.upper() in _CONSTRAINT_WORDS:
            continue
        rest = part.strip()[len(tokens[0]):].strip()
        cols[name.lower()] = _parse_type(rest)
    return cols


def _matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(text)


def detect_rollback(sf) -> Optional[str]:
    """Return a description of the detected rollback mechanism, or None."""
    p: Path = sf.path
    stem = p.stem
    parent = p.parent
    candidates = [
        stem + ".down.sql", stem + ".rollback.sql", stem + "_rollback.sql",
        stem + "_down.sql", stem + ".undo.sql", stem + "_undo.sql",
    ]
    if re.match(r"^V\d+__", stem):
        candidates.append("U" + stem[1:] + ".sql")
    if stem.endswith(".up"):
        candidates.append(stem[:-3] + ".down.sql")
    for cand in candidates:
        if (parent / cand).is_file():
            return cand
    if (parent / "rollback" / p.name).is_file():
        return "rollback/" + p.name
    if re.search(r"(?im)^\s*--\s*(rollback|down|undo)\b", sf.text):
        return "inline --rollback marker"
    return None


def _finding(rule_id, category, classification, severity, blocking, sf, line, evidence, **extra):
    f = {
        "rule_id": rule_id,
        "category": category,
        "classification": classification,
        "severity": severity,
        "blocking": blocking,
        "file": sf.rel,
        "line": line,
        "evidence": evidence,
    }
    f.update(extra)
    return f


def analyze_migrations(sql_files, data_deletion_enabled: bool = True) -> List[Dict]:
    """Analyze SQL files (sorted by rel path) for migration/data-deletion risk."""
    findings: List[Dict] = []
    catalog: Dict[Tuple[str, str], Tuple[str, Optional[int]]] = {}
    for sf in sorted(sql_files, key=lambda s: s.rel):
        text = _strip_comments(sf.text)
        rollback = detect_rollback(sf)
        file_destructive = False
        for stmt, offset in _split_statements(text):
            line = text.count("\n", 0, offset) + 1
            u = stmt.upper()

            # catalog maintenance (CREATE TABLE)
            cm = _CREATE_RE.search(stmt)
            if cm:
                open_idx = cm.end() - 1
                close_idx = _matching_paren(stmt, open_idx)
                table = cm.group(1).split(".")[-1].lower()
                for col, typ in _create_columns(stmt[open_idx + 1:close_idx]).items():
                    catalog[(table, col)] = typ

            # destructive operations
            dm = _DROP_RE.search(stmt)
            if dm:
                file_destructive = True
                findings.append(_finding(
                    "SEC-MIG-DESTRUCTIVE", "migration", "MIGRATION_DESTRUCTIVE",
                    "high", True, sf, line,
                    f"DROP {dm.group(1).upper()} {dm.group(2)} — destructive DDL (EQ-06); "
                    "requires governed approval and a verified rollback",
                    rollback_detected=rollback is not None, operation=f"DROP {dm.group(1).upper()}"))
            tm = _TRUNCATE_RE.search(stmt)
            if tm:
                file_destructive = True
                findings.append(_finding(
                    "SEC-MIG-DESTRUCTIVE", "migration", "MIGRATION_DESTRUCTIVE",
                    "high", True, sf, line,
                    f"TRUNCATE {tm.group(1)} — deletes all rows without per-row logging (EQ-06)",
                    rollback_detected=rollback is not None, operation="TRUNCATE"))
            am = _ALTER_TABLE_RE.search(stmt)
            if am and u.startswith("ALTER"):
                dcm = _ALTER_DROP_COL_RE.search(stmt)
                if dcm:
                    file_destructive = True
                    findings.append(_finding(
                        "SEC-MIG-DESTRUCTIVE", "migration", "MIGRATION_DESTRUCTIVE",
                        "high", True, sf, line,
                        f"ALTER TABLE {am.group(1)} DROP COLUMN {dcm.group(1)} — "
                        "destructive DDL (EQ-06)",
                        rollback_detected=rollback is not None, operation="DROP COLUMN"))
                # column type changes
                table = am.group(1).split(".")[-1].lower()
                changes: List[Tuple[str, str]] = []
                pm = _TYPE_PG_RE.search(stmt)
                if pm:
                    changes.append((pm.group(1), pm.group(2)))
                mm = _TYPE_MODIFY_RE.search(stmt)
                if mm:
                    changes.append((mm.group(1), mm.group(2)))
                chm = _TYPE_CHANGE_RE.search(stmt)
                if chm:
                    changes.append((chm.group(2), chm.group(3)))
                for col, new_raw in changes:
                    new_base, new_size = _parse_type(new_raw)
                    old = catalog.get((table, col.lower()))
                    evidence_base = (
                        f"ALTER TABLE {table} column '{col}' type change to {new_raw.strip()}"
                    )
                    if old is None:
                        findings.append(_finding(
                            "SEC-MIG-TYPE-UNKNOWN", "migration", "UNKNOWN",
                            "medium", False, sf, line,
                            evidence_base + " — prior column type not found in scanned DDL; "
                            "narrowing can be neither confirmed nor ruled out (fail-closed UNKNOWN)"))
                        continue
                    old_base, old_size = old
                    if old_base == new_base:
                        if old_size is not None and new_size is not None:
                            if new_size < old_size:
                                file_destructive = True
                                findings.append(_finding(
                                    "SEC-MIG-TYPE-NARROW", "migration", "MIGRATION_TYPE_NARROWING",
                                    "high", True, sf, line,
                                    evidence_base + f" — narrows {old_base}({old_size}) -> "
                                    f"{new_base}({new_size}); existing data may be truncated"))
                            continue
                        if old_size is None and new_size is None:
                            continue
                        findings.append(_finding(
                            "SEC-MIG-TYPE-UNKNOWN", "migration", "UNKNOWN",
                            "medium", False, sf, line,
                            evidence_base + " — size/precision change undeterminable "
                            "(fail-closed UNKNOWN)"))
                        continue
                    if old_base in _INT_RANK and new_base in _INT_RANK:
                        if _INT_RANK[new_base] < _INT_RANK[old_base]:
                            file_destructive = True
                            findings.append(_finding(
                                "SEC-MIG-TYPE-NARROW", "migration", "MIGRATION_TYPE_NARROWING",
                                "high", True, sf, line,
                                evidence_base + f" — narrows {old_base} -> {new_base}"))
                        continue
                    if new_base in ("text", "clob") and old_base in ("varchar", "char", "text"):
                        continue  # widening to unbounded text
                    findings.append(_finding(
                        "SEC-MIG-TYPE-UNKNOWN", "migration", "UNKNOWN",
                        "medium", False, sf, line,
                        evidence_base + f" — type family changed ({old_base} -> {new_base}); "
                        "compatibility undeterminable (fail-closed UNKNOWN)"))

            # data deletion
            if data_deletion_enabled:
                delm = _DELETE_RE.search(stmt)
                if delm:
                    if not re.search(r"\bWHERE\b", stmt, re.I):
                        file_destructive = True
                        findings.append(_finding(
                            "SEC-DATA-DEL-UNBOUNDED", "data-deletion", "DATA_DELETION_UNBOUNDED",
                            "high", True, sf, line,
                            f"DELETE FROM {delm.group(1)} without WHERE — unbounded deletion "
                            "(EQ-06); impact analysis stub cannot bound the row scope"))
                    else:
                        findings.append(_finding(
                            "SEC-DATA-DEL-IMPACT-STUB", "data-deletion", "DATA_DELETION_IMPACT",
                            "medium", False, sf, line,
                            f"DELETE FROM {delm.group(1)} with WHERE — data-deletion impact "
                            "analysis is a STUB (not implemented): manually verify row scope, "
                            "FK cascades and backup before execution"))

        if file_destructive and rollback is None:
            findings.append(_finding(
                "SEC-MIG-NO-ROLLBACK", "migration", "MIGRATION_NO_ROLLBACK",
                "medium", False, sf, 1,
                "destructive migration without a detectable rollback "
                "(no *.down.sql / U*__ undo / rollback/ sibling / inline --rollback marker); "
                "EQ-06 requires a recovery path"))
    return findings