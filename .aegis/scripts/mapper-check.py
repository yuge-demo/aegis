#!/usr/bin/env python3
"""mapper-check.py — ARCH-003 Mapper data-ownership checker (AEGIS v1.1 P2-B).

Project-aware. All module / mapper-root / table-ownership knowledge comes from
the unified config model (core.loader.load_config). No RuoYi table names, no
TABLE_OWNER dictionary, no namespace-as-ownership guessing.

Frozen consumer contracts (verified, NOT modified by P2-B):
  gate-check.py:51-53   CHECKS["mapper"] = "mapper-check.py scan", cwd=project root
  gate-check.py:113-118 run_checker: exit==0 -> PASS else FAIL; output=stdout[:5000]
  gate-check.py:146-149 classify_gate(mapper): PASS + ("ARCH_003_VIOLATION" or
                        "CROSS_MODULE" in stdout) -> REVIEW; else PASS.
                        There is NO BLOCK path for mapper in the frozen gate;
                        BLOCK belongs to the arch/baseline confirmed paths.
  baseline-check.py     compare() consumes phase2.1/p3a only; it does NOT consume
                        p3c-scan.json. P2-B keeps writing a compatible artifact;
                        mapper baseline consumption is a P2-C candidate.

Fail-closed exit codes (frozen gate: exit!=0 -> FAIL; exit==0 -> PASS then
stdout markers; the mapper path has no BLOCK/UNKNOWN stdout branch):
  COMPLETED, no block/unknown  -> 0   (gate REVIEW if CROSS_MODULE marker else PASS)
  COMPLETED, new WRITE/expired -> 4   (gate FAIL — blocking equivalent of BLOCK)
  COMPLETED, unknown_count>0   -> 3   (gate FAIL — unknown SQL is not a pass)
  BLOCKED                      -> 2   (gate FAIL)
  SKIPPED (mybatis disabled)   -> 0   (intentional skip; reason printed)
True BLOCK is reserved by the frozen gate for baseline-confirmed new violations;
mapper signals new cross-module WRITE / expired exceptions via non-zero exit.

Reuse (EQ-05, single owner of business rules): build_table_owner / load_exceptions
/ match_exception / discover_maven / build_classifier are imported from the
frozen P2-A arch-check.py — not re-implemented here.

Stdlib only. Python >= 3.9.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

AEGIS_DIR = Path(__file__).resolve().parent.parent   # .aegis/
sys.path.insert(0, str(AEGIS_DIR))
from core.mapper_scope import _discover_resource_mappers, _is_mapper_xml, declared_xml
from core.loader import load_config            # noqa: E402
from core.models import Module                 # noqa: E402

# Reuse the frozen P2-A ownership/exception helpers (single source of truth).
_spec = importlib.util.spec_from_file_location(
    "_aegis_arch_check", str(Path(__file__).resolve().parent / "arch-check.py"))
_arch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_arch)
build_table_owner = _arch.build_table_owner
load_exceptions = _arch.load_exceptions
match_exception = _arch.match_exception
discover_maven = _arch.discover_maven
build_classifier = _arch.build_classifier
_rel = _arch._rel
_line_of = _arch._line_of

VERSION = "1.1.2-p2b2"
DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["mapper"]

STATUS_COMPLETED = "COMPLETED"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_SKIPPED = "SKIPPED"
EXIT_COMPLETED = 0
EXIT_BLOCKED = 2
EXIT_UNKNOWN = 3
EXIT_VIOLATION = 4

READ = "READ"
WRITE = "WRITE"
RULE = "ARCH-003"

# ---------------------------------------------------------------------------
# SQL table-access extraction (tokenizer + context walker).
# Recognises READ and WRITE targets in the SAME statement, incl. subqueries,
# CTEs, UNION, multi-table UPDATE/DELETE, INSERT..SELECT, REPLACE, MERGE.
# ---------------------------------------------------------------------------
_DYN = "__DYN__"          # marker for a MyBatis ${...} identifier substitution
_BIND = "?"               # marker for a MyBatis #{...} value placeholder

_TOKEN_RE = re.compile(
    r"(?P<ws>\s+)"
    r"|(?P<qident>`[^`]*`|\"[^\"]*\"|\[[^\]]*\])"
    r"|(?P<string>'(?:[^']|'')*')"
    r"|(?P<word>[A-Za-z_][A-Za-z_0-9$]*)"
    r"|(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<sym>[(),.;=<>!+\-*/%])"
)

# Words that terminate a table list / are never table names.
_STOP = {
    "WHERE", "GROUP", "ORDER", "HAVING", "LIMIT", "OFFSET", "UNION", "EXCEPT",
    "INTERSECT", "MINUS", "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS",
    "STRAIGHT_JOIN", "ON", "USING", "SET", "VALUES", "VALUE", "SELECT", "FROM",
    "INTO", "UPDATE", "DELETE", "INSERT", "REPLACE", "MERGE", "WITH", "AS",
    "AND", "OR", "NOT", "NULL", "IS", "IN", "EXISTS", "BETWEEN", "LIKE", "CASE",
    "WHEN", "THEN", "ELSE", "END", "ASC", "DESC", "FOR", "OF", "RETURNING",
    "OVER", "PARTITION", "BY", "ROWS", "RANGE", "WINDOW", "FETCH", "FIRST",
    "NEXT", "ONLY", "LATERAL", "DUPLICATE", "KEY", "IGNORE", "LOW_PRIORITY",
    "DELAYED", "HIGH_PRIORITY", "QUICK", "SQL_NO_CACHE", "SQL_CALC_FOUND_ROWS",
    "DISTINCT", "ALL", "ANY", "SOME", "TOP", "RECURSIVE", "NATURAL", "OUTER",
    "APPLY", "PIVOT", "UNPIVOT", "MATCHED", "SOURCE", "TARGET", "WHEN",
}
_JOINERS = {"JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "STRAIGHT_JOIN",
            "NATURAL", "OUTER"}


def _prepare_sql(sql: str):
    """Replace MyBatis placeholders; strip SQL comments. Return (text, has_dollar)."""
    has_dollar = "${" in sql
    sql = re.sub(r"#\{[^}]*\}", " ? ", sql)          # value bind -> never a table
    sql = re.sub(r"\$\{[^}]*\}", f" {_DYN} ", sql)    # identifier substitution
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return sql, has_dollar


def _tokenize(sql: str):
    toks = []
    for m in _TOKEN_RE.finditer(sql):
        kind = m.lastgroup
        text = m.group()
        if kind == "ws":
            continue
        if kind == "word":
            toks.append(("word", text.upper(), text))
        elif kind == "qident":
            inner = text[1:-1]
            toks.append(("qident", inner.upper(), inner))
        elif kind == "string":
            toks.append(("string", text, text))
        elif kind == "num":
            toks.append(("num", text, text))
        else:
            toks.append(("sym", text, text))
    return toks


def _match_parens(toks):
    stack, pairs = [], {}
    for i, (k, u, r) in enumerate(toks):
        if k == "sym" and u == "(":
            stack.append(i)
        elif k == "sym" and u == ")" and stack:
            pairs[stack.pop()] = i
    return pairs


def _is_table_token(toks, i):
    if i >= len(toks):
        return False
    k, u, r = toks[i]
    return k in ("word", "qident") and u not in _STOP and u != _BIND


def _read_table(toks, i, cte_names):
    """Read [schema.]name at i. Return (ref|None, next_i). ref={name,raw,dynamic}."""
    n = len(toks)
    if not _is_table_token(toks, i):
        return None, i
    parts, raw_parts = [], []
    dynamic = False
    j = i
    while j < n and toks[j][0] in ("word", "qident"):
        k, u, r = toks[j]
        if u == _DYN:
            dynamic = True
            parts.append(_DYN)
            raw_parts.append("${...}")
        elif u in _STOP or u == _BIND:
            break
        else:
            parts.append(u)
            raw_parts.append(r)
        j += 1
        if j < n and toks[j][0] == "sym" and toks[j][1] == ".":
            j += 1
            continue
        break
    if not parts:
        return None, i
    bare = parts[-1]
    full = ".".join(raw_parts)
    # skip optional alias: [AS] alias  (alias is a non-keyword word)
    if j < n and toks[j][0] == "word" and toks[j][1] == "AS":
        j += 1
        if j < n and toks[j][0] in ("word", "qident") and toks[j][1] not in _STOP:
            j += 1
    elif (j < n and toks[j][0] in ("word", "qident")
          and toks[j][1] not in _STOP and toks[j][1] != _DYN):
        j += 1
    ref = {"name": bare, "raw": full, "dynamic": dynamic,
           "is_cte": bare in cte_names}
    return ref, j


def _skip_alias_only(toks, j):
    return j


def extract_tables(sql: str):
    """Return list of {name, raw, operation, dynamic} for real table accesses."""
    text, _ = _prepare_sql(sql)
    toks = _tokenize(text)
    parens = _match_parens(toks)
    out = []
    cte_names = set()
    _walk(toks, 0, len(toks), parens, cte_names, out)
    # de-duplicate (name, operation), keep first
    seen, uniq = set(), []
    for r in out:
        key = (r["name"], r["operation"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    return uniq


def _walk(toks, i, n, parens, cte_names, out):
    """Walk a statement segment [i,n). Emits table refs into out."""
    verb = None                 # SELECT/INSERT/UPDATE/DELETE/REPLACE/MERGE

    def add(ref, op):
        if ref is None or ref["is_cte"]:
            return
        out.append({"name": ref["name"], "raw": ref["raw"],
                    "operation": op, "dynamic": ref["dynamic"]})

    def read_list(start, op, stop_extra=(), exclude=()):
        """Read comma-separated table list (each may be a subquery)."""
        j = start
        while j < n:
            k, u, r = toks[j]
            if k == "sym" and u == "(":
                # subquery or derived table
                close = parens.get(j)
                if close is not None:
                    inner_first = _first_word(toks, j + 1, close)
                    if inner_first in ("SELECT", "WITH"):
                        _walk(toks, j + 1, close, parens, cte_names, out)
                    j = close + 1
                else:
                    j += 1
                # optional alias after derived table
                if j < n and toks[j][0] == "word" and toks[j][1] == "AS":
                    j += 1
                if j < n and toks[j][0] in ("word", "qident") and toks[j][1] not in _STOP:
                    j += 1
            elif _is_table_token(toks, j):
                ref, j2 = _read_table(toks, j, cte_names)
                if ref is not None and ref["name"] not in exclude:
                    add(ref, op)
                j = j2
            else:
                break
            # comma continues the list
            if j < n and toks[j][0] == "sym" and toks[j][1] == ",":
                j += 1
                continue
            break
        return j

    while i < n:
        k, u, r = toks[i]
        if k == "sym" and u == "(":
            close = parens.get(i)
            if close is not None:
                fw = _first_word(toks, i + 1, close)
                if fw in ("SELECT", "WITH"):
                    _walk(toks, i + 1, close, parens, cte_names, out)
                i = close + 1
            else:
                i += 1
            continue
        if k != "word":
            i += 1
            continue

        if u == "WITH" and verb is None:
            i = _parse_cte(toks, i + 1, n, parens, cte_names, out)
            continue
        if u in ("SELECT",):
            verb = "SELECT"
            i += 1
            continue
        if u in ("INSERT", "REPLACE"):
            verb = u
            i += 1
            continue
        if u == "MERGE":
            verb = "MERGE"
            i += 1
            continue
        if u == "UPDATE" and verb is None:
            verb = "UPDATE"
            i = _parse_update(toks, i + 1, n, parens, cte_names, out, add)
            continue
        if u == "DELETE" and verb is None:
            verb = "DELETE"
            i = _parse_delete(toks, i + 1, n, parens, cte_names, out, add)
            continue
        if u == "INTO" and verb in ("INSERT", "REPLACE", "MERGE"):
            ref, i2 = _read_table(toks, i + 1, cte_names)
            add(ref, WRITE)
            i = i2
            continue
        if u == "USING" and verb == "MERGE":
            i = read_list(i + 1, READ)
            continue
        if u == "FROM":
            i = read_list(i + 1, READ)
            continue
        if u in _JOINERS:
            # find the JOIN keyword then read one READ table
            j = i
            while j < n and toks[j][0] == "word" and toks[j][1] in _JOINERS:
                j += 1
            if j < n and toks[j][0] == "word" and toks[j][1] == "JOIN":
                j += 1
            ref, i2 = _read_table(toks, j, cte_names)
            add(ref, READ)
            i = i2
            continue
        if u == "SET":
            i += 1
            continue
        if u == "UNION":
            i += 1
            continue
        i += 1
    return i


def _first_word(toks, i, n):
    while i < n:
        if toks[i][0] == "word":
            return toks[i][1]
        i += 1
    return None


def _parse_cte(toks, i, n, parens, cte_names, out):
    """Parse WITH name AS (...) [, name2 AS (...)] ... return index after CTEs."""
    if i < n and toks[i][0] == "word" and toks[i][1] == "RECURSIVE":
        i += 1
    while i < n:
        if toks[i][0] not in ("word", "qident") or toks[i][1] in _STOP:
            break
        name = toks[i][1]
        i += 1
        if i < n and toks[i][0] == "word" and toks[i][1] == "AS":
            i += 1
        # optional column list (...)
        if i < n and toks[i][0] == "sym" and toks[i][1] == "(":
            # could be column list before AS-body; detect by next word after close
            close = parens.get(i)
            if close is not None:
                fw = _first_word(toks, i + 1, close)
                if fw not in ("SELECT", "WITH"):
                    i = close + 1   # column list, skip
        if i < n and toks[i][0] == "sym" and toks[i][1] == "(":
            close = parens.get(i)
            if close is not None:
                cte_names.add(name)
                _walk(toks, i + 1, close, parens, cte_names, out)
                i = close + 1
        if i < n and toks[i][0] == "sym" and toks[i][1] == ",":
            i += 1
            continue
        break
    return i


def _read_table_alias(toks, i, cte_names):
    """Like _read_table but also returns the table alias (upper) or None."""
    n = len(toks)
    if not _is_table_token(toks, i):
        return None, None, i
    parts, raw_parts = [], []
    dynamic = False
    j = i
    while j < n and toks[j][0] in ("word", "qident"):
        k, u, r = toks[j]
        if u == _DYN:
            dynamic = True
            parts.append(_DYN)
            raw_parts.append("${...}")
        elif u in _STOP or u == _BIND:
            break
        else:
            parts.append(u)
            raw_parts.append(r)
        j += 1
        if j < n and toks[j][0] == "sym" and toks[j][1] == ".":
            j += 1
            continue
        break
    if not parts:
        return None, None, i
    bare = parts[-1]
    full = ".".join(raw_parts)
    alias = None
    if j < n and toks[j][0] == "word" and toks[j][1] == "AS":
        j += 1
        if j < n and toks[j][0] in ("word", "qident") and toks[j][1] not in _STOP:
            alias = toks[j][1]
            j += 1
    elif (j < n and toks[j][0] in ("word", "qident")
          and toks[j][1] not in _STOP and toks[j][1] != _DYN):
        alias = toks[j][1]
        j += 1
    ref = {"name": bare, "raw": full, "dynamic": dynamic,
           "is_cte": bare in cte_names}
    return ref, alias, j


def _skip_on(toks, j, n, parens):
    """Skip a JOIN ... ON <cond> up to the next JOIN/SET/WHERE/clause keyword."""
    while j < n:
        k, u, r = toks[j]
        if k == "sym" and u == "(":
            close = parens.get(j)
            j = (close + 1) if close is not None else j + 1
            continue
        if k == "word" and (u in _JOINERS or u in (
                "JOIN", "SET", "WHERE", "ORDER", "LIMIT", "GROUP",
                "HAVING", "UNION", "RETURNING")):
            break
        j += 1
    return j


def _at_assignment(toks, j, n):
    """B4/ADR-0003 D4: True if toks[j] begins a SET assignment LHS (`col = ...` or
    `alias.col = ...`) — an implicit SET boundary even when the SET keyword was lost.
    A real table reference is never immediately followed by `=` at top level."""
    if j >= n or toks[j][0] not in ("word", "qident"):
        return False
    k = j
    while k < n and toks[k][0] in ("word", "qident"):
        k += 1
        if k < n and toks[k][0] == "sym" and toks[k][1] == ".":
            k += 1
            continue
        break
    return k < n and toks[k][0] == "sym" and toks[k][1] == "="


def _collect_table_scope(toks, j, n, parens, cte_names, out, stop_words):
    """Collect (ref, alias) table refs in an UPDATE-target / FROM scope, walking
    JOIN/ON and derived-table subqueries (READ). Stops at stop_words."""
    scope = []
    while j < n:
        k, u, r = toks[j]
        if k == "word" and u in stop_words:
            break
        if _at_assignment(toks, j, n):
            break   # implicit SET boundary: columns are fields, never tables
        if k == "word" and (u in _JOINERS or u == "JOIN"):
            j += 1
            continue
        if k == "word" and u == "ON":
            j = _skip_on(toks, j + 1, n, parens)
            continue
        if k == "sym" and u == "(":
            close = parens.get(j)
            if close is not None:
                fw = _first_word(toks, j + 1, close)
                if fw in ("SELECT", "WITH"):
                    _walk(toks, j + 1, close, parens, cte_names, out)
                j = close + 1
            else:
                j += 1
            if j < n and toks[j][0] == "word" and toks[j][1] == "AS":
                j += 1
            if j < n and toks[j][0] in ("word", "qident") and toks[j][1] not in _STOP:
                j += 1
            continue
        if _is_table_token(toks, j):
            ref, alias, j2 = _read_table_alias(toks, j, cte_names)
            if ref is not None:
                scope.append((ref, alias))
            j = j2
            continue
        j += 1
    return j, scope


def _skip_set_rhs(toks, j, n, parens, cte_names, out):
    """Skip one SET assignment RHS (= expr) to the next top-level comma or
    clause keyword; unfold parenthesised SELECT subqueries as READ."""
    while j < n:
        k, u, r = toks[j]
        if k == "sym" and u == "(":
            close = parens.get(j)
            if close is not None:
                fw = _first_word(toks, j + 1, close)
                if fw in ("SELECT", "WITH"):
                    _walk(toks, j + 1, close, parens, cte_names, out)
                j = close + 1
            else:
                j += 1
            continue
        if k == "sym" and u == ",":
            break
        if k == "word" and u in ("WHERE", "ORDER", "LIMIT", "GROUP",
                                 "HAVING", "RETURNING"):
            break
        j += 1
    return j


def _parse_set(toks, j, n, parens, cte_names, out, alias_map, name_map, scope):
    """Parse SET assignments; return (next_i, write_refs, unknown_target).
    A qualified LHS (alias.col) maps to its real table; an unqualified column
    is only unambiguous when the scope has exactly one real table."""
    write_refs = []
    unknown = False
    real = [ref for ref, a in scope if not ref["is_cte"]]
    while j < n:
        k, u, r = toks[j]
        if k == "word" and u in ("WHERE", "ORDER", "LIMIT", "GROUP",
                                 "HAVING", "RETURNING"):
            break
        if k in ("word", "qident") and u not in _STOP and u != _BIND:
            parts = []
            jj = j
            while jj < n and toks[jj][0] in ("word", "qident"):
                parts.append(toks[jj][1])
                jj += 1
                if jj < n and toks[jj][0] == "sym" and toks[jj][1] == ".":
                    jj += 1
                    continue
                break
            if len(parts) >= 2:
                target = alias_map.get(parts[0]) or name_map.get(parts[0])
                if target is None:
                    unknown = True
                else:
                    write_refs.append(target)
            elif len(real) == 1:
                write_refs.append(real[0])
            else:
                unknown = True   # unqualified column, ambiguous write target
            j = jj
        j = _skip_set_rhs(toks, j, n, parens, cte_names, out)
        if j < n and toks[j][0] == "sym" and toks[j][1] == ",":
            j += 1
            continue
        break
    return j, write_refs, unknown


def _emit_scope(scope, write_names, out, add, unknown):
    """Emit each scope table as WRITE (if a target) else READ; an undeterminable
    write target becomes a dynamic UNKNOWN ref (never downgraded to READ)."""
    for ref, alias in scope:
        if ref["is_cte"]:
            continue
        add(ref, WRITE if ref["name"] in write_names else READ)
    if unknown:
        out.append({"name": _DYN, "raw": "${undeterminable write target}",
                    "operation": WRITE, "dynamic": True})


def _parse_update(toks, i, n, parens, cte_names, out, add):
    """Multi-table UPDATE: scope tables READ by default; SET targets WRITE."""
    j, scope = _collect_table_scope(toks, i, n, parens, cte_names, out, {"SET"})
    alias_map, name_map = {}, {}
    for ref, alias in scope:
        if ref["is_cte"]:
            continue
        name_map[ref["name"]] = ref
        if alias:
            alias_map[alias] = ref
    write_refs, unknown = [], False
    if j < n and toks[j][0] == "word" and toks[j][1] == "SET":
        j, write_refs, unknown = _parse_set(
            toks, j + 1, n, parens, cte_names, out, alias_map, name_map, scope)
    elif scope:
        unknown = True   # UPDATE without SET — write target undeterminable
    write_names = {r["name"] for r in write_refs}
    _emit_scope(scope, write_names, out, add, unknown)
    return j


def _read_delete_target_list(toks, j, n, cte_names):
    """Read a comma-separated DELETE target list (aliases or real table names;
    schema-qualified / backtick identifiers ok). Stops at a clause keyword
    (USING / FROM / WHERE ...). Returns (refs, next_j). Reuses _read_table —
    no simple keyword guessing of the write target (F-36)."""
    refs = []
    while j < n and _is_table_token(toks, j):
        ref, j2 = _read_table(toks, j, cte_names)
        if ref is not None:
            refs.append(ref)
        j = j2
        if j < n and toks[j][0] == "sym" and toks[j][1] == ",":
            j += 1
            continue
        break
    return refs, j


def _parse_delete(toks, i, n, parens, cte_names, out, add):
    """MySQL multi-table DELETE write targeting (F-36).

    A: DELETE target_list FROM table_references
    B: DELETE FROM target_list USING table_references
    Single: DELETE FROM t [WHERE ...]

    Every target (alias or real name) is mapped to its real table via the
    alias/name map built from the table_references scope; ALL resolved targets
    are WRITE, the remaining scope tables are READ. An unresolved/ambiguous
    target yields UNKNOWN (never downgraded to READ)."""
    j = i
    while j < n and toks[j][0] == "word" and toks[j][1] in (
            "LOW_PRIORITY", "QUICK", "IGNORE"):
        j += 1
    stop = {"WHERE", "ORDER", "LIMIT", "GROUP", "HAVING", "UNION", "RETURNING"}
    target_refs = []
    scope = []
    if j < n and toks[j][0] == "word" and toks[j][1] == "FROM":
        # DELETE FROM ... : a target list, optionally USING table_references.
        j += 1
        from_refs, j = _read_delete_target_list(toks, j, n, cte_names)
        target_refs = from_refs
        if j < n and toks[j][0] == "word" and toks[j][1] == "USING":
            # form B: targets resolve against the USING table_references.
            j += 1
            j, scope = _collect_table_scope(
                toks, j, n, parens, cte_names, out, stop)
        else:
            # no USING: the FROM list itself are the delete targets; any
            # following JOIN sources are READ scope.
            j, extra = _collect_table_scope(
                toks, j, n, parens, cte_names, out, stop)
            scope = [(r, None) for r in from_refs] + extra
    else:
        # form A: DELETE target_list FROM table_references.
        target_refs, j = _read_delete_target_list(toks, j, n, cte_names)
        if j < n and toks[j][0] == "word" and toks[j][1] == "FROM":
            j, scope = _collect_table_scope(
                toks, j + 1, n, parens, cte_names, out, stop)
    targets = [r["name"] for r in target_refs]
    alias_map, name_map = {}, {}
    for ref, alias in scope:
        if ref["is_cte"]:
            continue
        name_map[ref["name"]] = ref
        if alias:
            alias_map[alias] = ref
    write_names, unknown = set(), False
    if targets:
        for t in targets:
            ref = alias_map.get(t) or name_map.get(t)
            if ref is None:
                unknown = True
            else:
                write_names.add(ref["name"])
    else:
        real = [ref for ref, a in scope if not ref["is_cte"]]
        if real:
            write_names.add(real[0]["name"])
        else:
            unknown = True
    _emit_scope(scope, write_names, out, add, unknown)
    return j


# ---------------------------------------------------------------------------
# MyBatis XML parsing: statements, sql fragments, include resolution, dynamic
# tags. Dynamic CONDITIONS do not block table identification; ${} in a table
# position yields UNKNOWN; unresolved include yields UNKNOWN (never silent).
# ---------------------------------------------------------------------------
_STMT_TAGS = {"select", "insert", "update", "delete"}
_DYNAMIC_TAGS = {"if", "choose", "when", "otherwise", "foreach", "where",
                 "set", "trim", "bind"}


_MAX_INCLUDE_DEPTH = 20

_LEADING_AND_OR = re.compile(r"(?i)^(?:AND|OR)\b\s*")


def _apply_dynamic_tag(tag, elem, inner):
    """B4/ADR-0003 D4: restore the MyBatis dynamic-tag SQL affixes that plain text
    flattening drops. <set> contributes SET (trailing comma trimmed); <where>
    contributes WHERE (leading AND/OR trimmed); <trim> applies its
    prefix/suffix/prefixOverrides/suffixOverrides; <foreach> applies open/close.
    Other tags (if/choose/when/otherwise/bind/unknown) pass through unchanged. An
    empty body contributes no keyword (MyBatis omits it). Without this, an UPDATE
    whose SET comes from <set>/<trim> loses the SET keyword and its column names
    are misread as tables (the field-name-as-table defect)."""
    body = inner.strip()
    if tag == "set":
        if not body:
            return " "
        return " SET " + body.rstrip().rstrip(",").rstrip() + " "
    if tag == "where":
        if not body:
            return " "
        return " WHERE " + _LEADING_AND_OR.sub("", body) + " "
    if tag == "trim":
        if not body:
            return " "
        b = body
        po = (elem.get("prefixOverrides", "") or "").strip()
        if po:
            for ov in po.split("|"):
                ov = ov.strip()
                if ov and re.match(r"(?i)^" + re.escape(ov) + r"(?:\b|\s)", b):
                    b = b[len(ov):].lstrip()
                    break
        so = (elem.get("suffixOverrides", "") or "").strip()
        if so:
            for ov in so.split("|"):
                ov = ov.strip()
                if ov and b.rstrip().lower().endswith(ov.lower()):
                    b = b.rstrip()[: -len(ov)].rstrip()
                    break
        prefix = elem.get("prefix", "") or ""
        suffix = elem.get("suffix", "") or ""
        return " " + prefix + " " + b + " " + suffix + " "
    if tag == "foreach":
        open_ = elem.get("open", "") or ""
        close_ = elem.get("close", "") or ""
        return " " + open_ + " " + inner + " " + close_ + " "
    return inner


def _flatten(elem, global_fragments, namespace, unresolved, depth=0, stack=(),
             include_errors=None):
    """Concatenate SQL text, resolving <include> against the GLOBAL fragment
    index keyed by (namespace, sql_id) (F-37). A short refid resolves in the
    current namespace; a fully-qualified refid must match EXACTLY — there is no
    fallback to a local same-name fragment. Unresolved / dynamic refids and
    cycle/depth overflow yield a ${...} marker (UNKNOWN), never an empty string
    that would silently erase the SQL. A nested fragment resolves its own short
    refids in ITS namespace, preserving the include call context."""
    if include_errors is None:
        include_errors = []
    if depth > _MAX_INCLUDE_DEPTH:
        include_errors.append(("INCLUDE_DEPTH_EXCEEDED",
                               f"include nesting exceeds {_MAX_INCLUDE_DEPTH}"))
        return f" {_DYN} "
    parts = []
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        tag = child.tag.lower() if isinstance(child.tag, str) else ""
        if tag == "include":
            refid = (child.get("refid", "") or "").strip()
            if not refid:
                unresolved.append("(empty)")
                parts.append(f" {_DYN} ")
            elif "${" in refid or "#{" in refid:
                # dynamic refid cannot be resolved statically -> UNKNOWN
                unresolved.append(refid)
                parts.append(f" {_DYN} ")
            else:
                if "." in refid:
                    fns, fid = refid.rsplit(".", 1)   # fully-qualified refid
                else:
                    fns, fid = namespace, refid        # local short refid
                key = (fns, fid)
                frag = global_fragments.get(key)
                if frag is None:
                    # exact match only; never fall back to a local same-name
                    unresolved.append(refid)
                    parts.append(f" {_DYN} ")
                elif key in stack:
                    include_errors.append((
                        "INCLUDE_CYCLE",
                        "circular include " + " -> ".join(
                            f"{ns}.{sid}" for ns, sid in stack + (key,))))
                    parts.append(f" {_DYN} ")
                else:
                    parts.append(_flatten(frag, global_fragments, fns,
                                          unresolved, depth + 1,
                                          stack + (key,), include_errors))
        else:
            # dynamic tags / nested statements / unknown tags: unfold text, then
            # restore the MyBatis SQL affixes (B4/ADR-0003 D4) so <set>/<where>/<trim>
            # contribute their SET/WHERE/prefix keywords.
            inner = _flatten(child, global_fragments, namespace,
                             unresolved, depth + 1, stack, include_errors)
            parts.append(_apply_dynamic_tag(tag, child, inner))
        if child.tail:
            parts.append(child.tail)
    return " ".join(parts)


def _statement_line(content: str, sql_id: str, table_raw: str, fallback: int):
    """Best-effort source line for a table inside a statement block."""
    m = re.search(r'<(?:select|insert|update|delete)\b[^>]*\bid\s*=\s*["\']'
                  + re.escape(sql_id) + r'["\']', content)
    if not m:
        return fallback
    block_start = m.start()
    start_line = content.count("\n", 0, block_start) + 1
    # find end of this statement block
    end_m = re.search(r"</(?:select|insert|update|delete)>", content[block_start:])
    block_end = block_start + (end_m.end() if end_m else len(content) - block_start)
    block = content[block_start:block_end]
    bare = table_raw.split(".")[-1].strip("`\"[] ")
    tm = re.search(r"(?<![\w])" + re.escape(bare) + r"(?![\w])", block, re.I)
    if tm:
        return start_line + block.count("\n", 0, tm.start())
    return start_line


def _read_mapper_raw(path: Path):
    """F-37 Phase 1: parse a Mapper XML WITHOUT resolving includes.
    Return (namespace, fragment_elems, statement_elems, content, err).
    fragment_elems: {sql_id: elem}; statement_elems: [(sql_id, tag, elem)]."""
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, {}, [], "", f"read failed: {exc}"
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        return None, {}, [], "", f"XML parse error: {exc}"
    if root.tag != "mapper":
        return None, {}, [], "", "root element is not <mapper>"
    namespace = root.get("namespace", "")
    frag_elems = {}
    for sql in root.findall("sql"):
        sid = sql.get("id")
        if sid:
            frag_elems[sid] = sql
    stmt_elems = []
    for elem in root:
        tag = elem.tag.lower() if isinstance(elem.tag, str) else ""
        if tag in _STMT_TAGS:
            stmt_elems.append((elem.get("id", ""), tag, elem))
    return namespace, frag_elems, stmt_elems, content, None


def _resolve_statements(stmt_elems, namespace, global_fragments, content):
    """F-37 Phase 2: resolve each statement's includes against the global
    (namespace, sql_id) fragment index. Returns the statement dict list."""
    statements = []
    for sql_id, tag, elem in stmt_elems:
        unresolved = []
        include_errors = []
        sql = _flatten(elem, global_fragments, namespace, unresolved, 0, (),
                       include_errors)
        statements.append({
            "sql_id": sql_id, "kind": tag, "sql": sql,
            "unresolved": unresolved, "include_errors": include_errors,
            "dynamic_dollar": "${" in sql,
            "content": content,
        })
    return statements


def parse_mapper_file(path: Path, global_fragments=None):
    """Return (namespace, statements, parse_error). statements: list of
    {sql_id, kind, sql, unresolved, include_errors, dynamic_dollar, content}.

    global_fragments: optional {(namespace, sql_id): elem} index spanning ALL
    mapper files (F-37 two-phase scan). When None, a local single-file index is
    used (backward-compatible standalone behaviour)."""
    namespace, frag_elems, stmt_elems, content, err = _read_mapper_raw(path)
    if err is not None:
        return None, [], err
    if global_fragments is None:
        global_fragments = {(namespace, sid): e
                            for sid, e in frag_elems.items()}
    statements = _resolve_statements(stmt_elems, namespace, global_fragments,
                                     content)
    return namespace, statements, None


# ---------------------------------------------------------------------------
# Module mapping (mapper_roots authority) + namespace cross-validation.
# ---------------------------------------------------------------------------
def _module_for_file(path: Path, modules):
    """Return list of modules whose mapper_roots contain path (absolute)."""
    owners = []
    rp = path.resolve()
    for m in modules:
        for root in m.mapper_roots:
            try:
                rr = Path(root).resolve()
            except (OSError, ValueError):
                continue
            if rp == rr or rr in rp.parents:
                owners.append(m)
                break
    return owners


def _norm_table(name: str) -> str:
    """Normalize a SQL table identifier for ownership lookup: strip quotes,
    take bare table part of schema-qualified name, lowercase."""
    bare = name.split(".")[-1]
    return bare.strip("`\"[] ").lower()


def _is_system_ref(ref, key, system_set):
    """B4/ADR-0003 D3: a system-schema / pseudo-table reference. information_schema
    is detected by its RAW schema prefix (ownership normalization strips schema);
    dual and configured system_tables are matched by bare normalized name."""
    raw = (ref.get("raw") or "").lower()
    if raw == "information_schema" or raw.startswith("information_schema."):
        return True
    return key in system_set


# ---------------------------------------------------------------------------
# Scan orchestration.
# ---------------------------------------------------------------------------
def scan_project(config_path: Path):
    cfg_result = load_config(str(config_path))
    cfg = cfg_result.config
    project_root = Path(cfg.project_root).resolve() if cfg else Path(os.getcwd()).resolve()
    scan_root = Path(cfg.scan_root).resolve() if cfg else Path(os.getcwd()).resolve()
    structure = []
    findings = []
    reasons = []

    def sf(rule, detail, **kw):
        structure.append({"rule": rule, "classification": "STRUCTURE",
                          "detail": detail, **kw})

    if cfg is None:
        for iss in cfg_result.issues:
            sf("CONFIG", iss.message,
               category=getattr(iss.category, "value", iss.category),
               code=getattr(iss.code, "value", iss.code))
        return _report(STATUS_BLOCKED, ["config could not be loaded"],
                       project_root, 0, 0, 0, findings, structure, cfg_result)

    tech = cfg.technology or {}
    mybatis = tech.get("mybatis") or {}
    java = tech.get("java") or {}
    if not mybatis.get("enabled", False):
        return _report(STATUS_SKIPPED,
                       ["technology.mybatis.enabled is false — MyBatis profile not active"],
                       project_root, 0, 0, 0, findings, structure, cfg_result)

    java_modules = [m for m in cfg.modules if m.kind == "java"]
    owner_map, owner_conflicts = build_table_owner(cfg)
    for c in owner_conflicts:
        sf("DUPLICATE_TABLE_OWNER", c["detail"], table=c.get("table"))

    # B4/ADR-0003: shared-read + system-table governance (config-driven, generic;
    # no RuoYi/business hardcoding). shared_read_modules must reference declared modules.
    msettings = (cfg.governance.checker_settings or {}).get("mapper") or {}
    shared_set = {_norm_table(t) for t in (msettings.get("shared_read_tables") or [])}
    shared_modules = set(msettings.get("shared_read_modules") or [])
    # 2026-12-03 dynamic_sql_acks：动态 SQL 知情确认（fail-closed 的窄豁免口）。
    # 背景：RuoYi 代码生成器等场景的语句天然使用 ${...} 动态表名（如 CREATE TABLE ${tableName}），
    # 无法静态判定操作对象 → 按 fail-closed 语义计入 unknown_count → exit 3 → 门禁 FAIL。
    # 本设置允许项目按「file:sql_id」精确到语句粒度声明"该语句动态是设计使然"：
    # 命中的发现保留（classification=ACK_DYNAMIC，可见性不变、仍写入 artifact），
    # 但不计入 unknown_count（见 F-38 单一计数源——只数 classification==UNKNOWN）。
    # 语义边界：只豁免「认不出表」这一类；权限豁免仍走 exceptions 通道，两者不混用。
    dynamic_acks = {}
    for ack in (msettings.get("dynamic_sql_acks") or []):
        if not isinstance(ack, str) or ":" not in ack:
            sf("DYNAMIC_ACK_INVALID",
               f"dynamic_sql_acks entry must be 'file:sql_id' string, got: {ack!r}")
            continue
        file_part, sql_part = ack.rsplit(":", 1)
        dynamic_acks[(file_part.replace(os.sep, "/"), sql_part)] = True
    all_module_ids = {m.module_id for m in cfg.modules}
    for mid in sorted(shared_modules - all_module_ids):
        sf("SHARED_READ_MODULE_UNKNOWN",
           f"shared_read_modules references undeclared module: {mid}", module=mid)
    system_set = {_norm_table(t) for t in (msettings.get("system_tables") or [])} | {"dual"}

    classifier = build_classifier(java_modules)
    exceptions, exc_blocking, exc_struct = load_exceptions(cfg)
    for iss in exc_struct:
        sf(iss["code"], iss["detail"])
    if exc_blocking:
        for b in exc_blocking:
            reasons.append(f"exception registry: {b['detail']}")
        return _report(STATUS_BLOCKED, reasons, project_root, 0, 0, 0,
                       findings, structure, cfg_result)

    # discover Maven topology (informational; module ownership is config-driven)
    maven = discover_maven(scan_root)
    topology = [{"path": rel, "artifact_id": n["artifact_id"],
                 "packaging": n["packaging"], "is_aggregator": n["is_aggregator"],
                 "modules": n["modules"], "parse_error": n["parse_error"]}
                for rel, n in maven["nodes"].items()]

    # validate declared mapper_roots exist (F-32: required roots must exist;
    # a trailing '?' marks an optional root — checker-side convention, the
    # frozen schema's mapper_roots stays a plain path list).
    scanned_files = 0
    parsed_files = 0
    failed_files = 0
    read_count = 0
    write_count = 0
    new_violation_count = 0
    existing_exception_count = 0
    expired_exception_count = 0
    compliant_count = 0

    required_missing = []
    xml_files = []
    for m in java_modules:
        for root in m.mapper_roots:
            root_str = str(root)
            optional = root_str.endswith("?")
            rp = Path(root_str[:-1] if optional else root_str)
            if not rp.is_dir():
                if optional:
                    sf("MAPPER_ROOT_OPTIONAL_MISSING",
                       f"module {m.module_id}: optional mapper_root absent: "
                       f"{_rel(rp, scan_root)}", module=m.module_id)
                else:
                    required_missing.append((m.module_id, rp))
                    sf("MAPPER_ROOT_MISSING",
                       f"module {m.module_id}: required mapper_root does not exist: "
                       f"{_rel(rp, scan_root)}", module=m.module_id)
                continue
            for x in sorted(declared_xml(rp, cfg.scan_root)):
                xml_files.append((m, x))

    # de-dup files claimed by multiple modules -> ambiguity
    file_owners = {}
    for m, x in xml_files:
        file_owners.setdefault(x.resolve(), []).append(m)

    # F-33: discover MyBatis mapper XML in module resource scope that no declared
    # mapper_root covers -> MAPPER_UNASSIGNED (a cross-module WRITE there must
    # never be silently ignored). Ordinary XML is not flagged.
    unassigned = []
    for cand in _discover_resource_mappers(java_modules, cfg.scan_root):
        if cand in file_owners:
            continue
        if _is_mapper_xml(cand):
            unassigned.append(cand)
    for cand in sorted(unassigned, key=str):
        rel = _rel(cand, scan_root)
        sf("MAPPER_UNASSIGNED",
           f"{rel}: MyBatis mapper XML not covered by any module mapper_roots",
           file=rel)
        findings.append(_finding(
            source_module=None, target_module=None, table=None, operation=None,
            classification="UNKNOWN", file=rel, line=1, sql_id=None,
            evidence="mapper XML outside all declared mapper_roots — "
                     "ownership undeterminable",
            exception_status="NONE"))

    # F-37 Phase 1: parse every single-owner Mapper XML and build the GLOBAL
    # sql-fragment index (namespace, sql_id) -> elem BEFORE resolving includes.
    raw_by_file = {}
    global_fragments = {}
    for xpath, owners in sorted(file_owners.items(), key=lambda kv: str(kv[0])):
        if len(owners) != 1:
            continue                      # ambiguous files handled in phase 2
        raw = _read_mapper_raw(xpath)
        raw_by_file[xpath] = raw
        ns, frag_elems, _stmts, _content, rerr = raw
        if rerr is None:
            for sid, elem in frag_elems.items():
                global_fragments.setdefault((ns, sid), elem)

    # F-37 Phase 2: resolve includes against the global index, then classify.
    for xpath, owners in sorted(file_owners.items(), key=lambda kv: str(kv[0])):
        scanned_files += 1
        rel = _rel(xpath, scan_root)
        if len(owners) > 1:
            sf("MODULE_AMBIGUOUS",
               f"{rel}: claimed by multiple modules "
               f"{', '.join(o.module_id for o in owners)}", file=rel)
            findings.append(_finding(
                source_module=owners[0].module_id, target_module=None,
                table=None, operation=None, classification="UNKNOWN",
                file=rel, line=1, sql_id=None,
                evidence="mapper XML matches multiple module mapper_roots",
                exception_status="NONE"))
            continue
        src = owners[0]
        namespace, frag_elems, stmt_elems, content, err = raw_by_file[xpath]
        if err is not None:
            failed_files += 1
            sf("MAPPER_PARSE_FAILED", f"{rel}: {err}", file=rel)
            findings.append(_finding(
                source_module=src.module_id, target_module=None, table=None,
                operation=None, classification="UNKNOWN", file=rel, line=1,
                sql_id=None, evidence=err, exception_status="NONE"))
            continue
        parsed_files += 1

        # namespace cross-validation (must not contradict the mapper_root owner)
        if namespace:
            ns_module = classifier(namespace)
            if ns_module is not None and ns_module != src.module_id:
                sf("NAMESPACE_CONFLICT",
                   f"{rel}: namespace {namespace} maps to module {ns_module} "
                   f"but mapper_root belongs to {src.module_id}",
                   file=rel, namespace=namespace)
                findings.append(_finding(
                    source_module=src.module_id, target_module=ns_module,
                    table=None, operation=None, classification="UNKNOWN",
                    file=rel, line=1, sql_id=None,
                    evidence=f"namespace {namespace} conflicts with mapper_root owner",
                    exception_status="NONE"))

        statements = _resolve_statements(stmt_elems, namespace,
                                         global_fragments, content)
        if not statements:
            # a mapper file with no CRUD statements is not itself a violation
            continue

        for st in statements:
            refs = extract_tables(st["sql"])
            unresolved = st["unresolved"]
            include_errors = st.get("include_errors", [])
            if include_errors:
                for code, detail in include_errors:
                    sf(code, f"{rel}: sql_id={st['sql_id']} {detail}",
                       file=rel, sql_id=st["sql_id"])
                findings.append(_finding(
                    source_module=src.module_id, target_module=None, table=None,
                    operation=None, classification="UNKNOWN", file=rel,
                    line=_statement_line(st["content"], st["sql_id"], "", 1),
                    sql_id=st["sql_id"],
                    evidence="; ".join(f"{c}: {d}" for c, d in include_errors),
                    exception_status="NONE"))
                continue
            if unresolved:
                findings.append(_finding(
                    source_module=src.module_id, target_module=None, table=None,
                    operation=None, classification="UNKNOWN", file=rel,
                    line=_statement_line(st["content"], st["sql_id"], "", 1),
                    sql_id=st["sql_id"],
                    evidence=f"unresolved include refid(s): {', '.join(unresolved)}",
                    exception_status="NONE"))
            if not refs and not unresolved:
                # no table identified and no unresolved include: dynamic/unknown
                if st["dynamic_dollar"] or _DYN in st["sql"]:
                    acked = dynamic_acks.get((rel, st["sql_id"]))
                    findings.append(_finding(
                        source_module=src.module_id, target_module=None,
                        table=None, operation=None,
                        classification="ACK_DYNAMIC" if acked else "UNKNOWN",
                        file=rel,
                        line=_statement_line(st["content"], st["sql_id"], "", 1),
                        sql_id=st["sql_id"],
                        evidence="dynamic SQL (${...}) prevents table identification"
                                 + (" [acknowledged dynamic-by-design]" if acked else ""),
                        exception_status="NONE"))
                continue
            for ref in refs:
                op = ref["operation"]
                if op == READ:
                    read_count += 1
                else:
                    write_count += 1
                line = _statement_line(st["content"], st["sql_id"], ref["raw"], 1)
                if ref["dynamic"]:
                    acked = dynamic_acks.get((rel, st["sql_id"]))
                    findings.append(_finding(
                        source_module=src.module_id, target_module=None,
                        table=ref["raw"], operation=op,
                        classification="ACK_DYNAMIC" if acked else "UNKNOWN",
                        file=rel, line=line, sql_id=st["sql_id"],
                        evidence="dynamic table name (${...}) — owner undeterminable"
                                 + (" [acknowledged dynamic-by-design]" if acked else ""),
                        exception_status="NONE"))
                    continue
                key = _norm_table(ref["name"])
                # B4-B: system tables — READ is compliant; WRITE / unknown is fail-closed
                # UNKNOWN (never a silent PASS). Detected before ownership lookup.
                if _is_system_ref(ref, key, system_set):
                    if op == READ:
                        compliant_count += 1
                        findings.append(_finding(
                            source_module=src.module_id, target_module=None,
                            table=ref["raw"], operation=op, classification="SYSTEM_READ",
                            file=rel, line=line, sql_id=st["sql_id"],
                            evidence=f"READ on system table {ref['raw']}",
                            exception_status="NONE"))
                    else:
                        findings.append(_finding(
                            source_module=src.module_id, target_module=None,
                            table=ref["raw"], operation=op, classification="UNKNOWN",
                            file=rel, line=line, sql_id=st["sql_id"],
                            evidence=f"WRITE on system table {ref['raw']} — "
                                     f"not permitted / ownership undeterminable",
                            exception_status="NONE"))
                    continue
                # B4-A: shared read-only tables — a READ by an authorized module is
                # SHARED_READ (compliant). A WRITE NEVER bypasses normal ownership.
                if (op == READ and key in shared_set
                        and (not shared_modules or src.module_id in shared_modules)):
                    compliant_count += 1
                    findings.append(_finding(
                        source_module=src.module_id, target_module=None,
                        table=ref["raw"], operation=op, classification="SHARED_READ",
                        file=rel, line=line, sql_id=st["sql_id"],
                        evidence=f"READ on shared table {ref['raw']} "
                                 f"(registered shared_read_tables)",
                        exception_status="NONE"))
                    continue
                owner = owner_map.get(key)
                if owner is None:
                    findings.append(_finding(
                        source_module=src.module_id, target_module=None,
                        table=ref["raw"], operation=op, classification="UNKNOWN",
                        file=rel, line=line, sql_id=st["sql_id"],
                        evidence=f"table {ref['raw']} has no declared owner "
                                 f"(owned_tables) — not guessed",
                        exception_status="NONE"))
                    continue
                if owner == src.module_id:
                    compliant_count += 1
                    findings.append(_finding(
                        source_module=src.module_id, target_module=owner,
                        table=ref["raw"], operation=op, classification="COMPLIANT",
                        file=rel, line=line, sql_id=st["sql_id"],
                        evidence=f"{op} on own table {ref['raw']}",
                        exception_status="NONE"))
                    continue
                # cross-module access
                exc = match_exception(
                    exceptions, RULE, src.module_id, owner, key, rel, op)
                entry, expired = exc if exc is not None else (None, False)
                if entry is not None and not expired:
                    existing_exception_count += 1
                    findings.append(_finding(
                        source_module=src.module_id, target_module=owner,
                        table=ref["raw"], operation=op,
                        classification="EXISTING_EXCEPTION", file=rel, line=line,
                        sql_id=st["sql_id"],
                        evidence=f"registered exception {entry.get('exception_id','')}",
                        exception_status="EXISTING_EXCEPTION",
                        exception_id=entry.get("exception_id")))
                elif entry is not None and expired:
                    expired_exception_count += 1
                    findings.append(_finding(
                        source_module=src.module_id, target_module=owner,
                        table=ref["raw"], operation=op,
                        classification="EXPIRED_EXCEPTION", file=rel, line=line,
                        sql_id=st["sql_id"],
                        evidence=f"exception expired {entry.get('expires')}",
                        exception_status="EXPIRED_EXCEPTION",
                        exception_id=entry.get("exception_id")))
                else:
                    new_violation_count += 1
                    cls = ("CROSS_MODULE_READ" if op == READ
                           else "ARCH_003_VIOLATION")
                    findings.append(_finding(
                        source_module=src.module_id, target_module=owner,
                        table=ref["raw"], operation=op, classification=cls,
                        file=rel, line=line, sql_id=st["sql_id"],
                        evidence=f"new cross-module {op}: {src.module_id} -> "
                                 f"{owner}.{ref['raw']}",
                        exception_status="NEW_VIOLATION"))

    # F-32/F-33: a missing required mapper_root or an unassignable MyBatis mapper
    # blocks even when other directories scanned fine (partial success must not
    # mask the gap). Non-zero exit -> frozen gate FAIL (non-PASS).
    if required_missing or unassigned:
        if required_missing:
            reasons.append("required mapper_root(s) missing: " + ", ".join(
                f"{mid}:{_rel(rp, scan_root)}" for mid, rp in required_missing))
        if unassigned:
            reasons.append(f"{len(unassigned)} MyBatis mapper XML file(s) "
                           f"not assignable to any module mapper_roots")
        return _report(STATUS_BLOCKED, reasons, project_root, scanned_files,
                       parsed_files, failed_files, findings, structure, cfg_result,
                       counts=_counts(findings, read_count, write_count,
                                                              new_violation_count, existing_exception_count,
                                                              expired_exception_count, compliant_count))

    # zero-scan guard: MyBatis enabled but no valid mapper scanned
    if scanned_files == 0:
        reasons.append("MyBatis profile enabled but zero mapper XML files scanned")
        return _report(STATUS_BLOCKED, reasons, project_root, scanned_files,
                       parsed_files, failed_files, findings, structure, cfg_result,
                       counts=_counts(findings, read_count, write_count,
                                                              new_violation_count, existing_exception_count,
                                                              expired_exception_count, compliant_count))
    if parsed_files == 0:
        reasons.append("mapper XML files found but none parsed successfully")
        return _report(STATUS_BLOCKED, reasons, project_root, scanned_files,
                       parsed_files, failed_files, findings, structure, cfg_result,
                       counts=_counts(findings, read_count, write_count,
                                                              new_violation_count, existing_exception_count,
                                                              expired_exception_count, compliant_count))

    return _report(STATUS_COMPLETED, reasons, project_root, scanned_files,
                   parsed_files, failed_files, findings, structure, cfg_result,
                   counts=_counts(findings, read_count, write_count,
                                                      new_violation_count, existing_exception_count,
                                                      expired_exception_count, compliant_count),
                   topology=topology,
                   scanned_paths={_rel(x, cfg.scan_root) for m, x in xml_files}
                   | {_rel(c, cfg.scan_root) for c in unassigned})


def _counts(findings, read_count, write_count, new_violation_count,
            existing_exception_count, expired_exception_count, compliant_count):
    # F-38: single source of truth — unknown_count is EXACTLY the number of
    # UNKNOWN findings. No manual counter can drift again. BLOCKED/SKIPPED do
    # not masquerade as UNKNOWN: _gate_exit_code reports BLOCKED first, and a
    # SKIPPED run has no findings (count 0).
    unknown_count = sum(1 for f in findings
                        if f.get("classification") == "UNKNOWN")
    return {
        "read_count": read_count, "write_count": write_count,
        "unknown_count": unknown_count,
        "new_violation_count": new_violation_count,
        "existing_exception_count": existing_exception_count,
        "expired_exception_count": expired_exception_count,
        "compliant_count": compliant_count,
    }


def _finding(**kw):
    base = {"rule_id": RULE, "rule": RULE}
    base.update(kw)
    return base


def _report(status, reasons, project_root, scanned, parsed, failed, findings,
            structure, cfg_result, counts=None, topology=None, scanned_paths=None):
    counts = counts or _counts([], 0, 0, 0, 0, 0, 0)
    summary = {
        "scanned_files": scanned, "parsed_files": parsed, "failed_files": failed,
        **counts,
        "total_findings": len(findings),
        "structure_findings": len(structure),
    }
    cfg_summary = None
    if cfg_result.config is not None:
        cfg_summary = {"project_name": cfg_result.config.project_name,
                       "schema_version": cfg_result.config.schema_version}
    report = {
        "version": VERSION, "checker": "mapper-check", "mode": "observe",
        "execution_status": status, "reasons": reasons,
        "project_root": str(project_root),
        "config": cfg_summary,
        "config_issues": [i.to_dict() for i in cfg_result.issues],
        "maven_topology": topology or [],
        "summary": summary,
        "structure_findings": structure,
        "findings": findings,
    }
    # WP-03: actual scanned paths (source_root-relative) for the coverage contract.
    if scanned_paths is not None:
        report["scanned_paths"] = sorted(scanned_paths)
        report["scanned_count"] = len(report["scanned_paths"])
    return report


# ---------------------------------------------------------------------------
# stdout + artifact + CLI. Gate markers are emitted EARLY (before verbose
# evidence) so they survive the frozen gate's stdout[:5000] truncation.
# Summary labels stay lowercase so they never accidentally emit gate tokens.
# ---------------------------------------------------------------------------
def _gate_exit_code(report):
    st = report["execution_status"]
    if st == STATUS_BLOCKED:
        return EXIT_BLOCKED
    if st == STATUS_SKIPPED:
        return EXIT_COMPLETED
    # Fail-closed: a new cross-module WRITE or an expired exception must never
    # PASS the frozen gate. Non-zero exit -> gate FAIL (the frozen mapper path
    # has no BLOCK branch; FAIL is its blocking equivalent, gate-check.py:183).
    if any(f["classification"] in ("ARCH_003_VIOLATION", "EXPIRED_EXCEPTION")
           for f in report["findings"]):
        return EXIT_VIOLATION
    if report["summary"]["unknown_count"] > 0:
        return EXIT_UNKNOWN
    return EXIT_COMPLETED


def emit_stdout(report):
    s = report["summary"]
    lines = []
    lines.append(f"=== AEGIS mapper-check {VERSION} (observe) ===")
    lines.append(f"Execution status: {report['execution_status']}")
    if report["execution_status"] != STATUS_COMPLETED:
        for r in report["reasons"]:
            lines.append(f"  reason: {r}")
        for sf in report["structure_findings"]:
            lines.append(f"  {sf['rule']}: {sf['detail']}")
        if report["execution_status"] == STATUS_SKIPPED:
            lines.append("SKIPPED: MyBatis profile not enabled")
        print("\n".join(lines))
        return
    # compact summary (lowercase labels — no gate tokens at zero counts)
    lines.append(
        f"scanned={s['scanned_files']} parsed={s['parsed_files']} "
        f"failed={s['failed_files']} | read={s['read_count']} "
        f"write={s['write_count']} compliant={s['compliant_count']} "
        f"unknown={s['unknown_count']} new={s['new_violation_count']} "
        f"existing_exception={s['existing_exception_count']} "
        f"expired_exception={s['expired_exception_count']}")
    # GATE MARKERS — emitted early, only for real findings (frozen tokens).
    markers = []
    for f in report["findings"]:
        c = f["classification"]
        if c == "CROSS_MODULE_READ":
            markers.append(f"CROSS_MODULE_READ: {f['source_module']} -> "
                           f"{f['target_module']}.{f['table']} operation=READ "
                           f"file={f['file']} sql_id={f['sql_id']}")
        elif c == "ARCH_003_VIOLATION":
            markers.append(f"ARCH_003_VIOLATION: {f['source_module']} -> "
                           f"{f['target_module']}.{f['table']} operation=WRITE "
                           f"file={f['file']} sql_id={f['sql_id']}")
        elif c == "EXPIRED_EXCEPTION":
            markers.append(f"EXPIRED_EXCEPTION: {f['source_module']} -> "
                           f"{f['target_module']}.{f['table']} "
                           f"operation={f['operation']} file={f['file']} "
                           f"exception_id={f.get('exception_id')}")
    if markers:
        lines.append(f"--- gate markers ({len(markers)}) ---")
        lines.extend(markers)
    if s["unknown_count"] > 0:
        lines.append(f"UNKNOWN findings: {s['unknown_count']} — fail-closed "
                     f"(exit {EXIT_UNKNOWN}); unknown SQL is not a pass")
    # verbose structure + evidence (after markers; may exceed 5000 chars)
    if report["structure_findings"]:
        lines.append(f"--- structure findings ({len(report['structure_findings'])}) ---")
        for sf in report["structure_findings"]:
            lines.append(f"  {sf['rule']}: {sf['detail']}")
    lines.append(f"--- findings ({s['total_findings']}) ---")
    for f in report["findings"]:
        lines.append(f"  [{f['classification']}] {f['source_module']} -> "
                     f"{f.get('target_module')}.{f.get('table')} "
                     f"op={f.get('operation')} {f['file']}:{f['line']} "
                     f"sql_id={f.get('sql_id')} :: {f['evidence']}")
    print("\n".join(lines))


def write_artifact(report, project_root):
    from core.engine.artifact import finalize_artifact
    return finalize_artifact(project_root, ARTIFACT_RELPATH, report,
                             checker_id="mapper")


def main(argv=None):
    ap = argparse.ArgumentParser(description="AEGIS project-aware mapper checker")
    ap.add_argument("mode", nargs="?", default="scan", choices=["scan"],
                    help="scan (default)")
    ap.add_argument("--config", default=None,
                    help="path to aegis-project.yaml (default: discover from cwd)")
    ap.add_argument("--json", action="store_true",
                    help="print the full JSON report to stdout instead of text")
    args = ap.parse_args(argv)

    if args.config:
        config_path = Path(args.config).resolve()
    else:
        config_path = Path(os.getcwd()) / DEFAULT_CONFIG_RELPATH
    report = scan_project(config_path)
    project_root = Path(report["project_root"])
    if report["execution_status"] in (STATUS_COMPLETED, STATUS_UNKNOWN):
        write_artifact(report, project_root)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        emit_stdout(report)
    return _gate_exit_code(report)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:  # R2: artifact write failure -> BLOCKED, never PASS
        print(f"mapper-check: BLOCKED (artifact write failed: {exc})", file=sys.stderr)
        sys.exit(4)