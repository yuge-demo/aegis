#!/usr/bin/env python3
"""AEGIS v1.1 P2-D — Project-aware Asset Checker.

Replaces the v0.2 P3-A hardcoded scanner. Project root and module roots ALWAYS
come from core.loader.load_config(); never os.getcwd() root inference, never a
second config parser, never hardcoded RuoYi-Vue / ruoyi-system / sql paths.

Frozen consumer contracts (verified, NOT modified by P2-D):
  * gate-check.run_asset_check() = run_checker("asset-check.py", timeout=30)
    -> NO args, NO --json, cwd = project root. Default mode MUST be production
       "scan". run_checker maps exit 0 -> status PASS, exit != 0 -> FAIL.
       classify_gate("asset") then text-matches stdout[:5000]:
           "NEW missing" or "MISSING" -> REVIEW; else PASS.
    => production scan keeps those exact markers; key markers are emitted within
       the first 5000 stdout chars. BLOCKED / zero-scan use a non-zero exit so the
       frozen gate yields a non-PASS (FAIL). Structured BLOCKED consumption is P2-F.
  * baseline-check.build_baseline_snapshot() reads p3a-scan.json and consumes
    reverse_index / wildcard_consumers / missing_fixtures / seed_uniqueness_issues
    / ddl_idempotency_issues. => the legacy artifact keeps exactly those keys.

Dialect policy (task §5, route B / zero schema extension): no dialect field exists
in the schema, so dialect-specific verdicts (MySQL SP guard, INSERT IGNORE strict
rules, ...) are reported SKIPPED / UNKNOWN with a reason; generic checks still run.
A skipped dialect check is never disguised as a PASS.

Production purity (task §7): scan never injects synthetic references, never mutates
the index, never fabricates MISSING. All simulated scenarios live in the unittest
fixtures (test_asset_check.py) on temporary projects.
"""

import os
import re
import sys
import json
import time
import fnmatch
import argparse
import subprocess
from pathlib import Path
from datetime import datetime
from collections import defaultdict

AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))
from core.loader import load_config            # noqa: E402

VERSION = "1.1.0-p2d2"
DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["asset"]
LEGACY_ARTIFACT_RELPATH = ".aegis/assessments/architecture/p3a-scan.json"

STATUS_PASS = "PASS"
STATUS_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_SKIPPED = "SKIPPED"

ASSET_EXTS = {".sql", ".ddl", ".json", ".csv", ".yaml", ".yml"}
TEST_LANG = {
    ".java": "java",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".py": "python",
}
# Non-code files that may sit under test_roots but are fixtures/resources, not test
# code: they must NOT be reported as an unsupported test language.
RESOURCE_EXTS = ASSET_EXTS | {
    ".xml", ".properties", ".txt", ".md", ".html", ".css", ".png", ".jpg", ".jpeg",
    ".svg", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".lock", ".gitkeep", ".bmp",
}
EXCLUDE_DIRS = {
    ".git", ".aegis", "node_modules", "target", "dist", "build", "out", ".venv",
    "venv", "env", "__pycache__", ".idea", ".gradle", ".mvn", "coverage", ".next",
    ".nuxt", ".pytest_cache", ".mypy_cache", ".tox", "bower_components",
}
# B3 / ADR-0002: generated / backup / release trees pruned by EXACT directory-name
# match at a path boundary (never a basename glob — '*backup*' would wrongly prune
# a real 'my_backup_service' business directory). Suppressed for any subtree the
# project explicitly declares (an asset_roots entry, or a module source/test/mapper
# root, including the ancestor chain leading to it), so a formal migration under a
# directory named 'backup' is still scanned. Real business SQL/DDL/migrations and
# test fixtures are never excluded by a name heuristic alone.
DEFAULT_SCAN_EXCLUDE_DIRS = {
    "output", "backups", "backup", "dump", "release", "docs",
    ".playwright-mcp", ".playwright-cli",
}

# B3-C: per-module test-coverage states. NOT_APPLICABLE (an explicit library
# capability with no test_roots) never blocks other applicable modules' coverage;
# UNKNOWN (a non-library module that declares no test_roots) is never assumed
# complete. Only INCOMPLETE / UNKNOWN make global coverage_complete False.
COVERAGE_COMPLETE = "COMPLETE"
COVERAGE_INCOMPLETE = "INCOMPLETE"
COVERAGE_NOT_APPLICABLE = "NOT_APPLICABLE"
COVERAGE_UNKNOWN = "UNKNOWN"

# Generic idempotency clauses recognised across dialects (heuristic only; the
# dialect-specific strict verdict is SKIPPED when no dialect is configured).
SEED_GUARD_RE = re.compile(
    r"INSERT\s+IGNORE|ON\s+DUPLICATE\s+KEY|REPLACE\s+INTO|ON\s+CONFLICT|"
    r"INSERT\s+OR\s+IGNORE|INSERT\s+OR\s+REPLACE|MERGE\s+INTO", re.IGNORECASE)
INSERT_RE = re.compile(r"\bINSERT\s+INTO\b", re.IGNORECASE)
CREATE_TABLE_RE = re.compile(
    r"CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"]?[\w.]+[`\"]?)", re.IGNORECASE)
CREATE_VIEW_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"]?[\w.]+[`\"]?)",
    re.IGNORECASE)
ALTER_TABLE_RE = re.compile(r"ALTER\s+TABLE\s+([`\"]?[\w.]+[`\"]?)", re.IGNORECASE)
IF_NOT_EXISTS_RE = re.compile(r"IF\s+NOT\s+EXISTS", re.IGNORECASE)
OR_REPLACE_RE = re.compile(r"OR\s+REPLACE", re.IGNORECASE)
SP_GUARD_RE = re.compile(r"CREATE\s+PROCEDURE|DELIMITER|\bSIGNAL\b", re.IGNORECASE)
# Per-statement detectors (F-41/F-42): matched against the comment/string-blanked
# skeleton of EACH statement, never a file-level search or fixed char window.
SEED_STMT_RE = re.compile(r"\bINSERT\b|\bREPLACE\s+INTO\b|\bMERGE\s+INTO\b", re.IGNORECASE)
CREATE_TABLE_STMT_RE = re.compile(r"\bCREATE\s+(?:TEMPORARY\s+)?TABLE\b", re.IGNORECASE)
# F-48: keyword-only detectors (no name capture) used to locate REAL DDL keyword
# positions in the comment/string-blanked skeleton; the table name is then read
# from the length-aligned statement text so quoted identifiers survive.
CREATE_VIEW_STMT_RE = re.compile(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\b", re.IGNORECASE)
ALTER_TABLE_STMT_RE = re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE)
QUOTED_RE = re.compile(r"""["'`]([^"'`\n]+)["'`]""")
READ_CALL_RE = re.compile(
    r"(readModuleFile|getResourceAsStream|newDirectoryStream|Files\.list|readFileSync|"
    r"readFile|createReadStream|open|Path|read_csv|read_sql|glob|loadFixture|fixture)"
    r"\s*\(\s*[\"'`]([^\"'`]+)[\"'`]", re.IGNORECASE)


def _rel(p, root):
    try:
        return Path(p).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(p).as_posix()


def _norm_table(name):
    n = name.strip().strip("`\"").lower()
    return n.split(".")[-1]


def _path_match(a, b):
    """F-45: exact full project-relative path equality only.

    Suffix / basename inference is forbidden — sql/a/data.sql and
    other/sql/a/data.sql are distinct files, never conflated.
    """
    return bool(a) and bool(b) and a == b


# ---- discovery -------------------------------------------------------------

def _within_root(path, root_real):
    """F-40: True iff the normalized REAL path (symlinks resolved) stays inside
    the project root. Lexical '..' escapes and symlinks pointing outside fail."""
    try:
        rp = Path(path).resolve()
        rp.relative_to(root_real)
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _sql_statements(text):
    """Split SQL into top-level statements respecting strings / comments /
    dollar-quoted blocks. NEVER a naive split(';').

    Returns (statements, reliable). Each statement = {text, skeleton, line};
    skeleton blanks string literals and comments so keywords inside them cannot
    masquerade as guards. reliable=False for DELIMITER directives, stored
    procedure/function/trigger bodies, or unterminated constructs — callers MUST
    report UNKNOWN and never guess PASS (F-41/F-42).
    """
    if re.search(r"(?im)^\s*DELIMITER\b", text) or \
       re.search(r"(?i)\bCREATE\s+(PROCEDURE|FUNCTION|TRIGGER)\b", text):
        return [], False
    stmts = []
    n = len(text)
    i = 0
    line = 1
    buf, skel = [], []
    start_line = None
    state = None          # None | ' | " | ` | -- | # | /* | $
    dollar_tag = ""
    reliable = True
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state is None:
            if ch == "\n":
                line += 1
                buf.append(ch); skel.append(ch); i += 1; continue
            if ch in ("'", '"', '`'):
                state = ch
                if start_line is None:
                    start_line = line
                buf.append(ch); skel.append(" "); i += 1; continue
            if ch == "-" and nxt == "-":
                state = "--"; i += 2; continue
            if ch == "#":
                state = "#"; i += 1; continue
            if ch == "/" and nxt == "*":
                state = "/*"; i += 2; continue
            if ch == "$":
                m = re.match(r"\$([A-Za-z_0-9]*)\$", text[i:])
                if m:
                    state = "$"; dollar_tag = m.group(0)
                    if start_line is None:
                        start_line = line
                    buf.append(dollar_tag); skel.append(" " * len(dollar_tag))
                    i += len(dollar_tag); continue
            if ch == ";":
                sk = "".join(skel)
                if sk.strip():
                    stmts.append({"text": "".join(buf), "skeleton": sk,
                                  "line": start_line or line})
                buf, skel, start_line = [], [], None
                i += 1; continue
            if start_line is None and not ch.isspace():
                start_line = line
            buf.append(ch); skel.append(ch); i += 1; continue
        if state in ("'", '"', '`'):
            buf.append(ch); skel.append(" ")
            if ch == "\\" and state in ("'", '"') and i + 1 < n:
                buf.append(text[i + 1]); skel.append(" "); i += 2; continue
            if ch == state:
                if state == "'" and nxt == "'":
                    buf.append(nxt); skel.append(" "); i += 2; continue
                state = None
            if ch == "\n":
                line += 1
            i += 1; continue
        if state in ("--", "#"):
            if ch == "\n":
                line += 1; state = None; buf.append(ch); skel.append(ch)
            i += 1; continue
        if state == "/*":
            if ch == "*" and nxt == "/":
                state = None; i += 2; continue
            if ch == "\n":
                line += 1
            i += 1; continue
        if state == "$":
            if text[i:i + len(dollar_tag)] == dollar_tag:
                buf.append(dollar_tag); skel.append(" " * len(dollar_tag))
                state = None; i += len(dollar_tag); continue
            if ch == "\n":
                line += 1
            buf.append(ch); skel.append(" "); i += 1; continue
    if state is not None:
        reliable = False
    sk = "".join(skel)
    if sk.strip():
        stmts.append({"text": "".join(buf), "skeleton": sk, "line": start_line or line})
    return stmts, reliable


def _count_asset_files(dirpath):
    """Name-only count of asset-ext files under dirpath (NO content read).

    Reports excluded_files for a pruned tree without parsing it — the performance
    problem was reading/parsing huge backup SQL, not walking names. Symlinks are
    not followed (metadata only); build/VCS dirs are pruned.
    """
    n = 0
    for dp, dns, fns in os.walk(dirpath, followlinks=False):
        dns[:] = [d for d in dns if d not in EXCLUDE_DIRS]
        for fn in fns:
            if os.path.splitext(fn)[1].lower() in ASSET_EXTS:
                n += 1
    return n


def _scope_roots(project_root, cfg, settings):
    """Resolve B3 scan-scope inputs (ADR-0002).

    Returns (walk_bases, protected_roots, exclude_set, scope_issues):
      walk_bases      — explicit asset_roots (resolved, containment-checked) when
                        declared, else [project_root] (whole-tree discovery).
      protected_roots — real paths of explicit asset_roots + every declared module
                        source/test/mapper root; default exclusion is suppressed
                        for these subtrees AND their ancestor chain.
      exclude_set     — normalized project-relative exclude_paths (boundary match).
      scope_issues    — explainable problems (escaping/missing roots), never silent.
    """
    root = Path(project_root).resolve()
    settings = settings or {}
    issues, protected, walk_bases = [], set(), []
    for ar in settings.get("asset_roots", []) or []:
        p = root / ar
        try:
            real = p.resolve()
            real.relative_to(root)
        except (ValueError, OSError, RuntimeError):
            issues.append({"path": str(ar), "rule": "asset_roots",
                           "reason": "asset_root escapes project root or is unreadable"})
            continue
        if not real.is_dir():
            issues.append({"path": str(ar), "rule": "asset_roots",
                           "reason": "asset_root directory missing"})
            continue
        walk_bases.append(real)
        protected.add(str(real))
    if cfg is not None:
        for m in cfg.modules:
            for coll in (m.source_roots, m.test_roots, m.mapper_roots):
                for r in coll:
                    try:
                        protected.add(str(Path(r).resolve()))
                    except (OSError, RuntimeError):
                        continue
    exclude_set = set()
    for ep in settings.get("exclude_paths", []) or []:
        norm = os.path.normpath(str(ep)).replace(os.sep, "/")
        if norm and norm != ".":
            exclude_set.add(norm)
    if not walk_bases:
        walk_bases = [root]
    return walk_bases, protected, exclude_set, issues


def _is_protected(real_str, protected):
    """True iff real_str is under a protected root OR is an ancestor of one."""
    for pr in protected:
        if real_str == pr or real_str.startswith(pr + os.sep) or pr.startswith(real_str + os.sep):
            return True
    return False


def _excluded_by_paths(rel, exclude_set):
    """Exact project-relative path-boundary match (never basename fuzzy)."""
    return any(rel == e or rel.startswith(e + "/") for e in exclude_set)


def discover_assets(project_root, cfg=None, settings=None):
    """F-44 + B3/ADR-0002: walk for asset files with symlink boundary control AND
    project-configurable scan scope.

    Returns (assets, out_of_scope, scan_stats, exclusions). External / dangling /
    looping symlinks never enter assets (their content is never read, so external
    DDL cannot pollute table ownership); each is an OUT_OF_SCOPE finding. Internal
    symlinks resolve to their canonical real project-relative key and dedup.

    Scope: explicit asset_roots limit the walk; exclude_paths always prunes by path
    boundary; DEFAULT_SCAN_EXCLUDE_DIRS prunes generated/backup/release trees unless
    the project explicitly declares them (asset_roots / module roots). Exclusions are
    recorded with rule + reason; scan_stats proves a large backup tree is not read.
    """
    root = Path(project_root).resolve()
    walk_bases, protected, exclude_set, scope_issues = _scope_roots(root, cfg, settings)
    assets = {}
    out_of_scope = []
    exclusions = list(scope_issues)
    visited_dirs = set()
    discovered = excluded = skipped = 0

    def link_rel(p):
        try:
            return str(Path(p).relative_to(root)).replace(os.sep, "/")
        except ValueError:
            return Path(p).as_posix()

    def rel_of(p):
        try:
            return Path(p).relative_to(root).as_posix()
        except ValueError:
            return Path(p).as_posix()

    for base in walk_bases:
        for dirpath, dirnames, filenames in os.walk(base, followlinks=True):
            dp_real = str(Path(dirpath).resolve())
            if dp_real in visited_dirs:        # symlink loop back into a walked dir
                dirnames[:] = []
                continue
            visited_dirs.add(dp_real)
            keep = []
            for d in sorted(dirnames):
                if d in EXCLUDE_DIRS:
                    continue
                full = Path(dirpath) / d
                rel_d = rel_of(full)
                if _excluded_by_paths(rel_d, exclude_set):
                    cnt = _count_asset_files(full) if full.is_dir() else 0
                    excluded += cnt; discovered += cnt
                    exclusions.append({"path": rel_d, "rule": "exclude_paths",
                                       "reason": "project exclude_paths", "excluded_files": cnt})
                    continue
                if d in DEFAULT_SCAN_EXCLUDE_DIRS:
                    full_real = str(full.resolve()) if full.exists() else str(full)
                    if not _is_protected(full_real, protected):
                        cnt = _count_asset_files(full) if full.is_dir() else 0
                        excluded += cnt; discovered += cnt
                        exclusions.append({"path": rel_d, "rule": "default_generated_backup",
                                           "reason": "generated/backup/release directory (default exclusion)",
                                           "excluded_files": cnt})
                        continue
                if full.is_symlink():
                    try:
                        real = full.resolve()
                    except (OSError, RuntimeError):
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "symlink_loop"})
                        continue
                    if not full.exists():
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "dangling_symlink"})
                        continue
                    if not _within_root(full, root):
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "external_symlink", "target": str(real)})
                        continue
                    if str(real) == dp_real or dp_real.startswith(str(real) + os.sep):
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "symlink_loop"})   # ancestor cycle
                        continue
                    if str(real) in visited_dirs:
                        continue   # cross-link to an already-walked dir: dedup, not a loop
                keep.append(d)
            dirnames[:] = keep
            for fn in sorted(filenames):
                ext = os.path.splitext(fn)[1].lower()
                if ext not in ASSET_EXTS:
                    continue
                ap = Path(dirpath) / fn
                rel_f = rel_of(ap)
                discovered += 1
                if _excluded_by_paths(rel_f, exclude_set):
                    excluded += 1
                    exclusions.append({"path": rel_f, "rule": "exclude_paths",
                                       "reason": "project exclude_paths", "excluded_files": 1})
                    continue
                if ap.is_symlink():
                    try:
                        real = ap.resolve()
                    except (OSError, RuntimeError):
                        out_of_scope.append({"path": link_rel(ap), "kind": "file",
                                             "reason": "symlink_loop"})
                        skipped += 1
                        continue
                    if not ap.exists():
                        out_of_scope.append({"path": link_rel(ap), "kind": "file",
                                             "reason": "dangling_symlink"})
                        skipped += 1
                        continue
                    if not _within_root(ap, root):
                        out_of_scope.append({"path": link_rel(ap), "kind": "file",
                                             "reason": "external_symlink", "target": str(real)})
                        skipped += 1
                        continue
                rp = _rel(ap, root)
                assets.setdefault(rp, str(ap.resolve()))   # dedup by canonical real key
    scan_stats = {
        "discovered_files": discovered,
        "scanned_files": len(assets),
        "excluded_files": excluded,
        "skipped_files": skipped,
    }
    return assets, out_of_scope, scan_stats, exclusions


def discover_tests(cfg, project_root):
    """Per-module test_roots, multi-language. Returns (tests, gaps, missing_roots).

    tests: list of {relpath, abspath, language, module_id}
    gaps:  unsupported test-language capability gaps (never silently ignored)
    missing_roots: configured test_roots that do not exist
    """
    tests, gaps, missing_roots = [], [], []
    seen = set()
    root = Path(project_root).resolve()
    for m in sorted(cfg.modules, key=lambda x: x.module_id):
        if not m.test_roots:
            # B3-C: a module that declares no test_roots is NOT a missing-root
            # finding. Its coverage state (NOT_APPLICABLE for an explicit library
            # capability, UNKNOWN otherwise) is decided by classify_module_coverage.
            continue
        for tr in m.test_roots:
            trp = Path(tr)
            if not trp.is_dir():
                missing_roots.append({"module_id": m.module_id,
                                      "test_root": _rel(tr, root),
                                      "reason": "configured test_root missing"})
                continue
            for dirpath, dirnames, filenames in os.walk(trp):
                dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
                for fn in sorted(filenames):
                    ext = os.path.splitext(fn)[1].lower()
                    ap = (Path(dirpath) / fn).resolve()
                    if str(ap) in seen:
                        continue
                    seen.add(str(ap))
                    rp = _rel(ap, root)
                    if ext in TEST_LANG:
                        tests.append({"relpath": rp, "abspath": str(ap),
                                      "language": TEST_LANG[ext], "module_id": m.module_id})
                    elif ext in RESOURCE_EXTS or ext == "":
                        continue  # fixture/resource, not test code
                    else:
                        gaps.append({"file": rp, "module_id": m.module_id,
                                     "extension": ext,
                                     "reason": "unsupported test language"})
    return tests, gaps, missing_roots


def classify_module_coverage(cfg, tests, gaps, missing_roots):
    """B3-C: per-module test-coverage state (COMPLETE / INCOMPLETE /
    NOT_APPLICABLE / UNKNOWN).

    COMPLETE        — declared test_roots exist and were scanned (zero tests is a
                      valid scanned result; global zero-scan safety is separate).
    INCOMPLETE      — a declared test_root is missing, or an unsupported test
                      language gap exists.
    NOT_APPLICABLE  — an explicit library capability (kind=library) declares no
                      test_roots; never blocks other applicable modules' coverage.
    UNKNOWN         — a non-library module declares no test_roots; coverage cannot
                      be confirmed and is never assumed complete.

    Returns a deterministically ordered list of per-module coverage records.
    """
    tests_by_mod = defaultdict(int)
    for t in tests:
        tests_by_mod[t["module_id"]] += 1
    gaps_by_mod = defaultdict(list)
    for g in gaps:
        gaps_by_mod[g["module_id"]].append(g)
    missing_by_mod = defaultdict(list)
    for mr in missing_roots:
        missing_by_mod[mr["module_id"]].append(mr)
    coverage = []
    for m in sorted(cfg.modules, key=lambda x: x.module_id):
        mid = m.module_id
        ntests = tests_by_mod.get(mid, 0)
        if missing_by_mod.get(mid):
            status, reason = COVERAGE_INCOMPLETE, "declared test_root missing"
        elif gaps_by_mod.get(mid):
            status, reason = COVERAGE_INCOMPLETE, "unsupported test language"
        elif m.test_roots:
            status, reason = COVERAGE_COMPLETE, "declared test_roots scanned"
        elif m.kind == "library":
            status, reason = COVERAGE_NOT_APPLICABLE, \
                "library module declares no test_roots (explicit capability)"
        else:
            status, reason = COVERAGE_UNKNOWN, \
                "no test_roots declared; test coverage cannot be confirmed"
        coverage.append({"module_id": mid, "kind": m.kind, "status": status,
                         "test_files": ntests, "reason": reason})
    return coverage


# ---- reference extraction & resolution -------------------------------------

_JAVA_IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_EXT_CONST_RE = re.compile(r"\.[A-Za-z0-9]+")


def _classify_literal(lit):
    """B3-B: separate resource paths from extension constants, Java FQCNs and
    uncertain literals. The extension gate is CASE-SENSITIVE, following real
    filesystem semantics. Returns one of:
      RESOURCE           — a genuine asset path / filename (resolve it)
      EXTENSION_CONSTANT — a bare extension like ".sql" (never a resource path)
      CLASS_NAME         — a Java fully-qualified class name (never a resource)
      UNKNOWN            — ambiguous (multi-dot FQCN-like, or uppercase extension);
                           retained as an unknown reference, NEVER a fake MISSING
      NOT_RESOURCE       — no asset-extension semantics (ignored)
    """
    s = lit.strip()
    if not s:
        return "NOT_RESOURCE"
    if _EXT_CONST_RE.fullmatch(s) or s in ASSET_EXTS:
        return "EXTENSION_CONSTANT"
    has_sep = "/" in s or "\\" in s
    segs = s.split(".")
    all_ident = len(segs) >= 2 and all(_JAVA_IDENT_RE.fullmatch(x) for x in segs)
    # Java FQCN: dotted identifiers, no path separator, capitalized last segment
    # (class convention) — com.alibaba.fastjson2.JSON must not become a .json file.
    if not has_sep and all_ident and segs[-1][:1].isupper():
        return "CLASS_NAME"
    # No separator + >=2 dots + all identifiers: ambiguous between a package path
    # and a multi-dot filename (com.example.sql / data.backup.sql) -> UNKNOWN.
    if not has_sep and len(segs) >= 3 and all_ident:
        return "UNKNOWN"
    ext = s.rsplit(".", 1)[-1] if "." in s else ""
    if "." + ext in ASSET_EXTS:
        return "RESOURCE"
    if "." + ext.lower() in ASSET_EXTS:
        return "UNKNOWN"   # case-uncertain extension (e.g. data.SQL)
    return "NOT_RESOURCE"


def extract_references(text):
    """Generic multi-language resource reference extraction (B3-B hardened).

    Returns list of (ref, ref_type). Captures quoted asset literals, wildcard
    globs and file-read / helper-call path arguments (Java / JS / TS / Python).
    Extension constants and Java FQCNs are NOT resources; ambiguous literals are
    returned as UNKNOWN (retained, never fabricated MISSING). Real missing paths
    still resolve to MISSING downstream — string references are not ignored.
    """
    refs = {}

    def add(path, base_type):
        is_glob = "*" in path or "?" in path
        if is_glob:
            if any(path.endswith(e) for e in ASSET_EXTS):
                refs[path] = "WILDCARD"
            elif any(path.lower().endswith(e) for e in ASSET_EXTS):
                refs[path] = "UNKNOWN"   # case-uncertain glob, retained
            return
        kind = _classify_literal(path)
        if kind in ("EXTENSION_CONSTANT", "CLASS_NAME", "NOT_RESOURCE"):
            return
        refs[path] = "UNKNOWN" if kind == "UNKNOWN" else base_type

    for m in READ_CALL_RE.finditer(text):
        path = m.group(2).strip()
        if path:
            add(path, "READ_CALL")
    for m in QUOTED_RE.finditer(text):
        lit = m.group(1).strip()
        if not lit or lit in refs:
            continue
        add(lit, "LITERAL")
    return [(r, t) for r, t in sorted(refs.items())]


def _ref_line(text, ref):
    """F-50: 1-based line of the first occurrence of ref in text (provenance).

    Returns None when not locatable. Pure text scan — never executes anything.
    """
    if not ref:
        return None
    for i, line in enumerate(text.splitlines(), 1):
        if ref in line:
            return i
    return None


def _resolution_basis(status):
    """F-50: human-readable basis for how a literal reference's candidates arose."""
    return {
        "RESOLVED": "unique-existing-internal",
        "AMBIGUOUS": "multiple-existing-internal",
        "OUT_OF_BOUNDS": "external-real-path",
        "MISSING": "lexical-internal-candidates",
    }.get(status, "unknown")


def _resolve_literal(ref, test, assets, project_root):
    """Resolve a literal reference to a project-root-relative asset path.

    Never bare-basename: exact relpath, directory-boundary suffix, or base/ref
    existence. Same-name assets in different dirs are disambiguated by the test's
    module context; if still ambiguous, flag AMBIGUOUS rather than guess.

    F-40: every accepted target's REAL path (symlinks resolved, '..' collapsed)
    must stay inside project_root. An existing target outside the root yields
    OUT_OF_BOUNDS (an explicit finding) — never RESOLVED / fake PASS.
    """
    root = Path(project_root).resolve()
    r = ref.replace("\\", "/")
    while r.startswith("./"):
        r = r[2:]
    # absolute path: boundary-checked on the real path
    if os.path.isabs(ref):
        if Path(ref).exists():
            if _within_root(ref, root):
                rp = _rel(ref, root)
                return "RESOLVED", rp, [rp]
            return "OUT_OF_BOUNDS", None, [str(Path(ref).resolve())]
        return "MISSING", None, []
    # exact project-relative (assets values are resolved real paths)
    if r in assets:
        if _within_root(assets[r], root):
            return "RESOLVED", r, [r]
        return "OUT_OF_BOUNDS", None, [str(Path(assets[r]).resolve())]
    # F-45/F-49: resolve against candidate bases by REAL filesystem path,
    # normalized to a canonical project-relative key. No suffix / basename
    # guessing; legal internal '../' is collapsed; symlinks resolve to real key.
    # F-49 priority: a legal INTERNAL candidate always wins over an external one
    # (internal+external existing -> internal; only external existing -> OUT_OF_BOUNDS;
    # multiple legal internal -> AMBIGUOUS). A legal internal ref is never judged
    # out-of-bounds merely because another base yields an external candidate.
    # F-47: lexical internal keys are retained even when the file is absent, so a
    # deleted asset's consumers can still be recovered by exact normalized path.
    test_dir = Path(test["abspath"]).parent
    bases = [root, test_dir]
    mod = test.get("module_path")
    if mod:
        bases.append(root / mod)
    internal_existing = set()
    internal_keys = set()
    outside = []
    for b in bases:
        fp = b / r
        try:
            real = fp.resolve()
            try:
                key = real.relative_to(root).as_posix()
            except ValueError:
                if fp.is_file():
                    outside.append(str(real))
                continue
            internal_keys.add(key)
            if fp.is_file():
                internal_existing.add(key)
        except (OSError, RuntimeError):
            continue
    if internal_existing:
        if len(internal_existing) == 1:
            rp = next(iter(internal_existing))
            return "RESOLVED", rp, [rp]
        return "AMBIGUOUS", None, sorted(internal_existing)
    if outside:
        return "OUT_OF_BOUNDS", None, sorted(set(outside))
    return "MISSING", None, sorted(internal_keys)


def _resolve_wildcard(ref, assets, project_root):
    r = ref.replace("\\", "/")
    while r.startswith("./"):
        r = r[2:]
    root = Path(project_root).resolve()
    # Full-path glob or directory-boundary suffix glob; never bare-basename matching.
    # F-40: every match must stay inside the project root on its real path.
    return sorted(a for a in assets
                  if (fnmatch.fnmatch(a, r) or fnmatch.fnmatch(a, "*/" + r))
                  and _within_root(assets[a], root))


def build_references(tests, assets, cfg, project_root):
    """Scan every test file; build reverse index, missing, ambiguous, wildcards."""
    root = Path(project_root).resolve()
    mod_path = {m.module_id: _rel(m.module_path, root) for m in cfg.modules}
    reverse_index = defaultdict(set)
    wildcard_consumers = []
    missing, ambiguous, references, out_of_bounds = [], [], [], []
    unknown_refs = []
    for t in tests:
        try:
            text = Path(t["abspath"]).read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            missing.append({"reference": t["relpath"], "test": t["relpath"],
                            "status": "UNREADABLE", "reason": str(exc)})
            continue
        tctx = dict(t, module_path=mod_path.get(t["module_id"], ""))
        for ref, rtype in extract_references(text):
            # F-50 Reference Provenance: original_reference / test_file /
            # source_language / reference_line retained alongside legacy keys.
            line = _ref_line(text, ref)
            entry = {"reference": ref, "ref_type": rtype, "test": t["relpath"],
                     "module_id": t["module_id"], "language": t["language"],
                     "original_reference": ref, "test_file": t["relpath"],
                     "source_language": t["language"], "reference_line": line}
            if rtype == "WILDCARD":
                matches = _resolve_wildcard(ref, assets, project_root)
                entry.update(status="WILDCARD", resolved=matches,
                             candidate_paths=matches,
                             candidate_resolution_basis="wildcard-full-path",
                             resolution_status="WILDCARD")
                wildcard_consumers.append({"test": t["relpath"], "pattern": ref,
                                           "matches": matches})
                for a in matches:
                    reverse_index[a].add(t["relpath"])
                if not matches:
                    entry["status"] = "MISSING"
                    entry["resolution_status"] = "MISSING"
                    missing.append({"reference": ref, "test": t["relpath"],
                                    "module_id": t["module_id"],
                                    "status": "MISSING", "ref_type": "WILDCARD",
                                    "reference_line": line})
            elif rtype == "UNKNOWN":
                # B3-B: an ambiguous literal (FQCN-like multi-dot, or a case-uncertain
                # extension) is retained as UNKNOWN — never resolved, never a fake
                # MISSING. Uncertainty is surfaced, not discarded.
                entry.update(status="UNKNOWN", resolved=None, candidates=[],
                             candidate_paths=[],
                             candidate_resolution_basis="unclassified-literal",
                             resolution_status="UNKNOWN")
                unknown_refs.append({"reference": ref, "test": t["relpath"],
                                     "module_id": t["module_id"], "status": "UNKNOWN",
                                     "ref_type": rtype, "reference_line": line,
                                     "reason": "ambiguous literal (FQCN-like or case-uncertain extension)"})
            else:
                status, resolved, cands = _resolve_literal(ref, tctx, assets, project_root)
                entry.update(status=status, resolved=resolved, candidates=cands,
                             candidate_paths=cands,
                             candidate_resolution_basis=_resolution_basis(status),
                             resolution_status=status)
                if status == "RESOLVED":
                    reverse_index[resolved].add(t["relpath"])
                elif status == "AMBIGUOUS":
                    ambiguous.append(entry)
                elif status == "OUT_OF_BOUNDS":
                    out_of_bounds.append({"reference": ref, "test": t["relpath"],
                                          "module_id": t["module_id"], "targets": cands})
                else:
                    # F-47: keep raw reference + test + module_id AND the normalized
                    # internal candidate keys so a deleted asset's consumer can be
                    # recovered by exact project-relative path (no basename guess).
                    missing.append({"reference": ref, "test": t["relpath"],
                                    "module_id": t["module_id"],
                                    "status": "MISSING", "ref_type": rtype,
                                    "candidates": cands, "reference_line": line})
            references.append(entry)
    return {
        "reverse_index": {k: sorted(v) for k, v in sorted(reverse_index.items())},
        "wildcard_consumers": wildcard_consumers,
        "missing_fixtures": missing,
        "ambiguous_references": ambiguous,
        "out_of_bounds": out_of_bounds,
        "references": references,
        "unknown_references": unknown_refs,
    }


# ---- SQL / DDL analysis ----------------------------------------------------

def _tables_from_content(content):
    """F-48: precise DDL table extraction reusing _sql_statements.

    Comments and string literals cannot masquerade as DDL: keyword positions are
    located in the comment/string-blanked skeleton, then the table name is read
    from the length-aligned statement text so backtick/quoted identifiers survive.
    Returns (tables_sorted, status): status 'OK' means the split was reliable and
    every detected DDL keyword yielded a recognizable name (tables may legitimately
    be empty); 'UNKNOWN' means unreliable split or unrecognizable table syntax.
    An empty table set is NOT a parse failure.
    """
    stmts, reliable = _sql_statements(content)
    if not reliable:
        return [], "UNKNOWN"
    tables = set()
    unknown = False
    for st in stmts:
        skel, text = st["skeleton"], st["text"]
        for kw_re, name_re in ((CREATE_TABLE_STMT_RE, CREATE_TABLE_RE),
                               (CREATE_VIEW_STMT_RE, CREATE_VIEW_RE),
                               (ALTER_TABLE_STMT_RE, ALTER_TABLE_RE)):
            for km in kw_re.finditer(skel):
                nm = name_re.match(text, km.start())
                if nm and nm.group(1):
                    tables.add(_norm_table(nm.group(1)))
                else:
                    unknown = True   # real DDL keyword but unrecognizable name syntax
    return sorted(tables), ("UNKNOWN" if unknown else "OK")


def scan_sql_tables(abspath):
    try:
        content = Path(abspath).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return [], "", "UNKNOWN"
    tables, status = _tables_from_content(content)
    return tables, content, status


def build_ddl_ownership(assets, cfg):
    ownership = {}
    owners_by_table = defaultdict(list)
    for m in cfg.modules:
        for tbl in m.owned_tables:
            owners_by_table[_norm_table(tbl)].append(m.module_id)
    sql_assets = {rp: ap for rp, ap in assets.items()
                  if os.path.splitext(rp)[1].lower() in (".sql", ".ddl")}
    contents = {}
    for rp, ap in sorted(sql_assets.items()):
        tables, content, _status = scan_sql_tables(ap)
        contents[rp] = content
        for tbl in tables:
            entry = ownership.setdefault(tbl, {"files": [], "owners": [],
                                               "unknown_owner": False})
            if rp not in entry["files"]:
                entry["files"].append(rp)
    for tbl, entry in ownership.items():
        entry["owners"] = sorted(set(owners_by_table.get(tbl, [])))
        entry["unknown_owner"] = not entry["owners"]
    return ownership, contents, sql_assets


def check_seed_idempotency(contents):
    """F-41: per-statement INSERT idempotency. A safe statement never masks an
    unsafe one; line numbers preserved. Dialect-specific verdict SKIPPED;
    un-splittable complex SQL -> UNKNOWN (never a fake PASS)."""
    issues = []
    for rp, content in sorted(contents.items()):
        stmts, reliable = _sql_statements(content)
        if not reliable:
            issues.append({"file": rp, "issue": "UNKNOWN_STATEMENT_SPLIT",
                           "dialect_check": "UNKNOWN",
                           "reason": "complex SQL cannot be reliably split into statements"})
            continue
        for st in stmts:
            skel = st["skeleton"]
            if SEED_STMT_RE.search(skel) and not SEED_GUARD_RE.search(skel):
                issues.append({"file": rp, "line": st["line"],
                               "issue": "NO_IDEMPOTENCY_GENERIC", "dialect_check": "SKIPPED",
                               "statement": st["text"].strip()[:120],
                               "reason": "dialect not configured; generic heuristic only"})
    return issues


def check_ddl_idempotency(contents):
    """F-42: per-CREATE-TABLE idempotency (no fixed 120-char window). Each CREATE
    is checked independently; IF NOT EXISTS inside comments/strings cannot mask a
    plain CREATE, and a later statement cannot mask an earlier one. Un-splittable
    SQL -> UNKNOWN. MySQL SP-guard presence still reported (verdict SKIPPED)."""
    issues = []
    for rp, content in sorted(contents.items()):
        stmts, reliable = _sql_statements(content)
        if not reliable:
            issues.append({"file": rp, "issue": "UNKNOWN_STATEMENT_SPLIT",
                           "dialect_check": "UNKNOWN",
                           "reason": "complex SQL cannot be reliably split into statements"})
        else:
            for st in stmts:
                skel = st["skeleton"]
                if CREATE_TABLE_STMT_RE.search(skel) and not IF_NOT_EXISTS_RE.search(skel):
                    m = CREATE_TABLE_RE.search(skel)
                    table = _norm_table(m.group(1)) if m else "(unknown)"
                    issues.append({"file": rp, "line": st["line"], "table": table,
                                   "issue": "NO_IF_NOT_EXISTS_GENERIC", "dialect_check": "SKIPPED",
                                   "reason": "dialect not configured; generic heuristic only"})
        if SP_GUARD_RE.search(content):
            issues.append({"file": rp, "issue": "MYSQL_SP_GUARD_PRESENT",
                           "dialect_check": "SKIPPED",
                           "reason": "MySQL-specific SP guard not adjudicated without dialect"})
    return issues


# ---- deletion impact (real git state, no basename guessing) ----------------

def git_deletions(project_root):
    """Staged / unstaged / current-commit deletions, project-root-relative.

    F-43: the three deletion states are distinguished and never mixed across
    commits (committed = HEAD commit only). UNKNOWN if git is unavailable.
    """
    root = str(Path(project_root).resolve())
    deleted = {}
    # F-50: -z (NUL-separated, unquoted) so spaces and non-ASCII paths survive
    # verbatim — core.quotePath octal escaping must not corrupt the deletion key.
    cmds = [("staged", ["git", "diff", "--cached", "-z", "--name-only", "--diff-filter=D"]),
            ("unstaged", ["git", "diff", "-z", "--name-only", "--diff-filter=D"]),
            ("committed", ["git", "show", "--pretty=format:", "-z", "--name-only",
                           "--diff-filter=D", "HEAD"])]
    available = False
    for source, cmd in cmds:
        try:
            res = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        if res.returncode != 0:
            continue
        available = True
        for line in res.stdout.split("\0"):
            p = line.strip().replace("\\", "/")
            if p:
                deleted.setdefault(p, source)
    return sorted(deleted.items()), available


def _find_delete_commit(root, relpath):
    """F-46: most recent commit that deleted relpath (argv only, no shell)."""
    try:
        res = subprocess.run(["git", "log", "--diff-filter=D", "--format=%H",
                              "-n", "1", "--", relpath], cwd=root,
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip().splitlines()[0]
    return None


def _git_show_file(project_root, relpath, source=None):
    """F-46: recover historical content of a deleted file WITH provenance.

    staged   -> HEAD still holds the file -> read HEAD:relpath
    unstaged -> index still holds the file -> read :relpath
    committed-> locate the deleting commit, read its PARENT (<commit>^:relpath)

    Returns (content_or_None, provenance). Content is only read/parsed as text,
    never executed. Paths go through subprocess argv (no shell interpolation).
    A None result carries an explicit reason — callers must mark UNKNOWN, never
    silently default tables to [].
    """
    root = str(Path(project_root).resolve())
    prov = {"source": source, "recovered_from": None, "delete_commit": None}

    def show(spec):
        try:
            res = subprocess.run(["git", "show", spec], cwd=root,
                                 capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            return None
        return res.stdout if res.returncode == 0 and res.stdout else None

    if source == "staged":
        order = [(f"HEAD:{relpath}", "HEAD")]
    elif source == "unstaged":
        order = [(f":{relpath}", "index")]
    elif source == "committed":
        commit = _find_delete_commit(root, relpath)
        prov["delete_commit"] = commit
        order = ([(f"{commit}^:{relpath}", f"{commit}^")] if commit else [])
        order += [(f"HEAD:{relpath}", "HEAD"), (f":{relpath}", "index")]
    else:
        commit = _find_delete_commit(root, relpath)
        prov["delete_commit"] = commit
        order = [(f"HEAD:{relpath}", "HEAD"), (f":{relpath}", "index")]
        if commit:
            order.append((f"{commit}^:{relpath}", f"{commit}^"))
    for spec, label in order:
        content = show(spec)
        if content is not None:
            prov["recovered_from"] = label
            return content, prov
    prov["reason"] = ("historical content not recoverable from HEAD/index/"
                      "deleting-commit parent")
    return None, prov


def _snapshot_exists(project_root, basis, relpath):
    """F-51: does relpath exist in one specific Git snapshot?

    basis is "HEAD" (staged deletion), "index" (unstaged deletion) or a revision
    such as "<delete_commit>^" (committed deletion). Returns True/False, or None
    when the snapshot query fails (UNKNOWN — never silently 'absent').
    subprocess argv only; -z keeps spaces / non-ASCII paths intact.
    """
    root = str(Path(project_root).resolve())
    if basis == "index":
        argv = ["git", "ls-files", "-z", "--", relpath]
    else:
        argv = ["git", "ls-tree", "-z", "--name-only", basis, "--", relpath]
    try:
        res = subprocess.run(argv, cwd=root, capture_output=True,
                             text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return bool(res.stdout.strip("\0"))


def _snapshot_content(project_root, basis, relpath):
    """F-51: read relpath's historical content from one specific snapshot.

    basis "index" -> ":<path>"; otherwise "<basis>:<path>". Reads blob text only,
    NEVER executes historical code. Returns the text, or None when unreadable
    (UNKNOWN). subprocess argv only (spaces / non-ASCII safe).
    """
    root = str(Path(project_root).resolve())
    spec = f":{relpath}" if basis == "index" else f"{basis}:{relpath}"
    try:
        res = subprocess.run(["git", "show", spec], cwd=root,
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def _historical_exists(project_root, relpath, source):
    """F-50: unified historical file-existence check for one deletion event.

    staged    -> HEAD tree (file gone from index, still present in HEAD)
    unstaged  -> Git index (file gone from worktree, still present in index)
    committed -> the deleting commit's PARENT tree

    subprocess argv only (spaces / non-ASCII paths safe); reads tree metadata
    only, never executes historical SQL. A merge deleting-commit, a delete commit
    that cannot be uniquely identified, or any git failure yields exists=None
    (UNKNOWN) — the parent is never guessed.
    Returns {exists: True/False/None, basis, [reason], [delete_commit]}.
    """
    root = str(Path(project_root).resolve())
    if source == "staged":
        basis = "HEAD"
    elif source == "unstaged":
        basis = "index"
    elif source == "committed":
        commit = _find_delete_commit(root, relpath)
        if not commit:
            return {"exists": None, "basis": None, "delete_commit": None,
                    "reason": "delete commit not uniquely identifiable"}
        try:
            mp = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{commit}^2"],
                                cwd=root, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            mp = None
        if mp is not None and mp.returncode == 0:
            return {"exists": None, "basis": None, "delete_commit": commit,
                    "reason": "delete commit is a merge; parent ambiguous"}
        basis = f"{commit}^"
        ex = _snapshot_exists(root, basis, relpath)
        if ex is None:
            return {"exists": None, "basis": basis, "delete_commit": commit,
                    "reason": "parent tree query failed"}
        return {"exists": ex, "basis": basis, "delete_commit": commit}
    else:
        return {"exists": None, "basis": None,
                "reason": f"unknown deletion source: {source}"}
    ex = _snapshot_exists(root, basis, relpath)
    if ex is None:
        return {"exists": None, "basis": basis, "reason": f"{basis} tree query failed"}
    return {"exists": ex, "basis": basis}


def _historical_consumer(project_root, test_relpath, reference, basis):
    """F-51: validate a deletion consumer against the SAME pre-deletion snapshot.

    A test is a genuine historical consumer only if, in the deletion event's
    snapshot (HEAD / index / deleting-commit parent):
      (a) the test file existed, AND
      (b) its historical content already contained the same resource reference.
    Current working-tree content alone is NOT trusted. Rules:
      VALID       test + reference both present before deletion (rule A)
      NO_RELATION test created after deletion (B) or reference added after (C)
      UNKNOWN     historical test file unreadable (D) or extraction unreliable (E)
    Returns {status, test_existed, [ref_present], [reason]}.
    """
    if not test_relpath:
        return {"status": "NO_RELATION", "test_existed": None,
                "reason": "no consumer test file"}
    if not basis:
        return {"status": "UNKNOWN", "test_existed": None,
                "reason": "no pre-deletion snapshot basis"}
    tex = _snapshot_exists(project_root, basis, test_relpath)
    if tex is None:
        return {"status": "UNKNOWN", "test_existed": None,
                "reason": "historical test file unreadable"}
    if tex is False:
        return {"status": "NO_RELATION", "test_existed": False,
                "reason": "test file created after deletion"}
    content = _snapshot_content(project_root, basis, test_relpath)
    if content is None:
        return {"status": "UNKNOWN", "test_existed": True,
                "reason": "historical test content unreadable"}
    try:
        hist_refs = {r for r, _ in extract_references(content)}
    except Exception:                               # Tier-2: unreliable extraction
        return {"status": "UNKNOWN", "test_existed": True,
                "reason": "historical reference extraction unreliable"}
    if reference in hist_refs:
        return {"status": "VALID", "test_existed": True, "ref_present": True}
    return {"status": "NO_RELATION", "test_existed": True, "ref_present": False,
            "reason": "reference added after deletion"}


def _disambig_entry(mf, candidates, evidence, status, consumer_evidence=None):
    """F-50/F-51: a deletion-reference finding retaining raw reference + location
    + full normalized candidate paths + per-candidate historical asset evidence
    (historical_evidence) AND per-candidate historical consumer evidence
    (consumer_evidence: did the test exist and already contain the reference)."""
    return {"reference": mf.get("reference"), "test": mf.get("test"),
            "module_id": mf.get("module_id"),
            "reference_line": mf.get("reference_line"),
            "status": status, "candidates": candidates,
            "historical_evidence": evidence,
            "consumer_evidence": consumer_evidence or {}}


def disambiguate_deletion_refs(missing_fixtures, deleted, project_root):
    """F-50/F-51: reference-centric disambiguation of MISSING refs against deletions.

    For each missing reference: take its normalized project-root-relative
    candidate paths, keep those matching a current deletion event, and check each
    against THAT event's pre-deletion historical snapshot. A candidate qualifies
    only when BOTH the asset existed before deletion (F-50) AND the consumer test
    file existed before deletion and already contained the same reference (F-51).
    Rules:
      A exactly one qualifying candidate            -> unique consumer (RESOLVED_UNIQUE)
      F >=2 qualifying candidates                   -> AMBIGUOUS (no multi-attribution)
      B/C test created after deletion, or reference added after -> NO_RELATION
      C no candidate qualifies                      -> NO_RELATION (no consumer link)
      D/E asset snapshot or historical test unreadable / extraction unreliable
                                                    -> UNKNOWN (never 'no consumer')

    Returns {attributed: {deleted_path: set(consumers)}, ref_results (aligned to
    missing_fixtures), ambiguous: [...], unknown: [...]}.
    """
    deleted_map = dict(deleted)
    deleted_paths = set(deleted_map)
    attributed = defaultdict(set)
    ref_results, ambiguous, unknown = [], [], []
    for mf in missing_fixtures:
        cands = set(mf.get("candidates") or [])
        ref = mf.get("reference", "")
        if ref:
            cands.add(ref)
        deleted_cands = sorted(c for c in cands if c in deleted_paths)
        res = {"status": "NO_DELETION", "target": None,
               "candidates": deleted_cands, "evidence": {}, "consumer_evidence": {}}
        if deleted_cands:
            qualified, unreadable = [], []
            for c in deleted_cands:
                h = _historical_exists(project_root, c, deleted_map[c])
                res["evidence"][c] = h
                if h["exists"] is True:
                    # F-51: validate the consumer against the SAME deletion snapshot.
                    ch = _historical_consumer(project_root, mf.get("test"),
                                              ref, h.get("basis"))
                    res["consumer_evidence"][c] = ch
                    if ch["status"] == "VALID":
                        qualified.append(c)
                    elif ch["status"] == "UNKNOWN":
                        unreadable.append(c)
                    # NO_RELATION (test/ref post-date deletion) -> not qualified
                elif h["exists"] is None:
                    unreadable.append(c)
            if len(qualified) >= 2:
                res["status"] = "AMBIGUOUS"
                res["candidates"] = qualified
                ambiguous.append(_disambig_entry(mf, qualified, res["evidence"],
                                                 "AMBIGUOUS", res["consumer_evidence"]))
            elif unreadable:
                res["status"] = "UNKNOWN"
                res["candidates"] = deleted_cands
                unknown.append(_disambig_entry(mf, deleted_cands, res["evidence"],
                                               "UNKNOWN", res["consumer_evidence"]))
            elif len(qualified) == 1:
                res["status"] = "RESOLVED_UNIQUE"
                res["target"] = qualified[0]
                if mf.get("test"):
                    attributed[qualified[0]].add(mf["test"])
            else:
                res["status"] = "NO_RELATION"
        ref_results.append(res)
    return {"attributed": attributed, "ref_results": ref_results,
            "ambiguous": ambiguous, "unknown": unknown}


def build_deletion_impacts(deleted, reverse_index, missing_fixtures, ownership,
                           assets, project_root, owners_by_table=None, disambig=None):
    """F-43/F-47/F-50: recover consumers from reverse_index AND missing_fixtures.

    F-50: missing-ref consumers are attributed via reference-centric historical
    disambiguation (disambiguate_deletion_refs), so a single consumer is NEVER
    attributed to multiple deleted assets. AMBIGUOUS / UNKNOWN deletion refs are
    surfaced separately by scan_project, not multi-attributed here. Matching uses
    normalized candidate keys by exact full project-root-relative path — never
    basename or suffix guessing. F-48: historical DDL is parsed precisely; an
    unreliable parse yields tables_status UNKNOWN (distinct from an empty set).
    Recovered tables are linked to module owners via owners_by_table when given.
    Returns (impacts, broken) — arity preserved for existing callers.
    """
    owners_by_table = owners_by_table or {}
    if disambig is None:
        disambig = disambiguate_deletion_refs(missing_fixtures, deleted, project_root)
    attributed = disambig["attributed"]
    impacts = []
    broken = []
    for dpath, source in deleted:
        consumers = set()
        for resolved, refs in reverse_index.items():
            if _path_match(resolved, dpath):
                consumers.update(refs)
        consumers.update(attributed.get(dpath, set()))
        consumers = sorted(consumers)
        tables = sorted(t for t, e in ownership.items()
                        if any(_path_match(f, dpath) for f in e["files"]))
        is_sql = os.path.splitext(dpath)[1].lower() in (".sql", ".ddl")
        provenance = {"source": source, "recovered_from": "ownership" if tables else None,
                      "delete_commit": None}
        recovery_reason = None
        if tables:
            tables_status = "RECOVERED"
        elif not is_sql:
            tables_status = "NOT_APPLICABLE"
        else:
            # F-46: recover historical DDL text (never execute it); on failure
            # mark UNKNOWN with a reason — never silently default tables to [].
            hist, prov = _git_show_file(project_root, dpath, source)
            provenance = prov
            if hist is not None:
                tables, ddl_status = _tables_from_content(hist)
                if ddl_status == "UNKNOWN":
                    tables_status = "UNKNOWN"
                    recovery_reason = "historical DDL not reliably parseable"
                else:
                    tables_status = "RECOVERED"
            else:
                tables_status = "UNKNOWN"
                recovery_reason = prov.get("reason", "historical content not recoverable")
        is_asset = os.path.splitext(dpath)[1].lower() in ASSET_EXTS
        impact = {"deleted_path": dpath, "source": source,
                  "consumers": consumers, "consumer_count": len(consumers),
                  "tables": tables, "tables_status": tables_status,
                  "provenance": provenance, "is_asset": is_asset,
                  "table_owners": {t: sorted(set(owners_by_table.get(t, [])))
                                   for t in tables}}
        if recovery_reason:
            impact["recovery_reason"] = recovery_reason
        impacts.append(impact)
        if consumers:
            broken.append({"reference": dpath, "test": consumers[0],
                           "status": "DELETED", "consumers": consumers,
                           "source": source})
    return impacts, broken


# ---- report ----------------------------------------------------------------

def _report(status, project_root, **kw):
    base = {
        "checker": "asset", "version": VERSION, "execution_status": status,
        "project_root": str(project_root), "timestamp": datetime.now().isoformat(),
        "summary": {}, "scanned_modules": [], "test_files_scanned": 0,
        "assets_scanned": 0, "references_found": 0, "missing_fixtures": [],
        "deletion_impacts": [], "ddl_ownership": {}, "seed_issues": [],
        "ddl_issues": [], "unsupported_details": [], "reasons": [],
        "dialect_check_status": "SKIPPED", "ambiguous_references": [],
        "out_of_bounds": [], "reverse_index": {}, "wildcard_consumers": [],
        "seed_uniqueness_issues": [], "ddl_idempotency_issues": [],
        "out_of_scope": [],
        "coverage_complete": False, "module_coverage": [], "scan_stats": {},
        "unknown_references": [], "exclusions": [],
    }
    base.update(kw)
    return base


def scan_project(config_path):
    cfg_result = load_config(str(config_path))
    cfg = cfg_result.config
    project_root = (Path(cfg.project_root).resolve() if cfg
                    else Path(config_path).resolve().parent.parent)
    scan_root = (Path(cfg.scan_root).resolve() if cfg
                 else Path(config_path).resolve().parent.parent)
    if cfg is None:
        reasons = ["config could not be loaded"]
        for iss in cfg_result.issues:
            reasons.append(f"{getattr(iss.code, 'value', iss.code)}: {iss.message}")
        return _report(STATUS_BLOCKED, project_root, reasons=reasons)

    settings = (cfg.governance.checker_settings or {}).get("asset") or {}
    if not settings.get("enabled", True):
        return _report(STATUS_SKIPPED, project_root,
                       reasons=["asset checker disabled by checker_settings.asset.enabled"])

    _t0 = time.perf_counter()
    try:
        assets, out_of_scope, disc_stats, exclusions = discover_assets(
            scan_root, cfg, settings)
        tests, gaps, missing_roots = discover_tests(cfg, scan_root)
        refs = build_references(tests, assets, cfg, scan_root)
        ownership, contents, sql_assets = build_ddl_ownership(assets, cfg)
        seed_issues = check_seed_idempotency(contents)
        ddl_issues = check_ddl_idempotency(contents)
        deleted, git_ok = git_deletions(scan_root)
        owners_by_table = defaultdict(list)
        for m in cfg.modules:
            for tbl in m.owned_tables:
                owners_by_table[_norm_table(tbl)].append(m.module_id)
        disambig = disambiguate_deletion_refs(refs["missing_fixtures"], deleted,
                                              scan_root)
        impacts, broken = build_deletion_impacts(deleted, refs["reverse_index"],
                                                 refs["missing_fixtures"], ownership,
                                                 assets, scan_root, owners_by_table,
                                                 disambig=disambig)
    except Exception as exc:                       # Tier-1: never crash silently
        return _report(STATUS_UNKNOWN, project_root,
                       reasons=[f"asset scan failed: {type(exc).__name__}: {exc}"])

    # F-50: compose missing fixtures from the reference-centric disambiguation.
    # RESOLVED_UNIQUE refs become broken (DELETED) entries; AMBIGUOUS / UNKNOWN
    # deletion refs become dedicated findings (never multi-attributed, never
    # silently dropped); NO_DELETION / NO_RELATION refs stay plain missing.
    ref_results = disambig["ref_results"]
    deletion_ambiguous = disambig["ambiguous"]
    deletion_unknown = disambig["unknown"]
    plain_missing = [m for m, rr in zip(refs["missing_fixtures"], ref_results)
                     if rr["status"] in ("NO_DELETION", "NO_RELATION")]
    missing = plain_missing + broken + deletion_ambiguous + deletion_unknown
    reasons = []
    dialect_reason = "dialect not configured; dialect-specific checks SKIPPED (route B)"
    reasons.append(dialect_reason)
    for mr in missing_roots:
        reasons.append(f"missing test_root: {mr['module_id']} ({mr['reason']})")
    for g in gaps:
        reasons.append(f"unsupported test language: {g['file']} ({g['extension']})")
    unknown_tables = sorted(t for t, e in ownership.items() if e["unknown_owner"])
    for t in unknown_tables:
        reasons.append(f"unknown table owner: {t}")
    if not git_ok:
        reasons.append("git unavailable; deletion impact UNKNOWN")
    unknown_deletions = [i for i in impacts if i.get("tables_status") == "UNKNOWN"]
    for i in unknown_deletions:
        reasons.append(f"deletion history UNKNOWN: {i['deleted_path']} "
                       f"({i.get('recovery_reason', 'not recoverable')})")
    for e in deletion_ambiguous:
        reasons.append(f"deletion reference AMBIGUOUS: {e['reference']} "
                       f"referenced by {e['test']} -> {e['candidates']}")
    for e in deletion_unknown:
        reasons.append(f"deletion reference history UNKNOWN: {e['reference']} "
                       f"referenced by {e['test']}")
    for o in out_of_scope:
        reasons.append(f"asset out of scope: {o['path']} ({o['reason']})")

    # B3-C: per-module coverage state; NOT_APPLICABLE never blocks, UNKNOWN is
    # never assumed complete. Global coverage_complete excludes INCOMPLETE/UNKNOWN.
    module_coverage = classify_module_coverage(cfg, tests, gaps, missing_roots)
    unknown_coverage = [c for c in module_coverage if c["status"] == COVERAGE_UNKNOWN]
    coverage_complete = all(c["status"] in (COVERAGE_COMPLETE, COVERAGE_NOT_APPLICABLE)
                            for c in module_coverage)
    scanned_modules = sorted(c["module_id"] for c in module_coverage)
    for c in unknown_coverage:
        reasons.append(f"module coverage UNKNOWN: {c['module_id']} ({c['reason']})")
    # B3-A: exclusions are explainable (path + rule + reason).
    for ex in exclusions:
        reasons.append(f"scan excluded: {ex['path']} [{ex['rule']}] ({ex['reason']})")

    # B3-D: scan statistics. bytes_scanned counts SQL text parsed + test files read;
    # a default-excluded backup tree contributes NO bytes (it is never read).
    bytes_scanned = sum(len(c.encode("utf-8", "ignore")) for c in contents.values())
    bytes_scanned += sum(Path(t["abspath"]).stat().st_size for t in tests
                         if Path(t["abspath"]).exists())
    resolved_references = sum(1 for e in refs["references"] if e.get("status") == "RESOLVED")
    resolved_references += sum(len(w.get("matches", [])) for w in refs["wildcard_consumers"])
    scan_stats = {
        **disc_stats,
        "bytes_scanned": bytes_scanned,
        "elapsed_ms": round((time.perf_counter() - _t0) * 1000, 3),
        "unknown_references": len(refs["unknown_references"]),
        "resolved_references": resolved_references,
    }
    zero_scan = len(tests) == 0

    summary = {
        "missing_fixtures": len(missing), "deletion_impacts": len(impacts),
        "seed_issues": len(seed_issues), "ddl_issues": len(ddl_issues),
        "unsupported_languages": len(gaps), "unknown_owner_tables": len(unknown_tables),
        "ambiguous_references": len(refs["ambiguous_references"]),
        "out_of_bounds_refs": len(refs["out_of_bounds"]),
        "out_of_scope_assets": len(out_of_scope),
        "deletion_history_unknown": len(unknown_deletions),
        "deletion_ambiguous": len(deletion_ambiguous),
        "deletion_unknown": len(deletion_unknown),
        "coverage_complete": coverage_complete, "dialect_check_status": "SKIPPED",
        "git_deletion_source_available": git_ok,
        "unknown_references": len(refs["unknown_references"]),
        "coverage_not_applicable": sum(1 for c in module_coverage
                                       if c["status"] == COVERAGE_NOT_APPLICABLE),
        "coverage_incomplete": sum(1 for c in module_coverage
                                   if c["status"] == COVERAGE_INCOMPLETE),
        "coverage_unknown": len(unknown_coverage),
    }
    kw = dict(
        summary=summary, scanned_modules=scanned_modules,
        test_files_scanned=len(tests), assets_scanned=len(assets),
        references_found=len(refs["references"]), missing_fixtures=missing,
        deletion_impacts=impacts, ddl_ownership=ownership, seed_issues=seed_issues,
        ddl_issues=ddl_issues, unsupported_details=gaps, reasons=reasons,
        ambiguous_references=refs["ambiguous_references"],
        out_of_bounds=refs["out_of_bounds"],
        out_of_scope=out_of_scope,
        reverse_index=refs["reverse_index"], wildcard_consumers=refs["wildcard_consumers"],
        seed_uniqueness_issues=seed_issues, ddl_idempotency_issues=ddl_issues,
        missing_test_roots=missing_roots, references=refs["references"],
        deletion_disambiguation={"ambiguous": deletion_ambiguous,
                                 "unknown": deletion_unknown,
                                 "ref_results": ref_results},
        coverage_complete=coverage_complete, module_coverage=module_coverage,
        scan_stats=scan_stats, unknown_references=refs["unknown_references"],
        exclusions=exclusions,
        # WP-03: actual scanned paths (source_root-relative) for coverage proof.
        scanned_paths=sorted(set(assets.keys()) | {t["relpath"] for t in tests}),
    )
    kw["scanned_count"] = len(set(assets.keys()) | {t["relpath"] for t in tests})
    if zero_scan:
        reasons.insert(0, "zero scan: no test files discovered (fail-closed)")
        return _report(STATUS_BLOCKED, project_root, **kw)
    has_findings = bool(missing or impacts or seed_issues or ddl_issues or gaps
                        or missing_roots or refs["ambiguous_references"]
                        or refs["out_of_bounds"] or unknown_tables
                        or out_of_scope or unknown_deletions
                        or deletion_ambiguous or deletion_unknown
                        or unknown_coverage)
    status = STATUS_FINDINGS if has_findings else STATUS_PASS
    return _report(status, project_root, **kw)


def write_artifacts(report, project_root):
    from core.engine.artifact import finalize_artifact, runtime_base, ArtifactWriteError
    root = Path(project_root)
    new = finalize_artifact(root, ARTIFACT_RELPATH, report, checker_id="asset",
                            scanned_files=(report.get("assets_scanned", 0)
                                           + report.get("test_files_scanned", 0)))
    # Legacy artifact: keep EXACTLY the five keys baseline-check consumes.
    legacy = {
        "version": VERSION, "checker": "asset",
        "execution_status": report["execution_status"],
        "reverse_index": report.get("reverse_index", {}),
        "wildcard_consumers": report.get("wildcard_consumers", []),
        "missing_fixtures": report.get("missing_fixtures", []),
        "seed_uniqueness_issues": report.get("seed_uniqueness_issues", []),
        "ddl_idempotency_issues": report.get("ddl_idempotency_issues", []),
        "ddl_ownership": report.get("ddl_ownership", {}),
    }
    # WP-13 WP-01: the legacy artifact is RUNTIME evidence, not trusted-core
    # content. Resolve its base through the single runtime authority so dual-root
    # PR mode (AEGIS_RUNTIME_ROOT) never writes back into the read-only trusted
    # core. It is written atomically and a failure is fail-closed (BLOCKED), not
    # a crash — the caller maps ArtifactWriteError to an explicit non-PASS.
    leg = runtime_base(root) / LEGACY_ARTIFACT_RELPATH
    try:
        leg.parent.mkdir(parents=True, exist_ok=True)
        tmp = leg.with_name(leg.name + f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps(legacy, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        os.replace(tmp, leg)
    except OSError as exc:
        raise ArtifactWriteError(
            f"cannot write legacy asset artifact {LEGACY_ARTIFACT_RELPATH}: {exc}"
        ) from exc
    return new, leg


def _marker_lines(report):
    lines = []
    for mf in report.get("missing_fixtures", []):
        st = mf.get("status")
        if st == "DELETED":
            lines.append(f"NEW missing (deleted): {mf['reference']} referenced by "
                         f"{', '.join(mf.get('consumers', []))}")
        elif st == "AMBIGUOUS":
            lines.append(f"MISSING unique deletion resolution (AMBIGUOUS): "
                         f"{mf['reference']} referenced by {mf.get('test')} "
                         f"-> {mf.get('candidates')}")
        elif st == "UNKNOWN":
            lines.append(f"MISSING deletion history (UNKNOWN): {mf['reference']} "
                         f"referenced by {mf.get('test')}")
        else:
            lines.append(f"NEW missing: {mf['reference']} referenced by {mf.get('test')}")
    for mr in report.get("missing_test_roots", []):
        lines.append(f"MISSING test_root: {mr['module_id']} ({mr['reason']})")
    for g in report.get("unsupported_details", []):
        lines.append(f"MISSING test-language coverage: {g['file']} ({g['extension']})")
    for a in report.get("ambiguous_references", []):
        lines.append(f"MISSING unique resolution: {a['reference']} -> {a.get('candidates')}")
    for ob in report.get("out_of_bounds", []):
        lines.append(f"MISSING path boundary (out-of-bounds): {ob['reference']} "
                     f"referenced by {ob['test']} -> {ob.get('targets')}")
    for o in report.get("out_of_scope", []):
        lines.append(f"MISSING asset boundary (out-of-scope): {o['path']} ({o['reason']})")
    for i in report.get("deletion_impacts", []):
        if i.get("tables_status") == "UNKNOWN":
            lines.append(f"MISSING deletion history (UNKNOWN): {i['deleted_path']}")
    for si in report.get("seed_uniqueness_issues", []):
        if si.get("dialect_check") == "UNKNOWN":
            lines.append(f"MISSING reliable SQL analysis (UNKNOWN): {si['file']}")
        else:
            lines.append(f"MISSING seed idempotency: {si['file']} "
                         f"line {si.get('line', '?')} ({si['issue']})")
    for di in report.get("ddl_idempotency_issues", []):
        if di.get("issue") == "MYSQL_SP_GUARD_PRESENT":
            continue
        if di.get("dialect_check") == "UNKNOWN":
            lines.append(f"MISSING reliable SQL analysis (UNKNOWN): {di['file']}")
        else:
            lines.append(f"MISSING DDL idempotency: {di['file']} "
                         f"table {di.get('table', '?')} line {di.get('line', '?')}")
    return lines


def print_report(report):
    """Human-readable stdout; key markers within the first 5000 chars (gate)."""
    s = report.get("summary", {})
    print("=== AEGIS Asset Checker v%s ===" % VERSION)
    print("execution_status: %s" % report["execution_status"])
    print("project_root: %s" % report["project_root"])
    print("scanned_modules: %d  test_files: %d  assets: %d  references: %d" % (
        len(report.get("scanned_modules", [])), report.get("test_files_scanned", 0),
        report.get("assets_scanned", 0), report.get("references_found", 0)))
    markers = _marker_lines(report)
    if markers:
        print("---- markers ----")
        for ln in markers[:40]:
            print(ln)
        if len(markers) > 40:
            print("... and %d more markers (see artifact)" % (len(markers) - 40))
    print("---- summary ----")
    print("missing_fixtures: %d  deletion_impacts: %d  seed_issues: %d  ddl_issues: %d" % (
        s.get("missing_fixtures", 0), s.get("deletion_impacts", 0),
        s.get("seed_issues", 0), s.get("ddl_issues", 0)))
    print("unsupported_languages: %d  unknown_owner_tables: %d  ambiguous: %d" % (
        s.get("unsupported_languages", 0), s.get("unknown_owner_tables", 0),
        s.get("ambiguous_references", 0)))
    print("dialect_check_status: %s" % report.get("dialect_check_status", "SKIPPED"))
    for r in report.get("reasons", [])[:20]:
        print("reason: %s" % r)
    if report["execution_status"] == STATUS_BLOCKED:
        print("BLOCKED: asset scan could not complete (non-PASS)")


def main(argv=None):
    ap = argparse.ArgumentParser(description="AEGIS project-aware asset checker")
    ap.add_argument("mode", nargs="?", default="scan", choices=["scan", "test"])
    ap.add_argument("--config", default=None,
                    help="path to aegis-project.yaml (default: discover from cwd)")
    ap.add_argument("--json", action="store_true",
                    help="print the full report JSON to stdout instead of text")
    args = ap.parse_args(argv)
    if args.mode == "test":
        return _self_test()
    config_path = (Path(args.config).resolve() if args.config
                   else Path(os.getcwd()) / DEFAULT_CONFIG_RELPATH)
    report = scan_project(config_path)
    from core.engine.artifact import ArtifactWriteError
    try:
        write_artifacts(report, report["project_root"])
    except (ArtifactWriteError, OSError) as exc:
        # WP-13 WP-01: a runtime artifact write failure must be an explicit
        # fail-closed BLOCKED, never a bare crash (which the scheduler would
        # otherwise surface as an opaque EXECUTION_FAILED).
        report["execution_status"] = STATUS_BLOCKED
        report.setdefault("reasons", []).append(f"ASSET_ARTIFACT_WRITE_FAILED:{exc}")
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_report(report)
    if report["execution_status"] in (STATUS_BLOCKED, STATUS_UNKNOWN):
        return 2
    return 0


def _self_test():
    """Production-pure self test: simulated scenarios run ONLY on temp projects.

    Never touches real project assets, never injects synthetic refs into a real
    scan. The canonical 20-scenario matrix lives in tests/test_asset_check.py.
    """
    import tempfile
    with tempfile.TemporaryDirectory(prefix="aegis-asset-selftest-") as td:
        root = Path(td)
        (root / ".aegis").mkdir()
        (root / "m/src/test/java").mkdir(parents=True)
        (root / "sql").mkdir()
        (root / "sql/seed.sql").write_text(
            "CREATE TABLE IF NOT EXISTS t_demo (id INT);\n"
            "INSERT IGNORE INTO t_demo VALUES (1);\n", encoding="utf-8")
        (root / "m/src/test/java/DemoTest.java").write_text(
            'class DemoTest { String f = "sql/seed.sql"; }', encoding="utf-8")
        (root / ".aegis/aegis-project.yaml").write_text(
            "schema_version: 1\nproject:\n  project_id: selftest\n  project_name: Selftest\n  root: ..\n"
            "technology:\n  java:\n    enabled: true\nmodules:\n"
            "  - module_id: m\n    module_path: m\n    kind: java\n"
            "    source_roots: [src/main/java]\n    test_roots: [src/test/java]\n"
            "    owned_tables: [t_demo]\n", encoding="utf-8")
        report = scan_project(root / ".aegis/aegis-project.yaml")
        ok = (report["execution_status"] == STATUS_PASS
              and report["test_files_scanned"] == 1
              and not report["missing_fixtures"])
        print("self_test (temp project): %s" % ("PASS" if ok else "FAIL"))
        print("execution_status: %s" % report["execution_status"])
        return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:  # R2: artifact write failure -> BLOCKED, never PASS
        print(f"asset-check: BLOCKED (artifact write failed: {exc})", file=sys.stderr)
        sys.exit(4)
